"""Opaque, optimistic identity and author-facing projection for a draft review plan."""
from __future__ import annotations

from .config import CHARACTER_TARGET_FOCUS_POLICY_V1
from .narrative_context import narrative_context_semantic_sha256, payload_sha256
from .service import _prepare_confirmed_trait_snapshots, document_content_sha256

_MAX_VISIBLE_EXCLUSIONS = 100
_REVIEW_INTENT_FIELDS = (
    "mode", "sensitivity", "requested_target_document_ids", "no_formal_context_expected",
    "character_review_enabled", "character_baseline_run_id",
)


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
