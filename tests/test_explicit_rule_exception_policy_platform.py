"""Synthetic native-route/worker contracts for versioned ordinary rule exceptions."""

from hashlib import sha256
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main, service
from app.config import EXPLICIT_RULE_EXCEPTION_POLICY_KEY, EXPLICIT_RULE_EXCEPTION_POLICY_V1
from app.db import AnalysisRunComparisonRow, AnalysisRunRow, SessionLocal
from app.provider import OpenAICompatibleProvider
from tests.test_review_batch import _document, _project, _register, _required_auth


_KEY = EXPLICIT_RULE_EXCEPTION_POLICY_KEY
_VERSION = EXPLICIT_RULE_EXCEPTION_POLICY_V1
_RULE = "在砂纹库内，禁止使用刻纹针。"
_ACTION_A = "孟寻在砂纹库内使用了刻纹针。"
_ACTION_B = "谷和在砂纹库内使用了刻纹针。"
_DRAFT = (
    "@fact subject=孟寻 predicate=rule_exception value=pending "
    "key=scope_action:砂纹库:刻纹针 status=active current=true | 孟寻的许可还在登记。\n"
    + _ACTION_A + "\n" + _ACTION_B
)
_REVISION = "巡检员翻开新的抄录册。\n" + _DRAFT
_SINGLE_DRAFT = _DRAFT.rsplit("\n", 1)[0]
_SINGLE_REVISION = _SINGLE_DRAFT + "\n巡检员翻开新的抄录册。"
_INCOMPATIBLE = "recheck_rule_exception_policy_incompatible"


def _frozen(run_id):
    with SessionLocal() as db:
        row = db.get(AnalysisRunRow, run_id)
        assert row is not None
        return row.batch_mode, row.batch_coverage, service.run_input_metadata(db, run_id)


def _assert_action_sources(client, run, wanted, *, history_id, draft_id, draft_sha, version, first_line):
    route = f"/api/v1/analysis-runs/{run}"
    response = client.get(route + "/issues")
    assert response.status_code == 200
    seen = {}
    for issue in response.json():
        if issue["category"] != "world_rule_conflict":
            continue
        assert issue["metadata"]["key"] == "scope_action:砂纹库:刻纹针"
        pair = issue["evidence"]
        assert len(pair) == 2  # Unknown permission is not a denied witness.
        assert pair[0]["text"] == _RULE and pair[0]["document_id"] == history_id
        assert pair[-1]["text"] in {_ACTION_A, _ACTION_B} and pair[-1]["document_id"] == draft_id
        assert pair[-1]["text"] not in seen
        seen[pair[-1]["text"]] = issue
        for index, evidence in enumerate(pair):
            preview = client.get(route + "/evidence-preview", params={
                "kind": "issue", "item_id": issue["id"], "evidence_index": index,
            })
            assert preview.status_code == 200
            r = preview.json()
            assert r["reference"]["document_id"] == evidence["document_id"]
            assert r["source"]["availability"] == "full_context"
            assert r["source"]["source_run_id"] == run and r["source"]["provenance"] == "run_input"
            assert r["source"]["document_version"] == (1 if index == 0 else version)
            assert r["source"]["content_sha256"] == (
                sha256(_RULE.encode()).hexdigest() if index == 0 else draft_sha
            )
            assert [line["text"] for line in r["lines"] if line["is_evidence"]] == [evidence["text"]]
            assert evidence["line_start"] == (1 if index == 0 else first_line + (evidence["text"] == _ACTION_B))
    assert set(seen) == wanted
    return seen


def _assert_comparable_pair(client, baseline_id, target_id, comparison_id, before, after):
    response = client.get(f"/api/v1/analysis-runs/{target_id}/comparison")
    assert response.status_code == 200
    comparison = response.json()
    assert (comparison["id"], comparison["baseline_run_id"], comparison["target_run_id"]) == (
        comparison_id, baseline_id, target_id,
    )
    assert comparison["status"] == "ready"
    assert comparison["provenance"]["compatibility"]["status"] == "comparable"
    assert comparison["provenance"]["compatibility"]["reasons"] == []
    assert comparison["provenance"]["semantic_equivalence_guaranteed"] is False
    expected = {"persisting": 1, "new": 0, "no_longer_detected": 0, "unverifiable": 0,
                "total_baseline": 1, "total_target": 1}
    assert {key: comparison["summary"][key] for key in expected} == expected
    item, = comparison["items"]
    assert item["outcome"] == "persisting" and item["match_method"] == "rule_identity"
    assert item["baseline_issue"]["id"] == before["id"]
    assert item["target_issue"]["id"] == after["id"]
    assert item["baseline_issue"]["evidence"] == before["evidence"]
    assert item["target_issue"]["evidence"] == after["evidence"]


