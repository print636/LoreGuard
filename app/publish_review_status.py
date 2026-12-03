"""A bounded, read-only publication advisory; never authorizes publishing."""
from __future__ import annotations

from hashlib import sha256

from sqlalchemy import func, select

from .db import (
    AnalysisDiagnosticRow, AnalysisRunInputContextRow, AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow, AnalysisRunRow, DocumentContextRow, DocumentRow,
)
from .narrative_context import (
    canonical_scope_payload, context_snapshot_payload, derive_authority_tier, latest_context_revisions,
    narrative_context_semantic_sha256, payload_sha256,
)
from .parser import STRUCTURED_INPUT_EXCLUSIONS_KEY, unparsed_structured_document


_RUN_WINDOW = 32
# Only marked partial runs need the wider proof.
_PARTICIPATION_INPUT_LIMIT = 256
_EXCLUDED_SOURCE_CHAR_LIMIT = 2_000_000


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


def _excluded_frozen_identity(source):
    if source.context_revision_id is not None:
        return _semantic_frozen_identity(source)
    # Full review can freeze sources without an author revision. Recognize
    # only the exact frozen default there; never relax the publish target's
    # own confirmed-context check.
    expected = context_snapshot_payload(
        None, document_role=source.document_role, story_scope=source.story_scope,
    )
    if type(source.schema_version) is int and source.schema_version == 1 and (
        source.payload == expected and payload_sha256(source.payload) == source.payload_sha256
    ):
        return narrative_context_semantic_sha256(expected)
    return None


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


def _report(run, payload, *, incomplete_inputs=False):
    choices = run.batch_coverage if isinstance(run.batch_coverage, dict) else {}

    def frozen_flag(key):
        choice = choices.get(key)
        return choice if type(choice) is bool else None

    character_enabled = frozen_flag("character_review_enabled")
    ordinary = "partial" if incomplete_inputs else _coverage(payload)
    return {"run_id": run.id, "coverage": _with_character_coverage(payload, ordinary, character_enabled),
            "character_review_enabled": character_enabled,
            "no_formal_context_expected": frozen_flag("no_formal_context_expected")}


def _frozen_sources():
    return select(
        AnalysisRunInputRow.id, AnalysisRunInputRow.run_id, AnalysisRunInputRow.document_id,
        AnalysisRunInputRow.document_name, AnalysisRunInputRow.document_version, AnalysisRunInputRow.content_sha256,
        AnalysisRunInputContextRow.batch_role, AnalysisRunInputContextRow.document_role,
        AnalysisRunInputContextRow.story_scope,
        AnalysisRunInputNarrativeContextRow.context_revision_id, AnalysisRunInputNarrativeContextRow.schema_version,
        AnalysisRunInputNarrativeContextRow.payload, AnalysisRunInputNarrativeContextRow.payload_sha256,
    ).outerjoin(AnalysisRunInputContextRow, AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id
    ).outerjoin(AnalysisRunInputNarrativeContextRow, AnalysisRunInputNarrativeContextRow.input_id == AnalysisRunInputRow.id)


def _id_set(values):
    if not isinstance(values, list) or any(type(value) is not str or not value for value in values):
        return None
    ids = set(values)
    return ids if len(ids) == len(values) else None


def _by_document(rows):
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return None
    ids = _id_set([row.get("document_id") for row in rows])
    return {row["document_id"]: row for row in rows} if ids is not None else None


