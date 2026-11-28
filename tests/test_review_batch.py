from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.character_consistency_stage import CharacterConsistencyStage
from app.db import (
    AnalysisRunInputContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    DocumentContextRow,
    SessionLocal,
)
from app.domain import ConsistencyIssue, EvidenceSpan, IssueCategory, Severity
from app.main import (
    _begin_project_write_transaction,
    _review_batch_selection,
    app,
    prepare_document_version,
    settings,
    write_limiter,
)
from app.pipeline import AnalysisPipeline, BaselineExtractor, DocumentInput, PipelineResult
from app.service import (
    _character_stage_settings_for_run,
    _enforce_draft_issue_boundary,
    _load_verified_snapshot,
    execute_analysis,
)


@pytest.fixture(autouse=True)
def _clear_write_limiter():
    write_limiter.events.clear()
    yield
    write_limiter.events.clear()


def _scope(branch: str | None = None) -> dict:
    payload: dict = {"timeline_key": "main"}
    if branch is not None:
        payload["branch"] = {
            "path": ["main", branch],
            "exclusive_group": "route",
        }
    return payload


def _document(
    client: TestClient,
    project_id: str,
    *,
    name: str,
    role: str,
    publication: str,
    confirmed: bool = True,
    branch: str | None = None,
    content: str | None = None,
    replace_document_id: str | None = None,
) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/documents/text",
        json={
            "name": name,
            "content": content or f"{name} 的正文",
            "replace_document_id": replace_document_id,
            "document_role": role,
            "narrative_context": {
                "resolution_state": "confirmed" if confirmed else "unresolved",
                "publication_status": publication,
                "scope": _scope(branch),
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _project(client: TestClient) -> dict:
    response = client.post(
        "/api/v1/projects", json={"name": f"审查批次-{uuid4().hex}"}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_legacy_missing_or_empty_body_keeps_full_review_contract():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        document = _document(
            client,
            project["id"],
            name="legacy.md",
            role="chapter",
            publication="unknown",
            confirmed=False,
        )
        missing = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs"
        )
        empty = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs", json={}
        )
    assert missing.status_code == 202, missing.text
    assert empty.status_code == 202, empty.text
    for response in (missing, empty):
        batch = response.json()["review_batch"]
        assert batch["mode"] == "full_review"
        assert batch["sensitivity"] == "balanced"
        assert batch["target_document_ids"] == [document["id"]]


def test_draft_review_freezes_targets_authority_history_and_visible_exclusions():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        canon = _document(
            client,
            project["id"],
            name="world.md",
            role="canon",
            publication="published",
        )
        profile = _document(
            client,
            project["id"],
            name="character.md",
            role="character_profile",
            publication="unknown",
        )
        history = _document(
            client,
            project["id"],
            name="chapter-01.md",
            role="chapter",
            publication="published",
            branch="route-a",
        )
        draft = _document(
            client,
            project["id"],
            name="chapter-02.md",
            role="chapter",
            publication="draft",
            branch="route-a",
        )
        unresolved = _document(
            client,
            project["id"],
            name="chapter-unconfirmed.md",
            role="chapter",
            publication="draft",
            confirmed=False,
        )
        incompatible = _document(
            client,
            project["id"],
            name="other-route.md",
            role="chapter",
            publication="published",
            branch="route-b",
        )
        retired = _document(
            client,
            project["id"],
            name="retired-world.md",
            role="canon",
            publication="retired",
        )
        response = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={
                "mode": "draft_review",
                "target_document_ids": [draft["id"]],
                "sensitivity": "exploratory",
            },
        )
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        status = client.get(f"/api/v1/analysis-runs/{run_id}").json()

    batch = status["review_batch"]
    assert batch["mode"] == "draft_review"
    assert batch["sensitivity"] == "exploratory"
    assert batch["target_document_ids"] == [draft["id"]]
    assert set(batch["background_document_ids"]) == {
        canon["id"],
        profile["id"],
        history["id"],
    }
    excluded = {
        row["document_id"]: row["reason"]
        for row in batch["excluded_documents"]
    }
    assert excluded[unresolved["id"]] == "narrative_context_unconfirmed"
    assert excluded[incompatible["id"]] == "narrative_scope_incompatible"
    assert excluded[retired["id"]] == "retired_document"
    roles = {
        row["document_id"]: row["batch_role"]
        for row in status["input_documents"]
    }
    assert roles[draft["id"]] == "target"
    assert all(roles[row_id] == "background" for row_id in batch["background_document_ids"])


