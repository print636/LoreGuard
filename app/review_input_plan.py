"""Opaque, optimistic identity and author-facing projection for a draft review plan."""
from __future__ import annotations

from .config import CHARACTER_TARGET_FOCUS_POLICY_V1
from .explicit_json_fact_review import can_preview_affected_json_fact
from .narrative_context import narrative_context_semantic_sha256, payload_sha256
from .parser import review_input_is_json, unparsed_structured_document
from .review_input_format import (
    ReviewFormatPlan, RulesOnlyReviewUnavailable, RULES_ONLY_EXECUTION, RULES_ONLY_REVIEW_FORMAT_POLICY,
    require_rules_only_sources, rules_only_context_sha256,
    current_review_format_members, review_format_signature_material, review_plan_intent,
)
from .service import _prepare_confirmed_trait_snapshots, document_content_sha256

_MAX_VISIBLE_EXCLUSIONS = 100
_STRUCTURED_PREFLIGHT_DOCUMENT_LIMIT = 32
_STRUCTURED_PREFLIGHT_DOCUMENT_CHAR_LIMIT = 256_000
_STRUCTURED_PREFLIGHT_TOTAL_CHAR_LIMIT = 1_000_000


def _structured_preflight_group(
    planned, limited, *, by_id, batch_roles, role, project_id, remaining, interpretation_by_id,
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
        # Use the worker parser for the decision. Only a legacy JSON name or
        # an exact JSON type is decoded; plain text consumes no JSON budget.
        kind = interpretation_by_id.get(document.id)
        if not review_input_is_json(document.name, kind):
            continue
        chars = len(document.content)
        if chars > _STRUCTURED_PREFLIGHT_DOCUMENT_CHAR_LIMIT or chars > remaining:
            unchecked += 1
            continue
        remaining -= chars
        try:
            rejected = unparsed_structured_document(document.name, document.content, interpretation_kind=kind)
        except (ValueError, RecursionError):
            unchecked += 1
            continue
        if rejected is None and (
            kind == "legacy_name"
            or (kind == "json_directives" and not can_preview_affected_json_fact(document.name, document.content))
        ):
            # A syntactically valid but unsupported JSON source is not an
            # invalid item and must not be announced as checked.
            unchecked += 1
        if rejected is not None:
            items.append({
                "document_id": document.id,
                "document_name": document.name,
                "document_version": document.version,
                "invalid_item_index": rejected.item_index,
                **({"format_origin": "verified_json_revision"}
                   if kind == "json_directives" and not document.name.lower().endswith(".json") else {}),
            })
    status = "checked" if not unchecked else "unavailable" if unchecked == len(planned) else "partial"
    return {"status": status, "items": items, "unchecked_count": unchecked}, remaining


def structured_input_preflights(
    documents, batch_roles, plan: dict, *, format_plan: ReviewFormatPlan | None = None,
) -> tuple[dict, dict]:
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
    modes = {member.document_id: member.interpretation_kind
             for member in format_plan.members} if format_plan else {}
    scope = {"by_id": by_id, "batch_roles": batch_roles, "project_id": plan["project_id"],
             "interpretation_by_id": modes}
    target_preflight, remaining = _structured_preflight_group(
        targets, limited_targets, role="target", remaining=_STRUCTURED_PREFLIGHT_TOTAL_CHAR_LIMIT, **scope,
    )
    background_preflight, _ = _structured_preflight_group(
        backgrounds, limited_backgrounds, role="background", remaining=remaining, **scope,
    )
    return target_preflight, background_preflight


def verified_review_format_repair_only(
    documents, batch_roles, plan: dict, format_plan: ReviewFormatPlan, narrative_contexts: dict,
) -> dict | None:
    """Project only actual bad-item advice, never the signed plan or its secrets."""
    project_id = plan["project_id"]
    intent = plan["intent"]
    if format_plan.project_id != project_id:
        return None
    target_ids = intent["requested_target_document_ids"]
    target_versions = {row["document_id"]: row["document_version"] for row in plan["targets"]}
    if not target_ids or len(target_ids) != len(target_versions) or set(target_ids) != set(target_versions):
        return None
    def scope_binding(document_id):
        # The same public context identity already returned with current docs.
        context = narrative_contexts.get(document_id, {})
        revision, scope_sha = context.get("context_revision"), context.get("scope_sha256")
        if (context.get("resolution_state") != "confirmed" or type(revision) is not int or revision < 1
                or type(scope_sha) is not str or len(scope_sha) != 64):
            return None
        return {"context_revision": revision, "scope_sha256": scope_sha}

    target_bindings = {document_id: scope_binding(document_id) for document_id in target_ids}
    if not all(target_bindings.values()):
        return None
    verified = {
        (member.document_id, member.document_name, member.document_version, member.batch_role)
        for member in format_plan.members
        if member.interpretation_kind == "json_directives" and member.changes_legacy_interpretation
        and member.document_role == "chapter"
    }
    if not verified:
        return None
    targets, backgrounds = structured_input_preflights(documents, batch_roles, plan, format_plan=format_plan)
    items = []
    for group, rows, preflight in (
        ("target", plan["targets"], targets), ("background", plan["backgrounds"], backgrounds),
    ):
        eligible = {row["document_id"] for row in rows
                    if row["resolution_state"] == "confirmed" and row["document_role"] == "chapter"
                    and row["publication_status"] in ({"draft", "in_review"} if group == "target" else {"published"})}
        for item in preflight["items"]:
            document_id = item["document_id"]
            name, version = item["document_name"], item["document_version"]
            binding = scope_binding(document_id)
            if (binding is not None and document_id in eligible and item.get("format_origin") == "verified_json_revision"
                    and (document_id, name, version, group) in verified):
                items.append({
                    "document_id": document_id, "document_name": name, "document_version": version,
                    "invalid_item_index": item["invalid_item_index"], "group": group,
                    "format_origin": "verified_json_revision", **binding,
                })
    if not items:
        return None
    # Bind inert advice to the same public versions and scope identity; omit
    # bodies, content digests, settings, background lists and signatures.
    return {
        "kind": "verified_json_item_repairs_v1",
        "project_id": project_id,
        "sensitivity": intent["sensitivity"],
        "no_formal_context_expected": intent["no_formal_context_expected"],
        "selected_versions": [
            {"document_id": document_id, "document_version": target_versions[document_id],
             **target_bindings[document_id]}
            for document_id in target_ids
        ],
        "items": items,
    }


def build_review_input_plan(
    db, *, project_id, documents, batch_roles, coverage, narrative_contexts,
) -> dict:
    """Project the selector's result with the original public signature."""
    plan, _ = _build_review_input_plan(
        db, project_id=project_id, documents=documents, batch_roles=batch_roles,
        coverage=coverage, narrative_contexts=narrative_contexts,
    )
    return plan


def build_explicit_format_review_input_plan(
    db, *, project_id, documents, batch_roles, coverage, narrative_contexts, rules_only_authority=None,
) -> tuple[dict, ReviewFormatPlan | None]:
    """Verify all selected version claims before the caller checks mode eligibility."""
    return _build_review_input_plan(
        db, project_id=project_id, documents=documents, batch_roles=batch_roles,
        coverage=coverage, narrative_contexts=narrative_contexts, explicit_format=True,
        rules_only_authority=rules_only_authority,
    )


def _build_review_input_plan(
    db, *, project_id, documents, batch_roles, coverage, narrative_contexts, explicit_format=False,
    rules_only_authority=None,
) -> tuple[dict, ReviewFormatPlan | None]:
    """Build the same selection; the new contract is a separate internal value."""

    intent = review_plan_intent(coverage)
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
    material = {
        "schema": "review-input-plan-v1",
        "project_id": project_id,
        "intent": intent,
        "documents": selected_signature,
        "character_inputs": role_semantics,
    }
    legacy_material = material
    if explicit_format:
        members = current_review_format_members(
            db, project_id=project_id, documents=documents, batch_roles=batch_roles,
            narrative_contexts=narrative_contexts,
        )
        material = review_format_signature_material(material, members)
    extra = {}
    if "review_execution" in coverage or rules_only_authority is not None:
        if (not explicit_format or not rules_only_authority or material is legacy_material
                or coverage.get("review_execution") != RULES_ONLY_EXECUTION):
            raise RulesOnlyReviewUnavailable()
        require_rules_only_sources(members, {doc.id: doc.content for doc in documents})
        context_sha = rules_only_context_sha256(members, narrative_contexts)
        extra = {"policy": RULES_ONLY_REVIEW_FORMAT_POLICY, "authority_sha256": rules_only_authority,
                 "context_sha256": context_sha}
        material = {**material, "schema": "review-input-plan-v3",
                    "format_policy": RULES_ONLY_REVIEW_FORMAT_POLICY,
                    "authority_sha256": rules_only_authority, "context_sha256": context_sha}
    signature = payload_sha256(material)
    format_plan = (
        ReviewFormatPlan(project_id, signature, members, payload_sha256(intent), **extra)
        if material is not legacy_material else None
    )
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
    }, format_plan