def _participation(db, run, payload, targets, source, frozen_body):
    """Prove a marked run's admitted scope against its own frozen sources."""
    if payload is None:
        return "legacy"
    if not isinstance(payload, dict):
        return "unknown"
    marked = STRUCTURED_INPUT_EXCLUSIONS_KEY in payload
    batch = payload.get("review_batch")
    chunking = payload.get("chunking")
    chunks = _by_document(chunking.get("documents")) if isinstance(chunking, dict) else None
    admitted = None
    if isinstance(batch, dict) and batch.get("mode") == run.batch_mode:
        admitted = {
            role: _id_set(batch.get(role + "_document_ids"))
            for role in ("target", "background")
        }
        if None in admitted.values() or admitted["target"] & admitted["background"]:
            admitted = None
    if not marked:
        # Older reports may lack execution projections. Do not ignore a
        # surviving projection that contradicts the frozen plan, however:
        # a missing exclusion marker must not turn it into a clean report.
        planned_background = _id_set(run.batch_coverage.get("background_document_ids"))
        if (
            ("review_batch" in payload and (
                admitted is None or admitted["target"] != targets
                or planned_background is not None and admitted["background"] != planned_background
            ))
            or ("chunking" in payload and (
                chunks is None or not targets <= chunks.keys()
                or planned_background is not None and not planned_background <= chunks.keys()
            ))
        ):
            return "unknown"
        return "legacy"

    raw_exclusions = payload[STRUCTURED_INPUT_EXCLUSIONS_KEY]
    if (admitted is None or chunks is None or not isinstance(raw_exclusions, list)
            or not 1 <= len(raw_exclusions) <= _PARTICIPATION_INPUT_LIMIT):
        return "unknown"
    exclusions = _by_document(raw_exclusions)
    snapshot = payload.get("input_snapshot")
    if exclusions is None or not isinstance(snapshot, dict) or snapshot.get("immutable") is not True:
        return "unknown"
    inputs = snapshot.get("documents")
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= _PARTICIPATION_INPUT_LIMIT:
        return "unknown"
    input_docs = _by_document(inputs)
    if input_docs is None:
        return "unknown"
    all_frozen = db.execute(_frozen_sources().where(AnalysisRunInputRow.run_id == run.id)
                           .limit(_PARTICIPATION_INPUT_LIMIT + 1)).all()
    by_id = {row.document_id: row for row in all_frozen}
    if (len(by_id) != len(all_frozen) or by_id.keys() != input_docs.keys()
            or not exclusions.keys() <= by_id.keys()
            or any(row.batch_role not in admitted for row in all_frozen)
            or {row.document_id for row in all_frozen if row.batch_role == "target"} != targets):
        return "unknown"
    for role in admitted:
        if admitted[role] != {row.document_id for row in all_frozen
                              if row.batch_role == role and row.document_id not in exclusions}:
            return "unknown"
    if chunks.keys() != (admitted["target"] | admitted["background"]):
        return "unknown"
    for key in exclusions.keys() | {source.document_id}:
        row = by_id[key]
        snap = input_docs[key]
        identity = ("document_name", "document_version", "content_sha256", "batch_role")
        if (type(snap.get("document_version")) is not int
                or any(snap.get(field) != getattr(row, field) for field in identity)
                or snap.get("document_role") != row.document_role
                or snap.get("story_scope") != row.story_scope
                or (scope := (_semantic_frozen_identity(row) if key == source.document_id
                             else _excluded_frozen_identity(row))) is None
                or snap.get("narrative_context_sha256") != scope
                or snap.get("narrative_context_payload_sha256") != row.payload_sha256
                or payload_sha256(snap.get("narrative_context")) != row.payload_sha256):
            return "unknown"
        if key in exclusions:
            note = exclusions[key]
            if (type(note.get("item_index")) is not int or note["item_index"] < 1
                    or type(note.get("document_version")) is not int
                    or any(note.get(field) != getattr(row, field) for field in identity)):
                return "unknown"
    other_exclusions = AnalysisRunInputRow.document_id.in_(exclusions.keys() - {source.document_id})
    where = (AnalysisRunInputRow.run_id == run.id, other_exclusions)
    other_chars = db.scalar(select(func.sum(func.length(AnalysisRunInputRow.content))).where(*where)) or 0
    if other_chars + (len(frozen_body) if source.document_id in exclusions else 0) > _EXCLUDED_SOURCE_CHAR_LIMIT:
        return "unknown"
    bodies = dict(db.execute(select(AnalysisRunInputRow.document_id, AnalysisRunInputRow.content)
                             .where(*where)).all())
    if source.document_id in exclusions:
        bodies[source.document_id] = frozen_body
    if bodies.keys() != exclusions.keys():
        return "unknown"
    if any(not isinstance(body, str) for body in bodies.values()) or (
        sum(len(body) for body in bodies.values()) > _EXCLUDED_SOURCE_CHAR_LIMIT
    ):
        return "unknown"
    for key, body in bodies.items():
        if sha256(body.encode("utf-8")).hexdigest() != by_id[key].content_sha256:
            return "unknown"
        unparsed = unparsed_structured_document(by_id[key].document_name, body)
        if unparsed is None or unparsed.item_index != exclusions[key]["item_index"]:
            return "unknown"
    if source.document_id in exclusions:
        return "excluded"
    return "partial" if source.document_id in admitted["target"] else "unknown"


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
    frozen = {row.run_id:row for row in db.execute(
        _frozen_sources().where(AnalysisRunInputRow.document_id == document_id,
                               AnalysisRunInputRow.run_id.in_([row.id for row in candidates]))
    ).all()}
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
            diagnostic = db.get(AnalysisDiagnosticRow, run.id)
            payload = diagnostic.payload if diagnostic is not None else None
            participation = _participation(db, run, payload, targets, source, frozen_body)
        except (ValueError, TypeError, AttributeError, RecursionError):
            unavailable = True
            continue
        if participation == "unknown":
            unavailable = True
            continue
        if participation == "excluded":
            continue
        return status("found", _report(run, payload, incomplete_inputs=participation == "partial"))
    return status("unknown" if unavailable else "not_found")