def test_auto_selection_excludes_unconfirmed_and_non_chapter_drafts():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        valid = _document(
            client,
            project["id"],
            name="valid.md",
            role="chapter",
            publication="in_review",
        )
        unresolved = _document(
            client,
            project["id"],
            name="unresolved.md",
            role="chapter",
            publication="draft",
            confirmed=False,
        )
        false_target = _document(
            client,
            project["id"],
            name="draft-canon.md",
            role="canon",
            publication="draft",
        )
        response = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={"mode": "draft_review"},
        )
    assert response.status_code == 202, response.text
    batch = response.json()["review_batch"]
    assert batch["target_document_ids"] == [valid["id"]]
    reasons = {
        row["document_id"]: row["reason"]
        for row in batch["excluded_documents"]
    }
    assert reasons[unresolved["id"]] == "narrative_context_unconfirmed"
    assert reasons[false_target["id"]] == "draft_excluded_from_background"
    assert batch["background_document_ids"] == []
    target_reasons = {
        row["document_id"]: row["reason"]
        for row in batch["target_selection_exclusions"]
    }
    assert target_reasons[false_target["id"]] == "target_must_be_chapter"


def test_explicit_invalid_and_cross_project_targets_fail_closed():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        first = _project(client)
        second = _project(client)
        unresolved = _document(
            client,
            first["id"],
            name="unresolved.md",
            role="chapter",
            publication="draft",
            confirmed=False,
        )
        foreign = _document(
            client,
            second["id"],
            name="foreign.md",
            role="chapter",
            publication="draft",
        )
        blocked = client.post(
            f"/api/v1/projects/{first['id']}/analysis-runs",
            json={"mode": "draft_review", "target_document_ids": [unresolved["id"]]},
        )
        hidden = client.post(
            f"/api/v1/projects/{first['id']}/analysis-runs",
            json={"mode": "draft_review", "target_document_ids": [foreign["id"]]},
        )
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "invalid_draft_review_targets"
    assert hidden.status_code == 404


def test_chapter_only_review_freezes_explicit_draft_without_formal_documents():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        draft = _document(
            client, project["id"], name="new.md", role="chapter", publication="draft"
        )
        retired = _document(
            client, project["id"], name="old-world.md", role="canon",
            publication="retired",
        )
        retired_profile = _document(
            client, project["id"], name="old-profile.md", role="character_profile",
            publication="retired",
        )
        reference = _document(
            client, project["id"], name="notes.md", role="reference",
            publication="published",
        )
        response = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={
                "mode": "draft_review",
                "target_document_ids": [draft["id"]],
                "no_formal_context_expected": True,
            },
        )
        assert response.status_code == 202, response.text
        status = client.get(f"/api/v1/analysis-runs/{response.json()['id']}").json()
    assert status["review_batch"]["no_formal_context_expected"] is True
    assert status["review_batch"]["target_document_ids"] == [draft["id"]]
    assert status["review_batch"]["background_document_ids"] == []
    assert [row["document_id"] for row in status["input_documents"]] == [draft["id"]]
    assert {row["document_id"] for row in status["review_batch"]["excluded_documents"]} == {
        retired["id"], retired_profile["id"], reference["id"],
    }


@pytest.mark.parametrize(
    ("role", "publication", "confirmed"),
    [
        ("canon", "published", True),
        ("canon", "unknown", False),
        ("canon", "retired", False),
        ("character_profile", "draft", True),
        ("character_profile", "retired", False),
        ("chapter", "published", True),
        ("chapter", "published", False),
    ],
)
def test_chapter_only_review_rejects_active_formal_context(
    role: str, publication: str, confirmed: bool,
):
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        draft = _document(
            client, project["id"], name="new.md", role="chapter", publication="draft"
        )
        formal = _document(
            client, project["id"], name="other.md", role=role,
            publication=publication, confirmed=confirmed,
            branch="route-b",  # Even incompatible formal context must be visible.
        )
        path = f"/api/v1/projects/{project['id']}/analysis-runs"
        guarded = client.post(
            path,
            json={
                "mode": "draft_review",
                "target_document_ids": [draft["id"]],
                "no_formal_context_expected": True,
            },
        )
        legacy = client.post(
            path,
            json={
                "mode": "draft_review",
                "target_document_ids": [draft["id"]],
            },
        )
    assert guarded.status_code == 409, guarded.text
    detail = guarded.json()["detail"]
    assert detail["code"] == "formal_context_present"
    assert [row["document_id"] for row in detail["blocking_documents"]] == [formal["id"]]
    assert legacy.status_code == 202, legacy.text
    assert legacy.json()["review_batch"]["no_formal_context_expected"] is False


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "full_review", "no_formal_context_expected": True},
        {"mode": "baseline_build", "no_formal_context_expected": True},
        {"mode": "draft_review", "no_formal_context_expected": True},
        {
            "mode": "draft_review",
            "target_document_ids": [],
            "no_formal_context_expected": True,
        },
    ],
)
def test_chapter_only_opt_in_requires_explicit_draft_targets(body: dict):
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        _document(
            client, project["id"], name="new.md", role="chapter", publication="draft"
        )
        response = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs", json=body
        )
    assert response.status_code == 422, response.text


