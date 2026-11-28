"""The fixed, public Foggy Ferry story and its private author-owned copies."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid5

from sqlalchemy import select

from .db import DocumentContextRow, DocumentRow, ProjectRow, WorkspaceRow
from .project_sort import project_name_sort_key
from .narrative_context import add_context_revision

SLUG = "foggy-ferry"
SAMPLE_PATH = f"/api/v1/story-samples/{SLUG}"
TITLE = "薄雾渡口"
PROJECT_NAME = "薄雾渡口 · 原创体验"
INTRODUCTION = (
    "一趟雾中的送药旅程，配有一份历史素材、一份待审稿和一份独立修订稿。"
    "可先阅读原稿，再体验确认章节、发布历史、审查和用修订稿回传的过程。"
)
PROJECT_DESCRIPTION = "LoreGuard 原创试用：先确认两份章节身份，手动发布《值守旧记》，再审查《送药》。"
_SAMPLE_ROOT = Path(__file__).resolve().parents[1] / "examples" / "knowledge-timing"
_OPERATION_NAMESPACE = UUID("b2772347-656e-4bad-8a64-42eab5ac34fb")


@dataclass(frozen=True)
class PublicStoryFile:
    key: str
    source_name: str
    filename: str
    digest: str

    def read(self) -> bytes:
        try:
            data = (_SAMPLE_ROOT / self.source_name).read_bytes()
        except OSError as exc:
            raise StorySampleUnavailable from exc
        if sha256(data).hexdigest() != self.digest:
            raise StorySampleUnavailable
        return data

    def attachment_header(self) -> str:
        return f"attachment; filename={self.source_name}; filename*=UTF-8''{quote(self.filename, safe='')}"


class StorySampleUnavailable(RuntimeError):
    """The expected public manuscript is missing or was altered."""


class StorySampleOperationConflict(RuntimeError):
    """A previously allocated identifier cannot be safely resumed."""


_FILES = (
    PublicStoryFile(
        "history", "01-published-history.md", "薄雾渡口-值守旧记.md",
        "a846c63539f47c2c16ae09b123132daf5c8beef8138884cbddc5b93d47f790f5",
    ),
    PublicStoryFile(
        "draft-v1", "02-draft.md", "薄雾渡口-送药.md",
        "9990df08b209d006dc361bfe13795dd0955ed9883c9d7710ce82b19d3e0fe957",
    ),
    PublicStoryFile(
        "revision-v2", "03-draft-revised.md", "薄雾渡口-送药-修订稿.md",
        "0c3d415e4ffa0a2964b7c2d4a4c77cef4acbc94f9b2b88d2f8ab68709326e69c",
    ),
)
_BY_KEY = {asset.key: asset for asset in _FILES}
_SEED_FILES = (("history", _BY_KEY["history"]), ("draft_v1", _BY_KEY["draft-v1"]))


def foggy_ferry_info() -> dict:
    return {
        "slug": SLUG,
        "title": TITLE,
        "introduction": INTRODUCTION,
        "files": [
            {"key": asset.key, "filename": asset.filename, "download_url": f"{SAMPLE_PATH}/files/{asset.key}"}
            for asset in _FILES
        ],
    }


def foggy_ferry_file(file_key: str) -> PublicStoryFile | None:
    return _BY_KEY.get(file_key)


def _seed_id(project_id: str, key: str) -> str:
    return str(uuid5(UUID(project_id), f"initial-sample-document:{key}"))


def _operation_id(workspace_id: str, user_id: str, operation_key: str) -> str:
    binding = json.dumps([SLUG, workspace_id, user_id, operation_key], separators=(",", ":"))
    return str(uuid5(_OPERATION_NAMESPACE, binding))


def create_foggy_ferry_copy(
    db, *, workspace_id: str, user_id: str, operation_key: str,
) -> dict:
    """Create exactly one private copy per explicit author operation; no review."""
    # Serialize with other copies of the same operation without a new receipt
    # table. The SQLite caller uses BEGIN IMMEDIATE before this work.
    workspace = db.scalar(
        select(WorkspaceRow).where(WorkspaceRow.id == workspace_id).with_for_update()
    )
    if workspace is None:
        raise StorySampleOperationConflict
    project_id = _operation_id(workspace_id, user_id, operation_key)
    project = db.get(ProjectRow, project_id)
    deduplicated = project is not None
    if project is None:
        try:
            seed_bodies = [(key, asset, asset.read().decode("utf-8")) for key, asset in _SEED_FILES]
        except UnicodeDecodeError as exc:
            raise StorySampleUnavailable from exc
        # The replacement draft is not read or uploaded by this operation.
        project = ProjectRow(
            id=project_id, workspace_id=workspace_id, name=PROJECT_NAME,
            name_sort_key=project_name_sort_key(PROJECT_NAME), description=PROJECT_DESCRIPTION,
        )
        db.add(project)
        db.flush()
        for key, asset, body in seed_bodies:
            doc = DocumentRow(
                id=_seed_id(project.id, key), project_id=project.id, name=asset.filename,
                content=body, active=True, version=1,
            )
            db.add(doc)
            db.flush()
            db.add(DocumentContextRow(document_id=doc.id, document_role="chapter", story_scope="global"))
            # Both files are authors' imported drafts. A published-history role
            # can only arise after the author's existing confirm/publish path.
            add_context_revision(
                db, project_id=project.id, document_id=doc.id, document_role="chapter",
                resolution_state="unresolved", publication_status="draft",
                scope={"timeline_key": "main"}, origin="explicit", created_by_user_id=user_id,
            )
    if project.workspace_id != workspace_id:
        raise StorySampleOperationConflict

    payload_documents = {}
    for key, _ in _SEED_FILES:
        # The seed is allowed to have become inactive. Repeating a successful
        # creation must not replace later work or overwrite the author’s name.
        doc = db.get(DocumentRow, _seed_id(project.id, key))
        if doc is None or doc.project_id != project.id or doc.version != 1:
            raise StorySampleOperationConflict
        payload_documents[key] = {"document_id": doc.id, "filename": doc.name, "version": doc.version}
    payload = {
        "id": project.id,
        "name": project.name,
        "document_count": len(payload_documents),
        "documents": payload_documents,
        "deduplicated": deduplicated,
    }
    if not deduplicated:
        db.commit()
    return payload
