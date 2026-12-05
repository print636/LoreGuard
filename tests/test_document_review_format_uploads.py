"""Synthetic upload-side checks for the server-owned review format freeze.

These tests never start an analysis task or call a model. The logical document
name can survive a replacement while the newly uploaded file changes format.
"""

from hashlib import sha256

import pytest
from sqlalchemy import func, select

from app.db import (
    DocumentRevisionReviewFormatRow,
    DocumentRow,
    DocumentUploadReceiptRow,
)
from tests.test_docx_import import make_docx
from tests.test_project_import_foundation_api import _upload, foundation_api


def _assert_frozen(db, *, document_id: str, kind: str) -> None:
    document = db.get(DocumentRow, document_id)
    frozen = db.get(DocumentRevisionReviewFormatRow, document_id)
    assert document is not None and frozen is not None
    assert document.review_format_version == 1
    assert frozen.document_id == document.id
    assert frozen.project_id == document.project_id
    assert frozen.document_version == document.version
    assert frozen.content_sha256 == sha256(document.content.encode("utf-8")).hexdigest()
    assert frozen.interpretation_kind == kind


@pytest.mark.parametrize(
    (
        "original_name", "original_bytes", "replacement_name",
        "replacement_bytes", "first_kind", "new_kind",
    ),
    [
        (
            "chapter.md",
            "第一章：主角进入旧城。".encode("utf-8"),
            "structured.json",
            b'{"directives":[]}',
            "plain_text",
            "json_directives",
        ),
        (
            "chapter.json",
            b'{"directives":[]}',
            "prose.md",
            "第二章：主角离开旧城。".encode("utf-8"),
            "json_directives",
            "plain_text",
        ),
    ],
)
def test_no_key_multipart_replacement_freezes_actual_format_not_logical_name(
    foundation_api,
    original_name: str,
    original_bytes: bytes,
    replacement_name: str,
    replacement_bytes: bytes,
    first_kind: str,
    new_kind: str,
) -> None:
    state = foundation_api
    original = _upload(state, key=None, name=original_name, body=original_bytes)
    assert original.status_code == 201, original.text
    old = original.json()

    replacement = _upload(
        state,
        key=None,
        name=replacement_name,
        body=replacement_bytes,
        fields={"replace_document_id": old["id"]},
    )
    assert replacement.status_code == 201, replacement.text
    new = replacement.json()
    assert (new["name"], new["version"]) == (original_name, 2)
    assert new["uploaded_filename"] == replacement_name
    assert new["replaces_document_id"] == old["id"]
    assert "deduplicated" not in new
    assert "interpretation_kind" not in new  # frozen policy is not public yet

    with state.sessions() as db:
        old_row = db.get(DocumentRow, old["id"])
        new_row = db.get(DocumentRow, new["id"])
        assert old_row.content == original_bytes.decode("utf-8")
        assert new_row.content == replacement_bytes.decode("utf-8")
        assert old_row.active is False and new_row.active is True
        _assert_frozen(db, document_id=old["id"], kind=first_kind)
        _assert_frozen(db, document_id=new["id"], kind=new_kind)
        assert db.scalar(select(func.count()).select_from(DocumentUploadReceiptRow)) == 0


def test_docx_replacement_freezes_plain_text_and_preserves_extracted_body(
    foundation_api,
) -> None:
    state = foundation_api
    original = _upload(state, key=None, name="chapter.json", body=b'{"directives":[]}')
    assert original.status_code == 201, original.text
    replacement = _upload(
        state,
        key=None,
        name="editor.docx",
        body=make_docx("<w:p><w:r><w:t>Word 解析文本</w:t></w:r></w:p>"),
        fields={"replace_document_id": original.json()["id"]},
    )
    assert replacement.status_code == 201, replacement.text
    new = replacement.json()
    assert (new["name"], new["uploaded_format"], new["version"]) == (
        "chapter.json", "docx", 2,
    )
    with state.sessions() as db:
        assert db.get(DocumentRow, new["id"]).content == "Word 解析文本"
        _assert_frozen(db, document_id=new["id"], kind="plain_text")


def test_keyed_replay_does_not_create_another_review_format_row(foundation_api) -> None:
    state = foundation_api
    args = {"key": "format-freeze", "name": "chapter.md", "body": b"public synthetic text"}
    first = _upload(state, **args)
    replay = _upload(state, **args)
    assert first.status_code == replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["deduplicated"] is True
    with state.sessions() as db:
        _assert_frozen(db, document_id=first.json()["id"], kind="plain_text")
        assert db.scalar(select(func.count()).select_from(DocumentRow)) == 1
        assert db.scalar(select(func.count()).select_from(DocumentRevisionReviewFormatRow)) == 1
        assert db.scalar(select(func.count()).select_from(DocumentUploadReceiptRow)) == 1


def test_legacy_keyed_replay_does_not_backfill_review_format(foundation_api) -> None:
    state = foundation_api
    args = {"key": "legacy-replay", "name": "legacy.md", "body": b"public synthetic text"}
    first = _upload(state, **args)
    assert first.status_code == 201, first.text
    document_id = first.json()["id"]
    # Simulate a pre-freeze saved document and its existing upload receipt.
    with state.sessions() as db:
        document = db.get(DocumentRow, document_id)
        frozen = db.get(DocumentRevisionReviewFormatRow, document_id)
        document.review_format_version = None
        db.delete(frozen)
        db.commit()

    replay = _upload(state, **args)
    assert replay.status_code == 201, replay.text
    assert replay.json()["id"] == document_id
    assert replay.json()["deduplicated"] is True
    with state.sessions() as db:
        assert db.get(DocumentRow, document_id).review_format_version is None
        assert db.get(DocumentRevisionReviewFormatRow, document_id) is None
        assert db.scalar(select(func.count()).select_from(DocumentUploadReceiptRow)) == 1