def test_chapter_only_recheck_rejects_new_formal_context():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        draft = _document(
            client, project["id"], name="new.md", role="chapter",
            publication="draft", content="第一版",
        )
        baseline = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={
                "mode": "draft_review",
                "target_document_ids": [draft["id"]],
                "no_formal_context_expected": True,
            },
        )
        assert baseline.status_code == 202, baseline.text
        with SessionLocal() as db:
            db.get(AnalysisRunRow, baseline.json()["id"]).status = "completed"
            db.commit()
        _document(
            client, project["id"], name="new.md", role="chapter",
            publication="draft", content="第二版", replace_document_id=draft["id"],
        )
        _document(
            client, project["id"], name="new-world.md", role="canon",
            publication="published", confirmed=False,
        )
        response = client.post(
            f"/api/v1/analysis-runs/{baseline.json()['id']}/rechecks"
        )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "formal_context_present"


def test_sqlite_formal_upload_commits_before_chapter_only_guard_reads():
    """A concurrent upload must not slip between the guard and run snapshot."""
    upload_locked = Event()
    release_upload = Event()
    analysis_trying = Event()

    def paused_prepare(*args, **kwargs):
        result = prepare_document_version(*args, **kwargs)
        upload_locked.set()
        if not release_upload.wait(5):
            raise AssertionError("timed out while holding the upload transaction")
        return result

    def observed_begin(db):
        if upload_locked.is_set():
            analysis_trying.set()
        return _begin_project_write_transaction(db)

    with (
        TestClient(app) as upload_client,
        TestClient(app) as analysis_client,
        patch("app.main.dispatch_analysis"),
    ):
        project = _project(upload_client)
        draft = _document(
            upload_client, project["id"], name="draft.md", role="chapter",
            publication="draft",
        )
        upload_path = f"/api/v1/projects/{project['id']}/documents/text"
        run_path = f"/api/v1/projects/{project['id']}/analysis-runs"
        with (
            patch("app.main.prepare_document_version", side_effect=paused_prepare),
            patch("app.main._begin_project_write_transaction", side_effect=observed_begin),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            upload = pool.submit(
                upload_client.post,
                upload_path,
                json={
                    "name": "new-world.md", "content": "世界规则",
                    "document_role": "canon",
                    "narrative_context": {
                        "resolution_state": "confirmed",
                        "publication_status": "published",
                    },
                },
            )
            try:
                assert upload_locked.wait(5)
                analysis = pool.submit(
                    analysis_client.post,
                    run_path,
                    json={
                        "mode": "draft_review",
                        "target_document_ids": [draft["id"]],
                        "no_formal_context_expected": True,
                    },
                )
                assert analysis_trying.wait(5)
                assert not analysis.done()
            finally:
                release_upload.set()
            upload_response = upload.result(timeout=5)
            analysis_response = analysis.result(timeout=5)
    assert upload_response.status_code == 201, upload_response.text
    assert analysis_response.status_code == 409, analysis_response.text
    assert analysis_response.json()["detail"]["code"] == "formal_context_present"


def test_sqlite_chapter_only_snapshot_finishes_before_later_formal_upload():
    selected = Event()
    release_analysis = Event()
    upload_trying = Event()

    def paused_selection(*args, **kwargs):
        result = _review_batch_selection(*args, **kwargs)
        selected.set()
        if not release_analysis.wait(5):
            raise AssertionError("timed out while holding the analysis transaction")
        return result

    def observed_begin(db):
        if selected.is_set():
            upload_trying.set()
        return _begin_project_write_transaction(db)

    with (
        TestClient(app) as analysis_client,
        TestClient(app) as upload_client,
        patch("app.main.dispatch_analysis"),
    ):
        project = _project(analysis_client)
        draft = _document(
            analysis_client, project["id"], name="draft.md", role="chapter",
            publication="draft",
        )
        run_path = f"/api/v1/projects/{project['id']}/analysis-runs"
        upload_path = f"/api/v1/projects/{project['id']}/documents/text"
        with (
            patch("app.main._review_batch_selection", side_effect=paused_selection),
            patch("app.main._begin_project_write_transaction", side_effect=observed_begin),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            analysis = pool.submit(
                analysis_client.post,
                run_path,
                json={
                    "mode": "draft_review",
                    "target_document_ids": [draft["id"]],
                    "no_formal_context_expected": True,
                },
            )
            try:
                assert selected.wait(5)
                upload = pool.submit(
                    upload_client.post,
                    upload_path,
                    json={
                        "name": "later-world.md", "content": "世界规则",
                        "document_role": "canon",
                        "narrative_context": {
                            "resolution_state": "confirmed",
                            "publication_status": "published",
                        },
                    },
                )
                assert upload_trying.wait(5)
                assert not upload.done()
            finally:
                release_analysis.set()
            analysis_response = analysis.result(timeout=5)
            upload_response = upload.result(timeout=5)
    assert analysis_response.status_code == 202, analysis_response.text
    assert analysis_response.json()["review_batch"]["background_document_ids"] == []
    assert upload_response.status_code == 201, upload_response.text


def test_baseline_build_has_only_background_and_excludes_draft():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        canon = _document(
            client, project["id"], name="world.md", role="canon", publication="unknown"
        )
        history = _document(
            client,
            project["id"],
            name="old.md",
            role="chapter",
            publication="published",
        )
        draft = _document(
            client,
            project["id"],
            name="new.md",
            role="chapter",
            publication="draft",
        )
        response = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={"mode": "baseline_build", "sensitivity": "conservative"},
        )
    assert response.status_code == 202, response.text
    batch = response.json()["review_batch"]
    assert batch["target_document_ids"] == []
    assert set(batch["background_document_ids"]) == {canon["id"], history["id"]}
    assert any(
        row["document_id"] == draft["id"]
        and row["reason"] == "draft_excluded_from_baseline"
        for row in batch["excluded_documents"]
    )


@pytest.mark.parametrize("mode", ["baseline_build", "draft_review"])
def test_guided_batch_background_authority_is_role_and_status_bound(mode: str):
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project_id = _project(client)["id"]
        documents = {
            name: _document(
                client,
                project_id,
                name=f"{name}.md",
                role=role,
                publication=publication,
                confirmed=confirmed,
            )
            for name, role, publication, confirmed in (
                ("canon_unknown", "canon", "unknown", True),
                ("profile_published", "character_profile", "published", True),
                ("history_published", "chapter", "published", True),
                ("reference_published", "reference", "published", True),
                ("canon_draft", "canon", "draft", True),
                ("profile_in_review", "character_profile", "in_review", True),
                ("chapter_unknown", "chapter", "unknown", True),
                ("chapter_in_review", "chapter", "in_review", True),
                ("retired", "canon", "retired", True),
                ("unconfirmed", "canon", "published", False),
                ("target", "chapter", "draft", True),
            )
        }
        request: dict = {"mode": mode}
        if mode == "draft_review":
            request["target_document_ids"] = [documents["target"]["id"]]
        response = client.post(
            f"/api/v1/projects/{project_id}/analysis-runs", json=request
        )
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        status = client.get(f"/api/v1/analysis-runs/{run_id}").json()

    batch = status["review_batch"]
    eligible_background_ids = {
        documents[name]["id"]
        for name in ("canon_unknown", "profile_published", "history_published")
    }
    target_id = documents["target"]["id"]
    assert set(batch["background_document_ids"]) == eligible_background_ids
    assert batch["target_document_ids"] == (
        [target_id] if mode == "draft_review" else []
    )
    excluded = {
        row["document_id"]: row["reason"]
        for row in batch["excluded_documents"]
    }
    draft_reason = (
        "draft_excluded_from_baseline"
        if mode == "baseline_build"
        else "draft_excluded_from_background"
    )
    expected_reasons = {
        "reference_published": "not_authority_or_published_history",
        "canon_draft": draft_reason,
        "profile_in_review": draft_reason,
        "chapter_unknown": "not_authority_or_published_history",
        "chapter_in_review": draft_reason,
        "retired": "retired_document",
        "unconfirmed": "narrative_context_unconfirmed",
    }
    if mode == "baseline_build":
        expected_reasons["target"] = draft_reason
    for name, reason in expected_reasons.items():
        assert excluded[documents[name]["id"]] == reason

    # The public frozen-input projection is also the worker's input allowlist:
    # excluded documents cannot seed formal character candidates in this run.
    input_documents = {
        row["document_id"]: row for row in status["input_documents"]
    }
    expected_frozen_ids = eligible_background_ids | (
        {target_id} if mode == "draft_review" else set()
    )
    assert set(input_documents) == expected_frozen_ids
    assert status["input_snapshot_available"] is True
    for document_id in eligible_background_ids:
        frozen = input_documents[document_id]
        assert frozen["batch_role"] == "background"
        assert frozen["narrative_context"]["resolution_state"] == "confirmed"
        assert frozen["content_sha256"]
        assert frozen["narrative_context_sha256"]
    if mode == "draft_review":
        assert input_documents[target_id]["batch_role"] == "target"

    with SessionLocal() as db:
        frozen_documents, metadata = _load_verified_snapshot(db, run_id)
        bound = CharacterConsistencyStage(settings=settings)._bind_frozen_documents(
            db,
            run_id=run_id,
            documents=frozen_documents,
            metadata=metadata,
            reasons=Counter(),
        )
    source_kinds = {row.document.id: row.source_kind for row in bound}
    assert set(source_kinds) == expected_frozen_ids
    for name in ("canon_unknown", "profile_published"):
        assert source_kinds[documents[name]["id"]] == "formal_character_profile"
    assert source_kinds[documents["history_published"]["id"]] == "published_history"
    if mode == "draft_review":
        assert source_kinds[target_id] == "draft"


def test_idempotency_binds_normalized_batch_intent():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        draft = _document(
            client,
            project["id"],
            name="draft.md",
            role="chapter",
            publication="draft",
        )
        path = f"/api/v1/projects/{project['id']}/analysis-runs"
        headers = {"Idempotency-Key": f"batch-{uuid4().hex}"}
        body = {
            "mode": "draft_review",
            "target_document_ids": [draft["id"]],
            "sensitivity": "balanced",
        }
        first = client.post(path, headers=headers, json=body)
        replay = client.post(path, headers=headers, json=body)
        changed = client.post(
            path,
            headers=headers,
            json={**body, "sensitivity": "exploratory"},
        )
    assert first.status_code == replay.status_code == 202
    assert first.json()["id"] == replay.json()["id"]
    assert replay.json()["deduplicated"] is True
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "idempotency_key_conflict"


def test_chapter_only_flag_is_bound_to_idempotency_key():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        draft = _document(
            client, project["id"], name="draft.md", role="chapter", publication="draft"
        )
        path = f"/api/v1/projects/{project['id']}/analysis-runs"
        headers = {"Idempotency-Key": f"chapter-only-{uuid4().hex}"}
        body = {
            "mode": "draft_review",
            "target_document_ids": [draft["id"]],
            "no_formal_context_expected": True,
        }
        first = client.post(path, headers=headers, json=body)
        replay = client.post(path, headers=headers, json=body)
        changed = client.post(
            path,
            headers=headers,
            json={**body, "no_formal_context_expected": False},
        )
    assert first.status_code == replay.status_code == 202
    assert first.json()["id"] == replay.json()["id"]
    assert replay.json()["deduplicated"] is True
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "idempotency_key_conflict"


def test_retry_copies_frozen_batch_semantics():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        _document(
            client, project["id"], name="world.md", role="canon", publication="published"
        )
        draft = _document(
            client,
            project["id"],
            name="draft.md",
            role="chapter",
            publication="draft",
        )
        original = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={
                "mode": "draft_review",
                "target_document_ids": [draft["id"]],
                "sensitivity": "exploratory",
            },
        ).json()
        with SessionLocal() as db:
            db.get(AnalysisRunRow, original["id"]).status = "failed"
            db.commit()
        retry = client.post(f"/api/v1/analysis-runs/{original['id']}/retry")
        assert retry.status_code == 202, retry.text
        retried = client.get(f"/api/v1/analysis-runs/{retry.json()['id']}").json()
        original_status = client.get(
            f"/api/v1/analysis-runs/{original['id']}"
        ).json()
    assert retried["review_batch"] == original["review_batch"]
    assert [row["batch_role"] for row in retried["input_documents"]] == [
        row["batch_role"]
        for row in original_status["input_documents"]
    ]


