"""Author-input preview and run creation verify one project-scoped plan."""
from __future__ import annotations

import re
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select

from app import main
from app.db import (
    AnalysisRunInputRow, AnalysisRunRow, CharacterTraitReviewRow, SessionLocal, engine,
)
from tests.test_character_api_contract import (
    _candidate, _completed_run, _confirm, _project_and_document,
)
from tests.test_review_batch import _document, _project, _register, _required_auth


@pytest.fixture(autouse=True)
def _clear_rate_limit():
    main.write_limiter.events.clear()
    yield
    main.write_limiter.events.clear()


def _paths(project_id):
    launch = f"/api/v1/projects/{project_id}/analysis-runs"
    return launch + "/input-plan", launch


def _request(*targets):
    return {"mode": "draft_review", "target_document_ids": [document["id"] for document in targets]}


def _setup(client):
    project = _project(client)
    project_id = project["id"]
    background = _document(client, project_id, name="设定.md", role="canon",
                           publication="published", branch="故事线一")
    draft = _document(client, project_id, name="章一.md", role="chapter",
                      publication="draft", branch="故事线一")
    return project_id, background, draft


def _plan(client, path, payload):
    response = client.post(path, json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    return response.json()


def _revise_context(client, project_id, document, **changes):
    response = client.post(
        f"/api/v1/projects/{project_id}/documents/{document['id']}/narrative-context/revisions",
        json={"expected_revision": 1, "resolution_state": "confirmed", "publication_status": "draft",
              "scope": document["narrative_context"]["scope"], **changes},
    )
    assert response.status_code == 201, response.text


def _run_count(project_id):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(AnalysisRunRow).where(
            AnalysisRunRow.project_id == project_id
        ))


def test_preview_is_read_only_authorized_and_launch_freezes_same_inputs():
    with _required_auth(), TestClient(main.app) as owner, TestClient(main.app) as stranger:
        owner.headers.update(_register(owner, "plan-owner"))
        project_id, background, first = _setup(owner)
        second = _document(owner, project_id, name="章二.md", role="chapter",
                           publication="in_review", branch="故事线一")
        _document(owner, project_id, name="未选章.md", role="chapter", publication="draft")
        _document(owner, project_id, name="他线设定.md", role="canon",
                  publication="published", branch="别的故事线")
        _document(owner, project_id, name="参考.md", role="reference", publication="published")
        preview, launch = _paths(project_id)
        payload = _request(second, first)
        assert stranger.post(preview, json=payload).status_code == 401
        stranger.headers.update(_register(stranger, "plan-stranger"))
        assert stranger.post(preview, json=payload).status_code == 404
        assert owner.post(preview, headers={"X-CSRF-Token": ""}, json=payload).status_code == 403
        other = _project(owner)
        foreign_draft = _document(owner, other["id"], name="另一个作品.md", role="chapter", publication="draft")
        denied = owner.post(preview, json=_request(foreign_draft))
        assert denied.status_code == 404 and "另一个作品" not in denied.text

        def check_sql(_connection, _cursor, statement, _parameters, _context, _many):
            assert statement.lstrip().upper().startswith(("BEGIN", "SELECT")), statement

        event.listen(engine, "before_cursor_execute", check_sql)
        try:
            with (patch("app.main.account_provider_runtime", side_effect=AssertionError("preview uses provider")),
                  patch("app.main.enforce_daily_model_budget", side_effect=AssertionError("preview checks model budget")),
                  patch("app.main.dispatch_analysis", side_effect=AssertionError("preview dispatches a run"))):
                plan = _plan(owner, preview, payload)
        finally:
            event.remove(engine, "before_cursor_execute", check_sql)
        assert _run_count(project_id) == 0
        assert plan["project_id"] == project_id
        assert re.fullmatch(r"[a-f0-9]{64}", plan["plan_signature"])
        assert plan["intent"]["requested_target_document_ids"] == sorted([first["id"], second["id"]])
        assert plan["intent"]["mode"] == "draft_review"
        assert plan["intent"]["sensitivity"] == "balanced"
        assert plan["intent"]["no_formal_context_expected"] is False
        assert [(item["document_id"], item["publication_status"]) for item in plan["targets"]] == [
            (first["id"], "draft"), (second["id"], "in_review"),
        ]
        assert plan["backgrounds"] == [{
            "document_id": background["id"], "document_name": "设定.md", "document_version": 1,
            "document_role": "canon", "publication_status": "published", "resolution_state": "confirmed",
            "narrative_scope": background["narrative_context"]["scope"],
        }]
        assert plan["excluded_documents_total"] == 3
        assert {item["document_name"]: item["reason"] for item in plan["excluded_documents"]} == {
            "未选章.md": "draft_excluded_from_background",
            "他线设定.md": "narrative_scope_incompatible",
            "参考.md": "not_authority_or_published_history",
        }
        signed = {**_request(first, second), "expected_review_plan_signature": plan["plan_signature"]}
        with patch("app.main.dispatch_analysis") as dispatch:
            accepted = owner.post(launch, json=signed)
        assert accepted.status_code == 202, accepted.text
        dispatch.assert_called_once_with(accepted.json()["id"])
        with SessionLocal() as db:
            run = db.get(AnalysisRunRow, accepted.json()["id"])
            assert run.batch_coverage["expected_review_plan_signature"] == plan["plan_signature"]
            inputs = db.scalars(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == run.id,
            ).order_by(AnalysisRunInputRow.ordinal)).all()
        assert [(row.document_id, row.document_version) for row in inputs] == [
            (background["id"], 1), (first["id"], 1), (second["id"], 1),
        ]


