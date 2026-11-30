"""A bounded, read-only publication advisory; never authorizes publishing."""
from __future__ import annotations

from hashlib import sha256

from sqlalchemy import select

from .db import (
    AnalysisDiagnosticRow, AnalysisRunInputContextRow, AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow, AnalysisRunRow, DocumentContextRow, DocumentRow,
)
from .narrative_context import (
    canonical_scope_payload, context_snapshot_payload, derive_authority_tier, latest_context_revisions,
    narrative_context_semantic_sha256, payload_sha256,
)


_RUN_WINDOW = 32


class PublicationReviewDocumentMissing(ValueError):
    pass


class PublicationReviewContextChanged(ValueError):
    pass


def _targets(value):
    ids = value.get("target_document_ids") if isinstance(value, dict) else None
    if (not isinstance(ids, list) or not ids or any(
        not isinstance(item, str) or not 1 <= len(item) <= 200 or item != item.strip() for item in ids
    ) or len(set(ids)) != len(ids)):
        return None
    return set(ids)


def _semantic_frozen_identity(source):
    p = source.payload
    if (not isinstance(p, dict) or type(source.schema_version) is not int or source.schema_version != 1
            or type(p.get("schema_version")) is not int or p["schema_version"] != 1
            or type(p.get("context_revision")) is not int or p["context_revision"] < 1
            or not source.context_revision_id or p.get("context_revision_id") != source.context_revision_id
            or payload_sha256(p) != source.payload_sha256
            or p.get("legacy_document_role") != source.document_role
            or p.get("legacy_story_scope") != source.story_scope):
        return None
    scope = canonical_scope_payload(p.get("scope"))
    if scope != p.get("scope") or payload_sha256(scope) != p.get("scope_sha256"):
        return None
    state, publication = p.get("resolution_state"), p.get("publication_status")
    if (state not in ("unresolved", "inferred", "confirmed")
            or publication not in ("draft", "in_review", "published", "retired", "unknown")
            or p.get("authority_tier") != derive_authority_tier(source.document_role, state, publication)):
        return None
    return narrative_context_semantic_sha256(p)


def _coverage(payload):
    if not isinstance(payload, dict) or not isinstance(model := payload.get("model"), dict):
        return "unknown"
    enabled, used, partial = (model.get(key) for key in ("enabled", "used", "partial_fallback"))
    if any(value is not None and type(value) is not bool for value in (enabled, used, partial)):
        return "unknown"
    names = ("succeeded_chunks", "failed_chunks", "skipped_chunks", "empty_response_chunks", "unresolved_invalid_records")
    counts = {key: model[key] for key in names if key in model}
    if any(type(value) is not int or not 0 <= value <= 1_000_000 for value in counts.values()):
        return "unknown"
    succeeded = counts.get("succeeded_chunks")
    if (enabled is False and (used is True or succeeded not in (None, 0))
            or used is True and succeeded == 0
            or succeeded is not None and counts.get("empty_response_chunks", 0) > succeeded):
        return "unknown"
    incomplete = any(counts.get(key, 0) > 0 for key in names[1:])
    if partial is False and incomplete:
        return "unknown"
    if partial is True or incomplete:
        return "partial"
    if partial is False and enabled is False and used is False:
        return "rules_only"
    if partial is False and enabled is True and used is True:
        return "model_report"
    return "unknown"


def _with_character_coverage(payload, ordinary, selected):
    if selected is not True or ordinary == "partial":
        return ordinary
    stage = payload.get("character_consistency") if isinstance(payload, dict) else None
    if not isinstance(stage, dict) or stage.get("enabled") is not True or stage.get("snapshot_bound") is not True:
        return "unknown"
    outcome, materials, explanation = (
        stage.get(key) for key in ("outcome", "material_coverage", "explanation_coverage")
    )
    if outcome in ("partial", "degraded", "skipped") or (
        outcome == "completed" and (materials == "partial" or explanation in ("partial", "not_run"))
    ):
        return "partial"
    if outcome == "completed" and materials == "complete" and explanation in ("complete", "not_applicable"):
        return ordinary
    return "unknown"


def _report(db, run):
    stored = db.get(AnalysisDiagnosticRow, run.id)
    choices = run.batch_coverage if isinstance(run.batch_coverage, dict) else {}

    def frozen_flag(key):
        choice = choices.get(key)
        return choice if type(choice) is bool else None

    payload = stored.payload if stored is not None else None
    character_enabled = frozen_flag("character_review_enabled")
    return {"run_id": run.id, "coverage": _with_character_coverage(payload, _coverage(payload), character_enabled),
            "character_review_enabled": character_enabled,
            "no_formal_context_expected": frozen_flag("no_formal_context_expected")}