def test_draft_recheck_replaces_only_logical_targets_and_rederives_background():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        world = _document(
            client, project["id"], name="world.md", role="canon", publication="published"
        )
        draft = _document(
            client,
            project["id"],
            name="draft.md",
            role="chapter",
            publication="draft",
            content="第一版",
        )
        baseline = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={"mode": "draft_review", "target_document_ids": [draft["id"]]},
        ).json()
        with SessionLocal() as db:
            db.get(AnalysisRunRow, baseline["id"]).status = "completed"
            db.commit()
        current = _document(
            client,
            project["id"],
            name="draft.md",
            role="chapter",
            publication="draft",
            content="第二版",
            replace_document_id=draft["id"],
        )
        unrelated = _document(
            client,
            project["id"],
            name="another-draft.md",
            role="chapter",
            publication="draft",
        )
        response = client.post(
            f"/api/v1/analysis-runs/{baseline['id']}/rechecks"
        )
        assert response.status_code == 202, response.text
        batch = response.json()["review_batch"]
    assert batch["target_document_ids"] == [current["id"]]
    assert batch["background_document_ids"] == [world["id"]]
    assert unrelated["id"] not in batch["target_document_ids"]


def _issue(*document_ids: str) -> ConsistencyIssue:
    return ConsistencyIssue(
        category=IssueCategory.fact_conflict,
        severity=Severity.high,
        confidence=0.9,
        title="冲突",
        explanation="冲突",
        evidence=[
            EvidenceSpan(
                document_id=document_id,
                document_name=f"{document_id}.md",
                line_start=1,
                line_end=1,
                text="证据",
            )
            for document_id in document_ids
        ],
        suggestion="核对",
    )


