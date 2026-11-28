"""Connect the native worker's V4 growth receipt to the existing author reader.

Only the provider and its isolated authorization fixture are controlled; the
frozen inputs, stage, observation journal, database transaction and GET are the
regular implementation. This is a transport/validation test, not a model score.
"""
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.character_consistency_stage import CharacterConsistencyStage
from app.character_drift import CHARACTER_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT
from app.character_explanation_review import (
    EXPLANATION_REVIEW_SCHEMA_V4,
    EXPLANATION_REVIEW_SYSTEM_PROMPT_V4,
    EXPLANATION_REVIEW_USER_PREFIX,
)
from app.character_growth_direction_storage import GROWTH_DIRECTION_REFS_KEY
from app.config import (
    CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1,
    CHARACTER_GROWTH_DIRECTION_POLICY_V1,
    CHARACTER_TARGET_FOCUS_POLICY_V1,
    HABIT_SCENE_POLICY_V1,
)
from app.db import AccountProviderConfigRow, AnalysisDiagnosticRow, AnalysisRunRow, SessionLocal
from app.main import app, write_limiter
from app.service import execute_analysis, _CharacterConsistencyAccountingProvider
from tests.test_character_consistency_stage import (
    _confirmed_speech_project, _context, _create_document, _record, _response,
)
from tests.test_character_explanation_assertions import _settings, selection_for
from tests.test_character_observation_pipeline import _new_review
from tests.test_character_target_focus import focused_response
from tests.test_habit_scene_policy import AuthorSettings
from tests.test_selected_claim_resolution_policy import POLICIES


