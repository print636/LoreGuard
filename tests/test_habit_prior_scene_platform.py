"""Exercise native stage, private digest persistence, and the existing observation GET."""
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.character_consistency_stage import CharacterConsistencyStage
from app.character_drift import CHARACTER_HABIT_PRIOR_SCENE_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT
from app.character_habit_prior_scene_storage import HABIT_PRIOR_SCENE_REFS_KEY
from app.config import CHARACTER_TARGET_FOCUS_POLICY_V1, HABIT_PRIOR_SCENE_POLICY_V1, HABIT_SCENE_POLICY_V1
from app.db import AccountProviderConfigRow, AnalysisDiagnosticRow, AnalysisRunRow, SessionLocal
from app.main import app, write_limiter
from app.service import _CharacterConsistencyAccountingProvider, execute_analysis
from tests.test_character_consistency_stage import (
    QueueProvider, _confirm_only_candidate, _context, _create_document, _new_run, _record, _response, _run_stage, _settings,
)
from tests.test_character_observation_pipeline import _new_review
from tests.test_character_target_focus import focused_response
from tests.test_habit_scene_policy import AuthorSettings
from tests.test_selected_claim_resolution_policy import POLICIES


def test_native_worker_persists_prior_scene_used_on_the_matched_frozen_action():
    """Fixture provider at the model boundary only; no synthetic public payload or write of the scene reference."""
    actor = "柳湄"
    trait_key = "rehearsal_tempo_feedback"
    scene_label = "剧团闭门联排"
    profile = "柳湄在剧团闭门联排时，总等当前乐段结束才提醒乐手改节拍。"
    scene = "这是剧团自己的闭门联排。观众席还没开放，谱架都已摆好。"
    action_quote = "柳湄当即叫乐手停下，要求从第二小节重来"
    action = "柳湄听出第二小节慢了一拍。乐段还没结束，" + action_quote + "。"
    profile_content = "# 角色档案：柳湄\n\n" + profile + "\n"
    draft_content = "# 开场前的空座\n\n" + scene + "\n\n" + action + "\n"
    inputs = dict(character=actor, dimension="contextual_behavior", trait_key=trait_key)
    setting_record = _record(**inputs, evidence=profile, polarity="positive", kind="explicit_declaration", line=3)
    setting_record["context"] = scene_label
    action_record = _record(**inputs, evidence=action, polarity="negative", kind="action", line=5,
                            statement="柳湄当即叫乐手停下")
    sent = []

    class FixtureProvider:
        def complete(self, system, user):
            if system == CHARACTER_HABIT_PRIOR_SCENE_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT:
                request = json.loads(user)
                sent.append(request)
                row, = [x for x in request["evidence"] if x["id"].startswith("C")]
                assert row["text"] == action
                assert row["line_start"] == row["line_end"] == 5
                assert row["prior_scene"] == {"line_start": 3, "line_end": 3, "text": scene}
                assert scene_label not in row["text"]
                response = focused_response(request, verdict="needs_confirmation", relation="not_established", basis="none")
                event, = response["events"]
                event["object_match"] = "not_applicable"
                event["situation_match"] = "same"
                event["context_checks"] = [{"citation": row["id"], "relation": "same",
                    "quote": "柳湄当即叫乐手停下", "prior_scene_quote": scene}]
            else:
                records = [action_record] if action in user else [setting_record] if profile in user else []
                response = json.loads(_response(*records))
            return SimpleNamespace(text=json.dumps(response, ensure_ascii=False), prompt_tokens=15, completion_tokens=49)

    provider = FixtureProvider()
    base_run = CharacterConsistencyStage.run

    def run_with_fixture_provider(stage, *args, **kwargs):
        assert stage.settings._character_habit_prior_scene_policy == HABIT_PRIOR_SCENE_POLICY_V1
        stage.provider = _CharacterConsistencyAccountingProvider(stage.settings, stage.provider.usage,
            signal_provider=provider, drift_provider=provider)
        return base_run(stage, *args, **kwargs)

    write_limiter.events.clear()
    with TestClient(app) as client:
        pid = client.post("/api/v1/projects", json={"name": "prior-scene-worker-" + uuid4().hex}).json()["id"]
        profile_doc = _create_document(client, pid, name="profile.md", role="character_profile",
            content=profile_content, narrative_context=_context(publication="unknown"))
        seed = _new_run(client, pid)
        _run_stage(seed, QueueProvider(_response(setting_record)))
        _confirm_only_candidate(client, pid, seed)

        draft = _create_document(client, pid, name="current.md", role="chapter",
            content=draft_content, narrative_context=_context(publication="draft"))
        run_id = _new_review(client, pid, draft["id"])
        with SessionLocal() as db:
            run = db.get(AnalysisRunRow, run_id)
            owner = run.requested_by_user_id
            revision = (db.scalar(select(func.max(AccountProviderConfigRow.revision)).where(
                AccountProviderConfigRow.user_id == owner)) or 0) + 1
            fixture_account = AccountProviderConfigRow(user_id=owner, revision=revision,
                base_url="https://prior-scene-fixture.invalid/v1", model_name="no-network-fixture",
                endpoint_sha256=uuid4().hex*2, state="usable")
            db.add(fixture_account)
            db.flush()
            config_id = fixture_account.id
            run.provider_config_id = config_id
            run.batch_coverage = {**run.batch_coverage, **POLICIES, "character_review_enabled": True,
                "character_baseline_run_id": seed, "habit_scene_policy": HABIT_SCENE_POLICY_V1,
                "target_focus_policy": CHARACTER_TARGET_FOCUS_POLICY_V1,
                "habit_prior_scene_policy": HABIT_PRIOR_SCENE_POLICY_V1}
            db.commit()

        native = AuthorSettings(_env_file=None, **{**_settings().model_dump(),
            "enable_model_extraction": False, "enable_review_agent": False, "enable_embeddings": False,
            "provider_runtime_config_id": config_id, "provider_runtime_user_id": owner,
            "character_consistency_stage_token_budget": 100000, "per_run_token_budget": 120000})
        runtime = SimpleNamespace(settings=native, identity=None, available=True, unavailable_reason=None)
        with patch("app.service.runtime_for_analysis_run", return_value=runtime), patch.object(CharacterConsistencyStage, "run", run_with_fixture_provider):
            execute_analysis(run_id, raise_on_failure=True)
        rp = f"/api/v1/analysis-runs/{run_id}"
        with SessionLocal() as db:
            assert db.get(AnalysisRunRow, run_id).status == "completed"
            durable = db.get(AnalysisDiagnosticRow, run_id).payload["character_consistency"]
        assert len(sent) == 1, (durable.get("failure_diagnostic_v1"), durable.get("case_trace"), durable.get("reason_counts"))
        ref, = durable[HABIT_PRIOR_SCENE_REFS_KEY]["references"]
        assert ref["scene_line"] == 3 and ref["relation"] == "same"
        assert ref["scene_sha256"] == sha256(scene.encode()).hexdigest()
        assert ref["content_sha256"] == sha256(draft_content.encode()).hexdigest()
        assert durable["case_trace"][0]["final_outcome"] == "needs_confirmation"
        assert client.get(rp + "/issues").json() == []

        response = client.get(rp + "/character-observations")
        assert response.status_code == 200
        observation, = [x for x in response.json()["items"] if x["evidence"]["text"] == action]
        assert observation["observation_id"] == ref["observation_id"]
        assert observation["evidence"]["line_start"] == observation["evidence"]["line_end"] == 5
        match, = [x for x in observation["matches"] if x["status"] == "matched"]
        assert match["baseline"]["input_id"] == ref["baseline_input_id"]
        assert match["baseline"]["payload"]["evidence"][0]["document_id"] == profile_doc["id"]
        assert match["scene_context"] == {"relation": "same", "source": {"document_name": draft["name"],
            "document_version": 1, "line_start": 3, "line_end": 3, "text": scene}}
        public = client.get(rp + "/diagnostics").json()["character_consistency"]
        assert HABIT_PRIOR_SCENE_REFS_KEY not in public