def test_draft_issue_boundary_suppresses_background_only_findings():
    result = PipelineResult(
        issues=[_issue("background"), _issue("background", "target")]
    )
    documents = [
        DocumentInput(id="background", name="world.md", content="设定"),
        DocumentInput(id="target", name="draft.md", content="新稿"),
    ]
    _enforce_draft_issue_boundary(
        result,
        batch_mode="draft_review",
        input_metadata=[
            {"document_id": "background", "batch_role": "background"},
            {"document_id": "target", "batch_role": "target"},
        ],
        documents=documents,
    )
    assert len(result.issues) == 1
    assert {span.document_id for span in result.issues[0].evidence} == {
        "background",
        "target",
    }
    assert result.diagnostics["review_batch"][
        "suppressed_background_only_issues"
    ] == 1


@pytest.mark.parametrize(
    "sensitivity", ["conservative", "balanced", "exploratory"]
)
def test_run_sensitivity_drives_stage_local_settings_without_global_mutation(
    sensitivity: str,
):
    global_value = settings.character_consistency_sensitivity
    run = AnalysisRunRow(project_id=str(uuid4()), sensitivity=sensitivity)
    local = _character_stage_settings_for_run(settings, run)
    assert local.character_consistency_sensitivity == sensitivity
    assert settings.character_consistency_sensitivity == global_value


