"""One synthetic native-route/worker contract for versioned ordinary rule exceptions."""

from hashlib import sha256
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import main, service
from app.config import EXPLICIT_RULE_EXCEPTION_POLICY_KEY, EXPLICIT_RULE_EXCEPTION_POLICY_V1
from app.db import AnalysisRunRow, SessionLocal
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


def _frozen(run_id):
    with SessionLocal() as db:
        row = db.get(AnalysisRunRow, run_id)
        assert row is not None
        return row.batch_mode, row.batch_coverage, service.run_input_metadata(db, run_id)


def _assert_action_sources(client, run, wanted, *, draft_sha, version, first_line):
    route = f"/api/v1/analysis-runs/{run}"
    response = client.get(route + "/issues")
    assert response.status_code == 200
    seen = set()
    for issue in response.json():
        if issue["category"] != "world_rule_conflict":
            continue
        assert issue["metadata"]["key"] == "scope_action:砂纹库:刻纹针"
        pair = issue["evidence"]
        assert len(pair) == 2  # Unknown permission is not a denied witness.
        assert pair[0]["text"] == _RULE
        assert pair[-1]["text"] in {_ACTION_A, _ACTION_B}
        seen.add(pair[-1]["text"])
        for index, evidence in enumerate(pair):
            preview = client.get(route + "/evidence-preview", params={
                "kind": "issue", "item_id": issue["id"], "evidence_index": index,
            })
            assert preview.status_code == 200
            r = preview.json()
            assert r["source"]["source_run_id"] == run and r["source"]["provenance"] == "run_input"
            assert r["source"]["document_version"] == (1 if index == 0 else version)
            assert r["source"]["content_sha256"] == (
                sha256(_RULE.encode()).hexdigest() if index == 0 else draft_sha
            )
            assert [line["text"] for line in r["lines"] if line["is_evidence"]] == [evidence["text"]]
            assert evidence["line_start"] == (1 if index == 0 else first_line + (evidence["text"] == _ACTION_B))
    assert seen == wanted


def test_signed_ordinary_creation_retry_and_recheck_freeze_rule_exception_policy(monkeypatch, capsys):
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

    with _required_auth(), TestClient(main.app) as client, patch("app.main.dispatch_analysis") as dispatch:
        client.headers.update(_register(client, "rule-exception-fixture-author"))
        project = _project(client)["id"]
        _document(client, project, name="砂纹库规约.md", role="canon", publication="published", content=_RULE)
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
        _assert_action_sources(client, unsigned_report, {_ACTION_B},
                               draft_sha=sha256(_DRAFT.encode()).hexdigest(), version=1, first_line=2)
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
        assert _frozen(fresh)[1][_KEY] == _VERSION
        assert _frozen(fresh)[1]["recheck_expected_input_signature"] == recheck_intent["expected_input_signature"]
        again = client.post(recheck_route, json=recheck_intent,
                            headers={"Idempotency-Key": "fixture-signed-rule-exception-recheck"})
        assert again.status_code == 202 and again.json()["id"] == fresh
        assert dispatch.call_count == dispatches + 1

        service.execute_analysis(fresh, raise_on_failure=True)
        report = client.get(f"/api/v1/analysis-runs/{fresh}").json()
        assert report["status"] == "completed"
        assert (report["prompt_tokens"], report["completion_tokens"]) == (0, 0)
        _assert_action_sources(client, fresh, {_ACTION_A, _ACTION_B},
                               draft_sha=sha256(_REVISION.encode()).hexdigest(), version=2, first_line=3)
        _assert_action_sources(client, unsigned_report, {_ACTION_B},
                               draft_sha=sha256(_DRAFT.encode()).hexdigest(), version=1, first_line=2)
        assert _frozen(unsigned_report) == old_state and not attempts

    with capsys.disabled():
        print("P74 signed rule exceptions: frozen ordinary routes, retries and dual sources verified")
