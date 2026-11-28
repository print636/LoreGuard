from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .config import (
    CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1, CHARACTER_GROWTH_DIRECTION_POLICY_V1, HABIT_PRIOR_SCENE_POLICY_V1, Settings,
)
from .character_drift import (
    CHARACTER_HABIT_CONTEXT_PROMPT_VERSION,
    CHARACTER_HABIT_CONTEXT_REVIEW_SYSTEM_PROMPT,
    CHARACTER_HABIT_CONTEXT_SCHEMA_VERSION,
    CHARACTER_HABIT_PRIOR_SCENE_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT,
    CHARACTER_REVIEW_POLICY_VERSION,
    CHARACTER_REVIEW_PROMPT_VERSION,
    CHARACTER_REVIEW_SCHEMA_VERSION,
    CHARACTER_REVIEWED_EVENTS_SCHEMA_VERSION,
)
from .character_trait_extraction import (
    ASSERTION_INDEX_V1, DRAFT_SIGNAL_TRACE_V1,
    DRAFT_ACTOR_SIGNAL_PROMPT_V1, DRAFT_SOURCE_EXCERPT_REPAIR_V1,
    TARGET_BOUND_DRAFT_SIGNAL_PROMPT_V2,
    TARGET_BOUND_DRAFT_SIGNAL_PROMPT_V3,
    SUPPORT_TRACE_V1,
    BASELINE_COVERAGE_SCHEMA_V1,
    BASELINE_COVERAGE_PROMPT_VERSION,
    build_baseline_coverage_system_prompt,
    build_formal_character_signal_system_prompt,
)
from .character_scope_review import SCOPE_REVIEW_PROMPT_V6, SCOPE_REVIEW_SCHEMA_V2
from .character_scope_review_provider import SCOPE_REVIEW_CONTRACT_RECOVERY_V1
from .character_history_semantic_review import (
    HISTORY_REVIEW_PROMPT_V1, HISTORY_REVIEW_SCHEMA_V1,
    HISTORY_REVIEW_SEGMENTER_V1,
)
from .character_draft_actor_review import (
    DRAFT_ACTOR_CLAUSE_INDEX_V1,
    HABIT_CONTEXT_TARGET_GUIDE,
    HABIT_CONTEXT_TARGET_VERSION,
    SCOPED_DRAFT_DIRECTION_VERSION,
    SCOPED_DRAFT_DIRECTION_GUIDE,
    DRAFT_ACTOR_REVIEW_BATCH_SCHEMA_V1,
    DRAFT_ACTOR_REVIEW_PROMPT_V1,
    DRAFT_ACTOR_REVIEW_SCHEMA_V1,
    TARGET_BOUND_DRAFT_REVIEW_BATCH_SCHEMA_V2,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V2,
    TARGET_BOUND_DRAFT_REVIEW_SCHEMA_V2,
    TARGET_BOUND_DRAFT_REVIEW_BATCH_SCHEMA_V4,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V9,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V10,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V11,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V12,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V13,
    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V14,
    TARGET_BOUND_DRAFT_REVIEW_SCHEMA_V4,
)
from .character_explanation_review import (
    EXPLANATION_REVIEW_PROMPT_V2,
    EXPLANATION_REVIEW_SCHEMA_V2,
    EXPLANATION_REVIEW_PROMPT_V3,
    EXPLANATION_REVIEW_SCHEMA_V3,
    EXPLANATION_REVIEW_PROMPT_V4,
    EXPLANATION_REVIEW_SCHEMA_V4,
)
from .character_draft_actor_review_provider import (
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V12,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V13,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V14,
)
from .embeddings import EmbeddingNotConfiguredError, OpenAICompatibleEmbeddingProvider
from .evidence_chunks import EvidenceChunker
from .provider import safe_thinking_configuration
from .provider_credentials import (
    ProviderEndpointRejected,
    is_local_model_gateway_endpoint,
)