def test_context_confirmation_can_correct_role_and_stale_cas_rolls_back_role():
    with TestClient(app) as client:
        project = _project(client)
        document = _document(
            client,
            project["id"],
            name="misclassified.md",
            role="chapter",
            publication="draft",
            confirmed=False,
        )
        path = (
            f"/api/v1/projects/{project['id']}/documents/{document['id']}"
            "/narrative-context/revisions"
        )
        corrected = client.post(
            path,
            json={
                "expected_revision": 1,
                "document_role": "canon",
                "resolution_state": "confirmed",
                "publication_status": "published",
                "scope": _scope(),
            },
        )
        assert corrected.status_code == 201, corrected.text
        assert corrected.json()["document_role"] == "canon"
        assert corrected.json()["authority_tier"] == "core_canon"
        stale = client.post(
            path,
            json={
                "expected_revision": 1,
                "document_role": "chapter",
                "resolution_state": "confirmed",
                "publication_status": "published",
                "scope": _scope(),
            },
        )
        assert stale.status_code == 409
        old_shape = client.post(
            path,
            json={
                "expected_revision": 2,
                "resolution_state": "confirmed",
                "publication_status": "published",
                "scope": _scope(),
            },
        )
        assert old_shape.status_code == 201, old_shape.text
        assert old_shape.json()["document_role"] == "canon"
        shown = client.get(f"/api/v1/projects/{project['id']}").json()
    assert shown["documents"][0]["document_role"] == "canon"
    assert shown["documents"][0]["narrative_context"]["authority_tier"] == "core_canon"


@contextmanager
def _required_auth():
    original = {
        "auth_mode": settings.auth_mode,
        "auth_secret_key": settings.auth_secret_key,
        "auth_cookie_secure": settings.auth_cookie_secure,
        "auth_cookie_samesite": settings.auth_cookie_samesite,
    }
    settings.auth_mode = "required"
    settings.auth_secret_key = "review-batch-permission-test-secret-32-bytes"
    settings.auth_cookie_secure = False
    settings.auth_cookie_samesite = "lax"
    write_limiter.events.clear()
    try:
        yield
    finally:
        for key, value in original.items():
            setattr(settings, key, value)
        write_limiter.events.clear()