def _project_runs_and_comparisons(project):
    with SessionLocal() as db:
        return (
            set(db.scalars(select(AnalysisRunRow.id).where(AnalysisRunRow.project_id == project))),
            set(db.scalars(select(AnalysisRunComparisonRow.id).where(AnalysisRunComparisonRow.project_id == project))),
        )


def _forbid_provider(monkeypatch):
    attempts = []

    def no_provider(*_args, **_kwargs):
        attempts.append(True)
        raise AssertionError("this isolated rule comparison must not call a provider")

    monkeypatch.setattr(OpenAICompatibleProvider, "complete", no_provider)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_provider)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_provider)
    assert not any(getattr(main.settings, option) for option in (
        "enable_model_extraction", "enable_review_agent", "enable_embeddings",
        "enable_character_consistency", "enable_evidence_investigator",
        "enable_issue_evidence_review",
    ))
    return attempts


def test_legacy_signed_recheck_keeps_legacy_sources_and_original_retries(monkeypatch, capsys):
    attempts = _forbid_provider(monkeypatch)
    with _required_auth(), TestClient(main.app) as client, patch("app.main.dispatch_analysis") as dispatch:
        client.headers.update(_register(client, "rule-exception-fixture-author"))
        project = _project(client)["id"]
        history = _document(client, project, name="砂纹库规约.md", role="canon", publication="published", content=_RULE)
        draft = _document(
            client, project, name="砂纹库巡检.md", role="chapter", publication="draft", content=_DRAFT,
        )
        launch = f"/api/v1/projects/{project}/analysis-runs"
        intent = {"mode": "draft_review", "target_document_ids": [draft["id"]]}

        def create(body, **headers):
            response = client.post(launch, json=body, headers=headers)
            assert response.status_code == 202
            return response.json()["id"]

        assert client.post(launch, json={**intent, _KEY: _VERSION}).status_code == 422
        unsigned_report = create(intent)
        unsigned_queued = create(intent)
        assert _KEY not in _frozen(unsigned_report)[1] and _KEY not in _frozen(unsigned_queued)[1]

        plan = client.post(launch + "/input-plan", json=intent)
        assert plan.status_code == 200 and _KEY not in plan.json()
        valid_intent = {**intent, "expected_review_plan_signature": plan.json()["plan_signature"]}
        stale = client.post(launch, json={**valid_intent, "expected_review_plan_signature": "0"*64})
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "review_input_plan_changed"
        signed = create(valid_intent, **{"Idempotency-Key": "fixture-signed-rule-exception"})
        assert _frozen(signed)[1][_KEY] == _VERSION
        assert create(valid_intent, **{"Idempotency-Key": "fixture-signed-rule-exception"}) == signed

        # A pre-existing unwritten extension version is read and inherited as
        # opaque metadata. The test only sets this simulated future value.
        unknown = create(valid_intent)
        with SessionLocal() as db:
            row = db.get(AnalysisRunRow, unknown)
            row.batch_coverage = dict(row.batch_coverage, **{_KEY: "unrecognized-rule-exception-version"})
            db.commit()
        for source in (unsigned_queued, signed, unknown):
            assert client.post(f"/api/v1/analysis-runs/{source}/cancel").status_code == 202

        service.execute_analysis(unsigned_report, raise_on_failure=True)
        old_state = _frozen(unsigned_report)
        initial = client.get(f"/api/v1/analysis-runs/{unsigned_report}").json()
        assert initial["status"] == "completed" and _KEY not in initial["review_batch"]
        before_issues = _assert_action_sources(
            client, unsigned_report, {_ACTION_B}, history_id=history["id"], draft_id=draft["id"],
            draft_sha=sha256(_DRAFT.encode()).hexdigest(), version=1, first_line=2,
        )
        revised = _document(
            client, project, name=draft["name"], role="chapter", publication="draft",
            content=_REVISION, replace_document_id=draft["id"],
        )
        assert revised["version"] == 2 and revised["id"] != draft["id"]

        for source in (unsigned_queued, signed, unknown):
            before = _frozen(source)
            retried = client.post(f"/api/v1/analysis-runs/{source}/retry")
            assert retried.status_code == 202
            retry_id = retried.json()["id"]
            assert retry_id != source and _frozen(retry_id) == before == _frozen(source)
            with SessionLocal() as db:
                row = db.get(AnalysisRunRow, retry_id)
                runtime = service._narrative_settings_for_run(main.settings, row)
                assert runtime._explicit_rule_exception_policy == (_VERSION if source == signed else None)

        baseline_path = f"/api/v1/analysis-runs/{unsigned_report}"
        material = client.get(baseline_path + "/material-impact")
        assert material.status_code == 200 and material.json()["recheck"]["can_prepare"] is True
        recheck_intent = {"expected_input_signature": material.json()["recheck"]["input_signature"]}
        recheck_route = baseline_path + "/rechecks"
        assert client.post(recheck_route, json={**recheck_intent, _KEY: _VERSION}).status_code == 422
        stale = client.post(recheck_route, json={"expected_input_signature": "0"*64})
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "recheck_inputs_changed"
        dispatches = dispatch.call_count
        result = client.post(recheck_route, json=recheck_intent,
                             headers={"Idempotency-Key": "fixture-signed-rule-exception-recheck"})
        assert result.status_code == 202
        fresh = result.json()["id"]
        assert result.json()["baseline_run_id"] == unsigned_report
        assert _KEY not in _frozen(fresh)[1]
        assert _frozen(fresh)[1]["recheck_expected_input_signature"] == recheck_intent["expected_input_signature"]
        again = client.post(recheck_route, json=recheck_intent,
                            headers={"Idempotency-Key": "fixture-signed-rule-exception-recheck"})
        assert again.status_code == 202 and again.json()["id"] == fresh
        assert dispatch.call_count == dispatches + 1

        service.execute_analysis(fresh, raise_on_failure=True)
        report = client.get(f"/api/v1/analysis-runs/{fresh}").json()
        assert report["status"] == "completed"
        assert (report["prompt_tokens"], report["completion_tokens"]) == (0, 0)
        after_issues = _assert_action_sources(
            client, fresh, {_ACTION_B}, history_id=history["id"], draft_id=revised["id"],
            draft_sha=sha256(_REVISION.encode()).hexdigest(), version=2, first_line=3,
        )
        _assert_comparable_pair(
            client, unsigned_report, fresh, result.json()["comparison_id"],
            before_issues[_ACTION_B], after_issues[_ACTION_B],
        )
        assert _assert_action_sources(
            client, unsigned_report, {_ACTION_B}, history_id=history["id"], draft_id=draft["id"],
            draft_sha=sha256(_DRAFT.encode()).hexdigest(), version=1, first_line=2,
        ) == before_issues
        assert _frozen(unsigned_report) == old_state and not attempts

    with capsys.disabled():
        print("P77 native legacy recheck: same-policy comparison, retries and dual frozen sources verified")