@pytest.mark.parametrize("direction", ["supports", "opposes"])
def test_native_worker_exposes_committed_growth_direction_on_its_matched_observation(direction):
    supports = direction == "supports"
    profile = "祁雾说话始终简短，这是她稳定的说话方式。"
    practice = "祁雾反复练习完整宣读值班名单"
    refused = "祁雾明确拒绝借点名斥责来练习公开发言"
    growth = f"{practice}，后来已经能把值班名单从头到尾当众读完。{refused}。"
    growth_assertion = practice if supports else refused
    act = "祁雾一口气把值班名单从头到尾读完了" if supports else "祁雾当众逐人点名斥责了足足半刻钟"
    draft = act + "。"
    sends = []

    class FixtureProvider:
        def complete(self, system, user):
            if system == EXPLANATION_REVIEW_SYSTEM_PROMPT_V4:
                sends.append("v4")
                request = json.loads(user.removeprefix(EXPLANATION_REVIEW_USER_PREFIX))
                assert len(request["observations"]) == 1
                current, = request["observations"]
                items = []
                for candidate in request["candidates"]:
                    history = any(growth_assertion in span["text"] for span in candidate["assertion_index"]["assertions"])
                    link = {"observation_citation": current["citation"], "direction": direction,
                            "independence": "independent_fact",
                            "explanation": selection_for(candidate, growth_assertion),
                            "observation": selection_for(current, act)} if history else None
                    items.append({
                        "citation": candidate["citation"], "explanation_type": "growth_or_recovery" if history else "irrelevant",
                        "actuality": "actual", "actor_relation": "same", "axis_relation": "same",
                        "temporal_relation": "prior_or_active", "causal_relation": "explicit_causal" if history and supports else "none",
                        "applicable_observation_citations": [current["citation"]] if history else [],
                        "assertion_links": [link] if history else [],
                    })
                value = {"schema_version": EXPLANATION_REVIEW_SCHEMA_V4,
                         "request_digest": request["request_digest"], "items": items}
            elif system == CHARACTER_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT:
                sends.append("main")
                request = json.loads(user)
                growth_evidence = [row["id"] for row in request["evidence"] if row["id"].startswith("G")]
                if supports:
                    assert growth_evidence == ["G01"]
                    value = focused_response(request, verdict="explained", relation="compatible", basis="none")
                    value["citations"].append("G01")
                else:
                    assert growth_evidence == []
                    value = focused_response(request, verdict="needs_confirmation", relation="not_established", basis="none")
            else:
                sends.append("signal")
                records = []
                if draft in user:
                    records.append(_record(character="祁雾", evidence=draft, polarity="negative",
                        kind="speech_sample", dimension="speech_pattern", trait_key="concise_speech", statement=act))
                elif profile in user:
                    records.append(_record(character="祁雾", evidence=profile, polarity="positive",
                        kind="explicit_declaration", dimension="speech_pattern", trait_key="concise_speech", statement="说话始终简短"))
                value = json.loads(_response(*records))
            return SimpleNamespace(text=json.dumps(value, ensure_ascii=False), prompt_tokens=21, completion_tokens=79)

    write_limiter.events.clear()
    fixture = FixtureProvider()
    base_run = CharacterConsistencyStage.run

    def run_with_fixture_provider(stage, *args, **kwargs):
        assert stage.settings._character_growth_direction_policy == CHARACTER_GROWTH_DIRECTION_POLICY_V1
        stage.provider = _CharacterConsistencyAccountingProvider(
            stage.settings, stage.provider.usage, signal_provider=fixture, drift_provider=fixture)
        return base_run(stage, *args, **kwargs)

    with TestClient(app) as client:
        project_id = _confirmed_speech_project(client)["id"]
        history = _create_document(client, project_id, name="clock-practice.md", role="chapter",
            content=growth, narrative_context=_context(publication="draft"))
        context_api = f"/api/v1/projects/{project_id}/documents/{history['id']}/narrative-context"
        current = client.get(context_api).json()["current"]
        published = client.post(context_api.removesuffix("/narrative-context")+"/publish", json={
            "expected_revision": current["revision"], "expected_document_version": 1,
        })
        assert published.status_code == 201
        target = _create_document(client, project_id, name="clock-current.md", role="chapter",
            content=draft, narrative_context=_context(publication="draft"))
        run_id = _new_review(client, project_id, target["id"])
        with SessionLocal() as db:
            run = db.get(AnalysisRunRow, run_id)
            owner = run.requested_by_user_id
            revision = (db.scalar(select(func.max(AccountProviderConfigRow.revision)).where(
                AccountProviderConfigRow.user_id == owner)) or 0) + 1
            config = AccountProviderConfigRow(user_id=owner, revision=revision, base_url="https://growth-fixture.invalid/v1",
                model_name="growth-no-network-fixture", endpoint_sha256=uuid4().hex*2, state="usable")
            db.add(config)
            db.flush()
            config_id = config.id
            baseline_run_id = db.scalar(select(AnalysisRunRow.id).where(
                AnalysisRunRow.project_id == project_id, AnalysisRunRow.id != run_id))
            assert baseline_run_id
            run.provider_config_id = config_id
            run.batch_coverage = {**run.batch_coverage, **POLICIES, "character_review_enabled": True,
                "character_baseline_run_id": baseline_run_id, "habit_scene_policy": HABIT_SCENE_POLICY_V1, "target_focus_policy": CHARACTER_TARGET_FOCUS_POLICY_V1,
                "explanation_assertions_policy": CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1,
                "growth_direction_policy": CHARACTER_GROWTH_DIRECTION_POLICY_V1}
            db.commit()

        native = AuthorSettings(_env_file=None, **{**_settings().model_dump(),
            "enable_model_extraction": False, "enable_review_agent": False, "enable_embeddings": False,
            "character_explanation_review_v1": True, "provider_runtime_config_id": config_id,
            "provider_runtime_user_id": owner, "character_consistency_stage_token_budget": 100000,
            "per_run_token_budget": 120000})
        runtime = SimpleNamespace(settings=native, identity=None, available=True, unavailable_reason=None)
        with patch("app.service.runtime_for_analysis_run", return_value=runtime), patch.object(CharacterConsistencyStage, "run", run_with_fixture_provider):
            execute_analysis(run_id, raise_on_failure=True)
        with SessionLocal() as db:
            run = db.get(AnalysisRunRow, run_id)
            assert run.status == "completed"
            pending = db.get(AnalysisDiagnosticRow, run_id).payload["character_consistency"]
        assert sends.count("v4") == sends.count("main") == 1, (sends, pending.get("failure_diagnostic_v1"), pending.get("reason_counts"), pending.get("case_trace"))
        receipt, = pending[GROWTH_DIRECTION_REFS_KEY]["receipts"]
        assert receipt["direction"] == direction
        assert receipt["binding"]["links"][0]["explanation"]["document_id"] == history["id"]
        assert pending["case_trace"][0]["final_outcome"] == ("no_issue" if supports else "needs_confirmation")
        assert client.get(f"/api/v1/analysis-runs/{run_id}/issues").json() == []

        result = client.get(f"/api/v1/analysis-runs/{run_id}/character-observations")
        assert result.status_code == 200
        observed, = [item for item in result.json()["items"] if item["evidence"]["text"] == draft]
        current_match, = [m for m in observed["matches"] if m["status"] == "matched"]
        public, = current_match["growth_directions"]
        assert public == {"direction": direction, "source": {"document_name": history["name"], "document_version": 1,
            "line_start": 1, "line_end": 1, "text": growth}}
        assert GROWTH_DIRECTION_REFS_KEY not in client.get(f"/api/v1/analysis-runs/{run_id}/diagnostics").json()["character_consistency"]
        assert "binding" not in public and result.json()["run_id"] == run_id