RUNTIME_PROVENANCE_SCHEMA = "loreguard-runtime-provenance-v3"
CHARACTER_SEMANTIC_SCOPE_PROTOCOL_V6 = "semantic-scope-v6"
CHARACTER_OOC_PROTOCOL_VERSION = "character-ooc-v1"
CHARACTER_OOC_SUPPORTED_DIMENSIONS = (
    "core_trait",
    "stable_preference",
    "speech_pattern",
    "value_boundary",
    "relationship_attitude",
    "motivation_goal",
)
_MAX_BUNDLE_FILES = 512
_MAX_BUNDLE_FILE_BYTES = 4 * 1024 * 1024
_MAX_BUNDLE_TOTAL_BYTES = 32 * 1024 * 1024


def safe_runtime_provenance(settings: Settings) -> dict[str, Any]:
    """Return content-free runtime identity shared by API and worker.

    The payload deliberately records only a hash of the normalized endpoint.
    It never contains a credential, hostname, URL query, response, source
    document, or complete base URL.
    """

    endpoint = _safe_endpoint_identity(settings.openai_base_url)
    try:
        local_gateway = is_local_model_gateway_endpoint(settings.openai_base_url, settings)
    except ProviderEndpointRejected:
        # Runtime identity cannot authorize an invalid/stale deployment policy.
        local_gateway = False
    thinking = safe_thinking_configuration(settings)
    profile_fingerprint = _embedding_profile_fingerprint(settings)
    chunker_fingerprint = _fingerprint(EvidenceChunker().version)
    effective_deadline = min(
        value
        for value in (
            float(settings.evidence_investigator_total_deadline_seconds),
            (
                float(settings.provider_total_deadline_seconds)
                if settings.provider_total_deadline_seconds is not None
                else None
            ),
        )
        if value is not None
    )
    effective_completion = min(
        value
        for value in (
            settings.evidence_investigator_max_completion_tokens,
            settings.provider_max_completion_tokens,
        )
        if value is not None
    )
    effective_response_bytes = min(
        value
        for value in (
            settings.evidence_investigator_max_response_bytes,
            settings.provider_max_response_bytes,
        )
        if value is not None
    )
    # Character extraction/review forks the chat provider with stage-specific
    # caps. Record both the raw stage limits (which affect admission and JSON
    # validation) and the effective transport caps after global provider
    # restrictions. Remaining wall time may tighten a single later call, but
    # that is run state rather than deployment configuration.
    signal_deadline = min(
        value
        for value in (
            float(settings.character_signal_total_deadline_seconds),
            (
                float(settings.provider_total_deadline_seconds)
                if settings.provider_total_deadline_seconds is not None
                else None
            ),
        )
        if value is not None
    )
    drift_deadline = min(
        value
        for value in (
            float(settings.character_drift_total_deadline_seconds),
            (
                float(settings.provider_total_deadline_seconds)
                if settings.provider_total_deadline_seconds is not None
                else None
            ),
        )
        if value is not None
    )
    signal_provider_completion = min(
        value
        for value in (
            settings.character_signal_max_completion_tokens,
            settings.provider_max_completion_tokens,
        )
        if value is not None
    )
    drift_provider_completion = min(
        value
        for value in (
            settings.character_drift_max_completion_tokens,
            settings.provider_max_completion_tokens,
        )
        if value is not None
    )
    explanation_provider_completion = min(
        value
        for value in (
            settings.character_explanation_max_completion_tokens,
            settings.provider_max_completion_tokens,
        )
        if value is not None
    )
    signal_provider_response_bytes = min(
        value
        for value in (
            settings.character_signal_max_response_bytes,
            settings.provider_max_response_bytes,
        )
        if value is not None
    )
    # Deployment ceilings only. Each review call can tighten timeout and total
    # deadline further as the shared signal stage consumes wall time.
    scope_review_deadline = min(
        float(settings.character_signal_scope_review_timeout_seconds),
        signal_deadline,
    )
    scope_review_provider_timeout = min(
        float(settings.character_signal_scope_review_timeout_seconds),
        float(settings.character_signal_timeout_seconds),
        float(settings.provider_timeout_seconds),
        scope_review_deadline,
    )
    scope_review_provider_completion = min(
        settings.character_signal_scope_review_completion_tokens,
        signal_provider_completion,
    )
    scope_review_provider_response_bytes = min(
        settings.character_signal_scope_review_max_response_bytes,
        signal_provider_response_bytes,
    )
    scope_review_provider_attempts = min(
        settings.character_signal_scope_review_max_attempts,
        settings.character_signal_max_attempts,
        settings.provider_max_attempts,
    )
    history_review_deadline = min(
        float(settings.character_history_semantic_review_timeout_seconds),
        signal_deadline,
    )
    history_review_provider_timeout = min(
        float(settings.character_history_semantic_review_timeout_seconds),
        float(settings.character_signal_timeout_seconds),
        float(settings.provider_timeout_seconds),
        history_review_deadline,
    )
    history_review_provider_completion = min(
        settings.character_history_semantic_review_completion_tokens,
        signal_provider_completion,
    )
    history_review_provider_response_bytes = min(
        settings.character_history_semantic_review_max_response_bytes,
        signal_provider_response_bytes,
    )
    history_review_provider_attempts = min(
        settings.character_history_semantic_review_max_attempts,
        settings.character_signal_max_attempts,
        settings.provider_max_attempts,
    )
    draft_actor_review_deadline = min(
        float(settings.character_draft_actor_review_timeout_seconds),
        signal_deadline,
    )
    draft_actor_review_provider_timeout = min(
        float(settings.character_draft_actor_review_timeout_seconds),
        float(settings.character_signal_timeout_seconds),
        float(settings.provider_timeout_seconds),
        draft_actor_review_deadline,
    )
    draft_actor_review_provider_completion = min(
        settings.character_draft_actor_review_completion_tokens,
        signal_provider_completion,
    )
    draft_actor_review_provider_response_bytes = min(
        settings.character_draft_actor_review_max_response_bytes,
        signal_provider_response_bytes,
    )
    draft_actor_review_provider_attempts = min(
        settings.character_draft_actor_review_max_attempts,
        settings.character_signal_max_attempts,
        settings.provider_max_attempts,
    )
    drift_provider_response_bytes = min(
        value
        for value in (
            settings.character_drift_max_response_bytes,
            settings.provider_max_response_bytes,
        )
        if value is not None
    )
    model_alias = _safe_label(settings.openai_model, maximum=255)
    revision = settings.loreguard_build_revision.strip() or None
    chat_provider = {
        "model_alias": model_alias,
        "endpoint_configuration_sha256": endpoint,
        "temperature": 0,
        "thinking_configured": thinking["configured"],
        "thinking_mode": thinking["mode"],
    }
    if local_gateway:
        # Keep the historical numeric ceilings below for local admission and
        # budget accounting, but do not describe them as upstream generation
        # caps: the pinned SIWC translator does not forward max_tokens or
        # temperature. Business Pydantic validation is still authoritative.
        chat_provider.update({
            "request_profile": "cli_proxy_siwc",
            "upstream_generation_token_limit_supported": False,
            "temperature": None,
            "response_format": "json_schema",
            "response_schema_strict": False,
            "completion_limit_semantics": "local_admission_budget_not_upstream_cap",
        })

    return {
        "schema_version": RUNTIME_PROVENANCE_SCHEMA,
        "build": {
            "git_revision": revision,
            "service_artifact_sha256": service_artifact_sha256(),
        },
        "chat_provider": chat_provider,
        "capabilities": {
            "model_extraction": settings.enable_model_extraction,
            "character_consistency": settings.enable_character_consistency,
            "issue_evidence_review": settings.enable_issue_evidence_review,
            "record_repair_agent": settings.enable_review_agent,
            "evidence_investigator": settings.enable_evidence_investigator,
            "embeddings": settings.enable_embeddings,
        },
        "character_consistency_limits": {
            "checker_version": "character-consistency-stage-v5",
            "drift_review_policy_version": CHARACTER_REVIEW_POLICY_VERSION,
            "drift_review_prompt_version": CHARACTER_REVIEW_PROMPT_VERSION,
            "drift_review_max_generations": settings.character_drift_review_max_generations,
            "drift_review_schema_version": CHARACTER_REVIEW_SCHEMA_VERSION,
            "reviewed_events_schema_version": CHARACTER_REVIEWED_EVENTS_SCHEMA_VERSION,
            # The build advertises these contracts even when no habit was reviewed.
            "habit_context_target_version": HABIT_CONTEXT_TARGET_VERSION,
            "habit_context_target_guide_sha256": _fingerprint(HABIT_CONTEXT_TARGET_GUIDE),
            "drift_habit_context_schema_version": CHARACTER_HABIT_CONTEXT_SCHEMA_VERSION,
            "drift_habit_context_prompt_version": CHARACTER_HABIT_CONTEXT_PROMPT_VERSION,
            "drift_habit_context_prompt_sha256": _fingerprint(CHARACTER_HABIT_CONTEXT_REVIEW_SYSTEM_PROMPT),
            **({
                "drift_habit_prior_scene_policy": HABIT_PRIOR_SCENE_POLICY_V1,
                "drift_habit_prior_scene_prompt_sha256": _fingerprint(
                    CHARACTER_HABIT_PRIOR_SCENE_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT
                ),
            } if settings._character_habit_prior_scene_policy == HABIT_PRIOR_SCENE_POLICY_V1 else {}),
            "ooc_protocol_version": CHARACTER_OOC_PROTOCOL_VERSION,
            "ooc_supported_dimensions": list(
                CHARACTER_OOC_SUPPORTED_DIMENSIONS
            ),
            "sensitivity": settings.character_consistency_sensitivity,
            "per_run_token_budget": max(0, int(settings.per_run_token_budget)),
            "daily_token_budget": max(0, int(settings.daily_token_budget)),
            "stage_token_budget": (
                settings.character_consistency_stage_token_budget
            ),
            "max_chunks_per_run": (
                settings.character_consistency_max_chunks_per_run
            ),
            "max_candidates_per_run": (
                settings.character_consistency_max_candidates_per_run
            ),
            "signal_max_chunk_chars": settings.character_signal_max_chunk_chars,
            "signal_max_records": settings.character_signal_max_records,
            "signal_full_line_echo_v2": (
                settings.character_signal_full_line_prompt_v2
            ),
            "scoped_axis_drift_v1": settings.character_scoped_axis_drift_v1,
            "signal_core_scope_v3": settings.character_signal_core_scope_prompt_v3,
            "signal_support_id_v4": settings.character_signal_support_id_v4,
            "baseline_coverage_recovery_schema_version": (
                BASELINE_COVERAGE_SCHEMA_V1
                if settings.character_signal_support_id_v4
                and settings.character_signal_semantic_scope_v5
                and settings.character_signal_scope_review_v1 else None
            ),
            "baseline_coverage_recovery_prompt_sha256": (
                _fingerprint(build_baseline_coverage_system_prompt(
                    build_formal_character_signal_system_prompt(
                        scope_review_v1=settings.character_signal_scope_review_v1,
                    )
                ))
                if settings.character_signal_support_id_v4
                and settings.character_signal_semantic_scope_v5
                and settings.character_signal_scope_review_v1 else None
            ),
            "baseline_coverage_recovery_prompt_version": (
                BASELINE_COVERAGE_PROMPT_VERSION
                if settings.character_signal_support_id_v4
                and settings.character_signal_semantic_scope_v5
                and settings.character_signal_scope_review_v1 else None
            ),
            "signal_semantic_scope_v5": settings.character_signal_semantic_scope_v5,
            "signal_semantic_scope_version": (
                CHARACTER_SEMANTIC_SCOPE_PROTOCOL_V6
                if settings.character_signal_semantic_scope_v5 else None
            ),
            "signal_scope_review_v1": settings.character_signal_scope_review_v1,
            "signal_scope_review_schema_version": (
                SCOPE_REVIEW_SCHEMA_V2 if settings.character_signal_scope_review_v1 else None
            ),
            "signal_scope_review_prompt_version": (
                SCOPE_REVIEW_PROMPT_V6 if settings.character_signal_scope_review_v1 else None
            ),
            "signal_scope_review_contract_recovery_version": (
                SCOPE_REVIEW_CONTRACT_RECOVERY_V1
                if settings.character_signal_scope_review_v1 else None
            ),
            "signal_scope_review_token_reserve": (
                settings.character_signal_scope_review_token_reserve
            ),
            "signal_scope_review_completion_tokens": (
                settings.character_signal_scope_review_completion_tokens
            ),
            "signal_scope_review_max_response_bytes": (
                settings.character_signal_scope_review_max_response_bytes
            ),
            "signal_scope_review_timeout_seconds": float(
                settings.character_signal_scope_review_timeout_seconds
            ),
            "signal_scope_review_max_attempts": (
                settings.character_signal_scope_review_max_attempts
            ),
            "signal_scope_review_provider_timeout_seconds": (
                scope_review_provider_timeout
            ),
            "signal_scope_review_provider_total_deadline_seconds": (
                scope_review_deadline
            ),
            "signal_scope_review_provider_max_completion_tokens": (
                scope_review_provider_completion
            ),
            "signal_scope_review_provider_max_response_bytes": (
                scope_review_provider_response_bytes
            ),
            "signal_scope_review_provider_max_attempts": (
                scope_review_provider_attempts
            ),
            "history_semantic_review_v1": (
                settings.character_history_semantic_review_v1
            ),
            "history_semantic_review_schema_version": (
                HISTORY_REVIEW_SCHEMA_V1
                if settings.character_history_semantic_review_v1 else None
            ),
            "history_semantic_review_prompt_version": (
                HISTORY_REVIEW_PROMPT_V1
                if settings.character_history_semantic_review_v1 else None
            ),
            "history_semantic_review_segmenter_version": (
                HISTORY_REVIEW_SEGMENTER_V1
                if settings.character_history_semantic_review_v1 else None
            ),
            "history_semantic_review_token_reserve": (
                settings.character_history_semantic_review_token_reserve
            ),
            "history_semantic_review_completion_tokens": (
                settings.character_history_semantic_review_completion_tokens
            ),
            "history_semantic_review_max_response_bytes": (
                settings.character_history_semantic_review_max_response_bytes
            ),
            "history_semantic_review_timeout_seconds": float(
                settings.character_history_semantic_review_timeout_seconds
            ),
            "history_semantic_review_max_attempts": (
                settings.character_history_semantic_review_max_attempts
            ),
            "history_semantic_review_provider_timeout_seconds": (
                history_review_provider_timeout
            ),
            "history_semantic_review_provider_total_deadline_seconds": (
                history_review_deadline
            ),
            "history_semantic_review_provider_max_completion_tokens": (
                history_review_provider_completion
            ),
            "history_semantic_review_provider_max_response_bytes": (
                history_review_provider_response_bytes
            ),
            "history_semantic_review_provider_max_attempts": (
                history_review_provider_attempts
            ),
            "draft_actor_review_v1": settings.character_draft_actor_review_v1,
            "draft_actor_review_schema_version": (
                DRAFT_ACTOR_REVIEW_SCHEMA_V1
                if settings.character_draft_actor_review_v1 else None
            ),
            "draft_actor_review_batch_schema_version": (
                DRAFT_ACTOR_REVIEW_BATCH_SCHEMA_V1
                if settings.character_draft_actor_review_v1 else None
            ),
            "draft_actor_review_prompt_version": (
                DRAFT_ACTOR_REVIEW_PROMPT_V1
                if settings.character_draft_actor_review_v1 else None
            ),
            "draft_actor_review_signal_prompt_version": (
                DRAFT_ACTOR_SIGNAL_PROMPT_V1
                if settings.character_draft_actor_review_v1 else None
            ),
            "draft_actor_review_clause_index_version": (
                DRAFT_ACTOR_CLAUSE_INDEX_V1
                if settings.character_draft_actor_review_v1 else None
            ),
            "draft_actor_review_token_reserve": (
                settings.character_draft_actor_review_token_reserve
            ),
            "draft_actor_review_completion_tokens": (
                settings.character_draft_actor_review_completion_tokens
            ),
            "draft_actor_review_max_response_bytes": (
                settings.character_draft_actor_review_max_response_bytes
            ),
            "draft_actor_review_timeout_seconds": float(
                settings.character_draft_actor_review_timeout_seconds
            ),
            "draft_actor_review_max_attempts": (
                settings.character_draft_actor_review_max_attempts
            ),
            "draft_actor_review_provider_timeout_seconds": (
                draft_actor_review_provider_timeout
            ),
            "draft_actor_review_provider_total_deadline_seconds": (
                draft_actor_review_deadline
            ),
            "draft_actor_review_provider_max_completion_tokens": (
                draft_actor_review_provider_completion
            ),
            "draft_actor_review_provider_max_response_bytes": (
                draft_actor_review_provider_response_bytes
            ),
            "draft_actor_review_provider_max_attempts": (
                draft_actor_review_provider_attempts
            ),
            "target_bound_draft_review_v2": (
                settings.character_target_bound_draft_review_v2
            ),
            "target_bound_draft_review_v3": (
                settings.character_target_bound_draft_review_v3
            ),
            "target_bound_draft_review_schema_version": (
                TARGET_BOUND_DRAFT_REVIEW_SCHEMA_V4
                if settings.character_target_bound_draft_review_v3 else (
                    TARGET_BOUND_DRAFT_REVIEW_SCHEMA_V2
                    if settings.character_target_bound_draft_review_v2 else None
                )
            ),
            "target_bound_draft_review_batch_schema_version": (
                TARGET_BOUND_DRAFT_REVIEW_BATCH_SCHEMA_V4
                if settings.character_target_bound_draft_review_v3 else (
                    TARGET_BOUND_DRAFT_REVIEW_BATCH_SCHEMA_V2
                    if settings.character_target_bound_draft_review_v2 else None
                )
            ),
            "target_bound_draft_review_prompt_version": (
                TARGET_BOUND_DRAFT_REVIEW_PROMPT_V9
                if settings.character_target_bound_draft_review_v3 else (
                    TARGET_BOUND_DRAFT_REVIEW_PROMPT_V2
                    if settings.character_target_bound_draft_review_v2 else None
                )
            ),
            "primary_scoped_claim_review_prompt_version": (
                TARGET_BOUND_DRAFT_REVIEW_PROMPT_V10 if settings.character_target_bound_draft_review_v3 else None
            ),
            "primary_scoped_object_review_prompt_version": (
                TARGET_BOUND_DRAFT_REVIEW_PROMPT_V11 if settings.character_target_bound_draft_review_v3 else None
            ),
            "habit_action_review_prompt_version": (
                TARGET_BOUND_DRAFT_REVIEW_PROMPT_V12 if settings.character_target_bound_draft_review_v3 else None
            ),
            "habit_action_review_prompt_sha256": (
                _fingerprint(TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V12) if settings.character_target_bound_draft_review_v3 else None
            ),
            "habit_action_claim_review_prompt_version": (
                TARGET_BOUND_DRAFT_REVIEW_PROMPT_V13 if settings.character_target_bound_draft_review_v3 else None
            ),
            "habit_action_claim_review_prompt_sha256": (
                _fingerprint(TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V13) if settings.character_target_bound_draft_review_v3 else None
            ),
            "habit_object_claim_review_prompt_version": (
                TARGET_BOUND_DRAFT_REVIEW_PROMPT_V14 if settings.character_target_bound_draft_review_v3 else None
            ),
            "habit_object_claim_review_prompt_sha256": (
                _fingerprint(TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V14)
                if settings.character_target_bound_draft_review_v3 else None
            ),
            # Fixed capability shared by extraction and verification of author-defined axes.
            "scoped_draft_direction_version": SCOPED_DRAFT_DIRECTION_VERSION,
            "scoped_draft_direction_guide_sha256": _fingerprint(SCOPED_DRAFT_DIRECTION_GUIDE),
            "target_bound_draft_review_signal_prompt_version": (
                TARGET_BOUND_DRAFT_SIGNAL_PROMPT_V3
                if settings.character_target_bound_draft_review_v3 else (
                    TARGET_BOUND_DRAFT_SIGNAL_PROMPT_V2
                    if settings.character_target_bound_draft_review_v2 else None
                )
            ),
            "target_bound_draft_review_clause_index_version": (
                DRAFT_ACTOR_CLAUSE_INDEX_V1
                if (
                    settings.character_target_bound_draft_review_v2
                    or settings.character_target_bound_draft_review_v3
                ) else None
            ),
            "signal_support_trace_v1": settings.character_signal_support_trace_v1,
            "signal_support_trace_version": (
                SUPPORT_TRACE_V1 if settings.character_signal_support_trace_v1 else None
            ),
            "signal_draft_trace_v1": settings.character_signal_draft_trace_v1,
            "signal_draft_trace_version": (
                DRAFT_SIGNAL_TRACE_V1
                if settings.character_signal_draft_trace_v1 else None
            ),
            "signal_draft_source_excerpt_repair_v1": (
                settings.character_signal_draft_source_excerpt_repair_v1
            ),
            "signal_draft_source_excerpt_repair_version": (
                DRAFT_SOURCE_EXCERPT_REPAIR_V1
                if settings.character_signal_draft_source_excerpt_repair_v1 else None
            ),
            "signal_support_segmenter_version": (
                ASSERTION_INDEX_V1 if settings.character_signal_support_id_v4 else None
            ),
            "signal_targeted_max_targets_per_chunk": (
                settings.character_signal_targeted_max_targets_per_chunk
            ),
            "signal_timeout_seconds": float(
                settings.character_signal_timeout_seconds
            ),
            "signal_provider_max_attempts": (
                settings.character_signal_max_attempts
            ),
            "signal_package_max_attempts": (
                settings.character_signal_package_max_attempts
            ),
            "signal_token_budget": settings.character_signal_token_budget,
            "signal_max_completion_tokens": (
                settings.character_signal_max_completion_tokens
            ),
            "signal_max_response_bytes": settings.character_signal_max_response_bytes,
            "signal_total_deadline_seconds": signal_deadline,
            "signal_provider_timeout_seconds": min(
                float(settings.character_signal_timeout_seconds), signal_deadline
            ),
            "signal_provider_max_completion_tokens": signal_provider_completion,
            "signal_provider_max_response_bytes": signal_provider_response_bytes,
            "drift_max_observations": settings.character_drift_max_observations,
            "drift_max_support_evidence": (
                settings.character_drift_max_support_evidence
            ),
            "drift_max_evidence_chars": settings.character_drift_max_evidence_chars,
            "drift_token_budget": settings.character_drift_token_budget,
            "drift_timeout_seconds": float(settings.character_drift_timeout_seconds),
            "drift_provider_max_attempts": (
                settings.character_drift_max_attempts
            ),
            "drift_max_completion_tokens": settings.character_drift_max_completion_tokens,
            "drift_max_response_bytes": settings.character_drift_max_response_bytes,
            "drift_total_deadline_seconds": drift_deadline,
            "drift_provider_timeout_seconds": min(
                float(settings.character_drift_timeout_seconds), drift_deadline
            ),
            "drift_provider_max_completion_tokens": drift_provider_completion,
            "drift_provider_max_response_bytes": drift_provider_response_bytes,
            "explanation_review_v1": settings.character_explanation_review_v1,
            "explanation_review_schema_version": (
                (EXPLANATION_REVIEW_SCHEMA_V4
                 if settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
                 and settings._character_growth_direction_policy == CHARACTER_GROWTH_DIRECTION_POLICY_V1
                 else EXPLANATION_REVIEW_SCHEMA_V3
                 if settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
                 else EXPLANATION_REVIEW_SCHEMA_V2)
                if settings.character_explanation_review_v1 else None
            ),
            "explanation_review_prompt_version": (
                (EXPLANATION_REVIEW_PROMPT_V4
                 if settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
                 and settings._character_growth_direction_policy == CHARACTER_GROWTH_DIRECTION_POLICY_V1
                 else EXPLANATION_REVIEW_PROMPT_V3
                 if settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
                 else EXPLANATION_REVIEW_PROMPT_V2)
                if settings.character_explanation_review_v1 else None
            ),
            "explanation_token_budget": (
                settings.character_explanation_token_budget
            ),
            "explanation_max_completion_tokens": (
                settings.character_explanation_max_completion_tokens
            ),
            "explanation_provider_max_completion_tokens": (
                explanation_provider_completion
            ),
            "explanation_max_windows_per_case": (
                settings.character_explanation_max_windows_per_case
            ),
        },
        "investigator_limits": {
            "max_seeds": settings.evidence_investigator_max_seeds,
            "max_decision_rounds": (
                settings.evidence_investigator_max_decision_rounds
            ),
            "max_tool_calls": settings.evidence_investigator_max_tool_calls,
            "max_searches": settings.evidence_investigator_max_searches,
            "max_reads": settings.evidence_investigator_max_reads,
            "max_results": settings.evidence_investigator_max_results,
            "max_read_lines": settings.evidence_investigator_max_read_lines,
            "max_span_chars": settings.evidence_investigator_max_span_chars,
            "token_budget": settings.evidence_investigator_token_budget,
            "max_agent_input_bytes": settings.evidence_investigator_max_prompt_bytes,
            "provider_call_timeout_seconds": min(
                float(settings.provider_timeout_seconds),
                float(settings.evidence_investigator_timeout_seconds),
                effective_deadline,
            ),
            "total_deadline_seconds": effective_deadline,
            "max_completion_tokens": effective_completion,
            "max_response_bytes": effective_response_bytes,
            "provider_attempts_per_decision": 1,
            "top_k": settings.evidence_investigator_top_k,
            "branch_limit": settings.evidence_investigator_branch_limit,
            "embedding_max_input_chars": (
                settings.evidence_investigator_embedding_max_input_chars
            ),
            "require_hybrid": settings.evidence_investigator_require_hybrid,
            "daily_token_budget": settings.daily_token_budget,
        },
        "rag": {
            "strategy": "keyword+vector+entity-rrf",
            "profile_fingerprint": profile_fingerprint,
            "chunker_fingerprint": chunker_fingerprint,
            "require_hybrid": settings.evidence_investigator_require_hybrid,
            "top_k": settings.evidence_investigator_top_k,
            "branch_limit": settings.evidence_investigator_branch_limit,
        },
    }


