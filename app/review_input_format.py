"""Server-owned upload interpretation and a versioned frozen review contract."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import re

from sqlalchemy import select

from .db import (
    AnalysisRunInputContextRow, AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputReviewFormatRow, AnalysisRunInputRow, AnalysisRunRow, DocumentRevisionReviewFormatRow,
)
from .narrative_context import narrative_context_semantic_sha256, payload_sha256


REVIEW_FORMAT_POLICY_V1 = "explicit-review-format-v1"
REVIEW_FORMAT_COVERAGE_KEY = "frozen_review_format_v1"
REVIEW_FORMAT_NOT_ACTIVE = "此任务的冻结用稿解释方式尚不能执行，请返回核对本次用稿。"
REVIEW_FORMAT_PROOF_UNAVAILABLE = "冻结用稿的解释类型或原文无法核对。"
REVIEW_FORMAT_INCOMPATIBLE = "当前审查设置无法使用此跨格式用稿。请返回重新核对；本次不会按旧格式审查。"
REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED = "本次用稿超过跨格式审查可核对的 256 份上限，未创建任务。"
REVIEW_FORMAT_JSON_UNLOCATABLE = "本次有 JSON 指令的冻结原文出处无法核对，审查未完成；请按原稿检查指令结构后重新核对用稿。"
_MAX_MEMBERS = 256
_MAX_V2_DOCUMENT_NAME_CHARS = 255
_REVISION_LOOKUP_CHUNK = 128
_DOC_SCHEMA = 1
_UPLOAD_KINDS = {
    "json": "json_directives",
    "markdown": "plain_text",
    "text": "plain_text",
    "docx": "plain_text",
}
_KINDS = frozenset(_UPLOAD_KINDS.values())
_LEGACY = "legacy_name"
_HASH = re.compile(r"[0-9a-f]{64}")
_REVIEW_INTENT_FIELDS = (
    "mode", "sensitivity", "requested_target_document_ids", "no_formal_context_expected",
    "character_review_enabled", "character_baseline_run_id",
)


class ReviewInputFormatUnavailable(ValueError):
    """Fixed error: do not log document names, content, or hidden plan fields."""


def _require(condition: bool) -> None:
    if not condition:
        raise ReviewInputFormatUnavailable(REVIEW_FORMAT_PROOF_UNAVAILABLE)


def _hash(text: str) -> str:
    _require(type(text) is str)
    return sha256(text.encode("utf-8")).hexdigest()


def _is_hash(value: object) -> bool:
    return type(value) is str and _HASH.fullmatch(value) is not None


def _identity_text(value: object, max_len: int) -> bool:
    return type(value) is str and 0 < len(value) <= max_len and bool(value.strip())


def add_document_review_format(db, document, *, uploaded_format: str) -> None:
    """Bind the normalized format from the currently accepted upload.

    Call after flushing the new document, within the same project transaction.
    A receipt, logical name or sniffed manuscript content is not authority.
    """
    _require(type(uploaded_format) is str and uploaded_format in _UPLOAD_KINDS
             and _identity_text(document.id, 36) and _identity_text(document.project_id, 36)
             and type(document.version) is int and document.version > 0
             and document.review_format_version is None)
    document.review_format_version = _DOC_SCHEMA
    db.add(DocumentRevisionReviewFormatRow(
        document_id=document.id, project_id=document.project_id, document_version=document.version,
        content_sha256=_hash(document.content), interpretation_kind=_UPLOAD_KINDS[uploaded_format],
    ))


@dataclass(frozen=True, slots=True)
class ReviewFormatMember:
    document_id: str
    document_name: str
    document_version: int
    batch_role: str
    document_role: str
    story_scope: str
    content_sha256: str
    narrative_context_sha256: str
    interpretation_kind: str

    @property
    def changes_legacy_interpretation(self) -> bool:
        if self.interpretation_kind == _LEGACY:
            return False
        return (self.interpretation_kind == "json_directives") != self.document_name.lower().endswith(".json")


@dataclass(frozen=True, slots=True)
class ReviewFormatPlan:
    project_id: str
    signature: str
    members: tuple[ReviewFormatMember, ...]
    intent_sha256: str


def review_plan_intent(coverage: dict) -> dict:
    return {key: coverage[key] for key in _REVIEW_INTENT_FIELDS if key in coverage}


def _member(*, document_id, name, version, batch_role, context, content_sha, kind) -> ReviewFormatMember:
    # SQLite multipart can retain a longer logical name in a legitimate V1
    # plan. Validate the intact name here; limit only the V2 frozen shape.
    _require(_identity_text(document_id, 36) and type(name) is str and bool(name.strip())
             and type(version) is int and version > 0
             and type(batch_role) is str and batch_role in {"target", "background"}
             and type(context) is dict
             and _identity_text(context.get("legacy_document_role"), 40)
             and _identity_text(context.get("legacy_story_scope"), 200)
             and _is_hash(content_sha)
             and type(kind) is str and kind in _KINDS | {_LEGACY})
    return ReviewFormatMember(
        document_id, name, version, batch_role, context["legacy_document_role"], context["legacy_story_scope"],
        content_sha, narrative_context_semantic_sha256(context), kind,
    )


def _require_v2_member_limits(members) -> None:
    if len(members) > _MAX_MEMBERS:
        raise ReviewInputFormatUnavailable(REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED)
    _require(all(_identity_text(member.document_name, _MAX_V2_DOCUMENT_NAME_CHARS) for member in members))


def current_review_format_members(db, *, project_id, documents, batch_roles, narrative_contexts):
    """Validate every selected revision before deciding whether V2 is needed.

    Unchanged and legacy selections retain the prior V1 digest even above the
    new frozen-format member cap. Each sidecar lookup is bounded independently
    of the caller's selection size, including a malformed claim near its end.
    """
    ids = [row.id for row in documents]
    _require(_identity_text(project_id, 36) and bool(ids)
             and all(_identity_text(i, 36) for i in ids) and len(ids) == len(set(ids))
             and set(ids) == set(batch_roles) == set(narrative_contexts))
    sidecars = {}
    for offset in range(0, len(ids), _REVISION_LOOKUP_CHUNK):
        chunk = ids[offset:offset + _REVISION_LOOKUP_CHUNK]
        for row in db.scalars(select(DocumentRevisionReviewFormatRow).where(
            DocumentRevisionReviewFormatRow.document_id.in_(chunk)
        )):
            _require(row.document_id in chunk and row.document_id not in sidecars)
            sidecars[row.document_id] = row
    out = []
    for doc in documents:
        _require(doc.project_id == project_id and doc.active is True)
        content_sha = _hash(doc.content)
        sidecar = sidecars.get(doc.id)
        marker = doc.review_format_version
        if marker is None:
            _require(sidecar is None)
            kind = _LEGACY
        else:
            _require(type(marker) is int and marker == _DOC_SCHEMA and sidecar is not None
                     and sidecar.project_id == project_id and sidecar.document_version == doc.version
                     and sidecar.content_sha256 == content_sha and sidecar.interpretation_kind in _KINDS)
            kind = sidecar.interpretation_kind
        out.append(_member(document_id=doc.id, name=doc.name, version=doc.version,
                           batch_role=batch_roles[doc.id], context=narrative_contexts[doc.id],
                           content_sha=content_sha, kind=kind))
    if any(member.changes_legacy_interpretation for member in out):
        _require_v2_member_limits(out)
    return tuple(out)


def review_format_signature_material(original: dict, members: tuple[ReviewFormatMember, ...]) -> dict:
    """Only an affected, server-owned selection changes the signature material."""
    if not any(member.changes_legacy_interpretation for member in members):
        return original
    _require_v2_member_limits(members)
    _require(original.get("schema") == "review-input-plan-v1")
    rows = original["documents"]
    _require(len(rows) == len(members))
    bound = []
    for row, member in zip(rows, members, strict=True):
        expected = asdict(member)
        _require(all(expected.get(k) == v for k, v in row.items())
                 and set(row) == {"document_id", "document_name", "document_version", "batch_role",
                                  "content_sha256", "narrative_context_sha256"})
        bound.append({**row, "interpretation_kind": member.interpretation_kind})
    return {**original, "schema": "review-input-plan-v2", "format_policy": REVIEW_FORMAT_POLICY_V1,
            "documents": bound}


def has_frozen_review_format(coverage: object) -> bool:
    """A present unknown marker is non-legacy; it may not execute as legacy."""
    return isinstance(coverage, dict) and REVIEW_FORMAT_COVERAGE_KEY in coverage


def has_unexecutable_review_format(db, run) -> bool:
    # A stamp or an orphaned input proof may not use legacy comparison. The
    # check uses the run's frozen input join, never current drafts or receipts.
    if has_frozen_review_format(run.batch_coverage):
        return True
    return db.scalar(
        select(AnalysisRunInputReviewFormatRow.input_id)
        .join(AnalysisRunInputRow, AnalysisRunInputRow.id == AnalysisRunInputReviewFormatRow.input_id)
        .where(AnalysisRunInputRow.run_id == run.id)
        .limit(1)
    ) is not None


def _marker(plan: ReviewFormatPlan) -> dict:
    return {
        "policy": REVIEW_FORMAT_POLICY_V1,
        "review_plan_signature": plan.signature,
        "intent_sha256": plan.intent_sha256,
        "member_count": len(plan.members),
        "members_sha256": payload_sha256([asdict(member) for member in plan.members]),
    }


def _binding(run, row, member: ReviewFormatMember, marker: dict) -> str:
    return payload_sha256({
        "project_id": run.project_id, "run_id": run.id, "input_id": row.id, "ordinal": row.ordinal,
        "contract": marker, "member": asdict(member),
    })


def _validate_run_selection(run, plan: ReviewFormatPlan) -> None:
    coverage = run.batch_coverage
    _require(run.project_id == plan.project_id and run.batch_mode == "draft_review"
             and type(coverage) is dict and coverage.get("mode") == "draft_review"
             and coverage.get("character_review_enabled", False) is False
             and coverage.get("character_baseline_run_id") is None
             and (run.sensitivity or "balanced") == coverage.get("sensitivity", "balanced")
             and _is_hash(plan.intent_sha256) and plan.intent_sha256 == payload_sha256(review_plan_intent(coverage))
             and _is_hash(plan.signature) and coverage.get("expected_review_plan_signature") == plan.signature
             and 0 < len(plan.members) <= _MAX_MEMBERS
             and any(member.changes_legacy_interpretation for member in plan.members))
    ids = [member.document_id for member in plan.members]
    _require(len(ids) == len(set(ids)))
    for role, key in (("target", "target_document_ids"), ("background", "background_document_ids")):
        wanted = {member.document_id for member in plan.members if member.batch_role == role}
        actual = coverage.get(key)
        _require(type(actual) is list and all(_identity_text(i, 36) for i in actual)
                 and len(actual) == len(wanted) and set(actual) == wanted
                 and (role != "target" or bool(wanted)))


def _members_from_inputs(run, snapshots, contexts, narratives, kinds):
    _require(_identity_text(run.id, 36) and 0 < len(snapshots) <= _MAX_MEMBERS
             and len(snapshots) == len(kinds))
    ids = [row.id for row in snapshots]
    _require(all(_identity_text(i, 36) for i in ids) and len(ids) == len(set(ids))
             and set(ids) == set(contexts) == set(narratives))
    members = []
    for ordinal, (row, kind) in enumerate(zip(snapshots, kinds, strict=True)):
        context, narrative = contexts[row.id], narratives[row.id]
        _require(row.run_id == run.id and type(row.ordinal) is int and row.ordinal == ordinal
                 and _identity_text(row.document_name, _MAX_V2_DOCUMENT_NAME_CHARS)
                 and row.content_sha256 == _hash(row.content)
                 and context.input_id == narrative.input_id == row.id
                 and type(narrative.schema_version) is int and narrative.schema_version == 1
                 and type(narrative.payload) is dict
                 and narrative.payload_sha256 == payload_sha256(narrative.payload)
                 and narrative.payload.get("legacy_document_role") == context.document_role
                 and narrative.payload.get("legacy_story_scope") == context.story_scope)
        members.append(_member(document_id=row.document_id, name=row.document_name, version=row.document_version,
                               batch_role=context.batch_role, context=narrative.payload,
                               content_sha=row.content_sha256, kind=kind))
    return tuple(members)


def write_frozen_review_format(db, run, snapshots, contexts, narratives, plan, *, copying=False) -> None:
    """Store the exact server plan in the existing capture/copy transaction."""
    _validate_run_selection(run, plan)
    marker = _marker(plan)
    coverage = run.batch_coverage
    if copying:
        _require(coverage.get(REVIEW_FORMAT_COVERAGE_KEY) == marker)
    else:
        _require(not has_frozen_review_format(coverage))
    members = _members_from_inputs(run, snapshots, contexts, narratives,
                                   [member.interpretation_kind for member in plan.members])
    _require(members == plan.members)
    for row, member in zip(snapshots, members, strict=True):
        db.add(AnalysisRunInputReviewFormatRow(
            input_id=row.id, interpretation_kind=member.interpretation_kind,
            binding_sha256=_binding(run, row, member, marker),
        ))
    if not copying:
        run.batch_coverage = {**coverage, REVIEW_FORMAT_COVERAGE_KEY: marker}


def read_frozen_review_format(db, run, snapshots, contexts, narratives, *, refresh=False) -> ReviewFormatPlan | None:
    """Read only frozen inputs and their companions. Never look up active drafts."""
    claims = {
        row.input_id: row for row in db.scalars(select(AnalysisRunInputReviewFormatRow).where(
            AnalysisRunInputReviewFormatRow.input_id.in_([item.id for item in snapshots])
        ).execution_options(populate_existing=refresh))
    }
    coverage = run.batch_coverage
    if not has_frozen_review_format(coverage):
        _require(not claims)
        return None
    marker = coverage[REVIEW_FORMAT_COVERAGE_KEY]
    _require(type(marker) is dict and marker.get("policy") == REVIEW_FORMAT_POLICY_V1
             and _is_hash(marker.get("review_plan_signature")) and _is_hash(marker.get("members_sha256"))
             and _is_hash(marker.get("intent_sha256"))
             and type(marker.get("member_count")) is int and marker["member_count"] == len(snapshots)
             and 0 < len(snapshots) <= _MAX_MEMBERS
             and set(claims) == {row.id for row in snapshots})
    members = _members_from_inputs(run, snapshots, contexts, narratives,
                                   [claims[row.id].interpretation_kind for row in snapshots])
    plan = ReviewFormatPlan(run.project_id, marker["review_plan_signature"], members, marker["intent_sha256"])
    _validate_run_selection(run, plan)
    _require(_marker(plan) == marker)
    for row, member in zip(snapshots, members, strict=True):
        _require(claims[row.id].binding_sha256 == _binding(run, row, member, marker))
    return plan

_EXTRA_REVIEW_FORMAT_STAGES = (
    "enable_review_agent", "enable_embeddings", "enable_evidence_investigator", "enable_issue_evidence_review",
)


def _ordinary_review_format_intent(batch_mode, coverage):
    return (batch_mode == "draft_review" and type(coverage) is dict
            and coverage.get("mode") == "draft_review"
            and coverage.get("character_review_enabled", False) is False
            and coverage.get("character_baseline_run_id") is None
            and not coverage.get("recheck_baseline_run_id"))


def _review_format_character_active(settings, *, batch_mode, coverage):
    from .account_provider import run_character_review_consented

    return settings.enable_character_consistency and run_character_review_consented(
        settings, batch_mode=batch_mode, coverage=coverage,
    )


def require_ordinary_review_format(settings, *, batch_mode, coverage):
    """Check actual configured stages without changing flags or resolving a key."""
    ordinary = _ordinary_review_format_intent(batch_mode, coverage)
    incompatible = any(getattr(settings, name, None) is not False
                       for name in ("enable_model_extraction", *_EXTRA_REVIEW_FORMAT_STAGES))
    if not ordinary or incompatible or _review_format_character_active(settings, batch_mode=batch_mode, coverage=coverage):
        raise ReviewInputFormatUnavailable(REVIEW_FORMAT_INCOMPATIBLE)


def allows_review_format_repair_preview(settings, *, batch_mode, coverage):
    """Read-only advisory for the normal Local Pro mismatch, not a way to start."""
    return (_ordinary_review_format_intent(batch_mode, coverage)
            and getattr(settings, "enable_model_extraction", None) is True
            and all(getattr(settings, name, None) is False for name in _EXTRA_REVIEW_FORMAT_STAGES)
            and not _review_format_character_active(settings, batch_mode=batch_mode, coverage=coverage))


def load_run_review_format_inputs(db, run, *, refresh=False):
    """Return exact frozen plan plus its ordered inputs; orphan proofs fail closed."""
    if refresh:
        same_run = db.scalar(select(AnalysisRunRow).where(AnalysisRunRow.id == run.id)
                             .execution_options(populate_existing=True))
        _require(same_run is not None)
        run = same_run
    if not has_frozen_review_format(run.batch_coverage):
        _require(not has_unexecutable_review_format(db, run))
        return None, ()
    snapshots = tuple(db.scalars(
        select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run.id)
        .order_by(AnalysisRunInputRow.ordinal).limit(_MAX_MEMBERS + 1)
        .execution_options(populate_existing=refresh)
    ))
    _require(0 < len(snapshots) <= _MAX_MEMBERS)
    ids = [row.id for row in snapshots]
    contexts = {row.input_id: row for row in db.scalars(
        select(AnalysisRunInputContextRow).where(AnalysisRunInputContextRow.input_id.in_(ids))
        .execution_options(populate_existing=refresh)
    )}
    narratives = {row.input_id: row for row in db.scalars(
        select(AnalysisRunInputNarrativeContextRow).where(AnalysisRunInputNarrativeContextRow.input_id.in_(ids))
        .execution_options(populate_existing=refresh)
    )}
    return read_frozen_review_format(db, run, snapshots, contexts, narratives, refresh=refresh), snapshots


def load_run_review_format(db, run) -> ReviewFormatPlan | None:
    plan, _ = load_run_review_format_inputs(db, run)
    return plan