def test_v1_signed_recheck_keeps_v1_or_rejects_before_side_effects(monkeypatch, capsys):
    attempts = _forbid_provider(monkeypatch)
    with _required_auth(), TestClient(main.app) as client, patch("app.main.dispatch_analysis") as dispatch:
        client.headers.update(_register(client, "rule-exception-v1-fixture-author"))
        project = _project(client)["id"]
        history = _document(client, project, name="砂纹库规约.md", role="canon", publication="published", content=_RULE)
        draft = _document(
            client, project, name="砂纹库独立巡检.md", role="chapter", publication="draft", content=_SINGLE_DRAFT,
        )
        launch = f"/api/v1/projects/{project}/analysis-runs"
        intent = {"mode": "draft_review", "target_document_ids": [draft["id"]]}
        plan = client.post(launch + "/input-plan", json=intent)
        assert plan.status_code == 200
        signed = client.post(launch, json={**intent, "expected_review_plan_signature": plan.json()["plan_signature"]})
        assert signed.status_code == 202
        baseline_id = signed.json()["id"]
        assert _frozen(baseline_id)[1][_KEY] == _VERSION
        service.execute_analysis(baseline_id, raise_on_failure=True)
        baseline_state = _frozen(baseline_id)
        before_issues = _assert_action_sources(
            client, baseline_id, {_ACTION_A}, history_id=history["id"], draft_id=draft["id"],
            draft_sha=sha256(_SINGLE_DRAFT.encode()).hexdigest(), version=1, first_line=2,
        )
        edited = _document(
            client, project, name=draft["name"], role="chapter", publication="draft",
            content=_SINGLE_REVISION, replace_document_id=draft["id"],
        )
        assert edited["version"] == 2 and edited["id"] != draft["id"]
        base_path = f"/api/v1/analysis-runs/{baseline_id}"
        impact = client.get(base_path + "/material-impact")
        assert impact.status_code == 200 and impact.json()["recheck"]["can_prepare"] is True
        payload = {"expected_input_signature": impact.json()["recheck"]["input_signature"]}
        route = base_path + "/rechecks"
        key = {"Idempotency-Key": "fixture-v1-signed-recheck"}
        created = client.post(route, json=payload, headers=key)
        assert created.status_code == 202
        target_id = created.json()["id"]
        comparison_id = created.json()["comparison_id"]
        target_state = _frozen(target_id)
        assert target_state[1][_KEY] == _VERSION and target_state[1]["recheck_baseline_run_id"] == baseline_id
        assert target_state[1]["recheck_expected_input_signature"] == payload["expected_input_signature"]
        assert {(r["document_id"], r["document_version"], r["batch_role"]) for r in target_state[2]} == {
            (history["id"], 1, "background"), (edited["id"], 2, "target"),
        }
        original_ids = _project_runs_and_comparisons(project)
        dispatches = dispatch.call_count

        def reject(body, code, message=None):
            response = client.post(route, json=body)
            assert response.status_code == 409
            detail = response.json()["detail"]
            assert detail["code"] == code
            if message:
                assert message in detail["message"]

        # Even with an otherwise valid material signature, these rejection paths
        # must not resolve a provider, touch the budget, create or dispatch a run.
        with (
            patch("app.main.account_provider_runtime", side_effect=AssertionError("unexpected provider lookup")) as runtime,
            patch("app.main.enforce_daily_model_budget", side_effect=AssertionError("unexpected budget lookup")) as budget,
            patch("app.main.bind_account_provider_to_run", side_effect=AssertionError("unexpected provider binding")) as bind,
        ):
            reject({}, _INCOMPATIBLE, "重新核对本次用稿")
            for flag in (
                "enable_review_agent", "enable_evidence_investigator",
                "enable_issue_evidence_review", "enable_character_consistency",
            ):
                with monkeypatch.context() as scoped:
                    scoped.setattr(main.settings, flag, True)
                    reject(payload, _INCOMPATIBLE, "当前审查设置无法沿用基准报告的许可判定规则")
                    assert getattr(main.settings, flag) is True
                    if flag == "enable_review_agent":
                        reject({"expected_input_signature": "0"*64}, "recheck_inputs_changed")
                        replay = client.post(route, json=payload, headers=key)
                        assert replay.status_code == 202 and replay.json()["id"] == target_id
                        assert replay.json()["comparison_id"] == comparison_id and replay.json()["deduplicated"] is True
            with monkeypatch.context() as scoped:
                scoped.setattr(type(main.settings), "character_review_requires_opt_in", True)
                scoped.setattr(main.settings, "enable_character_consistency", True)
                reject({**payload, "character_review_enabled": True}, "character_baseline_not_ready")
                assert main.settings.enable_character_consistency is True
            runtime.assert_not_called()
            budget.assert_not_called()
            bind.assert_not_called()
        assert dispatch.call_count == dispatches and _project_runs_and_comparisons(project) == original_ids
        assert _frozen(baseline_id) == baseline_state and _frozen(target_id) == target_state

        service.execute_analysis(target_id, raise_on_failure=True)
        report = client.get(f"/api/v1/analysis-runs/{target_id}").json()
        assert report["status"] == "completed" and (report["prompt_tokens"], report["completion_tokens"]) == (0, 0)
        after_issues = _assert_action_sources(
            client, target_id, {_ACTION_A}, history_id=history["id"], draft_id=edited["id"],
            draft_sha=sha256(_SINGLE_REVISION.encode()).hexdigest(), version=2, first_line=2,
        )
        _assert_comparable_pair(client, baseline_id, target_id, comparison_id, before_issues[_ACTION_A], after_issues[_ACTION_A])
        assert _frozen(baseline_id) == baseline_state and _frozen(target_id) == target_state and not attempts

    with capsys.disabled():
        print("P77 native V1 recheck: same-policy comparison and no-side-effect incompatible branches verified")