def test_excluded_changes_do_not_invalidate_and_matching_idempotency_replays():
    with TestClient(main.app) as client:
        project_id, _, target = _setup(client)
        excluded = _document(client, project_id, name="未选草稿.md", role="chapter", publication="draft")
        preview, launch = _paths(project_id)
        payload = _request(target)
        initial = _plan(client, preview, payload)
        _document(client, project_id, name=excluded["name"], role="chapter", publication="draft",
                  replace_document_id=excluded["id"], content="未选的新版本。")
        _document(client, project_id, name="新参考.md", role="reference", publication="published")
        # Re-saving the exact same target identity is audit lineage only.
        _revise_context(client, project_id, target)
        second = _plan(client, preview, payload)
        assert second["plan_signature"] == initial["plan_signature"]
        assert second["excluded_documents_total"] == initial["excluded_documents_total"] + 1

        signed = {**payload, "expected_review_plan_signature": initial["plan_signature"]}
        headers = {"Idempotency-Key": "plan-review-agreed"}
        with patch("app.main.dispatch_analysis") as dispatch:
            first = client.post(launch, headers=headers, json=signed)
        assert first.status_code == 202 and dispatch.call_count == 1
        new_target = _document(client, project_id, name=target["name"], role="chapter",
                               publication="draft", replace_document_id=target["id"])
        next_signature = _plan(client, preview, _request(new_target))["plan_signature"]
        assert next_signature != initial["plan_signature"]
        with (patch("app.main.account_provider_runtime", side_effect=AssertionError("must not create")),
              patch("app.main.dispatch_analysis") as dispatch):
            repeat = client.post(launch, headers=headers, json=signed)
            changed = client.post(launch, headers=headers, json={
                **payload, "expected_review_plan_signature": next_signature,
            })
            omitted = client.post(launch, headers=headers, json=payload)
        assert repeat.status_code == 202
        assert repeat.json()["id"] == first.json()["id"] and repeat.json()["deduplicated"]
        assert not dispatch.called
        for response in (changed, omitted):
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "idempotency_key_conflict"
        assert _run_count(project_id) == 1


@pytest.mark.parametrize("change", ["target_version", "scope", "new_effective_background", "intent"])
def test_changed_plan_fails_before_provider_budget_or_dispatch(change):
    with TestClient(main.app) as client:
        project_id, _, target = _setup(client)
        preview, launch = _paths(project_id)
        payload = _request(target)
        plan = _plan(client, preview, payload)
        if change == "target_version":
            _document(client, project_id, name=target["name"], role="chapter", publication="draft",
                      replace_document_id=target["id"])
        elif change == "scope":
            _revise_context(client, project_id, target, scope={"timeline_key": "另一条时间线"})
        elif change == "new_effective_background":
            _document(client, project_id, name="新设定.md", role="canon", publication="published")
        else:
            payload["sensitivity"] = "exploratory"
        with (patch("app.main.account_provider_runtime", side_effect=AssertionError("must not resolve provider")),
              patch("app.main.enforce_daily_model_budget", side_effect=AssertionError("must not check budget")),
              patch("app.main.dispatch_analysis") as dispatch):
            denied = client.post(launch, json={
                **payload, "expected_review_plan_signature": plan["plan_signature"],
            })
        assert denied.status_code == 409, denied.text
        assert denied.json()["detail"]["code"] == "review_input_plan_changed"
        assert not dispatch.called and _run_count(project_id) == 0


def test_confirmed_character_input_changes_plan_but_private_note_does_not():
    with TestClient(main.app) as client:
        project, formal = _project_and_document(client)
        project_id = project["id"]
        target = _document(client, project_id, name="角色剧情.md", role="chapter", publication="draft")
        source = _completed_run(client, project_id)
        candidate_id = _candidate(project_id, source["id"], document_id=formal["id"])
        preview, launch = _paths(project_id)
        payload = _request(target)
        before = _plan(client, preview, payload)
        confirmed = _confirm(client, project_id, candidate_id)
        assert confirmed.status_code == 201, confirmed.text
        with patch("app.main.account_provider_runtime", side_effect=AssertionError("must not resolve provider")):
            denied = client.post(launch, json={
                **payload, "expected_review_plan_signature": before["plan_signature"],
            })
        assert denied.status_code == 409 and denied.json()["detail"]["code"] == "review_input_plan_changed"
        assert _run_count(project_id) == 1
        ready = _plan(client, preview, payload)
        assert ready["plan_signature"] != before["plan_signature"]
        with SessionLocal() as db:
            review = db.scalar(select(CharacterTraitReviewRow).where(
                CharacterTraitReviewRow.candidate_id == candidate_id,
            ))
            review.comment = "这只是测试中的审核备注，不是正文或角色设定"
            db.commit()
        assert _plan(client, preview, payload) == ready


def test_preview_bounds_exclusions_and_rejects_other_request_shapes(monkeypatch):
    monkeypatch.setattr("app.review_input_plan._MAX_VISIBLE_EXCLUSIONS", 1)
    with TestClient(main.app) as client:
        project_id, _, target = _setup(client)
        preview, launch = _paths(project_id)
        for index in (1, 2):
            _document(client, project_id, name=f"参考{index}.md", role="reference", publication="unknown")
        payload = _request(target)
        plan = _plan(client, preview, payload)
        assert len(plan["excluded_documents"]) == 1 and plan["excluded_documents_total"] == 2
        for path, request in [
            (preview, {"mode": "full_review"}),
            (preview, {"mode": "draft_review"}),
            (preview, {**payload, "expected_review_plan_signature": plan["plan_signature"]}),
            (launch, {"mode": "full_review", "expected_review_plan_signature": plan["plan_signature"]}),
            (launch, {**payload, "expected_review_plan_signature": "A" * 64}),
        ]:
            assert client.post(path, json=request).status_code == 422
