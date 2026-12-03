"""Opaque, optimistic identity and author-facing projection for a draft review plan."""
from __future__ import annotations

from .config import CHARACTER_TARGET_FOCUS_POLICY_V1
from .narrative_context import narrative_context_semantic_sha256, payload_sha256
from .parser import unparsed_structured_document
from .service import _prepare_confirmed_trait_snapshots, document_content_sha256

_MAX_VISIBLE_EXCLUSIONS = 100
_STRUCTURED_PREFLIGHT_DOCUMENT_LIMIT = 32
_STRUCTURED_PREFLIGHT_DOCUMENT_CHAR_LIMIT = 256_000
_STRUCTURED_PREFLIGHT_TOTAL_CHAR_LIMIT = 1_000_000
_REVIEW_INTENT_FIELDS = (
    "mode", "sensitivity", "requested_target_document_ids", "no_formal_context_expected",
    "character_review_enabled", "character_baseline_run_id",
)


def _structured_preflight_group(
    planned, limited, *, by_id, batch_roles, role, project_id, remaining,
) -> tuple[dict, int]:
    unchecked = len(planned) - len(limited)
    items = []
    for selected in limited:
        document = by_id.get(selected["document_id"])
        if (
            document is None
            or document.active is not True
            or document.project_id != project_id
            or batch_roles.get(document.id) != role
            or type(document.version) is not int
            or document.version < 1
            or document.version != selected["document_version"]
            or type(document.name) is not str
            or document.name != selected["document_name"]
            or type(document.content) is not str
        ):
            unchecked += 1
            continue
        # Use the worker parser for the decision. Only a JSON filename can
        # lead to decoding there; a text manuscript consumes no JSON budget.
        if not document.name.lower().endswith(".json"):
            continue
        chars = len(document.content)
        if chars > _STRUCTURED_PREFLIGHT_DOCUMENT_CHAR_LIMIT or chars > remaining:
            unchecked += 1
            continue
        remaining -= chars
        try:
            rejected = unparsed_structured_document(document.name, document.content)
        except (ValueError, RecursionError):
            unchecked += 1
            continue
        if rejected is not None:
            items.append({
                "document_id": document.id,
                "document_name": document.name,
                "document_version": document.version,
                "invalid_item_index": rejected.item_index,
            })
    status = "checked" if not unchecked else "unavailable" if unchecked == len(planned) else "partial"
    return {"status": status, "items": items, "unchecked_count": unchecked}, remaining


def structured_input_preflights(documents, batch_roles, plan: dict) -> tuple[dict, dict]:
    """Check one worker exclusion rule on selected preview inputs, targets first."""
    targets = plan["targets"]
    backgrounds = plan["backgrounds"]
    limited_targets = targets[:_STRUCTURED_PREFLIGHT_DOCUMENT_LIMIT]
    limited_backgrounds = backgrounds[:_STRUCTURED_PREFLIGHT_DOCUMENT_LIMIT - len(limited_targets)]
    selected_ids = {item["document_id"] for item in (*limited_targets, *limited_backgrounds)}
    by_id = {}
    for document in documents:
        if document.id in selected_ids:
            by_id[document.id] = document if document.id not in by_id else None
    scope = {"by_id": by_id, "batch_roles": batch_roles, "project_id": plan["project_id"]}
    target_preflight, remaining = _structured_preflight_group(
        targets, limited_targets, role="target", remaining=_STRUCTURED_PREFLIGHT_TOTAL_CHAR_LIMIT, **scope,
    )
    background_preflight, _ = _structured_preflight_group(
        backgrounds, limited_backgrounds, role="background", remaining=remaining, **scope,
    )
    return target_preflight, background_preflight


def build_review_input_plan(
    db, *, project_id, documents, batch_roles, coverage, narrative_contexts,
) -> dict:
    """Project the selector's result without changing the selector or freezing a run."""

    intent = {key: coverage[key] for key in _REVIEW_INTENT_FIELDS if key in coverage}
    targets = []
    backgrounds = []
    selected_signature = []
    contexts = []
    for document in documents:
        context = narrative_contexts[document.id]
        contexts.append(context)
        batch_role = batch_roles[document.id]
        item = {
            "document_id": document.id,
            "document_name": document.name,
            "document_version": document.version,
            "document_role": context["legacy_document_role"],
            "publication_status": context["publication_status"],
            "resolution_state": context["resolution_state"],
            "narrative_scope": context["scope"] if context["resolution_state"] == "confirmed" else None,
        }
        (targets if batch_role == "target" else backgrounds).append(item)
        selected_signature.append({
            "document_id": document.id,
            "document_name": document.name,
            "document_version": document.version,
            "batch_role": batch_role,
            "content_sha256": document_content_sha256(document.content),
            "narrative_context_sha256": narrative_context_semantic_sha256(context),
        })

    # Use the same verified, release-aware trait inputs as a real freeze.
    # The payload does not include author notes. Row/lock revisions of the
    # same confirmation are audit lineage, not a change in review material.
    role_semantics = [
        {key: value for key, value in payload.items()
         if key not in {"confirmation_review_id", "candidate_lock_version"}}
        for _, _, payload in _prepare_confirmed_trait_snapshots(
            db, project_id, contexts,
            include_target_support=coverage.get("target_focus_policy") == CHARACTER_TARGET_FOCUS_POLICY_V1,
        )
    ]
    signature = payload_sha256({
        "schema": "review-input-plan-v1",
        "project_id": project_id,
        "intent": intent,
        "documents": selected_signature,
        "character_inputs": role_semantics,
    })
    excluded = [
        *coverage["excluded_documents"],
        *coverage["target_selection_exclusions"],
    ]
    return {
        "project_id": project_id,
        "plan_signature": signature,
        "intent": intent,
        "targets": targets,
        "backgrounds": backgrounds,
        "excluded_documents": [
            {"document_name": item["document_name"], "reason": item["reason"]}
            for item in excluded[:_MAX_VISIBLE_EXCLUSIONS]
        ],
        "excluded_documents_total": len(excluded),
    }
