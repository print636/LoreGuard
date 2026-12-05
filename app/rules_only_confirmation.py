"""Bound, non-authorizing author offers and separate explicit preview proof."""
from __future__ import annotations

import hashlib
import hmac
import re
import time

from .narrative_context import payload_sha256

RULES_ONLY_OFFER_SCHEMA = "rules-only-offer-v1"
_CONFIRMATION_TTL_SECONDS = 600
_SHA256 = re.compile(r"[a-f0-9]{64}")
_CONFIRMATION = re.compile(r"([0-9]{1,12})\.([a-f0-9]{64})")


def local_pro_rules_only_choice(settings) -> bool:
    return (
        getattr(settings, "rules_only_author_choice_available", False) is True
        and settings.deployment_environment == "local"
        and settings.auth_mode == "required"
        and settings.use_celery is False
    )


def offer_scope_sha256(context, plan_signature: str) -> str:
    """Public consistency check, neither authentication nor a usable review signature."""
    return payload_sha256({
        "kind": RULES_ONLY_OFFER_SCHEMA,
        "workspace_id": context.workspace_id,
        "author_id": context.user_id,
        "session_id": context.session_id,
        "plan": plan_signature,
    })


def _preview_mac(secret, context, scope, signature, second) -> str:
    claims = payload_sha256({
        "kind": "rules-only-explicit-preview-v1",
        "workspace_id": context.workspace_id,
        "author_id": context.user_id,
        "session_id": context.session_id,
        "scope": scope,
        "plan": signature,
        "issued_at": second,
    })
    return hmac.new(secret.encode("utf-8"), claims.encode("ascii"), hashlib.sha256).hexdigest()


def preview_confirmation(secret, context, scope, signature) -> str:
    second = int(time.time())
    return f"{second}.{_preview_mac(secret, context, scope, signature, second)}"


def verified_preview_confirmation(secret, context, scope, signature, confirmation) -> bool:
    if type(confirmation) is not str or not (parsed := _CONFIRMATION.fullmatch(confirmation)):
        return False
    second, candidate = int(parsed[1]), parsed[2]
    age = int(time.time()) - second
    return 0 <= age < _CONFIRMATION_TTL_SECONDS and hmac.compare_digest(
        candidate, _preview_mac(secret, context, scope, signature, second),
    )


def rules_only_source_lists(plan: dict, contexts: dict) -> dict | None:
    """Only sources whose public, current narrative revision can be compared."""
    bound: dict[str, list[dict]] = {"targets": [], "backgrounds": []}
    target_ids = plan["intent"]["requested_target_document_ids"]
    if (not target_ids or len(target_ids) != len(plan["targets"])
            or set(target_ids) != {source["document_id"] for source in plan["targets"]}):
        return None
    for group in bound:
        for source in plan[group]:
            context = contexts.get(source["document_id"])
            if type(context) is not dict:
                return None
            rev, scope = context.get("context_revision"), context.get("scope_sha256")
            if (source["resolution_state"] != "confirmed" or type(rev) is not int or rev < 1
                    or type(scope) is not str or not _SHA256.fullmatch(scope)):
                return None
            bound[group].append({
                key: source[key] for key in ("document_id", "document_name", "document_version",
                    "document_role", "publication_status", "resolution_state", "narrative_scope")
            } | {"context_revision": rev, "scope_sha256": scope})
    return bound