def _register(client: TestClient, label: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"{label}-{uuid4().hex}@example.com",
            "password": "correct horse battery staple",
            "display_name": label,
        },
    )
    assert response.status_code == 201, response.text
    return {"X-CSRF-Token": response.headers["X-CSRF-Token"]}


def test_role_correction_and_batch_targets_are_workspace_isolated():
    with _required_auth(), TestClient(app) as owner, TestClient(app) as other:
        owner_headers = _register(owner, "owner")
        other_headers = _register(other, "other")
        project_response = owner.post(
            "/api/v1/projects", headers=owner_headers, json={"name": "private"}
        )
        assert project_response.status_code == 201, project_response.text
        project = project_response.json()
        document_response = owner.post(
            f"/api/v1/projects/{project['id']}/documents/text",
            headers=owner_headers,
            json={
                "name": "draft.md",
                "content": "私有草稿",
                "document_role": "chapter",
                "narrative_context": {
                    "resolution_state": "confirmed",
                    "publication_status": "draft",
                    "scope": _scope(),
                },
            },
        )
        assert document_response.status_code == 201, document_response.text
        document = document_response.json()
        correction = other.post(
            f"/api/v1/projects/{project['id']}/documents/{document['id']}"
            "/narrative-context/revisions",
            headers=other_headers,
            json={
                "expected_revision": 1,
                "document_role": "canon",
                "resolution_state": "confirmed",
                "publication_status": "published",
                "scope": _scope(),
            },
        )
        batch = other.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            headers=other_headers,
            json={
                "mode": "draft_review",
                "target_document_ids": [document["id"]],
            },
        )
    assert correction.status_code == 404
    assert batch.status_code == 404


def test_frozen_signature_and_context_store_batch_roles():
    with TestClient(app) as client, patch("app.main.dispatch_analysis"):
        project = _project(client)
        _document(
            client, project["id"], name="world.md", role="canon", publication="published"
        )
        draft = _document(
            client,
            project["id"],
            name="draft.md",
            role="chapter",
            publication="draft",
        )
        response = client.post(
            f"/api/v1/projects/{project['id']}/analysis-runs",
            json={"mode": "draft_review", "target_document_ids": [draft["id"]]},
        )
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
    with SessionLocal() as db:
        rows = list(
            db.execute(
                select(AnalysisRunInputRow, AnalysisRunInputContextRow)
                .join(
                    AnalysisRunInputContextRow,
                    AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id,
                )
                .where(AnalysisRunInputRow.run_id == run_id)
                .order_by(AnalysisRunInputRow.ordinal)
            ).all()
        )
        assert {context.batch_role for _, context in rows} == {
            "target",
            "background",
        }
        assert db.get(DocumentContextRow, draft["id"]).document_role == "chapter"


def _demo_conflict_topology():
    demo = Path(__file__).resolve().parents[1] / "data" / "demo"
    setting = next(line for line in (demo / "world.md").read_text(encoding="utf-8").splitlines()
                   if line.startswith("@fact"))
    chapter = (demo / "chapter-01.md").read_text(encoding="utf-8").splitlines()
    opposing = next(line for line in chapter if line.startswith("@fact"))
    first_event, second_event = (line for line in chapter if line.startswith("@event"))
    return "\n".join((setting, first_event)), "\n".join((opposing, second_event))