def publication_review_status(db, *, project_id, document_id, document_version, context_revision):
    """Read the caller's authorized project within its already-open read transaction."""
    document = db.scalar(select(DocumentRow).where(DocumentRow.project_id == project_id, DocumentRow.id == document_id))
    if document is None:
        raise PublicationReviewDocumentMissing
    if not document.active or document.version != document_version:
        raise PublicationReviewContextChanged
    context = db.get(DocumentContextRow, document_id)
    revision = latest_context_revisions(db, [document_id]).get(document_id)
    if (context is None or context.document_role != "chapter" or revision is None
            or revision.revision != context_revision or revision.resolution_state != "confirmed"
            or revision.publication_status not in ("draft", "in_review")):
        raise PublicationReviewContextChanged

    def status(code, report=None):
        return {"project_id": project_id, "document_id": document_id, "document_version": document_version,
                "context_revision": context_revision, "status": code, "report": report}

    try:
        current = context_snapshot_payload(revision, document_role=context.document_role, story_scope=context.story_scope)
        semantic = narrative_context_semantic_sha256(current)
        content_sha = sha256(document.content.encode("utf-8")).hexdigest()
    except (ValueError, TypeError, AttributeError):
        return status("unknown")

    # Bound the history walk itself, not just the final answer. The project/
    # created_at/id index supplies this order. Excluded modes still consume
    # window slots; unseen history cannot then be called an exhaustive absence.
    window = db.execute(select(AnalysisRunRow.id, AnalysisRunRow.status, AnalysisRunRow.batch_mode,
        AnalysisRunRow.batch_coverage).where(AnalysisRunRow.project_id == project_id)
        .order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc()).limit(_RUN_WINDOW + 1)).all()
    candidates = [row for row in window[:_RUN_WINDOW] if row.status == "completed" and row.batch_mode in ("draft_review", "full_review")]
    unavailable = len(window) > _RUN_WINDOW
    if not candidates:
        return status("unknown" if unavailable else "not_found")
    frozen = {row.run_id:row for row in db.execute(select(
        AnalysisRunInputRow.id, AnalysisRunInputRow.run_id, AnalysisRunInputRow.document_name,
        AnalysisRunInputRow.document_version, AnalysisRunInputRow.content_sha256,
        AnalysisRunInputContextRow.batch_role, AnalysisRunInputContextRow.document_role,
        AnalysisRunInputContextRow.story_scope,
        AnalysisRunInputNarrativeContextRow.context_revision_id, AnalysisRunInputNarrativeContextRow.schema_version,
        AnalysisRunInputNarrativeContextRow.payload, AnalysisRunInputNarrativeContextRow.payload_sha256,
    ).outerjoin(AnalysisRunInputContextRow, AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id)
      .outerjoin(AnalysisRunInputNarrativeContextRow, AnalysisRunInputNarrativeContextRow.input_id == AnalysisRunInputRow.id)
      .where(AnalysisRunInputRow.document_id == document_id, AnalysisRunInputRow.run_id.in_([row.id for row in candidates]))).all()}
    for run in candidates:
        source = frozen.get(run.id)
        targets = _targets(run.batch_coverage)
        if source is None:
            if targets is not None and document_id in targets or targets is None and run.batch_mode == "draft_review":
                unavailable = True
            continue
        if source.document_version != document_version:
            continue  # Exact document version, never the logical name or an older source.
        if source.batch_role == "background" and (targets is None or document_id not in targets):
            continue
        if (source.batch_role != "target" or targets is None or document_id not in targets
                or source.document_role is None or source.story_scope is None
                or source.document_name != document.name or source.content_sha256 != content_sha):
            unavailable = True
            continue
        try:
            frozen_semantic = _semantic_frozen_identity(source)
            if frozen_semantic is None:
                unavailable = True
                continue
            if frozen_semantic != semantic:
                continue  # A verified old story identity is known to be inapplicable.
            frozen_body = db.scalar(select(AnalysisRunInputRow.content).where(
                AnalysisRunInputRow.id == source.id, AnalysisRunInputRow.run_id == run.id))
            if not isinstance(frozen_body, str) or sha256(frozen_body.encode("utf-8")).hexdigest() != content_sha:
                unavailable = True
                continue
        except (ValueError, TypeError, AttributeError):
            unavailable = True
            continue
        return status("found", _report(db, run))
    return status("unknown" if unavailable else "not_found")
