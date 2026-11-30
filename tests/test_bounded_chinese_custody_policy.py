"""Native routes freeze the ordinary Chinese custody policy at admission."""
from hashlib import sha256
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main
from app.config import BOUNDED_CHINESE_CUSTODY_POLICY_KEY, BOUNDED_CHINESE_CUSTODY_POLICY_V1
from app.db import AnalysisRunRow, SessionLocal
from app.service import run_input_metadata
from tests.test_review_batch import _document, _project, _register, _required_auth


def _workspace(client):
    client.headers.update(_register(client, "fixture-author"))
    project_id = _project(client)["id"]
    background = _document(
        client, project_id, name="policy-setting.md", role="canon", publication="published",
        content="装订室的线轴统一放在木柜里。",
    )
    draft = _document(
        client, project_id, name="policy-chapter.md", role="chapter", publication="draft",
        content="雨停后，沈青推开装订室的窗。",
    )
    return project_id, background, draft


def _launch(client, project_id, **payload):
    response = client.post(f"/api/v1/projects/{project_id}/analysis-runs", json=payload)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def _saved(run_id):
    with SessionLocal() as db:
        row = db.get(AnalysisRunRow, run_id)
        assert row is not None
        return row.batch_mode, row.batch_coverage, run_input_metadata(db, run_id)


def _fixture_terminal(run_id, status, *, erase_policy=False, alternate_policy=None):
    """Only emulate prior terminal state and legacy/unknown frozen policy metadata."""
    with SessionLocal() as db:
        row = db.get(AnalysisRunRow, run_id)
        assert row is not None and row.status == "queued"
        coverage = dict(row.batch_coverage)
        if erase_policy:
            del coverage[BOUNDED_CHINESE_CUSTODY_POLICY_KEY]
        if alternate_policy is not None:
            coverage[BOUNDED_CHINESE_CUSTODY_POLICY_KEY] = alternate_policy
        row.batch_coverage = coverage
        row.status = status
        db.commit()


def test_ordinary_retry_preserves_version_and_sources_without_rebinding_live_draft():
    with _required_auth(), TestClient(main.app) as client, patch("app.main.dispatch_analysis") as dispatch:
        project_id, background, draft = _workspace(client)
        intent = {"mode": "draft_review", "target_document_ids": [draft["id"]]}
        original = _launch(client, project_id, **intent)
        legacy = _launch(client, project_id, **intent)
        unknown = _launch(client, project_id, **intent)
        _fixture_terminal(original, "failed")
        _fixture_terminal(legacy, "failed", erase_policy=True)
        _fixture_terminal(unknown, "cancelled", alternate_policy="test-future-policy")

        updated = _document(
            client, project_id, name=draft["name"], role="chapter", publication="draft",
            content="装订室合上了窗。", replace_document_id=draft["id"],
        )
        assert updated["id"] != draft["id"] and updated["version"] == 2
        for source, policy in (
            (original, {BOUNDED_CHINESE_CUSTODY_POLICY_KEY: BOUNDED_CHINESE_CUSTODY_POLICY_V1}),
            (legacy, {}),
            (unknown, {BOUNDED_CHINESE_CUSTODY_POLICY_KEY: "test-future-policy"}),
        ):
            before = _saved(source)
            mode, coverage, inputs = before
            assert mode == "draft_review"
            actual_policy = {
                key: value for key, value in coverage.items() if key == BOUNDED_CHINESE_CUSTODY_POLICY_KEY
            }
            assert actual_policy == policy
            assert {(r["document_id"], r["document_version"], r["batch_role"]) for r in inputs} == {
                (draft["id"], 1, "target"),
                (background["id"], 1, "background"),
            }
            retried = client.post(f"/api/v1/analysis-runs/{source}/retry")
            assert retried.status_code == 202, retried.text
            new_id = retried.json()["id"]
            assert new_id != source
            assert _saved(new_id) == before
            assert _saved(source) == before
            dispatch.assert_called_with(new_id)
        assert dispatch.call_count == 6


def test_signed_ordinary_recheck_freezes_its_own_policy_and_rejects_client_policy_injection():
    with _required_auth(), TestClient(main.app) as client, patch("app.main.dispatch_analysis") as dispatch:
        project_id, background, draft = _workspace(client)
        launch = f"/api/v1/projects/{project_id}/analysis-runs"
        intent = {"mode": "draft_review", "target_document_ids": [draft["id"]]}
        rejected = client.post(launch, json={**intent, BOUNDED_CHINESE_CUSTODY_POLICY_KEY: BOUNDED_CHINESE_CUSTODY_POLICY_V1})
        assert rejected.status_code == 422
        dispatch.assert_not_called()

        full = _launch(client, project_id, mode="full_review")
        assert _saved(full)[0] == "full_review"
        assert BOUNDED_CHINESE_CUSTODY_POLICY_KEY not in _saved(full)[1]

        plan = client.post(launch + "/input-plan", json=intent)
        assert plan.status_code == 200, plan.text
        baseline = _launch(
            client, project_id, **intent, expected_review_plan_signature=plan.json()["plan_signature"],
        )
        _fixture_terminal(baseline, "completed", erase_policy=True)
        before = _saved(baseline)
        assert BOUNDED_CHINESE_CUSTODY_POLICY_KEY not in before[1]
        original_inputs = {r["document_id"]: r for r in before[2]}
        assert original_inputs[draft["id"]]["document_version"] == 1

        revised_text = "沈青收好线轴，等雨停后再开窗。"
        revised = _document(
            client, project_id, name=draft["name"], role="chapter", publication="draft",
            content=revised_text, replace_document_id=draft["id"],
        )
        response = client.get(f"/api/v1/analysis-runs/{baseline}/material-impact")
        assert response.status_code == 200, response.text
        plan = response.json()["recheck"]
        assert plan["can_prepare"] is True and len(plan["input_signature"]) == 64
        recheck_path = f"/api/v1/analysis-runs/{baseline}/rechecks"
        checked_intent = {"expected_input_signature": plan["input_signature"]}
        rejected = client.post(recheck_path, json={**checked_intent, BOUNDED_CHINESE_CUSTODY_POLICY_KEY: None})
        assert rejected.status_code == 422
        assert dispatch.call_count == 2

        result = client.post(recheck_path, json=checked_intent)
        assert result.status_code == 202, result.text
        assert result.json()["baseline_run_id"] == baseline
        new_id = result.json()["id"]
        mode, coverage, frozen = _saved(new_id)
        assert mode == "draft_review"
        assert coverage[BOUNDED_CHINESE_CUSTODY_POLICY_KEY] == BOUNDED_CHINESE_CUSTODY_POLICY_V1
        assert coverage["recheck_expected_input_signature"] == plan["input_signature"]
        current_inputs = {r["document_id"]: r for r in frozen}
        assert set(current_inputs) == {background["id"], revised["id"]}
        assert current_inputs[background["id"]] == original_inputs[background["id"]]
        assert current_inputs[revised["id"]]["document_version"] == 2
        assert current_inputs[revised["id"]]["batch_role"] == "target"
        assert current_inputs[revised["id"]]["content_sha256"] == sha256(revised_text.encode("utf-8")).hexdigest()
        assert _saved(baseline) == before
        assert dispatch.call_count == 3
        dispatch.assert_called_with(new_id)