def test_draft_review_prefers_current_evidence_before_background_conflicts():
    # Same demo facts as ordinary prose, with independently readable whole-line sources.
    canon_text = "林澈的发色是银色。\n1026-04-03 10:00，林澈在北港。"
    later_text = "林澈的发色是黑色。\n1026-04-03 10:00，林澈在南塔。"
    with _required_auth(), TestClient(app) as client, patch("app.main.dispatch_analysis"):
        client.headers.update(_register(client, "conflict-author"))
        project = _project(client)["id"]
        common = {"client": client, "project_id": project}
        canon = _document(**common, name="world.md", role="canon", publication="published", content=canon_text)
        history = _document(**common, name="history.md", role="chapter", publication="published", content=later_text)
        draft = _document(**common, name="current.md", role="chapter", publication="draft", content=later_text)
        created = client.post(f"/api/v1/projects/{project}/analysis-runs", json={
            "mode": "draft_review", "target_document_ids": [draft["id"]],
        })
        assert created.status_code == 202, created.text
        batch = created.json()["review_batch"]
        run_id = created.json()["id"]
        run_url = f"/api/v1/analysis-runs/{run_id}"
        frozen = client.get(run_url).json()["input_documents"]
        assert [row["document_id"] for row in frozen] == [canon["id"], history["id"], draft["id"]]
        assert [row["batch_role"] for row in frozen] == ["background", "background", "target"]
        assert batch["target_document_ids"] == [draft["id"]]
        # The accepted run must keep v1, even though the live draft now agrees with the canon.
        _document(**common, name="current.md", role="chapter", publication="draft", content=canon_text,
                  replace_document_id=draft["id"])
        execute_analysis(run_id, raise_on_failure=True)
        assert client.get(run_url).json()["status"] == "completed"
        issues = client.get(run_url + "/issues").json()
        assert Counter(issue["category"] for issue in issues) == {"fact_conflict": 1, "location_collision": 1}
        for issue in issues:
            line_number = 1 if issue["category"] == "fact_conflict" else 2
            assert {evidence["document_id"] for evidence in issue["evidence"]} == {canon["id"], draft["id"]}
            for index, evidence in enumerate(issue["evidence"]):
                assert evidence["line_start"] == evidence["line_end"] == line_number
                response = client.get(run_url + "/evidence-preview", params={
                    "kind": "issue", "item_id": issue["id"], "evidence_index": index,
                })
                assert response.status_code == 200, response.text
                preview = response.json()
                assert preview["source"]["availability"] == "full_context"
                assert preview["source"]["document_version"] == 1
                original = canon_text if evidence["document_id"] == canon["id"] else later_text
                assert [row["text"] for row in preview["lines"]] == original.splitlines()
                assert [row["line_number"] for row in preview["lines"] if row["is_evidence"]] == [line_number]


def test_rule_target_priority_preserves_first_valid_pair_and_legacy_fallback():
    canon_text, later_text = _demo_conflict_topology()
    canon, history, target = (
        DocumentInput(id=name, name=name + ".md", content=text)
        for name, text in (("canon", canon_text), ("history", later_text), ("target", later_text))
    )
    metadata = [{"document_id": doc.id, "batch_role": "target" if doc == target else "background"}
                for doc in (canon, history, target)]
    scoped = AnalysisPipeline(extractor=BaselineExtractor(), target_document_ids=frozenset({target.id}))
    for docs in ([canon, history, target], [canon, target, history]):
        result = scoped.run(docs)
        _enforce_draft_issue_boundary(result, batch_mode="draft_review", input_metadata=metadata, documents=docs)
        assert Counter(issue.category for issue in result.issues) == {
            IssueCategory.fact_conflict: 1, IssueCategory.location_collision: 1,
        }
        assert all({span.document_id for span in issue.evidence} == {"canon", "target"} for issue in result.issues)
    # When target pairs are absent, the old background selection still reaches late suppression.
    quiet_target = DocumentInput(id=target.id, name=target.name, content="新稿暂不涉及这些设定。")
    docs = [canon, history, quiet_target]
    result = scoped.run(docs)
    assert len(result.issues) == 2 and all({span.document_id for span in issue.evidence} == {"canon", "history"}
                                           for issue in result.issues)
    _enforce_draft_issue_boundary(result, batch_mode="draft_review", input_metadata=metadata, documents=docs)
    assert not result.issues and result.diagnostics["review_batch"]["suppressed_background_only_issues"] == 2
    legacy = AnalysisPipeline(extractor=BaselineExtractor()).run([canon, history, target])
    assert len(legacy.issues) == 2 and all({span.document_id for span in issue.evidence} == {"canon", "history"}
                                           for issue in legacy.issues)


def test_rule_target_priority_keeps_fact_time_and_location_permission_gates():
    canon = DocumentInput(id="canon", name="canon.md", content="\n".join((
        '@fact subject="叶峤" predicate="徽章颜色" value="银色" time="1027-03-05 09:00" | 09:00，叶峤的徽章是银色的。',
        '1027-03-05 09:00，叶峤在雾港。',
        '管理局向叶峤签发瞬时通行许可：允许从雾港抵达山门，有效期从1027-03-01 00:00到1027-03-20 18:00，当前有效。',
    )))
    target = DocumentInput(id="target", name="new.md", content="\n".join((
        '@fact subject="叶峤" predicate="徽章颜色" value="银色" time="1027-03-05 09:00" | 09:00，叶峤的徽章仍是银色的。',
        '@fact subject="叶峤" predicate="徽章颜色" value="金色" time="1027-03-05 10:00" | 10:00，叶峤换成金色徽章。',
        '1027-03-05 09:00，叶峤在山门。',
    )))
    result = AnalysisPipeline(extractor=BaselineExtractor(), target_document_ids=frozenset({target.id})).run([canon, target])
    assert Counter(d.kind for d in result.directives) == {"fact": 4, "event": 2}
    assert not result.issues