@lru_cache(maxsize=1)
def service_artifact_sha256() -> str | None:
    """Fingerprint executable service sources copied into the image.

    This is not presented as an OCI registry digest. It is a deterministic
    proof that the API and worker loaded the same checked-in Python bundle and
    dependency lock input, even when the evaluator cannot access Docker.
    """

    try:
        root = Path(__file__).resolve().parents[1]
        app_root = root / "app"
        files = sorted(
            (path for path in app_root.rglob("*.py") if path.is_file()),
            key=lambda path: path.relative_to(root).as_posix(),
        )
        requirements = root / "requirements.txt"
        if requirements.is_file():
            files.append(requirements)
        if not 1 <= len(files) <= _MAX_BUNDLE_FILES:
            return None
        digest = hashlib.sha256()
        total_size = 0
        for path in files:
            relative = path.relative_to(root).as_posix().encode("utf-8")
            size = path.stat().st_size
            if size < 0 or size > _MAX_BUNDLE_FILE_BYTES:
                return None
            payload = path.read_bytes()
            if len(payload) != size:
                return None
            total_size += len(payload)
            if total_size > _MAX_BUNDLE_TOTAL_BYTES:
                return None
            digest.update(len(relative).to_bytes(4, "big"))
            digest.update(relative)
            digest.update(len(payload).to_bytes(8, "big"))
            digest.update(payload)
        return digest.hexdigest()
    except (OSError, ValueError):
        return None


def _embedding_profile_fingerprint(settings: Settings) -> str | None:
    try:
        profile = OpenAICompatibleEmbeddingProvider(settings).profile
    except (EmbeddingNotConfiguredError, TypeError, ValueError):
        return None
    return _fingerprint(profile.profile_id)


def _safe_endpoint_identity(value: object) -> str | None:
    if not isinstance(value, str) or value != value.strip() or len(value) > 2_048:
        return None
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        if (
            parsed.scheme not in {"http", "https"}
            or not hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            return None
        ascii_hostname = hostname.encode("idna").decode("ascii").lower()
        if not 1 <= len(ascii_hostname) <= 253:
            return None
        port = parsed.port
        netloc = ascii_hostname if port is None else f"{ascii_hostname}:{port}"
        path = parsed.path.rstrip("/")
        normalized = urlunsplit((parsed.scheme.lower(), netloc, path, "", ""))
    except (UnicodeError, ValueError):
        return None
    return _fingerprint(normalized)


def _safe_label(value: object, *, maximum: int) -> str | None:
    if not isinstance(value, str) or value != value.strip() or not value:
        return None
    if len(value) > maximum or any(ord(character) < 32 for character in value):
        return None
    return value


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
