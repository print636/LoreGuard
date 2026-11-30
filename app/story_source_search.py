"""Bounded read-only literal search of a work's current document versions."""
from __future__ import annotations

from hashlib import sha256
from types import SimpleNamespace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.orm import aliased

from .db import DocumentContextRow, DocumentNarrativeContextRevisionRow, DocumentRow
from .narrative_context import NarrativeScopeV1, classify_character_source_kind, context_snapshot_payload, payload_sha256

MAX_SEARCH_DOCUMENTS = 120
MAX_SEARCH_CHARACTERS = 2_000_000
MAX_EXCERPT_CHARACTERS = 260


class StorySourceSearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str
    scope: Literal["official", "drafts", "all"] = "official"
    activity_key: str | None = Field(default=None, strict=True)
    offset: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    snapshot_token: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("q")
    @classmethod
    def validate_query(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 160:
            raise ValueError("查询去掉首尾空白后应为 1 至 160 字")
        return value

    @field_validator("activity_key")
    @classmethod
    def validate_activity_key(cls, value: str | None) -> str | None:
        if value is not None:
            # Use the story identity's own key rules without trimming or
            # folding. “Not selected” is only omission/None, never an empty key.
            NarrativeScopeV1(activity_key=value)
        return value

    @model_validator(mode="after")
    def require_pagination_binding(self):
        if self.offset and self.snapshot_token is None:
            raise ValueError("翻页必须使用上一次搜索的快照标记")
        return self


class StorySourceSearchChanged(ValueError):
    """The previous result order or the just-captured document set is unavailable."""


class StorySourceSearchActivityUnavailable(ValueError):
    """An explicit activity is not present in this project's confirmed active sources."""


def _character_count(db):
    size = func.length(DocumentRow.content)
    if db.get_bind().dialect.name == "sqlite":
        # SQLite length(TEXT) ends at NUL. Do not read the rest of an
        # abnormal document under an incorrectly small budget estimate.
        return case((func.instr(DocumentRow.content, func.char(0)) != 0, None), else_=size)
    return size


def _current_manifest(db, project_id: str) -> list[dict]:
    revision = aliased(DocumentNarrativeContextRevisionRow)
    latest_id = select(DocumentNarrativeContextRevisionRow.id).where(
        DocumentNarrativeContextRevisionRow.project_id == project_id,
        DocumentNarrativeContextRevisionRow.document_id == DocumentRow.id,
    ).order_by(DocumentNarrativeContextRevisionRow.revision.desc()).limit(1).correlate(DocumentRow).scalar_subquery()
    rows = db.execute(select(
        DocumentRow.id.label("document_id"), DocumentRow.name.label("document_name"),
        DocumentRow.version.label("document_version"),
        DocumentContextRow.document_role, DocumentContextRow.story_scope,
        revision.id.label("revision_id"), revision.revision, revision.resolution_state,
        revision.origin, revision.authority_tier, revision.publication_status,
        revision.scope_payload, revision.scope_sha256,
    ).outerjoin(DocumentContextRow, DocumentContextRow.document_id == DocumentRow.id)
      .outerjoin(revision, revision.id == latest_id)
      .where(DocumentRow.project_id == project_id, DocumentRow.active.is_(True))).all()
    manifest = []
    for row in rows:
        role = row.document_role if row.document_role is not None else "chapter"
        scope = row.story_scope if row.story_scope is not None else "global"
        current = SimpleNamespace(id=row.revision_id, revision=row.revision, resolution_state=row.resolution_state,
            origin=row.origin, authority_tier=row.authority_tier, publication_status=row.publication_status,
            scope_payload=row.scope_payload, scope_sha256=row.scope_sha256) if row.revision_id is not None else None
        try:
            identity = context_snapshot_payload(current, document_role=role, story_scope=scope)
        except (ValueError, TypeError, AttributeError) as exc:
            # An unreadable authority record cannot silently acquire a role;
            # keep the whole result unavailable rather than guess the scope.
            raise StorySourceSearchChanged from exc
        manifest.append({
            "document_id": row.document_id, "document_name": row.document_name,
            "document_version": row.document_version, "document_role": role,
            "story_scope": scope, "identity": identity,
        })
    return sorted(manifest, key=lambda row: (row["document_name"], row["document_id"]))


def _in_scope(row: dict, scope: str) -> bool:
    role, identity = row["document_role"], row["identity"]
    state, publication = identity["resolution_state"], identity["publication_status"]
    if scope == "official":
        return classify_character_source_kind(role, state, publication) in {"formal_character_profile", "published_history"}
    if scope == "drafts":
        return role == "chapter" and publication in {"draft", "in_review"}
    return True


def _read_planned_bodies(db, project_id: str, plan: list[dict], size) -> dict:
    if not plan:
        return {}
    lengths = {row["document_id"]: row["characters"] for row in plan}
    rows = db.execute(select(DocumentRow.id, DocumentRow.name, DocumentRow.version, DocumentRow.content).where(
        DocumentRow.project_id == project_id, DocumentRow.id.in_(tuple(lengths)),
        size == case(lengths, value=DocumentRow.id, else_=-1),
    )).all()
    # An active version can become historical after the manifest query. The
    # same immutable ID/body is still valid for that captured first page.
    if len(rows) != len(plan):
        raise StorySourceSearchChanged
    result = {row.id: row for row in rows}
    for document in plan:
        row = result.get(document["document_id"])
        if (row is None or row.name != document["document_name"] or row.version != document["document_version"]
                or len(row.content) != document["characters"]):
            raise StorySourceSearchChanged
    return result


def _literal_excerpt(line: str, folded_length: int, start: int, end: int) -> tuple[str, bool, bool]:
    if len(line) <= MAX_EXCERPT_CHARACTERS:
        return line, False, False
    if folded_length != len(line):
        # A fold (e.g. ß -> ss) can shift code-point offsets. Keep the
        # original characters covering the folded hit, not normalized text.
        cursor = 0
        raw_start = raw_end = None
        for index, character in enumerate(line):
            cursor += len(character.casefold())
            if raw_start is None and cursor > start:
                raw_start = index
            if cursor >= end:
                raw_end = index + 1
                break
        start, end = raw_start, raw_end
    context = max(0, (MAX_EXCERPT_CHARACTERS - (end - start)) // 2)
    left = max(0, min(start - context, len(line) - MAX_EXCERPT_CHARACTERS))
    right = left + MAX_EXCERPT_CHARACTERS
    return line[left:right], left > 0, right < len(line)


def search_story_sources(db, project_id: str, request: StorySourceSearchIn) -> dict:
    size = _character_count(db)
    manifest = _current_manifest(db, project_id)
    selected = manifest
    if request.activity_key is not None:
        selected = [row for row in manifest if row["identity"]["resolution_state"] == "confirmed"
                    and row["identity"]["scope"].get("activity_key") == request.activity_key]
        if not selected:
            if request.snapshot_token is not None:
                raise StorySourceSearchChanged
            raise StorySourceSearchActivityUnavailable
    eligible = [row for row in selected if _in_scope(row, request.scope)]
    window = eligible[:MAX_SEARCH_DOCUMENTS]
    window_ids = [row["document_id"] for row in window]
    # Do not read/measure the whole project's content on SQLite. Only the
    # stable candidate window can trigger a body length or a text read.
    lengths = dict(db.execute(select(DocumentRow.id, size).where(
        DocumentRow.project_id == project_id, DocumentRow.id.in_(window_ids),
    )).all()) if window_ids else {}
    if set(lengths) != set(window_ids):
        raise StorySourceSearchChanged
    plan = []
    budget = MAX_SEARCH_CHARACTERS
    for row in window:
        characters = lengths[row["document_id"]]
        if type(characters) is not int or not 0 <= characters <= budget:
            continue
        plan.append({**row, "characters": characters})
        budget -= characters
    bodies = _read_planned_bodies(db, project_id, plan, size)
    digests = {key: sha256(row.content.encode("utf-8")).hexdigest() for key, row in bodies.items()}
    snapshot = {"schema": "story-source-search-v1", "project_id": project_id,
        "query": request.q, "scope": request.scope, "manifest": manifest, "lengths": lengths,
        "plan": [{"id": row["document_id"], "sha256": digests[row["document_id"]]} for row in plan]}
    if request.activity_key is not None:
        snapshot["activity_key"] = request.activity_key
    snapshot_token = payload_sha256(snapshot)
    if request.snapshot_token is not None and request.snapshot_token != snapshot_token:
        raise StorySourceSearchChanged

    items = []
    total = 0
    needle = request.q.casefold()
    for row in plan:
        document_id = row["document_id"]
        identity = row["identity"]
        for number, line in enumerate(bodies[document_id].content.splitlines(), start=1):
            folded = line.casefold()
            start = folded.find(needle)
            if start < 0:
                continue
            if request.offset <= total < request.offset + request.limit:
                excerpt, before, after = _literal_excerpt(line, len(folded), start, start + len(needle))
                items.append({"document_id": document_id, "document_name": row["document_name"],
                    "document_version": row["document_version"], "document_role": row["document_role"],
                    "publication_status": identity["publication_status"], "resolution_state": identity["resolution_state"],
                    "story_scope": row["story_scope"], "narrative_scope": identity["scope"], "line_number": number,
                    "excerpt": excerpt, "excerpt_has_before": before, "excerpt_has_after": after,
                    "content_sha256": digests[document_id]})
            total += 1
    result = {"project_id": project_id, "q": request.q, "scope": request.scope,
        "snapshot_token": snapshot_token, "items": items, "page": {
            "offset": request.offset, "limit": request.limit, "total": total,
            "has_more": request.offset + len(items) < total,
        }, "scan": {"eligible_documents": len(eligible), "scanned_documents": len(plan),
            "partial": len(plan) != len(eligible), "max_documents": MAX_SEARCH_DOCUMENTS,
            "max_characters": MAX_SEARCH_CHARACTERS}}
    if request.activity_key is not None:
        result["activity_key"] = request.activity_key
    return result
