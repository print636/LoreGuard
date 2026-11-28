"""The public example is separate from the author's explicit private import."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import main, story_samples
from app.db import AnalysisRunRow, DocumentRow, ProjectRow, SessionLocal
from tests.test_review_batch import _document, _register, _required_auth

SAMPLE = "/api/v1/story-samples/foggy-ferry"
CREATE = SAMPLE + "/projects"
SOURCE = Path(__file__).resolve().parents[1] / "examples" / "knowledge-timing"
SOURCE_FILES = {
    "history": "01-published-history.md",
    "draft-v1": "02-draft.md",
    "revision-v2": "03-draft-revised.md",
}


@pytest.fixture(autouse=True)
def _clear_limits():
    main.write_limiter.events.clear()
    yield
    main.write_limiter.events.clear()


def _counts():
    with SessionLocal() as db:
        return tuple(db.scalar(select(func.count()).select_from(model))
                     for model in (ProjectRow, DocumentRow, AnalysisRunRow))


def _fail(_reason):
    raise AssertionError("sample routes do not call or configure models")


def test_public_info_and_original_attachments_create_nothing():
    with _required_auth(), TestClient(main.app) as guest:
        before = _counts()
        with patch.object(story_samples.PublicStoryFile, "read", side_effect=AssertionError("metadata opens body")):
            metadata = guest.get(SAMPLE)
        assert metadata.status_code == 200
        sample = metadata.json()
        assert sample["slug"] == "foggy-ferry" and sample["title"] == "薄雾渡口"
        assert len(sample["files"]) == 3 and "1026-06-17" not in metadata.text
        for asset in sample["files"]:
            assert asset["download_url"] == f"{SAMPLE}/files/{asset['key']}"
            response = guest.get(asset["download_url"])
            assert response.status_code == 200 and response.content == (SOURCE / SOURCE_FILES[asset["key"]]).read_bytes()
            assert response.headers["Content-Type"] == "text/markdown; charset=utf-8"
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.headers["Content-Disposition"].startswith("attachment;")
            assert unquote(response.headers["Content-Disposition"].split("filename*=UTF-8''")[1]) == asset["filename"]
        assert guest.get(SAMPLE + "/files/README.md").status_code == 404
        assert guest.post(CREATE, headers={"Idempotency-Key": "guest-op"}).status_code == 401
        assert _counts() == before


def test_instance_anonymous_mode_allows_reading_but_not_creating_private_sample():
    with TestClient(main.app) as guest:
        before = _counts()
        assert guest.get(SAMPLE).status_code == 200
        assert guest.post(CREATE, headers={"Idempotency-Key": "anon-op"}).status_code == 401
        assert _counts() == before


def test_explicit_author_copy_is_atomic_idempotent_and_preserves_later_edits():
    with _required_auth(), TestClient(main.app) as owner:
        owner.headers.update(_register(owner, "sample-owner"))
        before = _counts()
        assert owner.post(CREATE, headers={
            "Idempotency-Key": "sample-1", "X-CSRF-Token": "",
        }).status_code == 403
        assert owner.post(CREATE).status_code == 422
        assert owner.post(CREATE, headers={"Idempotency-Key": "bad key"}).status_code == 422
        assert owner.post(CREATE, headers={"Idempotency-Key": "sample-1"},
                          json={"project_id": "must-not-be-accepted"}).status_code == 422
        assert _counts() == before

        read = story_samples.PublicStoryFile.read

        def watch(asset):
            assert asset.key != "revision-v2", "revision source should not be touched during creation"
            return read(asset)

        headers = {"Idempotency-Key": "sample-same-attempt"}
        with (
            patch.object(story_samples.PublicStoryFile, "read", new=watch),
            patch("app.main.account_provider_runtime", side_effect=_fail),
            patch("app.main.dispatch_analysis", side_effect=_fail),
            ThreadPoolExecutor(max_workers=3) as pool,
        ):
            replies = list(pool.map(lambda _: owner.post(CREATE, headers=headers), range(3)))
        responses = [response.json() for response in replies]
        for response in replies:
            assert response.status_code == 201, response.text
            assert response.headers["Cache-Control"] == "private, no-store"
        assert len({r["id"] for r in responses}) == 1
        assert sum(not r["deduplicated"] for r in responses) == 1
        created = responses[0]
        project_id = created["id"]
        assert created["document_count"] == 2 and set(created["documents"]) == {"history", "draft_v1"}
        assert _counts() == (before[0] + 1, before[1] + 2, before[2])
        docs_url = f"/api/v1/projects/{project_id}/documents"
        docs = {item["id"]: item for item in owner.get(docs_url).json()}
        with SessionLocal() as db:
            for key, expected_public_key in [("history", "history"), ("draft_v1", "draft-v1")]:
                seed = created["documents"][key]
                metadata = docs[seed["document_id"]]
                assert metadata["name"] == seed["filename"] and metadata["version"] == seed["version"] == 1
                assert metadata["active"] and metadata["document_role"] == "chapter"
                assert metadata["narrative_context"]["resolution_state"] == "unresolved"
                assert metadata["narrative_context"]["publication_status"] == "draft"
                assert metadata["narrative_context"]["scope"]["timeline_key"] == "main"
                assert db.get(DocumentRow, seed["document_id"]).content.encode("utf-8") == (
                    SOURCE / SOURCE_FILES[expected_public_key]
                ).read_bytes()

        history = created["documents"]["history"]
        history_url = f"{docs_url}/{history['document_id']}"
        publish = {"expected_revision": 1, "expected_document_version": 1}
        assert owner.post(history_url + "/publish", json=publish).status_code == 409
        confirmed = owner.post(history_url + "/narrative-context/revisions", json={
            "expected_revision": 1, "resolution_state": "confirmed", "publication_status": "draft",
            "scope": {"timeline_key": "main"},
        })
        assert confirmed.status_code == 201
        published = owner.post(history_url + "/publish", json={**publish, "expected_revision": 2})
        assert published.status_code == 201 and published.json()["publication_status"] == "published"

        renamed = owner.patch(f"/api/v1/projects/{project_id}/metadata", json={
            "expected_revision": 1, "name": "作者新名称", "description": "私有修订说明",
        })
        assert renamed.status_code == 200, renamed.text
        original_draft = created["documents"]["draft_v1"]
        replacement = _document(owner, project_id, name=original_draft["filename"], role="chapter",
                                publication="draft", content="这是作者自己的第二版。",
                                replace_document_id=original_draft["document_id"])
        with patch.object(story_samples.PublicStoryFile, "read", side_effect=AssertionError("replay reread source")):
            replay = owner.post(CREATE, headers=headers)
        assert replay.status_code == 201 and replay.json()["deduplicated"]
        assert replay.json()["id"] == project_id and replay.json()["name"] == "作者新名称"
        assert replay.json()["documents"] == created["documents"]
        assert _counts() == (before[0] + 1, before[1] + 3, before[2])
        active_after = {item["id"]: item for item in owner.get(docs_url).json()}
        assert active_after[history["document_id"]]["narrative_context"]["publication_status"] == "published"
        assert replacement["id"] in active_after and original_draft["document_id"] not in active_after

        with TestClient(main.app) as other:
            other.headers.update(_register(other, "another-author"))
            assert other.get(docs_url).status_code == 404
            isolated = other.post(CREATE, headers=headers)
            assert isolated.status_code == 201
            other_sample = isolated.json()
            assert not other_sample["deduplicated"] and other_sample["id"] != project_id
            assert other_sample["documents"]["history"]["document_id"] != history["document_id"]
            assert owner.get(f"/api/v1/projects/{other_sample['id']}/documents").status_code == 404


def test_missing_one_seed_does_not_write_and_same_key_can_retry():
    with _required_auth(), TestClient(main.app) as owner:
        owner.headers.update(_register(owner, "sample-retry"))
        before = _counts()
        original = story_samples.PublicStoryFile.read

        def fail_v1(asset):
            if asset.key == "draft-v1":
                raise story_samples.StorySampleUnavailable
            return original(asset)

        with patch.object(story_samples.PublicStoryFile, "read", new=fail_v1):
            failed = owner.post(CREATE, headers={"Idempotency-Key": "retryable"})
        assert failed.status_code == 503
        assert failed.json()["detail"]["code"] == "story_sample_unavailable"
        assert _counts() == before
        created = owner.post(CREATE, headers={"Idempotency-Key": "retryable"})
        assert created.status_code == 201 and not created.json()["deduplicated"]
        again = owner.post(CREATE, headers={"Idempotency-Key": "genuinely-new-intent"})
        assert again.status_code == 201 and again.json()["id"] != created.json()["id"]
        assert _counts() == (before[0] + 2, before[1] + 4, before[2])
