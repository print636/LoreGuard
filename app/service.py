from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from math import ceil, isfinite
import re
from threading import Event, Lock, Thread
from time import perf_counter
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import and_, delete, exists, func, or_, select, update

from .config import (
    CHARACTER_TARGET_FOCUS_POLICY_V1, CLAIM_RESOLUTION_POLICY_V1, HABIT_ACTION_SELECTION_POLICY_V1, HABIT_OBJECT_CHAIN_POLICY_V1, HABIT_SCENE_POLICY_V1, HABIT_SCOPE_POLICY_V1, HABIT_SCOPE_POLICY_V2, SELECTED_CLAIM_RESOLUTION_POLICY_V1, SELECTED_CLAIM_RESOLUTION_POLICY_V2, SELECTED_CLAIM_RESOLUTION_POLICY_V3, get_settings,
)
from .account_provider import runtime_for_analysis_run
from .config import PREFERENCE_CONTINUATION_POLICY_V1
from .character_preference_continuation import PREFERENCE_CONTINUATION_SYSTEM
from .config import (
    BOUNDED_CHINESE_CUSTODY_POLICY_KEY, BOUNDED_CHINESE_CUSTODY_POLICY_V1,
    NARRATIVE_TIME_KNOWLEDGE_POLICY_V1, SEMANTIC_STATE_POLICY_V1, NARRATIVE_TIME_SCOPE_POLICY_V1,
    bounded_chinese_custody_scope, frozen_explicit_rule_exception_policy,
)
from .config import KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1, KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2
from .semantic_state import SEMANTIC_STATE_REFS_KEY
from .semantic_state_storage import semantic_state_storage_payload
from .tentative_source_wording import (
    TENTATIVE_SOURCE_WORDING_REFS_KEY, tentative_source_wording_storage_payload,
)
from .narrative_time_scope import TIME_SCOPE_REFS_KEY
from .narrative_time_scope_storage import time_scope_storage_payload
from .config import CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1, CHARACTER_GROWTH_DIRECTION_POLICY_V1, HABIT_PRIOR_SCENE_POLICY_V1
from .character_habit_scope_review import HABIT_SCOPE_SYSTEM_PROMPT
from .character_habit_scope_review_v2 import HABIT_SCOPE_SYSTEM_PROMPT_V2, HABIT_SCOPE_MAX_COMPLETION_TOKENS_V2
from .db import (
    AnalysisDiagnosticRow,
    AnalysisRecordRow,
    AnalysisRunCharacterTraitInputRow,
    AnalysisRunExecutionRow,
    AnalysisRunComparisonRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    CharacterTraitAxisRow,
    CharacterTraitCandidateRow,
    DocumentContextRow,
    DocumentRow,
    IssueRow,
    RunEventRow,
    SessionLocal,
)
from .character_traits import (
    CHARACTER_TRAIT_SCHEMA_VERSION,
    MAX_CONFIRMED_TRAITS_PER_RUN,
    TraitEvidenceInput,
    candidate_snapshot_comparison_key,
    candidate_snapshot_key_object,
    candidate_snapshot_payload,
    formal_target_fingerprint_matches,
    _validated_comparison_key,
    latest_confirm_reviews,
    verified_character_trait_review_chain,
)
from .character_consistency_stage import (
    CharacterConsistencyStage,
    PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY,
    _safe_context_label,
    failed_character_consistency_stage,
)
from .character_observations import CharacterObservationRecorder
from .character_support_bindings import verify_stored_support_bindings
from .character_target_focus import TARGET_FOCUS_SIGNAL_INSTRUCTIONS
from .character_claim_resolution import CLAIM_RESOLUTION_KEY
from .character_claim_resolution_storage import validate_claim_resolution_payload
from .character_explanation_assertions import EXPLANATION_ASSERTION_REFS_KEY
from .character_explanation_assertion_storage import validate_explanation_assertion_payload
from .character_action_selection import (
    HABIT_ACTION_SELECTION_MAX_COMPLETION_TOKENS,
    HABIT_ACTION_SELECTION_SYSTEM_PROMPT_V1,
)
from .character_explanation_review import (
    EXPLANATION_REVIEW_SYSTEM_PROMPT, EXPLANATION_REVIEW_SYSTEM_PROMPT_V3,
    EXPLANATION_REVIEW_SYSTEM_PROMPT_V4,
)
from .character_scope_review_provider import SCOPE_REVIEW_SYSTEM_PROMPT
from .character_history_semantic_review import HISTORY_REVIEW_SYSTEM_PROMPT
from .character_draft_actor_review import SCOPED_DRAFT_DIRECTION_GUIDE
from .character_draft_actor_review_provider import (
    HABIT_OBJECT_CHAIN_MAX_COMPLETION_TOKENS,
    DRAFT_ACTOR_REVIEW_SYSTEM_PROMPT,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V7,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V8,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V9,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V10,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V11,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V12,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V13,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V14,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V15,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V16,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V17,
    TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V18,
)
from .character_drift import (
    CHARACTER_EVENT_IDENTITY_REVIEW_SYSTEM_PROMPT,
    CHARACTER_HABIT_CONTEXT_REVIEW_SYSTEM_PROMPT,
    CHARACTER_MULTI_EVENT_REVIEW_SYSTEM_PROMPT,
    CHARACTER_REVIEW_SYSTEM_PROMPT,
    CHARACTER_SCOPED_REVIEW_SYSTEM_PROMPT,
    CHARACTER_SINGLE_EVENT_REVIEW_SYSTEM_PROMPT,
    CHARACTER_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT,
    CHARACTER_HABIT_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT,
    CHARACTER_HABIT_PRIOR_SCENE_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT,
)
from .character_trait_extraction import (
    CHARACTER_SIGNAL_CORE_SCOPE_PROMPT_V3,
    CHARACTER_SIGNAL_FULL_LINE_PROMPT_V2,
    CHARACTER_SIGNAL_DRAFT_ACTOR_PROMPT_V1,
    CHARACTER_SIGNAL_SUPPORT_ID_PROMPT_V4,
    CHARACTER_SIGNAL_SYSTEM_PROMPT,
    TARGETED_CHARACTER_SIGNAL_SYSTEM_PROMPT,
    build_baseline_coverage_system_prompt,
    build_formal_character_signal_system_prompt,
    _validate_signal_prompt_variant_settings,
    _bounded_provider,
)
from .domain import AnalysisCancelled, ConsistencyIssue, EvidenceSpan, IssueCategory
from .evidence_investigator_runtime import (
    EvidenceInvestigatorRuntime,
    InvestigatorUsageAccumulator,
    build_frozen_investigation_bundle,
)
from .issue_evidence_review import (
    IssueEvidenceReviewUsageAccumulator,
    IssueEvidenceReviewer,
    failed_issue_evidence_review,
)
from .explicit_json_fact_review import (
    JsonFactAnchor, UnsupportedJsonFact, prepare_affected_json_fact, project_json_fact_review,
)
from .parser import STRUCTURED_INPUT_EXCLUSIONS_KEY, review_input_is_json, unparsed_structured_document
from .pipeline import AnalysisPipeline, BaselineExtractor, DocumentInput, build_result_provenance
from .provider import OpenAICompatibleProvider
from .narrative_context import (
    canonical_scope_payload,
    context_snapshot_payload,
    latest_context_revisions,
    narrative_context_semantic_sha256,
    payload_sha256,
)
from .review_input_format import (
    REVIEW_FORMAT_INCOMPATIBLE,
    REVIEW_FORMAT_JSON_UNLOCATABLE,
    REVIEW_FORMAT_NOT_ACTIVE,
    REVIEW_FORMAT_PROOF_UNAVAILABLE,
    ReviewFormatPlan,
    ReviewInputFormatUnavailable,
    has_frozen_review_format,
    load_run_review_format_inputs,
    read_frozen_review_format,
    require_ordinary_review_format,
    write_frozen_review_format,
    exact_rules_only_identity, has_rules_only_profile, require_rules_only_settings, rules_only_authority,
    RulesOnlyReviewUnavailable, RULES_ONLY_EXECUTION, RULES_ONLY_IDENTITY,
    RULES_ONLY_REVIEW_FORMAT_POLICY, RULES_ONLY_UNAVAILABLE,
)
from .runtime_provenance import safe_runtime_provenance
from .execution_timing import (
    EXECUTION_LIMITS_KEY, AnalysisDeadlineExceeded, ExecutionDeadline,
    settings_for_execution_limits,
)
from .run_comparison import mark_comparison_unverifiable, materialize_run_comparison
from .time_utils import utc_now_naive
from .usage import configured_cost_usd, estimate_issue_evidence_review_tokens


TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
TERMINAL_EVENT_STAGES = TERMINAL_STATUSES
WORKER_HEARTBEAT_JOIN_TIMEOUT_SECONDS = 5
DEFAULT_DOCUMENT_ROLE = "chapter"
DEFAULT_STORY_SCOPE = "global"
MISSING_SNAPSHOT_ERROR = (
    "RUN_INPUT_SNAPSHOT_MISSING: 此旧任务创建时未冻结输入，不能读取当前文档冒充原输入；"
    "请从项目重新发起分析以使用当前活动版本"
)
CORRUPT_SNAPSHOT_ERROR = (
    "RUN_INPUT_SNAPSHOT_CORRUPT: 分析输入快照校验失败；请从项目重新发起分析"
)
INTERNAL_ANALYSIS_ERROR = (
    "ANALYSIS_EXECUTION_FAILED: 分析执行失败，内部错误详情已隐藏；请重试任务"
)
DISPATCH_FAILED_ERROR = (
    "ANALYSIS_DISPATCH_FAILED: 分析任务未能进入执行队列；输入快照已保留，可安全重试"
)
ANALYSIS_TIMEOUT_ERROR = "审查已超时，可稍后重试；输入与已记录用量已保留。"
NO_REVIEWABLE_STRUCTURED_INPUT_ERROR = (
    "没有可审查的目标文稿；原稿仍按当次版本冻结。"
    "请在冻结用稿处查看问题，把 JSON 指令数组中标出的项改成文本，再用修订稿发起新审查。"
)

_SAFE_INTERRUPTED_PROVIDER_CATEGORIES = {
    "success",
    "not_configured",
    "provider",
    "rate_limit",
    "upstream_5xx",
    "unauthorized",
    "forbidden",
    "nonretry_http",
    "unsupported_content_encoding",
    "response_decompression",
    "body_json",
    "response_shape",
    "empty_content",
    "usage_shape",
    "truncated",
    "content_json",
    "connect_timeout",
    "read_timeout",
    "transport",
}
_SIGNED_64_MAX = (1 << 63) - 1
_CHARACTER_REVIEW_CITATION_HANDLE = re.compile(r"^[BCGXP][0-9]{2}$")


class WorkerLeaseLost(RuntimeError):
    pass


class WorkerLeaseBusy(RuntimeError):
    def __init__(self, retry_after_seconds: int):
        super().__init__("analysis run is already owned by another worker")
        self.retry_after_seconds = retry_after_seconds


class WorkerLeaseHeartbeatError(WorkerLeaseLost):
    """The background renewal loop could not verify continued ownership."""


class CharacterTraitSnapshotLimitExceeded(RuntimeError):
    pass


def safe_persisted_analysis_error(value: object) -> str | None:
    """Return only an allowlisted analysis error suitable for REST or SSE."""
    if value is None:
        return None
    message = value if isinstance(value, str) else ""
    if message == MISSING_SNAPSHOT_ERROR:
        return MISSING_SNAPSHOT_ERROR
    if message == CORRUPT_SNAPSHOT_ERROR or message.startswith(
        "RUN_INPUT_SNAPSHOT_CORRUPT:"
    ):
        return CORRUPT_SNAPSHOT_ERROR
    if message == INTERNAL_ANALYSIS_ERROR:
        return INTERNAL_ANALYSIS_ERROR
    if message == DISPATCH_FAILED_ERROR:
        return DISPATCH_FAILED_ERROR
    if message == ANALYSIS_TIMEOUT_ERROR:
        return ANALYSIS_TIMEOUT_ERROR
    if message == NO_REVIEWABLE_STRUCTURED_INPUT_ERROR:
        return NO_REVIEWABLE_STRUCTURED_INPUT_ERROR
    if message in {
        REVIEW_FORMAT_INCOMPATIBLE, REVIEW_FORMAT_NOT_ACTIVE, REVIEW_FORMAT_JSON_UNLOCATABLE,
        REVIEW_FORMAT_PROOF_UNAVAILABLE, RULES_ONLY_UNAVAILABLE,
    }:
        return message
    return INTERNAL_ANALYSIS_ERROR


def safe_analysis_error(exc: BaseException) -> str:
    """Map internal exceptions to the small set of messages exposed to clients.

    Worker and provider exceptions can contain URLs, filesystem paths, response
    fragments, or credentials supplied by a deployment.  AnalysisRun.error is
    returned by both the REST API and the SSE terminal event, so arbitrary
    exception text must never be persisted there.
    """
    try:
        message = str(exc)
    except Exception:
        return INTERNAL_ANALYSIS_ERROR
    return safe_persisted_analysis_error(message) or INTERNAL_ANALYSIS_ERROR


def _lease_seconds() -> float:
    return get_settings().worker_lease_seconds


def _heartbeat_seconds() -> float:
    settings = get_settings()
    # Even a bad deployment value must not place renewal close to expiry.
    return min(settings.worker_lease_heartbeat_seconds, settings.worker_lease_seconds / 3)


def _renew_execution_lease(
    run_id: str,
    worker_token: str,
    *,
    now: object | None = None,
    lease_seconds: float | None = None,
) -> bool:
    """Renew only while ``worker_token`` still owns the row.

    Each call deliberately opens and closes its own session.  The heartbeat
    therefore keeps moving while the pipeline thread is blocked in a provider,
    index, or checker call and never shares an ORM session across threads.
    """
    heartbeat_at = now if now is not None else utc_now_naive()
    ttl = _lease_seconds() if lease_seconds is None else lease_seconds
    with SessionLocal() as db:
        renewed = db.execute(
            update(AnalysisRunExecutionRow)
            .where(
                AnalysisRunExecutionRow.run_id == run_id,
                AnalysisRunExecutionRow.worker_token == worker_token,
            )
            .values(
                last_heartbeat_at=heartbeat_at,
                lease_expires_at=heartbeat_at + timedelta(seconds=ttl),
            )
        ).rowcount
        if renewed != 1:
            db.rollback()
            return False
        db.commit()
        return True


class ExecutionLeaseHeartbeat:
    """Daemon renewal loop with a checkpoint-visible, thread-safe failure."""

    def __init__(
        self,
        run_id: str,
        worker_token: str,
        *,
        lease_seconds: float | None = None,
        interval_seconds: float | None = None,
        clock: Callable[[], object] = utc_now_naive,
        renew: Callable[..., bool] = _renew_execution_lease,
    ) -> None:
        self.run_id = run_id
        self.worker_token = worker_token
        self.lease_seconds = _lease_seconds() if lease_seconds is None else lease_seconds
        configured_interval = (
            _heartbeat_seconds() if interval_seconds is None else interval_seconds
        )
        self.interval_seconds = min(configured_interval, self.lease_seconds / 3)
        self.clock = clock
        self.renew = renew
        self._stop = Event()
        self._failed = Event()
        self._failure_lock = Lock()
        self._failure: WorkerLeaseLost | None = None
        self._thread: Thread | None = None

    @property
    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("execution lease heartbeat was already started")
        self._thread = Thread(
            target=self._run,
            name=f"analysis-lease-{self.run_id}",
            daemon=True,
        )
        self._thread.start()

    def _record_failure(self, failure: WorkerLeaseLost) -> None:
        with self._failure_lock:
            if self._failure is None:
                self._failure = failure
        self._failed.set()
        self._stop.set()

    def beat_once(self) -> bool:
        """Perform one renewal; public for deterministic tests."""
        try:
            renewed = self.renew(
                self.run_id,
                self.worker_token,
                now=self.clock(),
                lease_seconds=self.lease_seconds,
            )
        except Exception as exc:
            failure = WorkerLeaseHeartbeatError(
                f"analysis lease heartbeat failed: {exc}"
            )
            failure.__cause__ = exc
            self._record_failure(failure)
            return False
        if not renewed:
            self._record_failure(WorkerLeaseLost("analysis worker lease was lost"))
            return False
        return True

    def _run(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            if not self.beat_once():
                return

    def raise_if_failed(self) -> None:
        if not self._failed.is_set():
            return
        with self._failure_lock:
            failure = self._failure
        if failure is not None:
            raise failure

    def stop(self, timeout: float = WORKER_HEARTBEAT_JOIN_TIMEOUT_SECONDS) -> None:
        self._stop.set()
        thread = self._thread
        if thread is None:
            return
        thread.join(timeout=max(0, timeout))
        if thread.is_alive():
            raise WorkerLeaseHeartbeatError(
                "analysis lease heartbeat did not stop before the join timeout"
            )


class CharacterConsistencyUsageAccumulator:
    """Content-free accounting for calls completed inside the character stage.

    The semantic stage normally returns aggregate usage, but cancellation and
    an unexpected integration failure can unwind it after one or more provider
    calls have already completed.  Recording immediately at the provider
    boundary keeps those calls chargeable without retaining prompts, source
    text, responses, request ids, URLs, or credentials.
    """

    def __init__(self) -> None:
        self.logical_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.charged_tokens = 0
        self.successful_calls = 0

    @staticmethod
    def _token_count(value: object) -> int:
        return value if type(value) is int and 0 <= value <= _SIGNED_64_MAX // 4 else 0

    def record(
        self,
        *,
        prompt_tokens: object,
        completion_tokens: object,
        charged_tokens: object,
        successful: bool,
    ) -> None:
        prompt = self._token_count(prompt_tokens)
        completion = self._token_count(completion_tokens)
        charged = self._token_count(charged_tokens)
        charged = max(charged, prompt + completion)
        self.logical_calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.charged_tokens += charged
        if successful:
            self.successful_calls += 1

    def safe_dict(self, *, terminal_status: str) -> dict[str, Any] | None:
        if self.logical_calls <= 0:
            return None
        values = (
            self.logical_calls,
            self.prompt_tokens,
            self.completion_tokens,
            self.charged_tokens,
        )
        if any(type(value) is not int or value < 0 for value in values):
            return None
        if self.charged_tokens < self.prompt_tokens + self.completion_tokens:
            return None
        return {
            "completeness": "completed_calls",
            "scope": "character_consistency",
            "terminal_status": terminal_status,
            "logical_calls": self.logical_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "charged_tokens": self.charged_tokens,
            "charged_token_semantics": "heuristic_or_reported_internal_debit",
            "provider_calls": None,
        }


class _CharacterConsistencyAccountingProvider:
    """Stage-bounded provider that records aggregate usage before unwinding."""

    def __init__(
        self,
        settings,
        usage: CharacterConsistencyUsageAccumulator,
        *,
        signal_provider=None,
        drift_provider=None,
        scope_review_provider=None,
        scope_review_completion_reserve: int | None = None,
        history_review_provider=None,
        history_review_completion_reserve: int | None = None,
        draft_actor_review_provider=None,
        draft_actor_review_completion_reserve: int | None = None,
    ) -> None:
        self.settings = settings
        self.usage = usage
        self._habit_scene_provider = signal_provider
        if settings._character_habit_scene_scheduling_v1 and signal_provider is None:
            # Signal generation has its own, shorter transport timeout. Start
            # the opted-in scene reviewer from the same authenticated account
            # before that cap is applied. Injected transports keep their limits.
            self._habit_scene_provider = OpenAICompatibleProvider(settings.model_copy(update={
                "provider_timeout_seconds": settings.character_habit_scene_timeout_seconds,
            }))
        if signal_provider is None or drift_provider is None:
            base = OpenAICompatibleProvider(settings)
            signal_provider = signal_provider or _bounded_provider(
                base, settings, stage="signal"
            )
            drift_provider = drift_provider or _bounded_provider(
                base, settings, stage="drift"
            )
        self.signal_provider = signal_provider
        self.drift_provider = drift_provider
        self.scope_review_provider = scope_review_provider
        self.scope_review_completion_reserve = scope_review_completion_reserve
        self.history_review_provider = history_review_provider
        self.history_review_completion_reserve = history_review_completion_reserve
        self.draft_actor_review_provider = draft_actor_review_provider
        self.draft_actor_review_completion_reserve = (
            draft_actor_review_completion_reserve
        )

    def fork_for_character_consistency(
        self,
        *,
        settings,
        stage: str,
        remaining_deadline_seconds: float | None = None,
    ):
        """Preserve accounting while forwarding per-call resource bounds.

        In particular, package regeneration receives only the remainder of
        the extractor's shared logical deadline instead of starting a fresh
        full provider deadline behind this wrapper.
        """

        if stage == "signal":
            signal_provider = _bounded_provider(
                self.signal_provider,
                settings,
                stage="signal",
                remaining_deadline_seconds=remaining_deadline_seconds,
            )
            drift_provider = self.drift_provider
        elif stage == "drift":
            signal_provider = self.signal_provider
            drift_provider = _bounded_provider(
                self.drift_provider,
                settings,
                stage="drift",
                remaining_deadline_seconds=remaining_deadline_seconds,
            )
        else:
            raise ValueError("unsupported character consistency provider stage")
        return _CharacterConsistencyAccountingProvider(
            settings,
            self.usage,
            signal_provider=signal_provider,
            drift_provider=drift_provider,
            scope_review_provider=self.scope_review_provider,
            scope_review_completion_reserve=self.scope_review_completion_reserve,
            history_review_provider=self.history_review_provider,
            history_review_completion_reserve=self.history_review_completion_reserve,
            draft_actor_review_provider=self.draft_actor_review_provider,
            draft_actor_review_completion_reserve=(
                self.draft_actor_review_completion_reserve
            ),
        )

    def fork_for_character_scope_review(
        self,
        *,
        timeout_seconds: float,
        remaining_deadline_seconds: float,
        completion_reserve: int,
        max_response_bytes: int,
        max_attempts: int,
    ):
        """Share the gateway ledger while tightening review transport caps."""

        _validate_signal_prompt_variant_settings(self.settings)
        if not self.settings.character_signal_scope_review_v1:
            raise ValueError("character scope review is disabled")
        if any(
            type(value) not in {int, float}
            or not isfinite(float(value))
            or value <= 0
            for value in (timeout_seconds, remaining_deadline_seconds)
        ):
            raise ValueError("character scope review deadline is invalid")
        if (
            type(completion_reserve) is not int or completion_reserve < 64
            or type(max_response_bytes) is not int or max_response_bytes < 1
            or type(max_attempts) is not int or max_attempts < 1
        ):
            raise ValueError("character scope review limits are invalid")

        review_provider = self.signal_provider
        reserve = min(
            completion_reserve,
            self.settings.character_signal_scope_review_completion_tokens,
        )
        if isinstance(review_provider, OpenAICompatibleProvider):
            provider_settings = review_provider.settings
            deadline = min(
                value for value in (
                    float(timeout_seconds),
                    float(remaining_deadline_seconds),
                    float(self.settings.character_signal_total_deadline_seconds),
                    provider_settings.provider_total_deadline_seconds,
                    self.settings.provider_total_deadline_seconds,
                ) if value is not None
            )
            timeout = min(
                float(timeout_seconds),
                deadline,
                float(self.settings.character_signal_scope_review_timeout_seconds),
                float(self.settings.provider_timeout_seconds),
                float(provider_settings.provider_timeout_seconds),
            )
            completion = min(
                value for value in (
                    reserve,
                    provider_settings.provider_max_completion_tokens,
                    self.settings.provider_max_completion_tokens,
                ) if value is not None
            )
            response_bytes = min(
                value for value in (
                    max_response_bytes,
                    self.settings.character_signal_scope_review_max_response_bytes,
                    provider_settings.provider_max_response_bytes,
                    self.settings.provider_max_response_bytes,
                ) if value is not None
            )
            attempts = min(
                max_attempts,
                self.settings.character_signal_scope_review_max_attempts,
                self.settings.provider_max_attempts,
                provider_settings.provider_max_attempts,
                review_provider.retry_policy.max_attempts,
            )
            bounded_settings = provider_settings.model_copy(update={
                "enable_model_extraction": False,
                "enable_review_agent": False,
                "enable_issue_evidence_review": False,
                "enable_evidence_investigator": False,
                "enable_character_consistency": True,
                "provider_timeout_seconds": timeout,
                "provider_total_deadline_seconds": deadline,
                "provider_max_attempts": attempts,
                "provider_max_completion_tokens": completion,
                "provider_max_response_bytes": response_bytes,
            })
            review_provider = OpenAICompatibleProvider(
                bounded_settings,
                transport=review_provider.transport,
                retry_policy=replace(review_provider.retry_policy, max_attempts=attempts),
                sleep=review_provider.sleep,
                monotonic=review_provider.monotonic,
                wall_time=review_provider.wall_time,
                random_value=review_provider.random_value,
            )
        return _CharacterConsistencyAccountingProvider(
            self.settings,
            self.usage,
            signal_provider=self.signal_provider,
            drift_provider=self.drift_provider,
            scope_review_provider=review_provider,
            scope_review_completion_reserve=reserve,
            history_review_provider=self.history_review_provider,
            history_review_completion_reserve=self.history_review_completion_reserve,
            draft_actor_review_provider=self.draft_actor_review_provider,
            draft_actor_review_completion_reserve=(
                self.draft_actor_review_completion_reserve
            ),
        )

    def fork_for_character_history_semantic_review(
        self,
        *,
        timeout_seconds: float,
        remaining_deadline_seconds: float,
        completion_reserve: int,
        max_response_bytes: int,
        max_attempts: int,
    ):
        """Give the history reviewer one separately bounded transport call."""

        _validate_signal_prompt_variant_settings(self.settings)
        if not self.settings.character_history_semantic_review_v1:
            raise ValueError("character history semantic review is disabled")
        if any(
            type(value) not in {int, float}
            or not isfinite(float(value))
            or value <= 0
            for value in (timeout_seconds, remaining_deadline_seconds)
        ):
            raise ValueError("character history review deadline is invalid")
        if (
            type(completion_reserve) is not int or completion_reserve < 64
            or type(max_response_bytes) is not int or max_response_bytes < 1
            or max_attempts != 1
            or type(max_attempts) is not int
        ):
            raise ValueError("character history review limits are invalid")
        review_provider = self.signal_provider
        reserve = min(
            completion_reserve,
            self.settings.character_history_semantic_review_completion_tokens,
        )
        if isinstance(review_provider, OpenAICompatibleProvider):
            provider_settings = review_provider.settings
            deadline = min(
                value for value in (
                    float(timeout_seconds),
                    float(remaining_deadline_seconds),
                    float(self.settings.character_signal_total_deadline_seconds),
                    provider_settings.provider_total_deadline_seconds,
                    self.settings.provider_total_deadline_seconds,
                ) if value is not None
            )
            timeout = min(
                float(timeout_seconds), deadline,
                float(self.settings.character_history_semantic_review_timeout_seconds),
                float(self.settings.provider_timeout_seconds),
                float(provider_settings.provider_timeout_seconds),
            )
            completion = min(
                value for value in (
                    reserve,
                    provider_settings.provider_max_completion_tokens,
                    self.settings.provider_max_completion_tokens,
                ) if value is not None
            )
            response_bytes = min(
                value for value in (
                    max_response_bytes,
                    self.settings.character_history_semantic_review_max_response_bytes,
                    provider_settings.provider_max_response_bytes,
                    self.settings.provider_max_response_bytes,
                ) if value is not None
            )
            bounded_settings = provider_settings.model_copy(update={
                "enable_model_extraction": False,
                "enable_review_agent": False,
                "enable_issue_evidence_review": False,
                "enable_evidence_investigator": False,
                "enable_character_consistency": True,
                "provider_timeout_seconds": timeout,
                "provider_total_deadline_seconds": deadline,
                "provider_max_attempts": 1,
                "provider_max_completion_tokens": completion,
                "provider_max_response_bytes": response_bytes,
            })
            review_provider = OpenAICompatibleProvider(
                bounded_settings,
                transport=review_provider.transport,
                retry_policy=replace(review_provider.retry_policy, max_attempts=1),
                sleep=review_provider.sleep,
                monotonic=review_provider.monotonic,
                wall_time=review_provider.wall_time,
                random_value=review_provider.random_value,
            )
        return _CharacterConsistencyAccountingProvider(
            self.settings,
            self.usage,
            signal_provider=self.signal_provider,
            drift_provider=self.drift_provider,
            scope_review_provider=self.scope_review_provider,
            scope_review_completion_reserve=self.scope_review_completion_reserve,
            history_review_provider=review_provider,
            history_review_completion_reserve=reserve,
            draft_actor_review_provider=self.draft_actor_review_provider,
            draft_actor_review_completion_reserve=(
                self.draft_actor_review_completion_reserve
            ),
        )

    def fork_for_habit_scene_review(self, **limits):
        return self.fork_for_character_draft_actor_review(**limits, habit_scene=True)

    def fork_for_character_draft_actor_review(
        self,
        *,
        timeout_seconds: float,
        remaining_deadline_seconds: float,
        completion_reserve: int,
        max_response_bytes: int,
        max_attempts: int,
        habit_scene: bool = False,
    ):
        """Give the source-bound draft actor batch one bounded model call."""

        _validate_signal_prompt_variant_settings(self.settings)
        if not self.settings.character_draft_actor_review_v1:
            raise ValueError("character draft actor review is disabled")
        if any(
            type(value) not in {int, float}
            or not isfinite(float(value))
            or value <= 0
            for value in (timeout_seconds, remaining_deadline_seconds)
        ):
            raise ValueError("character draft actor review deadline is invalid")
        if (
            type(completion_reserve) is not int
            or completion_reserve < 64
            or type(max_response_bytes) is not int
            or max_response_bytes < 1
            or type(max_attempts) is not int
            or max_attempts != 1
        ):
            raise ValueError("character draft actor review limits are invalid")

        if habit_scene and not self.settings._character_habit_scene_scheduling_v1:
            raise ValueError("habit scene scheduling is disabled")
        review_provider = self._habit_scene_provider if habit_scene else self.signal_provider
        reserve_cap = self.settings.character_draft_actor_review_completion_tokens
        if (
            self.settings.character_target_bound_draft_review_v3
            and self.settings._character_habit_scene_scheduling_v1
            and self.settings._character_habit_object_chain_v1
        ):
            reserve_cap = max(reserve_cap, HABIT_OBJECT_CHAIN_MAX_COMPLETION_TOKENS)
        reserve = min(completion_reserve, reserve_cap)
        if isinstance(review_provider, OpenAICompatibleProvider):
            provider_settings = review_provider.settings
            package_cap = self.settings.character_signal_total_deadline_seconds
            call_cap = min(self.settings.character_draft_actor_review_timeout_seconds, self.settings.provider_timeout_seconds)
            if habit_scene:
                package_cap = self.settings.character_habit_scene_total_deadline_seconds
                call_cap = self.settings.character_habit_scene_timeout_seconds
            deadline = min(
                value
                for value in (
                    float(timeout_seconds),
                    float(remaining_deadline_seconds),
                    package_cap,
                    provider_settings.provider_total_deadline_seconds,
                    self.settings.provider_total_deadline_seconds,
                )
                if value is not None
            )
            timeout = min(
                float(timeout_seconds),
                deadline,
                call_cap,
                float(provider_settings.provider_timeout_seconds),
            )
            completion = min(
                value
                for value in (
                    reserve,
                    provider_settings.provider_max_completion_tokens,
                    self.settings.provider_max_completion_tokens,
                )
                if value is not None
            )
            response_bytes = min(
                value
                for value in (
                    max_response_bytes,
                    self.settings.character_draft_actor_review_max_response_bytes,
                    provider_settings.provider_max_response_bytes,
                    self.settings.provider_max_response_bytes,
                )
                if value is not None
            )
            bounded_settings = provider_settings.model_copy(
                update={
                    "enable_model_extraction": False,
                    "enable_review_agent": False,
                    "enable_issue_evidence_review": False,
                    "enable_evidence_investigator": False,
                    "enable_character_consistency": True,
                    "provider_timeout_seconds": timeout,
                    "provider_total_deadline_seconds": deadline,
                    "provider_max_attempts": 1,
                    "provider_max_completion_tokens": completion,
                    "provider_max_response_bytes": response_bytes,
                }
            )
            review_provider = OpenAICompatibleProvider(
                bounded_settings,
                transport=review_provider.transport,
                retry_policy=replace(review_provider.retry_policy, max_attempts=1),
                sleep=review_provider.sleep,
                monotonic=review_provider.monotonic,
                wall_time=review_provider.wall_time,
                random_value=review_provider.random_value,
            )
        return _CharacterConsistencyAccountingProvider(
            self.settings,
            self.usage,
            signal_provider=self.signal_provider,
            drift_provider=self.drift_provider,
            scope_review_provider=self.scope_review_provider,
            scope_review_completion_reserve=self.scope_review_completion_reserve,
            history_review_provider=self.history_review_provider,
            history_review_completion_reserve=self.history_review_completion_reserve,
            draft_actor_review_provider=review_provider,
            draft_actor_review_completion_reserve=reserve,
        )

    def complete(self, system: str, user: str):
        # Settings.model_copy(update=...) can bypass model validators; fail
        # before purpose selection, estimation, provider call or charge.
        _validate_signal_prompt_variant_settings(self.settings)
        active_primary_system = (
            CHARACTER_SIGNAL_SYSTEM_PROMPT
            + (
                CHARACTER_SIGNAL_FULL_LINE_PROMPT_V2
                if self.settings.character_signal_full_line_prompt_v2 else ""
            )
            + (
                CHARACTER_SIGNAL_CORE_SCOPE_PROMPT_V3
                if self.settings.character_signal_core_scope_prompt_v3 else ""
            )
        )
        allowed_primary_systems = {active_primary_system}
        allowed_baseline_coverage_systems: set[str] = set()
        if self.settings.character_draft_actor_review_v1:
            allowed_primary_systems.add(
                active_primary_system + CHARACTER_SIGNAL_DRAFT_ACTOR_PROMPT_V1
            )
        if self.settings.character_signal_semantic_scope_v5:
            active_formal_system = build_formal_character_signal_system_prompt(
                scope_review_v1=self.settings.character_signal_scope_review_v1,
            )
            allowed_primary_systems.add(active_formal_system)
            # The formal-profile omission check reuses the exact active V5
            # extraction rules with one unambiguous server-owned envelope.
            # Do not accept suffix/sub-string matches on arbitrary prompts.
            allowed_baseline_coverage_systems.add(
                build_baseline_coverage_system_prompt(active_formal_system)
            )
        elif self.settings.character_signal_support_id_v4:
            allowed_primary_systems.add(
                active_primary_system + CHARACTER_SIGNAL_SUPPORT_ID_PROMPT_V4
            )
        targeted_bases = (
            TARGETED_CHARACTER_SIGNAL_SYSTEM_PROMPT,
            TARGETED_CHARACTER_SIGNAL_SYSTEM_PROMPT + SCOPED_DRAFT_DIRECTION_GUIDE,
        )
        allowed_targeted_systems = set(targeted_bases)
        if self.settings.character_draft_actor_review_v1:
            allowed_targeted_systems.update(
                base + CHARACTER_SIGNAL_DRAFT_ACTOR_PROMPT_V1 for base in targeted_bases
            )
        if self.settings._character_target_focus_policy == CHARACTER_TARGET_FOCUS_POLICY_V1:
            # Only this exact extension of an already authorized extraction
            # purpose can use the signal budget; meter/send the full prompt.
            allowed_primary_systems |= {
                base + TARGET_FOCUS_SIGNAL_INSTRUCTIONS for base in allowed_primary_systems
            }
            allowed_targeted_systems |= {
                base + TARGET_FOCUS_SIGNAL_INSTRUCTIONS for base in allowed_targeted_systems
            }
        # A frozen author-axis target may extend these specific review prompts.
        # Send and meter the original, including the guide.
        target_review_system = system.removesuffix(SCOPED_DRAFT_DIRECTION_GUIDE)
        if system in (
            allowed_primary_systems
            | allowed_targeted_systems
            | allowed_baseline_coverage_systems
        ):
            provider = self.signal_provider
            completion_reserve = self.settings.character_signal_max_completion_tokens
        elif (
            system == HABIT_ACTION_SELECTION_SYSTEM_PROMPT_V1
            and self.settings._character_habit_action_selection_v1
            and self.settings._character_habit_scene_scheduling_v1
            and self.settings._character_habit_object_chain_v1
        ):
            if (
                self.settings.character_signal_max_attempts != 1
                or self.settings.character_signal_max_completion_tokens > HABIT_ACTION_SELECTION_MAX_COMPLETION_TOKENS
            ):
                raise RuntimeError("habit action selection requires a bounded provider")
            provider = self.signal_provider
            completion_reserve = self.settings.character_signal_max_completion_tokens
        elif (
            system == SCOPE_REVIEW_SYSTEM_PROMPT
            and self.settings.character_signal_scope_review_v1
        ):
            if self.scope_review_provider is None:
                bounded = self.fork_for_character_scope_review(
                    timeout_seconds=self.settings.character_signal_scope_review_timeout_seconds,
                    remaining_deadline_seconds=(
                        self.settings.character_signal_total_deadline_seconds
                    ),
                    completion_reserve=(
                        self.settings.character_signal_scope_review_completion_tokens
                    ),
                    max_response_bytes=(
                        self.settings.character_signal_scope_review_max_response_bytes
                    ),
                    max_attempts=self.settings.character_signal_scope_review_max_attempts,
                )
                provider = bounded.scope_review_provider
            else:
                provider = self.scope_review_provider
            completion_reserve = (
                self.scope_review_completion_reserve
                or self.settings.character_signal_scope_review_completion_tokens
            )
        elif (
            system == HISTORY_REVIEW_SYSTEM_PROMPT
            and self.settings.character_history_semantic_review_v1
        ):
            if self.history_review_provider is None:
                bounded = self.fork_for_character_history_semantic_review(
                    timeout_seconds=(
                        self.settings.character_history_semantic_review_timeout_seconds
                    ),
                    remaining_deadline_seconds=(
                        self.settings.character_signal_total_deadline_seconds
                    ),
                    completion_reserve=(
                        self.settings.character_history_semantic_review_completion_tokens
                    ),
                    max_response_bytes=(
                        self.settings.character_history_semantic_review_max_response_bytes
                    ),
                    max_attempts=1,
                )
                provider = bounded.history_review_provider
            else:
                provider = self.history_review_provider
            completion_reserve = (
                self.history_review_completion_reserve
                or self.settings.character_history_semantic_review_completion_tokens
            )
        elif (
            system == DRAFT_ACTOR_REVIEW_SYSTEM_PROMPT
            and self.settings.character_draft_actor_review_v1
        ) or (
            system == PREFERENCE_CONTINUATION_SYSTEM
            and self.settings._character_preference_continuation_v1
            and self.settings.character_target_bound_draft_review_v3
        ) or (
            target_review_system == TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT
            and self.settings.character_target_bound_draft_review_v2
        ) or (
            target_review_system in {
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V7,
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V8,
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V9,
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V10,
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V11,
            }
            and self.settings.character_target_bound_draft_review_v3
        ) or (
            self.settings.character_target_bound_draft_review_v3 and system in {
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V12,
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V13,
                TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V14,
            }
        ) or (
            system == TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V15
            and self.settings.character_target_bound_draft_review_v3
            and self.settings._character_habit_scene_scheduling_v1
            and self.settings._character_habit_object_chain_v1
        ) or (
            system == TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V16
            and self.settings.character_target_bound_draft_review_v3
            and self.settings._character_habit_scene_scheduling_v1
            and self.settings._character_habit_object_chain_v1
            and self.settings._character_habit_action_selection_v1
        ) or (
            (system, self.settings._character_selected_claim_resolution_policy) in {
                (TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V17, SELECTED_CLAIM_RESOLUTION_POLICY_V1),
                (TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V18, SELECTED_CLAIM_RESOLUTION_POLICY_V2),
                (TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V18, SELECTED_CLAIM_RESOLUTION_POLICY_V3),
            }
            and self.settings.character_target_bound_draft_review_v3
            and self.settings._character_habit_scene_scheduling_v1
            and self.settings._character_habit_object_chain_v1
            and self.settings._character_habit_action_selection_v1
            and self.settings._character_claim_resolution_v1
        ):
            completion_reserve = (
                self.draft_actor_review_completion_reserve
                or self.settings.character_draft_actor_review_completion_tokens
            )
            prompt_cap = (
                HABIT_OBJECT_CHAIN_MAX_COMPLETION_TOKENS
                if system in {TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V15, TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V16,
                              TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V17, TARGET_BOUND_DRAFT_REVIEW_SYSTEM_PROMPT_V18}
                else self.settings.character_draft_actor_review_completion_tokens
            )
            if completion_reserve > prompt_cap:
                raise RuntimeError("draft actor review completion reserve exceeds prompt limit")
            if self.draft_actor_review_provider is None:
                bounded = self.fork_for_character_draft_actor_review(
                    timeout_seconds=(
                        self.settings.character_draft_actor_review_timeout_seconds
                    ),
                    remaining_deadline_seconds=(
                        self.settings.character_signal_total_deadline_seconds
                    ),
                    completion_reserve=(
                        self.settings.character_draft_actor_review_completion_tokens
                    ),
                    max_response_bytes=(
                        self.settings.character_draft_actor_review_max_response_bytes
                    ),
                    max_attempts=1,
                )
                provider = bounded.draft_actor_review_provider
            else:
                provider = self.draft_actor_review_provider
        elif system == HABIT_SCOPE_SYSTEM_PROMPT and self.settings._character_habit_scope_review_v1:
            if self.settings.character_drift_max_completion_tokens > 512 or self.settings.character_drift_max_attempts != 1:
                raise RuntimeError("habit scope review requires a bounded provider")
            provider = self.drift_provider
            completion_reserve = self.settings.character_drift_max_completion_tokens
        elif system == HABIT_SCOPE_SYSTEM_PROMPT_V2 and self.settings._character_habit_scope_review_policy == HABIT_SCOPE_POLICY_V2:
            if (self.settings.character_drift_max_completion_tokens > HABIT_SCOPE_MAX_COMPLETION_TOKENS_V2
                    or self.settings.character_drift_max_attempts != 1):
                raise RuntimeError("habit scope review requires a bounded provider")
            provider = self.drift_provider
            completion_reserve = self.settings.character_drift_max_completion_tokens
        elif (
            system == CHARACTER_HABIT_PRIOR_SCENE_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT
            and self.settings._character_habit_prior_scene_policy == HABIT_PRIOR_SCENE_POLICY_V1
            and self.settings._character_target_focus_policy == CHARACTER_TARGET_FOCUS_POLICY_V1
        ):
            provider = self.drift_provider
            completion_reserve = self.settings.character_drift_max_completion_tokens
        elif system in {
            CHARACTER_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT,
            CHARACTER_HABIT_TARGET_FOCUS_REVIEW_SYSTEM_PROMPT,
        } and self.settings._character_target_focus_policy == CHARACTER_TARGET_FOCUS_POLICY_V1:
            provider = self.drift_provider
            completion_reserve = self.settings.character_drift_max_completion_tokens
        elif (
            system == EXPLANATION_REVIEW_SYSTEM_PROMPT_V3
            and self.settings.character_explanation_review_v1
            and self.settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
            and self.settings._character_growth_direction_policy is None
        ) or (
            system == EXPLANATION_REVIEW_SYSTEM_PROMPT_V4
            and self.settings.character_explanation_review_v1
            and self.settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
            and self.settings._character_growth_direction_policy == CHARACTER_GROWTH_DIRECTION_POLICY_V1
        ) or (
            system == EXPLANATION_REVIEW_SYSTEM_PROMPT
            and self.settings._character_explanation_assertions_policy is None
        ):
            provider = self.drift_provider
            completion_reserve = self.settings.character_drift_max_completion_tokens
        elif system in {
            CHARACTER_REVIEW_SYSTEM_PROMPT,
            CHARACTER_EVENT_IDENTITY_REVIEW_SYSTEM_PROMPT,
            CHARACTER_HABIT_CONTEXT_REVIEW_SYSTEM_PROMPT,
            CHARACTER_MULTI_EVENT_REVIEW_SYSTEM_PROMPT,
            CHARACTER_SCOPED_REVIEW_SYSTEM_PROMPT,
            CHARACTER_SINGLE_EVENT_REVIEW_SYSTEM_PROMPT,
        }:
            provider = self.drift_provider
            completion_reserve = self.settings.character_drift_max_completion_tokens
        else:
            # This boundary is deliberately closed over the audited signal
            # (primary and targeted) plus drift-review prompt contracts. A new
            # model purpose must opt into its own limits and accounting instead
            # of silently borrowing either one.
            raise RuntimeError("unsupported character consistency provider purpose")
        estimate = estimate_issue_evidence_review_tokens(
            system,
            user,
            completion_reserve=completion_reserve,
        )
        try:
            result = provider.complete(system, user)
        except Exception:
            self.usage.record(
                prompt_tokens=0,
                completion_tokens=0,
                charged_tokens=estimate,
                successful=False,
            )
            raise
        prompt = getattr(result, "prompt_tokens", 0)
        completion = getattr(result, "completion_tokens", 0)
        self.usage.record(
            prompt_tokens=prompt,
            completion_tokens=completion,
            charged_tokens=max(
                estimate,
                (prompt if type(prompt) is int and prompt >= 0 else 0)
                + (
                    completion
                    if type(completion) is int and completion >= 0
                    else 0
                ),
            ),
            successful=True,
        )
        return result


class _EagerScalarRows:
    """Minimal detached ``ScalarResult`` surface consumed by the stage."""

    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return list(self._rows)


class CharacterConsistencyDatabase:
    """Short-transaction database boundary for the optional character stage.

    Model calls must not inherit a SQLite writer (or reader) transaction from
    candidate persistence. Reads are eagerly materialized and detached in a
    short-lived session. Each ``begin_nested`` requested by the stage is mapped
    to one independent top-level candidate transaction and fenced against the
    current worker token before commit. PostgreSQL therefore keeps its normal
    row-level correctness while SQLite never holds the candidate write lock
    across a later provider call.
    """

    def __init__(
        self,
        session_factory,
        *,
        run_id: str,
        worker_token: str,
    ) -> None:
        self.session_factory = session_factory
        self.run_id = run_id
        self.worker_token = worker_token
        self._active = None
        self._ownership_lost = False

    @staticmethod
    def _detach(session, value: object) -> object:
        try:
            session.expunge(value)
        except Exception:
            pass
        return value

    def scalars(self, statement):
        if self._active is not None:
            return self._active.scalars(statement)
        with self.session_factory() as session:
            rows = list(session.scalars(statement).all())
            detached = [self._detach(session, row) for row in rows]
            session.rollback()
        return _EagerScalarRows(detached)

    def scalar(self, statement):
        if self._active is not None:
            return self._active.scalar(statement)
        with self.session_factory() as session:
            value = session.scalar(statement)
            value = self._detach(session, value)
            session.rollback()
            return value

    def get(self, entity, identifier):
        if self._active is not None:
            return self._active.get(entity, identifier)
        with self.session_factory() as session:
            value = session.get(entity, identifier)
            value = self._detach(session, value)
            session.rollback()
            return value

    def add(self, value) -> None:
        if self._active is None:
            raise RuntimeError("character candidate write is outside its transaction")
        self._active.add(value)

    def flush(self) -> None:
        if self._active is None:
            raise RuntimeError("character candidate flush is outside its transaction")
        self._active.flush()

    def execute(self, statement):
        if self._active is None:
            raise RuntimeError("character candidate execution is outside its transaction")
        return self._active.execute(statement)

    @contextmanager
    def begin_nested(self):
        if self._active is not None:
            with self._active.begin_nested():
                yield
            return
        with self.session_factory() as session:
            self._active = session
            try:
                with session.begin():
                    yield
                    owned = session.execute(
                        update(AnalysisRunExecutionRow)
                        .where(
                            AnalysisRunExecutionRow.run_id == self.run_id,
                            AnalysisRunExecutionRow.worker_token
                            == self.worker_token,
                        )
                        .values(worker_token=self.worker_token)
                    ).rowcount
                    if owned != 1:
                        self._ownership_lost = True
                        raise WorkerLeaseLost(
                            "analysis worker lease was lost during candidate persistence"
                        )
            finally:
                self._active = None

    def raise_if_ownership_lost(self) -> None:
        if self._ownership_lost:
            raise WorkerLeaseLost(
                "analysis worker lease was lost during candidate persistence"
            )


def document_content_sha256(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def _snapshot_narrative_contexts(
    db,
    snapshots: list[AnalysisRunInputRow],
    documents: list[DocumentRow],
    document_contexts: dict[str, DocumentContextRow],
) -> list[dict[str, Any]]:
    latest = latest_context_revisions(db, [document.id for document in documents])
    payloads: list[dict[str, Any]] = []
    for snapshot, document in zip(snapshots, documents, strict=True):
        legacy = document_contexts.get(document.id)
        role = legacy.document_role if legacy else DEFAULT_DOCUMENT_ROLE
        story_scope = legacy.story_scope if legacy else DEFAULT_STORY_SCOPE
        revision = latest.get(document.id)
        payload = context_snapshot_payload(
            revision,
            document_role=role,
            story_scope=story_scope,
        )
        payloads.append(payload)
        db.add(
            AnalysisRunInputNarrativeContextRow(
                input_id=snapshot.id,
                context_revision_id=revision.id if revision else None,
                schema_version=1,
                payload=payload,
                payload_sha256=payload_sha256(payload),
            )
        )
    return payloads


def _draft_target_release_ordinals(
    narrative_contexts: list[dict[str, Any]],
) -> tuple[int, ...]:
    """Return only explicit release ordinals for documents the stage treats as drafts."""

    result: set[int] = set()
    for context in narrative_contexts:
        if (
            context.get("resolution_state") != "confirmed"
            or context.get("publication_status") != "draft"
            or context.get("legacy_document_role") != "chapter"
        ):
            continue
        scope = context.get("scope")
        release = scope.get("release") if isinstance(scope, dict) else None
        ordinal = release.get("ordinal") if isinstance(release, dict) else None
        if type(ordinal) is int and 0 <= ordinal <= 2_147_483_647:
            result.add(ordinal)
    return tuple(sorted(result))


def _approved_axis_snapshot_fields(db, candidate, review) -> dict[str, Any]:
    """Freeze an author-approved axis without changing any legacy payload."""

    axis_id = candidate.approved_axis_id
    axis_version = candidate.approved_axis_version
    if (
        axis_id != review.approved_axis_id
        or axis_version != review.approved_axis_version
    ):
        raise ValueError("approved character axis does not match confirmation review")
    if axis_id is None and axis_version is None:
        return {}
    if not axis_id or type(axis_version) is not int or axis_version < 1:
        raise ValueError("incomplete approved character axis binding")
    # A null mapping on the candidate is genuine legacy only if the complete
    # append-only review chain also says so. Never downgrade a corrupt or
    # forged mapping to legacy_unverified merely because one field is absent.
    verified_character_trait_review_chain(db, candidate)
    axis = db.get(CharacterTraitAxisRow, axis_id)
    if (
        axis is None
        or axis.project_id != candidate.project_id
        or axis.trait_type != candidate.trait_type
        or axis.trait_type not in {"core_personality", "value", "behavior_boundary"}
        or axis.version != axis_version
        or not isinstance(axis.definition, str)
        or not 1 <= len(axis.definition) <= 200
        or axis.definition != " ".join(axis.definition.split())
        or not isinstance(axis.display_name, str)
        or not 1 <= len(axis.display_name) <= 80
        or sha256(axis.definition.encode("utf-8")).hexdigest()
        != axis.definition_sha256
    ):
        raise ValueError("approved character axis binding is invalid")
    proposition = getattr(axis, "positive_proposition", None)
    proposition_hash = getattr(axis, "positive_proposition_sha256", None)
    if (proposition is None) != (proposition_hash is None):
        raise ValueError("approved character axis proposition is incomplete")
    if proposition is not None and (
        not isinstance(proposition, str)
        or not 1 <= len(proposition) <= 200
        or proposition != " ".join(proposition.split())
        or sha256(proposition.encode("utf-8")).hexdigest() != proposition_hash
    ):
        raise ValueError("approved character axis proposition is invalid")
    object_scope: dict[str, str] = {}
    if axis.trait_type == "core_personality":
        if any(
            getattr(axis, name) is not None
            for name in (
                "comparison_key", "applicability_scope",
                "applicability_scope_sha256",
            )
        ):
            raise ValueError("core character axis has an object scope")
    else:
        try:
            key = _validated_comparison_key(
                axis.comparison_key, trait_type=axis.trait_type
            )
            candidate_key = _validated_comparison_key(
                candidate.comparison_key, trait_type=candidate.trait_type
            )
        except ValueError as exc:
            raise ValueError("approved character axis object is invalid") from exc
        scope = axis.applicability_scope
        if (
            key is None
            or candidate_key != key
            or not _safe_context_label(key)
            or not isinstance(scope, str)
            or not _safe_context_label(scope)
            or scope != " ".join(scope.split())
            or sha256(scope.encode("utf-8")).hexdigest()
            != axis.applicability_scope_sha256
            or proposition is None
            or axis.positive_proposition_authored_at is None
        ):
            raise ValueError("approved character axis object or scope is invalid")
        object_scope = {
            "approved_axis_comparison_key": key,
            "approved_axis_applicability_scope": scope,
            "approved_axis_applicability_scope_sha256": (
                axis.applicability_scope_sha256
            ),
        }
    alignment = getattr(candidate, "axis_alignment", None)
    axis_polarity = getattr(candidate, "axis_polarity", None)
    approved_proposition_hash = getattr(
        candidate, "axis_positive_proposition_sha256", None
    )
    if alignment is None:
        if axis_polarity is not None or approved_proposition_hash is not None:
            raise ValueError("approved character axis alignment is incomplete")
        alignment = "legacy_unverified"
    else:
        if (
            alignment not in {"same", "opposite"}
            or candidate.polarity not in {"positive", "negative"}
            or proposition is None
            or approved_proposition_hash != proposition_hash
            or axis_polarity != (
                candidate.polarity
                if alignment == "same"
                else "negative" if candidate.polarity == "positive" else "positive"
            )
        ):
            raise ValueError("approved character axis alignment is invalid")
        # Confirmed legacy rows can be aligned later without rewriting the
        # original confirmation; the chain check above validates this path.
    if (
        axis.trait_type in {"value", "behavior_boundary"}
        and alignment not in {"same", "opposite"}
    ):
        raise ValueError("scoped character axis alignment is missing")
    return {
        "approved_axis_id": axis.id,
        "approved_axis_version": axis.version,
        "approved_axis_display_name": axis.display_name,
        "approved_axis_definition": axis.definition,
        "approved_axis_definition_sha256": axis.definition_sha256,
        "axis_positive_proposition": proposition,
        "axis_positive_proposition_sha256": proposition_hash,
        "axis_alignment": alignment,
        "axis_polarity": axis_polarity,
        **object_scope,
    }


def _confirmed_trait_snapshot_payload(db, candidate, review) -> dict[str, Any]:
    payload = candidate_snapshot_payload(candidate, review)
    payload.update(_approved_axis_snapshot_fields(db, candidate, review))
    return payload


def _target_support_snapshot_fields(db, candidate) -> dict[str, Any]:
    """Freeze verified target coordinates; old or invalid bindings stay absent."""
    if candidate.support_binding_mode != "required_v1":
        return {}
    source_run = db.get(AnalysisRunRow, candidate.source_run_id)
    if source_run is None or source_run.project_id != candidate.project_id:
        return {}
    try:
        input_ids = {item["input_id"] for item in candidate.evidence}
        frozen = {
            row.id: row for row in db.scalars(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == candidate.source_run_id,
                AnalysisRunInputRow.id.in_(input_ids),
            )).all()
        }
        if set(frozen) != input_ids:
            return {}
        binding = verify_stored_support_bindings(
            candidate.support_bindings_v1, candidate.support_bindings_sha256,
            evidence=candidate.evidence, frozen_by_id=frozen,
        )
        if binding is not None and formal_target_fingerprint_matches(candidate, binding, db=db):
            return {"target_support_bindings_v1": binding}
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return {}


def _historical_trait_snapshot_payload(candidate, review, db=None) -> dict[str, Any]:
    """Snapshot a formerly confirmed, explicitly version-bounded profile row."""

    lower = candidate.valid_from_release_ordinal
    upper = candidate.valid_until_release_ordinal
    if (
        candidate.review_state != "superseded"
        or review.decision != "confirm"
        or upper is None
        or (lower is not None and upper < lower)
    ):
        raise ValueError("historical character trait is not safely bounded")
    scope = canonical_scope_payload(candidate.scope_payload)
    if payload_sha256(scope) != candidate.scope_sha256:
        raise ValueError("candidate scope hash mismatch")
    if payload_sha256(candidate.evidence) != candidate.evidence_sha256:
        raise ValueError("candidate evidence hash mismatch")
    payload = {
        "schema_version": CHARACTER_TRAIT_SCHEMA_VERSION,
        "candidate_id": candidate.id,
        "confirmation_review_id": review.id,
        "character_key": candidate.character_key,
        "character_display_name": candidate.character_display_name,
        "trait_type": candidate.trait_type,
        "trait_key": candidate.trait_key,
        **candidate_snapshot_comparison_key(candidate),
        **candidate_snapshot_key_object(candidate),
        "value": candidate.value,
        "polarity": candidate.polarity,
        "stability": candidate.stability,
        "contexts": candidate.contexts,
        "origin": candidate.origin,
        "authority_tier": candidate.authority_tier,
        "scope": scope,
        "scope_sha256": candidate.scope_sha256,
        "valid_from_release_ordinal": lower,
        "valid_until_release_ordinal": upper,
        "evidence": candidate.evidence,
        "evidence_sha256": candidate.evidence_sha256,
        "candidate_fingerprint": candidate.candidate_fingerprint,
        "generator_version": candidate.generator_version,
        "candidate_lock_version": candidate.lock_version,
    }
    if db is not None:
        payload.update(_approved_axis_snapshot_fields(db, candidate, review))
    elif candidate.approved_axis_id is not None:
        raise ValueError("approved character axis requires snapshot database")
    return payload


def _prepare_confirmed_trait_snapshots(
    db,
    project_id: str,
    narrative_contexts: list[dict[str, Any]],
    *,
    include_target_support: bool,
):
    """Read active traits and historical traits applicable to a target release.

    Superseded rows are human-confirmed history, but an unbounded superseded row
    must never become a current baseline. They are included only when they have
    an explicit upper release bound and overlap an explicit, confirmed draft
    release in this run. The semantic stage still enforces scope compatibility.
    """

    target_ordinals = _draft_target_release_ordinals(narrative_contexts)
    historical_filters = [
        and_(
            CharacterTraitCandidateRow.review_state == "superseded",
            CharacterTraitCandidateRow.valid_until_release_ordinal.is_not(None),
            or_(
                CharacterTraitCandidateRow.valid_from_release_ordinal.is_(None),
                CharacterTraitCandidateRow.valid_from_release_ordinal <= ordinal,
            ),
            CharacterTraitCandidateRow.valid_until_release_ordinal >= ordinal,
            or_(
                CharacterTraitCandidateRow.valid_from_release_ordinal.is_(None),
                CharacterTraitCandidateRow.valid_from_release_ordinal
                <= CharacterTraitCandidateRow.valid_until_release_ordinal,
            ),
        )
        for ordinal in target_ordinals
    ]
    eligible_state = or_(
        CharacterTraitCandidateRow.review_state == "confirmed",
        *historical_filters,
    )
    candidates = list(
        db.scalars(
            select(CharacterTraitCandidateRow)
            .where(
                CharacterTraitCandidateRow.project_id == project_id,
                eligible_state,
            )
            .order_by(
                CharacterTraitCandidateRow.character_key,
                CharacterTraitCandidateRow.trait_type,
                CharacterTraitCandidateRow.trait_key,
                CharacterTraitCandidateRow.id,
            )
            .limit(MAX_CONFIRMED_TRAITS_PER_RUN + 1)
        ).all()
    )
    if len(candidates) > MAX_CONFIRMED_TRAITS_PER_RUN:
        raise CharacterTraitSnapshotLimitExceeded(
            "confirmed character profile exceeds the per-run snapshot limit"
        )
    reviews = latest_confirm_reviews(db, [row.id for row in candidates])
    if len(reviews) != len(candidates):
        raise ValueError("confirmed character profile is missing review provenance")
    for candidate in candidates:
        review = reviews[candidate.id]
        if review.project_id != project_id:
            raise ValueError("confirmed character profile crosses projects")
        payload = (
            _confirmed_trait_snapshot_payload(db, candidate, review)
            if candidate.review_state == "confirmed"
            else _historical_trait_snapshot_payload(candidate, review, db=db)
        )
        if include_target_support:
            payload.update(_target_support_snapshot_fields(db, candidate))
        yield candidate, review, payload


def _capture_confirmed_traits(
    db,
    run: AnalysisRunRow,
    narrative_contexts: list[dict[str, Any]],
) -> None:
    coverage = run.batch_coverage if isinstance(run.batch_coverage, dict) else {}
    prepared = _prepare_confirmed_trait_snapshots(
        db, run.project_id, narrative_contexts,
        include_target_support=coverage.get("target_focus_policy") == CHARACTER_TARGET_FOCUS_POLICY_V1,
    )
    for ordinal, (candidate, review, payload) in enumerate(prepared):
        db.add(
            AnalysisRunCharacterTraitInputRow(
                run_id=run.id,
                project_id=run.project_id,
                candidate_id=candidate.id,
                confirmation_review_id=review.id,
                candidate_lock_version=candidate.lock_version,
                ordinal=ordinal,
                payload=payload,
                payload_sha256=payload_sha256(payload),
            )
        )


def capture_run_inputs(
    db,
    run: AnalysisRunRow,
    documents: list[DocumentRow],
    *,
    batch_roles: dict[str, str] | None = None,
    review_format_plan: ReviewFormatPlan | None = None,
) -> list[AnalysisRunInputRow]:
    """Freeze current document bodies in the caller's creation transaction."""
    if has_frozen_review_format(run.batch_coverage):
        raise ReviewInputFormatUnavailable("冻结用稿的解释方式不能在创建前指定。")
    rules_only = has_rules_only_profile(run)
    if rules_only and (review_format_plan is None or review_format_plan.policy != RULES_ONLY_REVIEW_FORMAT_POLICY):
        raise RulesOnlyReviewUnavailable()
    resolved_batch_roles = batch_roles or {}
    invalid_roles = set(resolved_batch_roles.values()) - {"target", "background"}
    unknown_documents = set(resolved_batch_roles) - {
        document.id for document in documents
    }
    if invalid_roles or unknown_documents:
        raise ValueError("invalid analysis input batch role mapping")
    document_contexts = {
        row.document_id: row
        for row in db.scalars(
            select(DocumentContextRow).where(
                DocumentContextRow.document_id.in_([document.id for document in documents])
            )
        ).all()
    } if documents else {}
    snapshots: list[AnalysisRunInputRow] = []
    for ordinal, document in enumerate(documents):
        snapshot = AnalysisRunInputRow(
            run_id=run.id,
            document_id=document.id,
            document_name=document.name,
            document_version=document.version,
            content=document.content,
            content_sha256=document_content_sha256(document.content),
            ordinal=ordinal,
        )
        db.add(snapshot)
        snapshots.append(snapshot)
    db.flush()
    for snapshot, document in zip(snapshots, documents, strict=True):
        context = document_contexts.get(document.id)
        db.add(
            AnalysisRunInputContextRow(
                input_id=snapshot.id,
                document_role=(
                    context.document_role if context else DEFAULT_DOCUMENT_ROLE
                ),
                story_scope=context.story_scope if context else DEFAULT_STORY_SCOPE,
                batch_role=resolved_batch_roles.get(document.id, "target"),
            )
        )
    narrative_contexts = _snapshot_narrative_contexts(
        db, snapshots, documents, document_contexts
    )
    if review_format_plan is not None:
        # The internal plan is not a trusted signature by itself. Rebuild the
        # complete material (including ordinary intent and confirmed inputs)
        # inside the same transaction, using the exact frozen context payloads.
        from .review_input_plan import build_explicit_format_review_input_plan

        _, current_plan = build_explicit_format_review_input_plan(
            db, project_id=run.project_id, documents=documents, coverage=run.batch_coverage,
            batch_roles=resolved_batch_roles,
            narrative_contexts={doc.id: payload for doc, payload in zip(documents, narrative_contexts, strict=True)},
            rules_only_authority=(rules_only_authority(
                db, project_id=run.project_id, author_id=run.requested_by_user_id,
            ) if rules_only else None),
        )
        if current_plan != review_format_plan:
            raise ReviewInputFormatUnavailable("已核对的用稿格式或范围已经变化，请重新核对。")
        _store_review_format_inputs(db, run, snapshots, review_format_plan)
    _capture_confirmed_traits(db, run, narrative_contexts)
    db.add(AnalysisRunExecutionRow(run_id=run.id))
    run.input_chars = sum(len(row.content) for row in snapshots)
    return snapshots


def _store_review_format_inputs(db, run, snapshots, plan, *, copying=False) -> None:
    # SQL queries verify the rows we actually froze, not a reconstruction from
    # mutable content after commit. This is only used for the dormant contract.
    db.flush()
    ids = [row.id for row in snapshots]
    contexts = {row.input_id: row for row in db.scalars(select(AnalysisRunInputContextRow).where(
        AnalysisRunInputContextRow.input_id.in_(ids)
    ))}
    narratives = {row.input_id: row for row in db.scalars(select(AnalysisRunInputNarrativeContextRow).where(
        AnalysisRunInputNarrativeContextRow.input_id.in_(ids)
    ))}
    write_frozen_review_format(db, run, snapshots, contexts, narratives, plan, copying=copying)


def copy_run_inputs(
    db, source_run_id: str, target_run: AnalysisRunRow
) -> list[AnalysisRunInputRow]:
    """Create a retry run from the original immutable snapshot."""
    if has_rules_only_profile(target_run):
        raise RulesOnlyReviewUnavailable()
    source = db.scalars(
        select(AnalysisRunInputRow)
        .where(AnalysisRunInputRow.run_id == source_run_id)
        .order_by(AnalysisRunInputRow.ordinal)
    ).all()
    if not source:
        raise ValueError(MISSING_SNAPSHOT_ERROR)
    source_context = {
        row.input_id: row
        for row in db.scalars(
            select(AnalysisRunInputContextRow).where(
                AnalysisRunInputContextRow.input_id.in_([item.id for item in source])
            )
        ).all()
    }
    source_narrative_context = {
        row.input_id: row
        for row in db.scalars(
            select(AnalysisRunInputNarrativeContextRow).where(
                AnalysisRunInputNarrativeContextRow.input_id.in_(
                    [item.id for item in source]
                )
            )
        ).all()
    }
    source_run = db.get(AnalysisRunRow, source_run_id)
    if source_run is not None and has_rules_only_profile(source_run):
        raise RulesOnlyReviewUnavailable()
    if source_run is None or source_run.project_id != target_run.project_id or source_run.id == target_run.id:
        raise ReviewInputFormatUnavailable("不能复制另一任务身份下的冻结用稿。")
    format_plan = read_frozen_review_format(db, source_run, source, source_context, source_narrative_context)
    if format_plan is None and has_frozen_review_format(target_run.batch_coverage):
        raise ReviewInputFormatUnavailable("旧任务不能在重试时更换用稿解释方式。")
    copied: list[AnalysisRunInputRow] = []
    for row in source:
        snapshot = AnalysisRunInputRow(
            run_id=target_run.id,
            document_id=row.document_id,
            document_name=row.document_name,
            document_version=row.document_version,
            content=row.content,
            content_sha256=row.content_sha256,
            ordinal=row.ordinal,
        )
        db.add(snapshot)
        copied.append(snapshot)
    db.flush()
    for source_row, copied_row in zip(source, copied, strict=True):
        context = source_context.get(source_row.id)
        db.add(
            AnalysisRunInputContextRow(
                input_id=copied_row.id,
                document_role=(
                    context.document_role if context else DEFAULT_DOCUMENT_ROLE
                ),
                story_scope=context.story_scope if context else DEFAULT_STORY_SCOPE,
                batch_role=(
                    context.batch_role if context else "target"
                ),
            )
        )
        narrative = source_narrative_context.get(source_row.id)
        if narrative is not None:
            db.add(
                AnalysisRunInputNarrativeContextRow(
                    input_id=copied_row.id,
                    context_revision_id=narrative.context_revision_id,
                    schema_version=narrative.schema_version,
                    payload=narrative.payload,
                    payload_sha256=narrative.payload_sha256,
                )
            )
        else:
            payload = context_snapshot_payload(
                None,
                document_role=(
                    context.document_role if context else DEFAULT_DOCUMENT_ROLE
                ),
                story_scope=context.story_scope if context else DEFAULT_STORY_SCOPE,
            )
            db.add(
                AnalysisRunInputNarrativeContextRow(
                    input_id=copied_row.id,
                    context_revision_id=None,
                    schema_version=1,
                    payload=payload,
                    payload_sha256=payload_sha256(payload),
                )
            )
    if format_plan is not None:
        _store_review_format_inputs(db, target_run, copied, format_plan, copying=True)
    source_traits = list(
        db.scalars(
            select(AnalysisRunCharacterTraitInputRow)
            .where(AnalysisRunCharacterTraitInputRow.run_id == source_run_id)
            .order_by(AnalysisRunCharacterTraitInputRow.ordinal)
        ).all()
    )
    for trait in source_traits:
        db.add(
            AnalysisRunCharacterTraitInputRow(
                run_id=target_run.id,
                project_id=trait.project_id,
                candidate_id=trait.candidate_id,
                confirmation_review_id=trait.confirmation_review_id,
                candidate_lock_version=trait.candidate_lock_version,
                ordinal=trait.ordinal,
                payload=trait.payload,
                payload_sha256=trait.payload_sha256,
            )
        )
    db.add(
        AnalysisRunExecutionRow(
            run_id=target_run.id,
            retried_from_run_id=source_run_id,
        )
    )
    target_run.input_chars = sum(len(row.content) for row in copied)
    return copied


def run_input_metadata(db, run_id: str) -> list[dict]:
    rows = db.scalars(
        select(AnalysisRunInputRow)
        .where(AnalysisRunInputRow.run_id == run_id)
        .order_by(AnalysisRunInputRow.ordinal)
    ).all()
    contexts = {
        context.input_id: context
        for context in db.scalars(
            select(AnalysisRunInputContextRow).where(
                AnalysisRunInputContextRow.input_id.in_([row.id for row in rows])
            )
        ).all()
    } if rows else {}
    narrative_contexts = {
        context.input_id: context
        for context in db.scalars(
            select(AnalysisRunInputNarrativeContextRow).where(
                AnalysisRunInputNarrativeContextRow.input_id.in_(
                    [row.id for row in rows]
                )
            )
        ).all()
    } if rows else {}
    return [
        {
            "document_id": row.document_id,
            "document_name": row.document_name,
            "document_version": row.document_version,
            "document_role": (
                contexts[row.id].document_role
                if row.id in contexts
                else DEFAULT_DOCUMENT_ROLE
            ),
            "story_scope": (
                contexts[row.id].story_scope
                if row.id in contexts
                else DEFAULT_STORY_SCOPE
            ),
            "batch_role": (
                contexts[row.id].batch_role
                if row.id in contexts
                else "target"
            ),
            "context_explicit": row.id in contexts,
            "narrative_context": (
                narrative_contexts[row.id].payload
                if row.id in narrative_contexts
                else context_snapshot_payload(
                    None,
                    document_role=(
                        contexts[row.id].document_role
                        if row.id in contexts
                        else DEFAULT_DOCUMENT_ROLE
                    ),
                    story_scope=(
                        contexts[row.id].story_scope
                        if row.id in contexts
                        else DEFAULT_STORY_SCOPE
                    ),
                )
            ),
            "narrative_context_sha256": (
                narrative_context_semantic_sha256(
                    narrative_contexts[row.id].payload
                )
                if row.id in narrative_contexts
                else narrative_context_semantic_sha256(
                    context_snapshot_payload(
                        None,
                        document_role=(
                            contexts[row.id].document_role
                            if row.id in contexts
                            else DEFAULT_DOCUMENT_ROLE
                        ),
                        story_scope=(
                            contexts[row.id].story_scope
                            if row.id in contexts
                            else DEFAULT_STORY_SCOPE
                        ),
                    )
                )
            ),
            "narrative_context_payload_sha256": (
                narrative_contexts[row.id].payload_sha256
                if row.id in narrative_contexts
                else payload_sha256(
                    context_snapshot_payload(
                        None,
                        document_role=(
                            contexts[row.id].document_role
                            if row.id in contexts
                            else DEFAULT_DOCUMENT_ROLE
                        ),
                        story_scope=(
                            contexts[row.id].story_scope
                            if row.id in contexts
                            else DEFAULT_STORY_SCOPE
                        ),
                    )
                )
            ),
            "content_sha256": row.content_sha256,
            "char_count": len(row.content),
            "ordinal": row.ordinal,
        }
        for row in rows
    ]


def run_trait_snapshot_metadata(db, run_id: str, *, source_comparison: bool = False) -> dict:
    rows = list(
        db.scalars(
            select(AnalysisRunCharacterTraitInputRow)
            .where(AnalysisRunCharacterTraitInputRow.run_id == run_id)
            .order_by(AnalysisRunCharacterTraitInputRow.ordinal)
        ).all()
    )
    fingerprint = payload_sha256(
        [
            {
                "candidate_id": row.candidate_id,
                "candidate_lock_version": row.candidate_lock_version,
                "payload_sha256": (
                    payload_sha256({key: value for key, value in row.payload.items() if key != "target_support_bindings_v1"})
                    if source_comparison and isinstance(row.payload, dict) and "target_support_bindings_v1" in row.payload
                    else row.payload_sha256
                ),
                "ordinal": row.ordinal,
            }
            for row in rows
        ]
    )
    return {
        "confirmed_trait_count": len(rows),
        "character_profile_snapshot_sha256": fingerprint,
    }


def run_narrative_context_fingerprint(db, run_id: str) -> str:
    rows = run_input_metadata(db, run_id)
    return payload_sha256(
        [
            {
                "document_id": row["document_id"],
                "narrative_context_sha256": row["narrative_context_sha256"],
                "ordinal": row["ordinal"],
            }
            for row in rows
        ]
    )


def frozen_run_source_state(db, run_id: str) -> dict:
    documents = run_input_metadata(db, run_id)
    # New private provenance is not a change to the author's source. Keep the
    # complete snapshot digest everywhere else, including storage references.
    traits = run_trait_snapshot_metadata(db, run_id, source_comparison=True)
    return (
        {
            "documents": [
                {
                    "name": row["document_name"].casefold(),
                    "version": row["document_version"],
                    "content_sha256": row["content_sha256"],
                    "document_role": row["document_role"],
                    "story_scope": row["story_scope"],
                    "batch_role": row["batch_role"],
                    "narrative_context_sha256": row[
                        "narrative_context_sha256"
                    ],
                }
                for row in documents
            ],
            "character_profile_snapshot_sha256": traits[
                "character_profile_snapshot_sha256"
            ],
        }
    )


def frozen_run_source_signature(db, run_id: str) -> str:
    return payload_sha256(frozen_run_source_state(db, run_id))


def current_project_source_state(
    db,
    project_id: str,
    documents: list[DocumentRow],
    *,
    batch_roles: dict[str, str] | None = None,
) -> dict:
    resolved_batch_roles = batch_roles or {}
    contexts = {
        row.document_id: row
        for row in db.scalars(
            select(DocumentContextRow).where(
                DocumentContextRow.document_id.in_(
                    [document.id for document in documents]
                )
            )
        ).all()
    } if documents else {}
    narrative = latest_context_revisions(
        db, [document.id for document in documents]
    )
    document_rows: list[dict] = []
    for document in documents:
        legacy = contexts.get(document.id)
        role = legacy.document_role if legacy else DEFAULT_DOCUMENT_ROLE
        story_scope = legacy.story_scope if legacy else DEFAULT_STORY_SCOPE
        context_payload = context_snapshot_payload(
            narrative.get(document.id),
            document_role=role,
            story_scope=story_scope,
        )
        document_rows.append(
            {
                "name": document.name.casefold(),
                "version": document.version,
                "content_sha256": document_content_sha256(document.content),
                "document_role": role,
                "story_scope": story_scope,
                "batch_role": resolved_batch_roles.get(document.id, "target"),
                "narrative_context_sha256": narrative_context_semantic_sha256(
                    context_payload
                ),
            }
        )
    candidates = list(
        db.scalars(
            select(CharacterTraitCandidateRow)
            .where(
                CharacterTraitCandidateRow.project_id == project_id,
                CharacterTraitCandidateRow.review_state == "confirmed",
            )
            .order_by(
                CharacterTraitCandidateRow.character_key,
                CharacterTraitCandidateRow.trait_type,
                CharacterTraitCandidateRow.trait_key,
                CharacterTraitCandidateRow.id,
            )
            .limit(MAX_CONFIRMED_TRAITS_PER_RUN + 1)
        ).all()
    )
    if len(candidates) > MAX_CONFIRMED_TRAITS_PER_RUN:
        raise CharacterTraitSnapshotLimitExceeded(
            "confirmed character profile exceeds the per-run snapshot limit"
        )
    reviews = latest_confirm_reviews(db, [row.id for row in candidates])
    if len(reviews) != len(candidates):
        raise ValueError("confirmed character profile is missing review provenance")
    trait_fingerprint = payload_sha256(
        [
            {
                "candidate_id": candidate.id,
                "candidate_lock_version": candidate.lock_version,
                "payload_sha256": payload_sha256(
                    _confirmed_trait_snapshot_payload(db, candidate, reviews[candidate.id])
                ),
                "ordinal": ordinal,
            }
            for ordinal, candidate in enumerate(candidates)
        ]
    )
    return (
        {
            "documents": document_rows,
            "character_profile_snapshot_sha256": trait_fingerprint,
        }
    )


def current_project_source_signature(db, project_id: str, documents: list[DocumentRow], *, batch_roles: dict[str, str] | None = None) -> str:
    return payload_sha256(current_project_source_state(db, project_id, documents, batch_roles=batch_roles))


def emit(db, run_id: str, stage: str, progress: int, message: str) -> bool:
    """Append a monotonic non-terminal event."""
    if stage in TERMINAL_EVENT_STAGES:
        raise ValueError("terminal events must be emitted with the status transition")
    terminal_exists = db.scalar(
        select(func.count())
        .select_from(RunEventRow)
        .where(
            RunEventRow.run_id == run_id,
            RunEventRow.stage.in_(TERMINAL_EVENT_STAGES),
        )
    )
    if terminal_exists:
        return False
    last_progress = db.scalar(
        select(func.max(RunEventRow.progress)).where(RunEventRow.run_id == run_id)
    )
    if last_progress is not None and progress < last_progress:
        return False
    db.add(
        RunEventRow(
            run_id=run_id, stage=stage, progress=progress, message=message
        )
    )
    db.commit()
    return True


def _emit_owned(
    db,
    run_id: str,
    worker_token: str,
    stage: str,
    progress: int,
    message: str,
) -> bool:
    """Fence an optional-stage event in the same transaction as ownership.

    The no-op conditional update obtains the execution-row write lock and is
    re-evaluated against the current owner before ``emit`` commits the event.
    A stale worker can therefore neither append progress nor overwrite a newer
    worker's lower progress after losing its lease.
    """

    owned = db.execute(
        update(AnalysisRunExecutionRow)
        .where(
            AnalysisRunExecutionRow.run_id == run_id,
            AnalysisRunExecutionRow.worker_token == worker_token,
        )
        .values(worker_token=worker_token)
    ).rowcount
    if owned != 1:
        db.rollback()
        raise WorkerLeaseLost("analysis worker lease was lost")
    emitted = emit(db, run_id, stage, progress, message)
    if not emitted:
        db.rollback()
    return emitted


def analysis_mode(result) -> tuple[str, bool]:
    execution = getattr(result, "diagnostics", {}).get("model")
    state_comparison = getattr(result, "diagnostics", {}).get("semantic_state_comparison")
    state_incomplete = (
        isinstance(state_comparison, dict)
        and type(state_comparison.get("unresolved_pairs")) is int
        and state_comparison["unresolved_pairs"] > 0
    )
    required_counters = (
        "succeeded_chunks",
        "failed_chunks",
        "skipped_chunks",
        "invalid_records",
        "empty_response_chunks",
    )
    if not isinstance(execution, dict) or any(
        type(execution.get(key)) is not int or execution[key] < 0
        for key in required_counters
    ):
        return "执行状态未知（缺少结构化记录）", True
    if not execution["enabled"]:
        if state_incomplete:
            return "确定性基线（物品状态比较尚未完成）", True
        return "确定性基线", False
    succeeded = execution["succeeded_chunks"]
    empty_responses = execution["empty_response_chunks"]
    if empty_responses > succeeded:
        return "执行状态未知（结构化记录不一致）", True
    raw_invalid = execution["invalid_records"]
    disposition_values = (
        execution.get("unresolved_invalid_records"),
        execution.get("recovered_invalid_records"),
    )
    has_final_disposition = any(value is not None for value in disposition_values)
    if has_final_disposition:
        unresolved, recovered = disposition_values
        repair_failed = execution.get("repair_failed")
        repair_post_invalid = execution.get("repair_post_invalid")
        if (
            any(type(value) is not int or value < 0 for value in disposition_values)
            or type(repair_failed) is not bool
            or type(repair_post_invalid) is not int
            or repair_post_invalid < 0
            or raw_invalid != unresolved + recovered
        ):
            return "执行状态未知（无效记录诊断不一致）", True
        final_invalid = unresolved
        repair_incomplete = repair_failed or repair_post_invalid > 0
    else:
        # Stored legacy runs expose only the observed invalid count.
        final_invalid = raw_invalid
        repair_incomplete = False
    partial_fallback = bool(
        execution["failed_chunks"]
        or execution["skipped_chunks"]
        or final_invalid
        or repair_incomplete
        or empty_responses
        or not execution["configured"]
        or state_incomplete
    )
    if succeeded:
        if empty_responses:
            return "模型返回空结果，无法证明完整覆盖", True
        return (
            "模型增强（部分结果已降级）"
            if partial_fallback
            else "完整模型增强",
            partial_fallback,
        )
    return "确定性基线（模型未参与或已降级）", True


def _mark_legacy_run_unusable(run_id: str) -> None:
    """Fail a pre-snapshot nonterminal run without consulting live documents."""
    with SessionLocal() as db:
        now = utc_now_naive()
        changed = db.execute(
            update(AnalysisRunRow)
            .where(
                AnalysisRunRow.id == run_id,
                AnalysisRunRow.status.not_in(TERMINAL_STATUSES),
            )
            .values(status="failed", error=MISSING_SNAPSHOT_ERROR, completed_at=now)
        ).rowcount
        if changed:
            db.add(
                RunEventRow(
                    run_id=run_id,
                    stage="failed",
                    progress=100,
                    message="旧任务缺少不可变输入快照，已安全停止",
                )
            )
            db.commit()


def claim_analysis_run(run_id: str, worker_token: str) -> bool:
    """Atomically acquire the per-run execution record if its lease is free."""
    with SessionLocal() as db:
        run = db.get(AnalysisRunRow, run_id)
        if not run or run.status in {"completed", "cancelled"}:
            return False
        if run.status == "failed" and db.scalar(
            select(func.count())
            .select_from(RunEventRow)
            .where(RunEventRow.run_id == run_id, RunEventRow.stage == "failed")
        ):
            return False
        snapshot_count = db.scalar(
            select(func.count())
            .select_from(AnalysisRunInputRow)
            .where(AnalysisRunInputRow.run_id == run_id)
        )
        if not snapshot_count and not has_rules_only_profile(run):
            db.rollback()
            _mark_legacy_run_unusable(run_id)
            return False

        now = utc_now_naive()
        lease_seconds = _lease_seconds()
        claimed = db.execute(
            update(AnalysisRunExecutionRow)
            .where(
                AnalysisRunExecutionRow.run_id == run_id,
                or_(
                    AnalysisRunExecutionRow.worker_token.is_(None),
                    AnalysisRunExecutionRow.lease_expires_at < now,
                ),
            )
            .values(
                worker_token=worker_token,
                attempt_no=AnalysisRunExecutionRow.attempt_no + 1,
                claimed_at=now,
                last_heartbeat_at=now,
                lease_expires_at=now + timedelta(seconds=lease_seconds),
            )
        ).rowcount
        if claimed != 1:
            db.rollback()
            return False
        moved_to_running = db.execute(
            update(AnalysisRunRow)
            .where(
                AnalysisRunRow.id == run_id,
                AnalysisRunRow.status.in_(("queued", "running", "failed")),
            )
            .values(
                status="running",
                started_at=func.coalesce(AnalysisRunRow.started_at, now),
                completed_at=None,
                error=None,
            )
        ).rowcount
        if moved_to_running != 1:
            db.rollback()
            return False
        db.commit()
        return True


def active_lease_retry_after(run_id: str) -> int | None:
    """Return a safe redelivery delay while another worker owns this run."""
    with SessionLocal() as db:
        execution = db.get(AnalysisRunExecutionRow, run_id)
        run = db.get(AnalysisRunRow, run_id)
        if (
            not execution
            or not execution.worker_token
            or not execution.lease_expires_at
            or not run
            or run.status != "running"
        ):
            return None
        remaining = (execution.lease_expires_at - utc_now_naive()).total_seconds()
        return max(1, ceil(remaining) + 1) if remaining > 0 else None


def _checkpoint(
    run_id: str,
    worker_token: str,
    heartbeat: ExecutionLeaseHeartbeat | None = None,
) -> None:
    """Refresh ownership and read cancellation from a fresh DB session."""
    if heartbeat is not None:
        heartbeat.raise_if_failed()
    now = utc_now_naive()
    if not _renew_execution_lease(run_id, worker_token, now=now):
        raise WorkerLeaseLost("analysis worker lease was lost")
    with SessionLocal() as db:
        cancel_requested = db.scalar(
            select(AnalysisRunRow.cancel_requested).where(
                AnalysisRunRow.id == run_id
            )
        )
        db.commit()
        if heartbeat is not None:
            heartbeat.raise_if_failed()
        if cancel_requested:
            raise AnalysisCancelled("analysis cancellation requested")


def _owned_run_clause(run_id: str, worker_token: str):
    return exists(
        select(AnalysisRunExecutionRow.run_id).where(
            AnalysisRunExecutionRow.run_id == run_id,
            AnalysisRunExecutionRow.worker_token == worker_token,
        )
    )


def _optional_nonnegative_int(
    value, *, maximum: int = _SIGNED_64_MAX
) -> int | None:
    return value if type(value) is int and 0 <= value <= maximum else None


def _interrupted_usage_limits() -> dict[str, int]:
    """Derive finite persistence limits from the bounded Agent settings."""
    settings = get_settings()
    decision_rounds = min(
        _SIGNED_64_MAX,
        max(1, int(settings.review_agent_max_decision_rounds)),
    )
    run_budget = max(0, int(settings.per_run_token_budget))
    agent_budget = max(0, int(settings.review_agent_token_budget))
    effective_budget = max(1, min(run_budget, agent_budget))
    # One provider response may legitimately overshoot a pre-call estimate.
    # Four bounded rounds-worth leaves headroom without accepting arbitrary
    # provider-controlled integers into cost arithmetic or the database.
    token_count = min(
        _SIGNED_64_MAX,
        effective_budget * max(4, decision_rounds + 2),
    )
    response_chars = min(
        _SIGNED_64_MAX,
        max(1, int(settings.review_agent_max_response_bytes)),
    )
    input_basis = max(
        response_chars,
        int(settings.model_batch_max_chars),
        int(settings.model_chunk_max_chars),
        int(settings.review_agent_max_span_chars),
    )
    input_chars = min(
        _SIGNED_64_MAX, input_basis * max(8, decision_rounds + 2)
    )
    elapsed_ms = min(
        _SIGNED_64_MAX,
        max(
            1,
            int(settings.review_agent_total_deadline_seconds * 1000)
            * max(4, decision_rounds + 2),
        ),
    )
    return {
        "logical_calls": decision_rounds,
        "token_count": token_count,
        "attempt": 1,
        "elapsed_ms": elapsed_ms,
        "input_chars": input_chars,
        "response_chars": response_chars,
    }


def _safe_interrupted_provider_call(row, limits: dict[str, int]) -> dict | None:
    """Re-allowlist already content-free telemetry at the DB boundary."""
    if not isinstance(row, dict):
        return None
    status = row.get("status")
    category = row.get("category")
    if status not in {"success", "failure"}:
        return None
    if category not in _SAFE_INTERRUPTED_PROVIDER_CATEGORIES:
        category = "provider"
    integer_limits = {
        "attempt": limits["attempt"],
        "elapsed_ms": limits["elapsed_ms"],
        "input_chars": limits["input_chars"],
        "response_chars": limits["response_chars"],
        "prompt_tokens": limits["token_count"],
        "completion_tokens": limits["token_count"],
        "total_tokens": limits["token_count"],
    }
    normalized = {
        key: _optional_nonnegative_int(row.get(key), maximum=maximum)
        for key, maximum in integer_limits.items()
    }
    if any(
        row.get(key) is not None and normalized[key] is None
        for key in integer_limits
    ):
        # One impossible per-call counter makes this optional series
        # unavailable; aggregate counters are validated independently.
        return None
    http_status = _optional_nonnegative_int(row.get("http_status"), maximum=599)
    if row.get("http_status") is not None and http_status is None:
        return None
    if http_status is not None and not 100 <= http_status <= 599:
        http_status = None
    safe = {
        "status": status,
        "category": category,
        **normalized,
        "http_status": http_status,
        # Request IDs are provider-controlled opaque strings and are not
        # needed to prove interrupted usage. Dropping them entirely avoids a
        # credential-like value passing a permissive identifier regex.
        "request_id": None,
        # This interrupted ledger is exclusively populated by Review Agent
        # calls. Never trust a caller-provided purpose at persistence time.
        "purpose": "agent",
    }
    return safe


def _interrupted_review_agent_usage(pipeline) -> dict | None:
    """Build a safe, explicitly incomplete lower-bound usage diagnostic."""
    getter = getattr(pipeline, "interrupted_model_usage", None)
    if not callable(getter):
        return None
    try:
        source = getter()
    except Exception:
        # Accounting must never prevent cancellation from reaching a durable
        # terminal state. A broken custom extractor simply has no proof.
        return None
    if not isinstance(source, dict):
        return None
    if source.get("schema_version") == "model-extraction-accounting-v1":
        # This aggregate already includes the extractor's Agent. Revalidate
        # counters only; never persist caller-provided telemetry or content.
        run_budget = max(1, int(get_settings().per_run_token_budget))
        token_limit = min(_SIGNED_64_MAX // 4, run_budget * 4)
        counters = {
            key: _optional_nonnegative_int(source.get(key), maximum=(
                min(run_budget, 100_000) if key == "logical_calls" else token_limit
            )) for key in ("logical_calls", "prompt_tokens", "completion_tokens", "charged_tokens")
        }
        if (any(value is None for value in counters.values()) or not counters["logical_calls"]
                or counters["charged_tokens"] < counters["prompt_tokens"] + counters["completion_tokens"]):
            return None
        return {
            "completeness": "lower_bound", "scope": "model_extraction_and_agent_completed_calls",
            "terminal_status": "cancelled", **counters,
            "charged_token_semantics": "heuristic_or_reported_internal_debit", "provider_calls": None,
        }
    limits = _interrupted_usage_limits()
    counters = {
        "logical_calls": _optional_nonnegative_int(
            source.get("logical_calls"), maximum=limits["logical_calls"]
        ),
        **{
            key: _optional_nonnegative_int(
                source.get(key), maximum=limits["token_count"]
            )
            for key in (
                "prompt_tokens",
                "completion_tokens",
                "charged_tokens",
            )
        },
    }
    if any(value is None for value in counters.values()):
        return None
    logical_calls = counters["logical_calls"]
    prompt_tokens = counters["prompt_tokens"]
    completion_tokens = counters["completion_tokens"]
    charged_tokens = counters["charged_tokens"]
    if (
        not logical_calls
        or charged_tokens < prompt_tokens + completion_tokens
    ):
        return None

    raw_calls = source.get("provider_calls")
    provider_calls = None
    if isinstance(raw_calls, list):
        sanitized = [
            _safe_interrupted_provider_call(row, limits) for row in raw_calls
        ]
        # A partial or malformed series is unavailable, not a fake complete
        # list. Aggregate lower-bound counters remain independently valid.
        if (
            all(row is not None for row in sanitized)
            and len(sanitized) == logical_calls
        ):
            provider_calls = sanitized
    elif raw_calls is not None:
        provider_calls = None

    return {
        "completeness": "lower_bound",
        "scope": "review_agent_completed_calls_only",
        "terminal_status": "cancelled",
        "logical_calls": logical_calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "charged_tokens": charged_tokens,
        "charged_token_semantics": "heuristic_or_reported_internal_debit",
        "provider_calls": provider_calls,
    }


def _combined_interrupted_usage(
    pipeline,
    investigator_usage: InvestigatorUsageAccumulator,
    issue_review_usage: IssueEvidenceReviewUsageAccumulator,
    *,
    terminal_status: str,
    character_usage: CharacterConsistencyUsageAccumulator | None = None,
) -> dict | None:
    """Combine independently content-free completed-call ledgers."""
    agent = _interrupted_review_agent_usage(pipeline) if pipeline is not None else None
    investigator = investigator_usage.safe_dict(
        terminal_status=terminal_status
    )
    evidence = issue_review_usage.safe_dict(terminal_status=terminal_status)
    character = (
        character_usage.safe_dict(terminal_status=terminal_status)
        if character_usage is not None
        else None
    )
    parts = [
        row for row in (agent, character, investigator, evidence) if row is not None
    ]
    if not parts:
        return None
    if len(parts) == 1:
        # Preserve the established Review Agent lower-bound contract when no
        # evidence-review call participated in this terminal attempt.
        return dict(parts[0])
    calls: list[dict] | None = []
    for row in parts:
        row_calls = row.get("provider_calls")
        if not isinstance(row_calls, list):
            calls = None
            break
        calls.extend(row_calls)
    return {
        "completeness": "completed_calls",
        "scope": "combined_model_usage",
        "terminal_status": terminal_status,
        "logical_calls": sum(int(row["logical_calls"]) for row in parts),
        "prompt_tokens": sum(int(row["prompt_tokens"]) for row in parts),
        "completion_tokens": sum(int(row["completion_tokens"]) for row in parts),
        "charged_tokens": sum(int(row["charged_tokens"]) for row in parts),
        "charged_token_semantics": "heuristic_or_reported_internal_debit",
        "provider_calls": calls,
    }


def _merge_usage_accounting(
    previous: dict | None,
    current: dict | None,
    *,
    terminal_status: str,
) -> dict | None:
    """Add two already-sanitized attempt ledgers without overwriting either."""

    def valid(row: object) -> bool:
        if not isinstance(row, dict):
            return False
        values = [
            row.get("logical_calls"),
            row.get("prompt_tokens"),
            row.get("completion_tokens"),
            row.get("charged_tokens"),
        ]
        return (
            all(
                type(value) is int
                and 0 <= value <= _SIGNED_64_MAX // 4
                for value in values
            )
            and values[3] >= values[1] + values[2]
            and row.get("charged_token_semantics")
            in {
                "conservative_internal_budget_debit",
                "heuristic_or_reported_internal_debit",
            }
        )

    older = previous if valid(previous) else None
    newer = current if valid(current) else None
    if older is None:
        if newer is None:
            return None
        result = dict(newer)
        result["terminal_status"] = terminal_status
        result[
            "charged_token_semantics"
        ] = "heuristic_or_reported_internal_debit"
        return result
    if newer is None:
        result = dict(older)
        result["terminal_status"] = terminal_status
        result[
            "charged_token_semantics"
        ] = "heuristic_or_reported_internal_debit"
        return result
    sums = {
        key: int(older[key]) + int(newer[key])
        for key in (
            "logical_calls",
            "prompt_tokens",
            "completion_tokens",
            "charged_tokens",
        )
    }
    return {
        "completeness": (
            "lower_bound"
            if "lower_bound"
            in {older.get("completeness"), newer.get("completeness")}
            else "completed_calls"
        ),
        "scope": "combined_model_usage",
        "terminal_status": terminal_status,
        **sums,
        "charged_token_semantics": "heuristic_or_reported_internal_debit",
        # Aggregate counters remain exact. A multi-attempt per-call series is
        # intentionally unavailable instead of pretending it is complete.
        "provider_calls": None,
    }


def _finalize_terminal(
    run_id: str,
    worker_token: str,
    status: str,
    *,
    error: str | None,
    message: str,
    interrupted_usage: dict | None = None,
    structured_input_exclusions: list[dict] | None = None,
    preserve_diagnostics: bool = False,
) -> bool:
    if preserve_diagnostics and (interrupted_usage is not None or structured_input_exclusions):
        raise ValueError("terminal accounting cannot modify preserved diagnostics")
    with SessionLocal() as db:
        if status == "cancelled" and not preserve_diagnostics and interrupted_usage is None:
            # The first checkpoint can observe a pre-existing cancel before the
            # worker loads its contract. Inspect only the run before touching a
            # legacy accounting path, and preserve a V3 run's original ledger.
            cancelled_run = db.get(AnalysisRunRow, run_id)
            preserve_diagnostics = cancelled_run is not None and has_rules_only_profile(cancelled_run)
        diagnostic = None if preserve_diagnostics else db.get(AnalysisDiagnosticRow, run_id)
        existing_payload = dict(diagnostic.payload) if diagnostic else {}
        cumulative_usage = None if preserve_diagnostics else _merge_usage_accounting(
            existing_payload.get("usage_accounting"),
            interrupted_usage,
            terminal_status=status,
        )
        conditions = [
            AnalysisRunRow.id == run_id,
            AnalysisRunRow.status.not_in(TERMINAL_STATUSES),
            _owned_run_clause(run_id, worker_token),
        ]
        if status == "completed":
            conditions.append(AnalysisRunRow.cancel_requested.is_(False))
        if structured_input_exclusions or (preserve_diagnostics and status == "failed"):
            conditions.append(AnalysisRunRow.cancel_requested.is_(False))
        values = {
            "status": status,
            "error": safe_persisted_analysis_error(error),
            "completed_at": utc_now_naive(),
        }
        if status in {"cancelled", "failed"} and cumulative_usage is not None:
            values.update(
                prompt_tokens=cumulative_usage["prompt_tokens"],
                completion_tokens=cumulative_usage["completion_tokens"],
                estimated_cost_usd=(
                    configured_cost_usd(
                        cumulative_usage["prompt_tokens"],
                        cumulative_usage["completion_tokens"],
                        get_settings(),
                    )
                    or 0
                ),
            )
        changed = db.execute(
            update(AnalysisRunRow)
            .where(*conditions)
            .values(**values)
        ).rowcount
        if changed != 1:
            db.rollback()
            return False
        db.add(
            RunEventRow(
                run_id=run_id, stage=status, progress=100, message=message
            )
        )
        if status in {"cancelled", "failed"} and (
            cumulative_usage is not None or structured_input_exclusions
        ):
            payload = existing_payload
            if cumulative_usage is not None:
                payload["usage_accounting"] = cumulative_usage
            if structured_input_exclusions:
                payload[STRUCTURED_INPUT_EXCLUSIONS_KEY] = structured_input_exclusions
            if diagnostic:
                diagnostic.payload = payload
            else:
                db.add(AnalysisDiagnosticRow(run_id=run_id, payload=payload))
        db.execute(
            update(AnalysisRunExecutionRow)
            .where(
                AnalysisRunExecutionRow.run_id == run_id,
                AnalysisRunExecutionRow.worker_token == worker_token,
            )
            .values(worker_token=None, lease_expires_at=None)
        )
        db.commit()
        return True


def _release_failed_attempt(
    run_id: str,
    worker_token: str,
    error: str,
    *,
    interrupted_usage: dict | None = None,
) -> None:
    """Release a retriable attempt without creating a terminal SSE event."""
    public_error = safe_persisted_analysis_error(error) or INTERNAL_ANALYSIS_ERROR
    with SessionLocal() as db:
        changed = db.execute(
            update(AnalysisRunRow)
            .where(
                AnalysisRunRow.id == run_id,
                AnalysisRunRow.status == "running",
                _owned_run_clause(run_id, worker_token),
            )
            .values(status="queued", error=public_error, completed_at=None)
        ).rowcount
        if changed != 1:
            db.rollback()
            return
        diagnostic = db.get(AnalysisDiagnosticRow, run_id)
        payload = dict(diagnostic.payload) if diagnostic else {}
        cumulative_usage = _merge_usage_accounting(
            payload.get("usage_accounting"),
            interrupted_usage,
            terminal_status="running",
        )
        if cumulative_usage is not None:
            payload["usage_accounting"] = cumulative_usage
            if diagnostic:
                diagnostic.payload = payload
            else:
                db.add(AnalysisDiagnosticRow(run_id=run_id, payload=payload))
            # Keep the run's reported counters aligned with the accumulated
            # ledger while it waits in queued backoff. Daily debit can then add
            # only the conservative charged-minus-reported delta.
            db.execute(
                update(AnalysisRunRow)
                .where(
                    AnalysisRunRow.id == run_id,
                    _owned_run_clause(run_id, worker_token),
                )
                .values(
                    prompt_tokens=cumulative_usage["prompt_tokens"],
                    completion_tokens=cumulative_usage["completion_tokens"],
                    estimated_cost_usd=(
                        configured_cost_usd(
                            cumulative_usage["prompt_tokens"],
                            cumulative_usage["completion_tokens"],
                            get_settings(),
                        )
                        or 0
                    ),
                )
            )
        db.execute(
            update(AnalysisRunExecutionRow)
            .where(
                AnalysisRunExecutionRow.run_id == run_id,
                AnalysisRunExecutionRow.worker_token == worker_token,
            )
            .values(worker_token=None, lease_expires_at=None)
        )
        last_progress = db.scalar(
            select(func.max(RunEventRow.progress)).where(RunEventRow.run_id == run_id)
        ) or 0
        db.add(
            RunEventRow(
                run_id=run_id,
                stage="attempt_failed",
                progress=last_progress,
                message="本次执行失败，等待受限的工作进程重试",
            )
        )
        db.commit()


def _load_verified_snapshot(db, run_id: str) -> tuple[list[DocumentInput], list[dict]]:
    rows = db.scalars(
        select(AnalysisRunInputRow)
        .where(AnalysisRunInputRow.run_id == run_id)
        .order_by(AnalysisRunInputRow.ordinal)
    ).all()
    if not rows:
        raise RuntimeError(MISSING_SNAPSHOT_ERROR)
    contexts = {
        context.input_id: context
        for context in db.scalars(
            select(AnalysisRunInputContextRow).where(
                AnalysisRunInputContextRow.input_id.in_([row.id for row in rows])
            )
        ).all()
    }
    narrative_contexts = {
        context.input_id: context
        for context in db.scalars(
            select(AnalysisRunInputNarrativeContextRow).where(
                AnalysisRunInputNarrativeContextRow.input_id.in_(
                    [row.id for row in rows]
                )
            )
        ).all()
    }
    if narrative_contexts and len(narrative_contexts) != len(rows):
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: narrative context snapshot is incomplete"
        )
    run = db.get(AnalysisRunRow, run_id)
    if run is None:
        raise RuntimeError("RUN_INPUT_SNAPSHOT_CORRUPT: analysis run is missing")
    batch_mode = run.batch_mode or "full_review"
    sensitivity = run.sensitivity or "balanced"
    if batch_mode not in {"draft_review", "baseline_build", "full_review"}:
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: review batch mode is invalid"
        )
    if sensitivity not in {"conservative", "balanced", "exploratory"}:
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: review batch sensitivity is invalid"
        )
    trait_rows = list(
        db.scalars(
            select(AnalysisRunCharacterTraitInputRow)
            .where(AnalysisRunCharacterTraitInputRow.run_id == run_id)
            .order_by(AnalysisRunCharacterTraitInputRow.ordinal)
        ).all()
    )
    if [row.ordinal for row in trait_rows] != list(range(len(trait_rows))):
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: character profile ordinals are invalid"
        )
    for trait in trait_rows:
        if (
            trait.project_id != run.project_id
            or payload_sha256(trait.payload) != trait.payload_sha256
            or trait.payload.get("candidate_id") != trait.candidate_id
            or trait.payload.get("confirmation_review_id")
            != trait.confirmation_review_id
            or trait.payload.get("candidate_lock_version")
            != trait.candidate_lock_version
        ):
            raise RuntimeError(
                "RUN_INPUT_SNAPSHOT_CORRUPT: character profile snapshot is invalid"
            )
    documents: list[DocumentInput] = []
    metadata: list[dict] = []
    frozen_batch_roles: list[str] = []
    for row in rows:
        context = contexts.get(row.id)
        batch_role = context.batch_role if context else "target"
        if batch_role not in {"target", "background"}:
            raise RuntimeError(
                "RUN_INPUT_SNAPSHOT_CORRUPT: input batch role is invalid"
            )
        frozen_batch_roles.append(batch_role)
        actual_hash = document_content_sha256(row.content)
        if actual_hash != row.content_sha256:
            raise RuntimeError(
                f"RUN_INPUT_SNAPSHOT_CORRUPT: document {row.document_id} hash mismatch"
            )
        narrative = narrative_contexts.get(row.id)
        if narrative is not None:
            if (
                narrative.schema_version != 1
                or payload_sha256(narrative.payload) != narrative.payload_sha256
            ):
                raise RuntimeError(
                    "RUN_INPUT_SNAPSHOT_CORRUPT: narrative context hash mismatch"
                )
            narrative_payload = narrative.payload
            narrative_hash = narrative_context_semantic_sha256(
                narrative.payload
            )
        else:
            narrative_payload = context_snapshot_payload(
                None,
                document_role=(
                    context.document_role if context else DEFAULT_DOCUMENT_ROLE
                ),
                story_scope=context.story_scope if context else DEFAULT_STORY_SCOPE,
            )
            narrative_hash = narrative_context_semantic_sha256(
                narrative_payload
            )
        documents.append(
            DocumentInput(
                id=row.document_id,
                name=row.document_name,
                content=row.content,
                role=context.document_role if context else DEFAULT_DOCUMENT_ROLE,
                scope=context.story_scope if context else DEFAULT_STORY_SCOPE,
            )
        )
        metadata.append(
            {
                "document_id": row.document_id,
                "document_name": row.document_name,
                "document_version": row.document_version,
                "document_role": (
                    context.document_role if context else DEFAULT_DOCUMENT_ROLE
                ),
                "story_scope": context.story_scope if context else DEFAULT_STORY_SCOPE,
                "batch_role": batch_role,
                "context_explicit": context is not None,
                "narrative_context": narrative_payload,
                "narrative_context_sha256": narrative_hash,
                "narrative_context_payload_sha256": (
                    narrative.payload_sha256
                    if narrative is not None
                    else payload_sha256(narrative_payload)
                ),
                "content_sha256": row.content_sha256,
                "char_count": len(row.content),
                "ordinal": row.ordinal,
            }
        )
    if batch_mode == "draft_review" and "target" not in frozen_batch_roles:
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: draft review target is missing"
        )
    if batch_mode == "baseline_build" and (
        not frozen_batch_roles or "target" in frozen_batch_roles
    ):
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: baseline inputs must be background"
        )
    return documents, metadata


def _batch_target_document_ids(input_metadata: list[dict]) -> frozenset[str]:
    return frozenset(
        str(row["document_id"]) for row in input_metadata if row.get("batch_role") == "target"
    )


def _partition_structured_review_inputs(
    documents: list[DocumentInput], input_metadata: list[dict],
    *, interpretation_by_id: dict[str, str] | None = None,
) -> tuple[list[DocumentInput], list[dict], list[dict]]:
    """Partition the verified frozen projection, never the persisted snapshot."""
    review_documents, review_metadata, exclusions = [], [], []
    for document, metadata in zip(documents, input_metadata, strict=True):
        if (document.id, document.name) != (metadata["document_id"], metadata["document_name"]):
            raise RuntimeError(CORRUPT_SNAPSHOT_ERROR)
        kind = (interpretation_by_id or {}).get(document.id)
        try:
            unparsed = unparsed_structured_document(document.name, document.content, interpretation_kind=kind)
        except (ValueError, RecursionError):
            if kind is not None:
                raise ReviewInputFormatUnavailable(REVIEW_FORMAT_JSON_UNLOCATABLE) from None
            raise
        if unparsed is not None:
            exclusions.append({
                "document_id": document.id,
                "document_name": document.name,
                "document_version": metadata["document_version"],
                "batch_role": metadata["batch_role"],
                "content_sha256": document_content_sha256(document.content),
                "item_index": unparsed.item_index,
            })
        else:
            review_documents.append(document)
            review_metadata.append(metadata)
    return review_documents, review_metadata, exclusions


def _has_reviewable_structured_inputs(batch_mode: str, review_metadata: list[dict]) -> bool:
    if batch_mode == "draft_review":
        return bool(_batch_target_document_ids(review_metadata))
    return bool(review_metadata)


def structured_input_exclusion_items(
    snapshot: list[dict], diagnostic_payload: dict | None,
) -> dict[str, int]:
    """Bind the existing-run notice to the exact frozen revision; never to live material."""
    raw = (diagnostic_payload or {}).get(STRUCTURED_INPUT_EXCLUSIONS_KEY)
    if not isinstance(raw, list):
        return {}
    by_id = {}
    for row in raw:
        if not isinstance(row, dict) or type(row.get("document_id")) is not str:
            return {}
        if row["document_id"] in by_id:
            return {}
        by_id[row["document_id"]] = row
    found = {}
    for frozen in snapshot:
        doc_id = frozen["document_id"]
        row = by_id.get(doc_id)
        if row is None:
            continue
        if (
            type(row.get("item_index")) is not int or row["item_index"] < 1
            or type(row.get("document_version")) is not int
            or any(row.get(key) != frozen[key] for key in (
                "document_name", "document_version", "batch_role", "content_sha256",
            ))
        ):
            return {}
        found[doc_id] = row["item_index"]
    return found if len(found) == len(by_id) else {}


def _enforce_draft_issue_boundary(
    result,
    *,
    batch_mode: str,
    input_metadata: list[dict],
    documents: list[DocumentInput],
) -> None:
    """Keep a draft report scoped to findings that actually touch its targets.

    Background material is deliberately available to extraction and retrieval,
    but a pre-existing background/background inconsistency is not a defect in
    the newly submitted draft.  Suppressed findings remain visible as an
    aggregate diagnostic so the boundary cannot silently hide its operation.
    """

    target_ids = _batch_target_document_ids(input_metadata)
    batch_diagnostic = {
        "mode": batch_mode,
        "target_document_ids": sorted(target_ids),
        "background_document_ids": sorted(
            str(row.get("document_id"))
            for row in input_metadata
            if row.get("batch_role") == "background"
        ),
        "suppressed_background_only_issues": 0,
    }
    if batch_mode != "draft_review":
        result.diagnostics["review_batch"] = batch_diagnostic
        return
    kept = [
        issue
        for issue in result.issues
        if any(span.document_id in target_ids for span in issue.evidence)
    ]
    suppressed = len(result.issues) - len(kept)
    result.issues = kept
    batch_diagnostic["suppressed_background_only_issues"] = suppressed
    result.diagnostics["review_batch"] = batch_diagnostic
    # Provenance is an integrity map over the final report and must therefore
    # be rebuilt after enforcing the target boundary.
    result.diagnostics["provenance"] = build_result_provenance(
        result.directives,
        result.issues,
        documents,
    )


def _character_review_source_index(
    documents: list[DocumentInput],
) -> tuple[dict[str, DocumentInput], dict[str, list[str]]]:
    """Build the frozen source lookup once for a batch of clue checks."""

    return (
        {document.id: document for document in documents},
        {document.id: document.content.splitlines() for document in documents},
    )


def _character_review_snapshot_evidence_index(
    db,
    run_id: str,
    *,
    excluded_revisions: frozenset[tuple[str, int, str]] = frozenset(),
) -> dict[str, frozenset[tuple[str, str, int, int, str]]]:
    """Load exact B evidence from the hash-verified confirmed-trait snapshot.

    A confirmed trait remains authoritative after its original document is
    retired or replaced.  Its frozen B text therefore cannot always be
    rebound against the current run's document bodies.  The hash-verified run
    trait payload is the second trusted source, keyed by candidate so a clue
    cannot borrow evidence from another confirmed trait.
    """

    run = db.get(AnalysisRunRow, run_id)
    if run is None:
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: analysis run is missing"
        )
    rows = list(
        db.scalars(
            select(AnalysisRunCharacterTraitInputRow)
            .where(AnalysisRunCharacterTraitInputRow.run_id == run_id)
            .order_by(
                AnalysisRunCharacterTraitInputRow.ordinal,
                AnalysisRunCharacterTraitInputRow.id,
            )
        ).all()
    )
    if [row.ordinal for row in rows] != list(range(len(rows))):
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: character profile ordinals are invalid"
        )
    result: dict[str, frozenset[tuple[str, str, int, int, str]]] = {}
    for row in rows:
        payload = row.payload
        if (
            row.project_id != run.project_id
            or not isinstance(payload, dict)
            or payload_sha256(payload) != row.payload_sha256
            or payload.get("candidate_id") != row.candidate_id
            or payload.get("confirmation_review_id") != row.confirmation_review_id
            or payload.get("candidate_lock_version") != row.candidate_lock_version
        ):
            raise RuntimeError(
                "RUN_INPUT_SNAPSHOT_CORRUPT: character profile snapshot is invalid"
            )
        raw_evidence = payload.get("evidence")
        if (
            not isinstance(raw_evidence, list)
            or not 1 <= len(raw_evidence) <= 12
            or payload.get("evidence_sha256") != payload_sha256(raw_evidence)
            or any(
                not isinstance(item, dict)
                or not isinstance(item.get("input_id"), str)
                or not isinstance(item.get("document_id"), str)
                or not isinstance(item.get("document_name"), str)
                or type(item.get("document_version")) is not int
                or not isinstance(item.get("content_sha256"), str)
                or type(item.get("line_start")) is not int
                or type(item.get("line_end")) is not int
                or not isinstance(item.get("text"), str)
                for item in raw_evidence
            )
        ):
            raise RuntimeError(
                "RUN_INPUT_SNAPSHOT_CORRUPT: character profile evidence is invalid"
            )
        try:
            evidence = tuple(
                TraitEvidenceInput.model_validate(item) for item in raw_evidence
            )
        except (TypeError, ValueError) as exc:
            raise RuntimeError(
                "RUN_INPUT_SNAPSHOT_CORRUPT: character profile evidence is invalid"
            ) from exc
        if any(
            not 1 <= len(span.document_id.strip()) <= 200
            or not 1 <= len(span.document_name.strip()) <= 255
            or type(span.line_start) is not int
            or type(span.line_end) is not int
            or not 1 <= span.line_start <= span.line_end <= 10_000_000
            or not 1 <= len(span.text.strip()) <= 20_000
            for span in evidence
        ):
            raise RuntimeError(
                "RUN_INPUT_SNAPSHOT_CORRUPT: character profile evidence is invalid"
            )
        if any(
            (span.document_id, span.document_version, span.content_sha256) in excluded_revisions
            for span in evidence
        ):
            continue
        result[row.candidate_id] = frozenset(
            (
                span.document_id,
                span.document_name,
                span.line_start,
                span.line_end,
                span.text,
            )
            for span in evidence
        )
    return result


def _character_review_evidence_identity(
    span: EvidenceSpan,
) -> tuple[str, str, int, int, str]:
    return (
        span.document_id,
        span.document_name,
        span.line_start,
        span.line_end,
        span.text,
    )


def _character_review_snapshot_identity(
    span: EvidenceSpan,
) -> tuple[str, str, int, int, str]:
    return (
        span.document_id,
        span.document_name,
        span.line_start,
        span.line_end,
        span.text,
    )


def _character_review_clue_roles(
    clue: ConsistencyIssue,
) -> dict[int, set[str]] | None:
    metadata = clue.metadata
    binding = metadata.get("evidence_binding")
    if binding == "server_evidence_pair_v1":
        return (
            {0: {"B"}, 1: {"C"}}
            if len(clue.evidence) == 2
            and not clue.metadata.get("review_citation_refs")
            else None
        )
    if binding not in {
        "review_citations_v1",
        "first_pass_review_citations_v1",
    }:
        # Pre-v2 clues have no role map and can only use the legacy all-document
        # verification below.  Unknown v2-like bindings fail closed.
        return {} if binding is None else None
    raw_refs = metadata.get("review_citation_refs")
    if not isinstance(raw_refs, list) or not 1 <= len(raw_refs) <= 8:
        return None
    roles: dict[int, set[str]] = {}
    seen_handles: set[str] = set()
    response_indexes: set[int] = set()
    for raw in raw_refs:
        if not isinstance(raw, dict):
            return None
        handle = raw.get("handle")
        role = raw.get("role")
        evidence_index = raw.get("evidence_index")
        response_index = raw.get("response_index")
        if (
            not isinstance(handle, str)
            or _CHARACTER_REVIEW_CITATION_HANDLE.fullmatch(handle) is None
            or handle in seen_handles
            or role not in {"B", "C", "G", "X", "P"}
            or not handle.startswith(role)
            or type(evidence_index) is not int
            or not 0 <= evidence_index < len(clue.evidence)
            or type(response_index) is not int
            or not 0 <= response_index < len(raw_refs)
            or response_index in response_indexes
        ):
            return None
        if binding == "first_pass_review_citations_v1" and role not in {"B", "C"}:
            return None
        seen_handles.add(handle)
        response_indexes.add(response_index)
        roles.setdefault(evidence_index, set()).add(role)
        if "B" in roles[evidence_index] and len(roles[evidence_index]) != 1:
            return None
    if response_indexes != set(range(len(raw_refs))):
        return None
    if set(roles) != set(range(len(clue.evidence))):
        return None
    present = {role for values in roles.values() for role in values}
    if not {"B", "C"} <= present:
        return None
    if binding == "first_pass_review_citations_v1" and any(
        key in metadata
        for key in (
            "event_independence",
            "independent_event_citations",
            "event_identity_verification",
        )
    ):
        return None
    return roles


def _span_matches_frozen_document(
    span: EvidenceSpan,
    frozen: dict[str, DocumentInput],
    source_lines: dict[str, list[str]],
) -> bool:
    document = frozen.get(span.document_id)
    lines = source_lines.get(span.document_id, ())
    if (
        document is None
        or document.name != span.document_name
        or not 1 <= span.line_start <= span.line_end <= len(lines)
    ):
        return False
    literal = "\n".join(lines[span.line_start - 1:span.line_end])
    return span.text in {literal, literal.strip()}


def _verified_character_review_clues(
    clues: tuple[ConsistencyIssue, ...],
    documents: list[DocumentInput],
    *,
    source_index: tuple[dict[str, DocumentInput], dict[str, list[str]]] | None = None,
    confirmed_trait_evidence_by_candidate: (
        dict[str, frozenset[tuple[str, str, int, int, str]]] | None
    ) = None,
) -> tuple[tuple[ConsistencyIssue, ...], int]:
    """Rebind both sides and every supporting citation to frozen run input."""

    frozen, source_lines = source_index or _character_review_source_index(documents)
    accepted: list[ConsistencyIssue] = []
    rejected = 0
    for clue in clues[:256]:
        if (
            type(clue) is not ConsistencyIssue
            or clue.category != IssueCategory.character_drift
            or clue.metadata.get("final_outcome") not in {
                "needs_confirmation", "unverifiable"
            }
            or not 2 <= len(clue.evidence) <= 12
        ):
            rejected += 1
            continue
        roles = _character_review_clue_roles(clue)
        valid = roles is not None
        candidate_id = clue.metadata.get("confirmed_candidate_id")
        trait_evidence = (
            confirmed_trait_evidence_by_candidate.get(candidate_id, frozenset())
            if confirmed_trait_evidence_by_candidate is not None
            and isinstance(candidate_id, str)
            else frozenset()
        )
        if valid:
            for index, span in enumerate(clue.evidence):
                document_match = _span_matches_frozen_document(
                    span, frozen, source_lines
                )
                if roles:
                    evidence_roles = roles[index]
                    baseline_match = (
                        _character_review_snapshot_identity(span) in trait_evidence
                    )
                    if (
                        ("B" in evidence_roles and not baseline_match)
                        or (
                            evidence_roles & {"C", "G", "X", "P"}
                            and not document_match
                        )
                    ):
                        valid = False
                        break
                elif not document_match:
                    valid = False
                    break
        if valid:
            if roles:
                baseline_identities = {
                    _character_review_evidence_identity(clue.evidence[index])
                    for index, values in roles.items()
                    if "B" in values
                }
                current_identities = {
                    _character_review_evidence_identity(clue.evidence[index])
                    for index, values in roles.items()
                    if "C" in values
                }
                valid = any(
                    baseline != current
                    for baseline in baseline_identities
                    for current in current_identities
                )
            else:
                valid = (
                    _character_review_evidence_identity(clue.evidence[0])
                    != _character_review_evidence_identity(clue.evidence[1])
                )
        if valid:
            accepted.append(clue)
        else:
            rejected += 1
    return tuple(accepted), rejected + max(0, len(clues) - 256)


def _safe_character_failure(exc: Exception, *, stage: str) -> dict[str, str]:
    # Do not persist exception messages, repr, traceback, module paths or
    # arbitrary user-defined class names: any of those can contain source/key data.
    known_types = {
        "AssertionError", "AttributeError", "IndexError", "KeyError", "LookupError",
        "RuntimeError", "TypeError", "ValueError", "OverflowError", "OSError",
        "TimeoutError", "ValidationError", "IntegrityError", "OperationalError",
        "ProgrammingError", "StatementError", "SQLAlchemyError",
        "CharacterObservationIntegrityError",
    }
    exception_type = type(exc).__name__
    return {
        "schema_version": "character-failure-diagnostic-v1",
        "stage": stage,
        "exception_type": exception_type if exception_type in known_types else "OtherException",
    }


def _character_stage_settings_for_run(settings, run: AnalysisRunRow | None):
    """Create an immutable per-run sensitivity view without mutating globals."""

    sensitivity = run.sensitivity if run is not None else "balanced"
    if sensitivity not in {"conservative", "balanced", "exploratory"}:
        raise RuntimeError(
            "RUN_INPUT_SNAPSHOT_CORRUPT: review batch sensitivity is invalid"
        )
    stage = settings.model_copy(
        update={"character_consistency_sensitivity": sensitivity}
    )
    coverage = run.batch_coverage if run is not None and isinstance(run.batch_coverage, dict) else {}
    author_target_review = bool(
        settings.character_review_requires_opt_in
        and settings.enable_character_consistency and run is not None and run.batch_mode == "draft_review"
        and run.provider_config_id and run.provider_config_id == settings.provider_runtime_config_id
        and run.requested_by_user_id and run.requested_by_user_id == settings.provider_runtime_user_id
        and coverage.get("character_review_enabled") is True and coverage.get("character_baseline_run_id")
        and not coverage.get("no_formal_context_expected")
    )
    stage._character_habit_scene_scheduling_v1 = bool(
        author_target_review and settings.habit_scene_policy_available
        and coverage.get("habit_scene_policy") == HABIT_SCENE_POLICY_V1
    )
    stage._character_preference_continuation_v1 = bool(
        author_target_review and settings.character_target_bound_draft_review_v3
        and coverage.get("preference_continuation_policy") == PREFERENCE_CONTINUATION_POLICY_V1
    )
    stage._character_habit_scope_review_v1 = (
        stage._character_habit_scene_scheduling_v1 and coverage.get("habit_scope_policy") == HABIT_SCOPE_POLICY_V1
    )
    stage._character_habit_scope_review_policy = (
        HABIT_SCOPE_POLICY_V2 if stage._character_habit_scene_scheduling_v1
        and coverage.get("habit_scope_policy") == HABIT_SCOPE_POLICY_V2 else None
    )
    stage._character_habit_object_chain_v1 = (
        stage._character_habit_scene_scheduling_v1 and coverage.get("habit_object_chain_policy") == HABIT_OBJECT_CHAIN_POLICY_V1
    )
    stage._character_claim_resolution_v1 = (
        stage._character_habit_object_chain_v1 and coverage.get("claim_resolution_policy") == CLAIM_RESOLUTION_POLICY_V1
    )
    stage._character_habit_action_selection_v1 = (
        stage._character_habit_object_chain_v1 and coverage.get("habit_action_selection_policy") == HABIT_ACTION_SELECTION_POLICY_V1
    )
    selected_policy = coverage.get("selected_claim_resolution_policy")
    stage._character_selected_claim_resolution_policy = (
        selected_policy if stage._character_claim_resolution_v1 and stage._character_habit_action_selection_v1
        and selected_policy in (SELECTED_CLAIM_RESOLUTION_POLICY_V1, SELECTED_CLAIM_RESOLUTION_POLICY_V2,
                                SELECTED_CLAIM_RESOLUTION_POLICY_V3) else None
    )
    stage._character_target_focus_policy = (
        CHARACTER_TARGET_FOCUS_POLICY_V1
        if stage._character_selected_claim_resolution_policy is not None
        and coverage.get("target_focus_policy") == CHARACTER_TARGET_FOCUS_POLICY_V1
        else None
    )
    stage._character_habit_prior_scene_policy = (
        HABIT_PRIOR_SCENE_POLICY_V1
        if stage._character_target_focus_policy == CHARACTER_TARGET_FOCUS_POLICY_V1
        and coverage.get("habit_prior_scene_policy") == HABIT_PRIOR_SCENE_POLICY_V1
        else None
    )
    stage._character_explanation_assertions_policy = (
        CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
        if stage._character_target_focus_policy == CHARACTER_TARGET_FOCUS_POLICY_V1
        and stage.character_explanation_review_v1
        and coverage.get("explanation_assertions_policy") == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
        else None
    )
    stage._character_growth_direction_policy = (
        CHARACTER_GROWTH_DIRECTION_POLICY_V1
        if stage._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
        and coverage.get("growth_direction_policy") == CHARACTER_GROWTH_DIRECTION_POLICY_V1
        else None
    )
    return stage


def _narrative_settings_for_run(settings, run: AnalysisRunRow):
    """Only the server's frozen version activates the new fact semantics."""
    local = settings.model_copy()
    coverage = run.batch_coverage if isinstance(run.batch_coverage, dict) else {}
    local._narrative_time_knowledge_policy = (
        NARRATIVE_TIME_KNOWLEDGE_POLICY_V1
        if coverage.get("narrative_time_knowledge_policy") == NARRATIVE_TIME_KNOWLEDGE_POLICY_V1
        else None
    )
    acquisition_policy = coverage.get("knowledge_acquisition_proof_policy")
    local._knowledge_acquisition_proof_policy = (
        acquisition_policy
        if local._narrative_time_knowledge_policy == NARRATIVE_TIME_KNOWLEDGE_POLICY_V1
        and acquisition_policy in (KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1, KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2)
        else None
    )
    local._semantic_state_policy = (
        SEMANTIC_STATE_POLICY_V1
        if coverage.get("semantic_state_policy") == SEMANTIC_STATE_POLICY_V1
        else None
    )
    local._narrative_time_scope_policy = (
        NARRATIVE_TIME_SCOPE_POLICY_V1
        if coverage.get("narrative_time_scope_policy") == NARRATIVE_TIME_SCOPE_POLICY_V1
        else None
    )
    local._bounded_chinese_custody_policy = (
        BOUNDED_CHINESE_CUSTODY_POLICY_V1
        if (coverage.get(BOUNDED_CHINESE_CUSTODY_POLICY_KEY) == BOUNDED_CHINESE_CUSTODY_POLICY_V1
            and bounded_chinese_custody_scope(run.batch_mode, coverage))
        else None
    )
    local._explicit_rule_exception_policy = frozen_explicit_rule_exception_policy(run.batch_mode, coverage)
    return local


class _RulesOnlyExtractor(BaselineExtractor):
    """Normal baseline extraction, with no instantiated model or transport."""

    def extract(self, document: DocumentInput):
        from .domain import ModelExecutionDiagnostics

        parsed = super().extract(document)
        # No model chunks were planned. Rule-side chunk bounds remain separately
        # visible under pipeline chunking, and are not failed/skipped model work.
        parsed.model_execution = ModelExecutionDiagnostics(
            enabled=False, configured=False, reason_codes=["disabled"], provider_calls=[],
        )
        return parsed


def _rules_only_settings(base_settings):
    from .config import Settings
    from .execution_timing import _LOGICAL_FIELDS, _READ_FIELDS

    # Do not clone the deployment settings or resolve an account. Retain the
    # existing wall-clock and diagnostic chunk limits, not provider fields.
    safe_fields = (
        *_LOGICAL_FIELDS, *_READ_FIELDS, "analysis_run_timeout_seconds", "execution_timing_profile",
        "model_chunk_max_chars", "model_chunk_overlap_lines", "model_max_chunks_per_document",
    )
    return Settings.model_construct(
        **{field: getattr(base_settings, field) for field in safe_fields},
        enable_model_extraction=False, enable_character_consistency=False, enable_review_agent=False,
        enable_embeddings=False, enable_evidence_investigator=False, enable_issue_evidence_review=False,
    )


def _require_rules_only_pristine(db, run) -> None:
    # A zero-token request can still have called a provider. No pre-existing
    # diagnostic (including malformed payload) is legitimate for a live run
    # in this lane. Keep it and the counters unchanged on an invariant stop.
    if (run.provider_config_id is not None or not exact_rules_only_identity(run.provider_identity)
            or type(run.prompt_tokens) is not int or run.prompt_tokens != 0
            or type(run.completion_tokens) is not int or run.completion_tokens != 0
            or type(run.estimated_cost_usd) not in (int, float) or run.estimated_cost_usd != 0
            or db.get(AnalysisDiagnosticRow, run.id, populate_existing=True) is not None
            or db.scalar(select(AnalysisRunComparisonRow.id).where(
                AnalysisRunComparisonRow.target_run_id == run.id,
            ).limit(1)) is not None):
        raise RulesOnlyReviewUnavailable()


def execute_analysis(
    run_id: str,
    *,
    raise_on_failure: bool = False,
    finalize_failure: bool = True,
    worker_token: str | None = None,
    raise_on_busy: bool = False,
    heartbeat_factory: Callable[..., ExecutionLeaseHeartbeat] | None = None,
) -> None:
    service_started = perf_counter()
    token = worker_token or str(uuid4())
    if not claim_analysis_run(run_id, token):
        retry_after = active_lease_retry_after(run_id)
        if raise_on_busy and retry_after is not None:
            raise WorkerLeaseBusy(retry_after)
        return
    heartbeat = (heartbeat_factory or ExecutionLeaseHeartbeat)(run_id, token)
    heartbeat.start()
    pipeline = None
    investigator_usage = InvestigatorUsageAccumulator()
    issue_review_usage = IssueEvidenceReviewUsageAccumulator()
    character_usage_tracker = CharacterConsistencyUsageAccumulator()
    previous_usage: dict | None = None
    execution_deadline = None
    completed_pipeline_usage = None
    format_plan = None
    structured_exclusions = []
    rules_only = False

    def checkpoint():
        # Ownership/cancellation retain precedence over the timing failure.
        _checkpoint(run_id, token, heartbeat)
        if execution_deadline is not None:
            execution_deadline.checkpoint()

    try:
        checkpoint()
        with SessionLocal() as db:
            run = db.get(AnalysisRunRow, run_id)
            if run is None:
                raise ValueError("analysis run is unavailable")
            # Validate every frozen member and the current stage configuration
            # before projecting exclusions, resolving a provider or dispatching.
            rules_only = has_rules_only_profile(run)
            format_plan, format_sources = load_run_review_format_inputs(db, run)
            base_settings = get_settings()
            if rules_only:
                _require_rules_only_pristine(db, run)
                require_rules_only_settings(base_settings, batch_mode=run.batch_mode, coverage=run.batch_coverage)
                if format_plan is None or format_plan.policy != RULES_ONLY_REVIEW_FORMAT_POLICY:
                    raise RulesOnlyReviewUnavailable()
            elif format_plan is not None:
                require_ordinary_review_format(base_settings, batch_mode=run.batch_mode, coverage=run.batch_coverage)
            frozen_documents, frozen_metadata = _load_verified_snapshot(db, run_id)
            verified_modes = (
                {member.document_id: member.interpretation_kind for member in format_plan.members}
                if format_plan else {}
            )
            if format_plan is not None:
                documents, input_metadata, structured_exclusions = _partition_structured_review_inputs(
                    frozen_documents, frozen_metadata, interpretation_by_id=verified_modes,
                )
            else:
                documents, input_metadata, structured_exclusions = _partition_structured_review_inputs(
                    frozen_documents, frozen_metadata,
                )
            excluded_ids = frozenset(row["document_id"] for row in structured_exclusions)
            if structured_exclusions and not _has_reviewable_structured_inputs(
                run.batch_mode or "full_review", input_metadata,
            ):
                # This branch has only read the frozen snapshot. Release that
                # transaction before the checkpoint's lease renewal and the
                # terminal CAS, both of which write through fresh sessions.
                db.close()
                checkpoint()
                if not _finalize_terminal(
                    run_id, token, "failed",
                    error=NO_REVIEWABLE_STRUCTURED_INPUT_ERROR,
                    message=NO_REVIEWABLE_STRUCTURED_INPUT_ERROR,
                    structured_input_exclusions=structured_exclusions,
                ):
                    checkpoint()
                    raise WorkerLeaseLost("structured input failure could not be finalized")
                return
            semantic_documents = documents
            anchors: dict[str, JsonFactAnchor] = {}
            format_input_ids = tuple(row.id for row in format_sources)
            if format_plan is not None:
                snapshots = {row.document_id: row for row in format_sources}
                semantic_documents = []
                for document in documents:
                    checkpoint()
                    kind = verified_modes.get(document.id)
                    if kind is None:
                        raise ReviewInputFormatUnavailable(REVIEW_FORMAT_PROOF_UNAVAILABLE)
                    # In this new contract every JSON member needs readable
                    # physical evidence, not just the suffix mismatch that
                    # selected the contract. Legacy format guesses cannot
                    # supply that proof (the known bad-item rule still runs).
                    if kind == "legacy_name" and review_input_is_json(document.name, kind):
                        raise ReviewInputFormatUnavailable(REVIEW_FORMAT_JSON_UNLOCATABLE)
                    if kind == "json_directives":
                        raw = snapshots.get(document.id)
                        if raw is None:
                            raise ReviewInputFormatUnavailable(REVIEW_FORMAT_PROOF_UNAVAILABLE)
                        try:
                            view, anchors[document.id] = prepare_affected_json_fact(
                                document, input_id=raw.id, run_id=run.id, project_id=run.project_id,
                                document_version=raw.document_version, content_sha256=raw.content_sha256,
                            )
                        except UnsupportedJsonFact:
                            raise ReviewInputFormatUnavailable(REVIEW_FORMAT_JSON_UNLOCATABLE) from None
                        semantic_documents.append(view)
                    elif kind == "plain_text":
                        semantic_documents.append(replace(document, interpretation_kind="plain_text"))
                    else:
                        semantic_documents.append(document)
            provider_runtime = None
            if rules_only:
                execution_settings = _rules_only_settings(base_settings)
            else:
                provider_runtime = runtime_for_analysis_run(db, run, base_settings=base_settings)
                execution_settings = provider_runtime.settings
                if format_plan is not None:
                    require_ordinary_review_format(execution_settings, batch_mode=run.batch_mode, coverage=run.batch_coverage)
            settings = settings_for_execution_limits(
                execution_settings, (run.batch_coverage or {}).get(EXECUTION_LIMITS_KEY)
            )
            settings = _narrative_settings_for_run(settings, run)
            if settings.analysis_run_timeout_seconds is not None:
                if run.started_at is None:
                    raise ValueError("analysis start time is unavailable")
                elapsed = max(0.0, (utc_now_naive() - run.started_at).total_seconds())
                execution_deadline = ExecutionDeadline.from_remaining(
                    settings.analysis_run_timeout_seconds - elapsed
                )
                settings._execution_deadline = execution_deadline
                checkpoint()
            previous_diagnostic = None if rules_only else db.get(AnalysisDiagnosticRow, run_id)
            if previous_diagnostic and isinstance(previous_diagnostic.payload, dict):
                candidate_usage = previous_diagnostic.payload.get("usage_accounting")
                previous_usage = _merge_usage_accounting(
                    None,
                    candidate_usage if isinstance(candidate_usage, dict) else None,
                    terminal_status="running",
                )
            if rules_only:
                pipeline = AnalysisPipeline(
                    extractor=_RulesOnlyExtractor(), settings=settings,
                    target_document_ids=_batch_target_document_ids(input_metadata),
                )
            elif getattr(AnalysisPipeline, "accepts_run_local_settings", False):
                # Scope only the built-in pair selection; injected pipelines
                # keep their existing constructor and run contracts.
                if run.batch_mode == "draft_review" and getattr(AnalysisPipeline, "accepts_frozen_rule_targets", False) is True:
                    pipeline = AnalysisPipeline(
                        settings=settings, target_document_ids=_batch_target_document_ids(input_metadata),
                    )
                else:
                    pipeline = AnalysisPipeline(settings=settings)
            else:
                # Preserve the documented injectable orchestration boundary
                # for zero-argument test/adaptor pipelines. The real pipeline
                # always takes the guarded branch above.
                pipeline = AnalysisPipeline()

            def on_stage(stage: str, progress: int, message: str) -> None:
                checkpoint()
                emit(db, run_id, stage, progress, message)

            result = pipeline.run(
                semantic_documents,
                on_stage=on_stage,
                checkpoint=checkpoint,
            )
            if format_plan is not None:
                checkpoint()
                # emit() may have committed between reading and comparison.
                # Reread the exact stored proof and source, not a prior ORM
                # cache or the project's latest revision, before persisting.
                persisted_plan, persisted_inputs = load_run_review_format_inputs(db, run, refresh=True)
                if (persisted_plan != format_plan or tuple(row.id for row in persisted_inputs) != format_input_ids
                        or result.model_used or result.prompt_tokens or result.completion_tokens):
                    raise ReviewInputFormatUnavailable(REVIEW_FORMAT_PROOF_UNAVAILABLE)
                if rules_only:
                    _require_rules_only_pristine(db, run)
                    require_rules_only_settings(get_settings(), batch_mode=run.batch_mode, coverage=run.batch_coverage)
                    model_observation = result.diagnostics.get("model")
                    if (result.model_used is not False or type(result.prompt_tokens) is not int
                            or type(result.completion_tokens) is not int
                            or type(model_observation) is not dict or model_observation.get("enabled") is not False
                            or model_observation.get("provider_calls") != []):
                        raise RulesOnlyReviewUnavailable()
                if anchors:
                    try:
                        project_json_fact_review(result, documents, anchors)
                    except UnsupportedJsonFact:
                        raise ReviewInputFormatUnavailable(REVIEW_FORMAT_JSON_UNLOCATABLE) from None
                    result.warnings.append("本次只按可定位的 JSON 显式事实核对结构化稿；原 JSON 文件未被改写。")
            if structured_exclusions:
                result.diagnostics[STRUCTURED_INPUT_EXCLUSIONS_KEY] = structured_exclusions
                result.warnings[:0] = [
                    f"{row['document_name']}: JSON 指令数组第 {row['item_index']} 项应是文本。"
                    "原稿仍冻结，但该稿未参与本次审查；请改正后用修订稿重新发起。"
                    for row in structured_exclusions
                ]
            if result.prompt_tokens or result.completion_tokens:
                completed_pipeline_usage = {
                    "completeness": "lower_bound", "scope": "completed_pipeline_reported_usage",
                    "terminal_status": "failed", "logical_calls": 0,
                    "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
                    "charged_tokens": result.prompt_tokens + result.completion_tokens,
                    "charged_token_semantics": "heuristic_or_reported_internal_debit", "provider_calls": None,
                }
            result.diagnostics["account_provider_execution"] = (
                {"identity": dict(RULES_ONLY_IDENTITY), "available": False,
                 "unavailable_reason": None} if rules_only else {
                "identity": provider_runtime.identity,
                "available": provider_runtime.available,
                "unavailable_reason": (
                    provider_runtime.unavailable_reason
                    if provider_runtime.unavailable_reason
                    in {
                        None,
                        "not_configured",
                        "credential_revoked",
                        "credential_unavailable",
                        "identity_mismatch",
                        "endpoint_rejected",
                    }
                    else "provider_unavailable"
                ),
            })
            checkpoint()
            review_result = None
            baseline_reported_tokens = (
                result.prompt_tokens + result.completion_tokens
            )
            pipeline_budget_debit = baseline_reported_tokens
            if (
                settings.enable_evidence_investigator
                or settings.enable_character_consistency
            ):
                pipeline_budget_getter = getattr(
                    pipeline, "conservative_run_token_debit", None
                )
                if callable(pipeline_budget_getter):
                    try:
                        candidate_debit = pipeline_budget_getter(result)
                    except Exception:
                        candidate_debit = baseline_reported_tokens
                    if (
                        type(candidate_debit) is int
                        and candidate_debit >= baseline_reported_tokens
                    ):
                        pipeline_budget_debit = candidate_debit
            historical_charged_tokens = (
                int(previous_usage["charged_tokens"])
                if previous_usage is not None
                else 0
            )
            if rules_only:
                from .character_consistency_stage import _empty_stage_result

                character_review_clues = ()
                character_stage_result = _empty_stage_result("disabled", "feature_disabled")
            else:
                character_stage_settings = _character_stage_settings_for_run(
                    settings, run
                )
                character_stage_result = None
                character_stage = None
                character_failure_stage = "character_stage_initialization"
                character_review_clues = ()
                character_stage_db = CharacterConsistencyDatabase(
                    SessionLocal,
                    run_id=run_id,
                    worker_token=token,
                )
                if settings.enable_character_consistency:
                    checkpoint()
                    _emit_owned(
                        db,
                        run_id,
                        token,
                        "character_consistency",
                        76,
                        "正在从冻结设定与新稿中核对角色一致性",
                    )
                try:
                    if run is None:
                        raise ValueError("analysis run is unavailable")
                    character_stage = CharacterConsistencyStage(
                        settings=character_stage_settings,
                        provider=_CharacterConsistencyAccountingProvider(
                            character_stage_settings,
                            character_usage_tracker,
                        ),
                        checkpoint=checkpoint,
                        observation_recorder=CharacterObservationRecorder(),
                        observation_applicable=run.batch_mode != "baseline_build",
                    )
                    character_failure_stage = "character_stage_execution"
                    character_stage_result = character_stage.run(
                        character_stage_db,
                        run_id=run_id,
                        project_id=run.project_id,
                        documents=frozen_documents,
                        metadata=frozen_metadata,
                        **({"excluded_document_ids": excluded_ids} if excluded_ids else {}),
                        remaining_run_tokens=max(
                            0,
                            settings.per_run_token_budget
                            - pipeline_budget_debit
                            - historical_charged_tokens,
                        ),
                    )
                    character_stage_db.raise_if_ownership_lost()
                    character_failure_stage = "character_claim_resolution_validation"
                    claim_resolution = validate_claim_resolution_payload(
                        character_stage_db, run=run,
                        payload=character_stage_result.diagnostics.get(CLAIM_RESOLUTION_KEY),
                    )
                    if claim_resolution is not None:
                        character_stage_result.diagnostics[CLAIM_RESOLUTION_KEY] = claim_resolution
                    character_failure_stage = "character_explanation_assertion_validation"
                    assertion_refs = validate_explanation_assertion_payload(
                        character_stage_db, run=run,
                        payload=character_stage_result.diagnostics.get(EXPLANATION_ASSERTION_REFS_KEY),
                    )
                    if assertion_refs is not None:
                        character_stage_result.diagnostics[EXPLANATION_ASSERTION_REFS_KEY] = assertion_refs
                except (AnalysisCancelled, WorkerLeaseLost, AnalysisDeadlineExceeded):
                    raise
                except Exception as exc:
                    character_stage_result = failed_character_consistency_stage()
                    recording_failed = character_stage is not None and getattr(character_stage, "observation_recording_failed", False)
                    character_stage_result.diagnostics["failure_diagnostic_v1"] = _safe_character_failure(
                        exc, stage="character_observation_recording" if recording_failed else character_failure_stage,
                    )
                    character_stage_result.diagnostics["observation_recording"] = {
                        "status": "failed",
                        "reason_code": (
                            "observation_recording_failed"
                            if recording_failed
                            else "character_stage_failed"
                        ),
                    }

            tracked_character_usage = character_usage_tracker.safe_dict(
                terminal_status="completed"
            )
            character_usage = (
                tracked_character_usage
                or character_stage_result.usage_accounting(
                    terminal_status="completed"
                )
            )
            character_charged_tokens = (
                int(character_usage["charged_tokens"])
                if character_usage is not None
                else 0
            )
            if tracked_character_usage is not None:
                # Keep diagnostics useful after an integration failure without
                # exposing prompts or provider payloads.
                character_stage_result.diagnostics["usage"] = {
                    "attempted_calls": tracked_character_usage["logical_calls"],
                    "input_tokens": tracked_character_usage["prompt_tokens"],
                    "completion_tokens": tracked_character_usage[
                        "completion_tokens"
                    ],
                    "charged_tokens": tracked_character_usage["charged_tokens"],
                }

            result.diagnostics["character_consistency"] = (
                character_stage_result.diagnostics
            )
            if settings.enable_character_consistency:
                # Clues never enter the formal issue pipeline, investigator,
                # evidence reviewer, report provenance, or report statistics.
                character_review_clues = character_stage_result.review_clues
                if character_stage_result.issues:
                    try:
                        combined_issues = [
                            *result.issues,
                            *character_stage_result.issues,
                        ]
                        combined_provenance = build_result_provenance(
                            result.directives,
                            combined_issues,
                            documents,
                        )
                    except Exception as exc:
                        result.diagnostics[
                            "character_consistency"
                        ] = failed_character_consistency_stage().diagnostics
                        result.diagnostics["character_consistency"]["failure_diagnostic_v1"] = _safe_character_failure(
                            exc, stage="character_result_provenance",
                        )
                    else:
                        result.issues = combined_issues
                        result.diagnostics["provenance"] = combined_provenance
                if character_usage is not None:
                    result.prompt_tokens += int(character_usage["prompt_tokens"])
                    result.completion_tokens += int(
                        character_usage["completion_tokens"]
                    )
                result.model_used = (
                    result.model_used
                    or character_stage_result.model_used
                    or character_usage_tracker.successful_calls > 0
                )
                checkpoint()
                _emit_owned(
                    db,
                    run_id,
                    token,
                    "character_consistency",
                    78,
                    (
                        f"角色一致性阶段新增 {len(character_stage_result.issues)} 条问题"
                        if character_stage_result.issues
                        else "角色一致性阶段未追加问题或已安全降级"
                    ),
                )
                checkpoint()
            frozen_bundle = None
            if (
                settings.enable_evidence_investigator
                or settings.enable_issue_evidence_review
            ):
                try:
                    if run is None:
                        raise ValueError("analysis run is unavailable")
                    frozen_bundle = build_frozen_investigation_bundle(
                        project_id=run.project_id,
                        documents=frozen_documents,
                        metadata=frozen_metadata,
                        **({"excluded_document_ids": excluded_ids} if excluded_ids else {}),
                    )
                except Exception:
                    # Optional model stages may only consume the verified
                    # in-memory projection. A binding defect therefore closes
                    # both stages without consulting live DocumentRow values.
                    frozen_bundle = None

            if settings.enable_evidence_investigator:
                checkpoint()
                _emit_owned(
                    db,
                    run_id,
                    token,
                    "evidence_investigator",
                    80 if settings.enable_character_consistency else 76,
                    "正在用冻结版本建立证据调查范围",
                )
                investigator_runtime_result = None
                try:
                    if frozen_bundle is None:
                        raise ValueError("investigator snapshot bundle unavailable")
                    investigator_runtime_result = EvidenceInvestigatorRuntime(
                        session_factory=SessionLocal,
                        settings=settings,
                        checkpoint=lambda: _checkpoint(
                            run_id, token, heartbeat
                        ),
                        usage=investigator_usage,
                        passthrough_exceptions=(
                            AnalysisCancelled,
                            WorkerLeaseLost,
                        ),
                    ).run(
                        run_id=run_id,
                        bundle=frozen_bundle,
                        baseline_directives=tuple(result.directives),
                        baseline_issues=tuple(result.issues),
                        remaining_run_tokens=max(
                            0,
                            settings.per_run_token_budget
                            - pipeline_budget_debit
                            - historical_charged_tokens
                            - character_charged_tokens,
                        ),
                    )
                    investigator_diagnostics = dict(
                        investigator_runtime_result.diagnostics
                    )
                except (AnalysisCancelled, WorkerLeaseLost, AnalysisDeadlineExceeded):
                    raise
                except Exception:
                    # Provider, RAG, promotion, and integration defects are
                    # local to this optional additive path. Never turn them
                    # into a Celery retry or erase deterministic baseline rows.
                    investigator_diagnostics = {
                        "enabled": True,
                        "outcome": "degraded",
                        "reason_code": "internal_failure",
                        "seed_count": 0,
                        "snapshot_fingerprint": (
                            frozen_bundle.fingerprint
                            if frozen_bundle is not None
                            else None
                        ),
                        "budget_preflight": None,
                        "loop": None,
                        "rag": None,
                        "promotion": None,
                        "usage": investigator_usage.safe_dict(
                            terminal_status="completed"
                        ),
                        "boundary": (
                            "Optional additive stage; any degradation preserves "
                            "the baseline directives, issues, IDs, order and "
                            "provenance."
                        ),
                    }

                completed_investigator_usage = investigator_usage.safe_dict(
                    terminal_status="completed"
                )
                investigator_diagnostics["usage"] = (
                    completed_investigator_usage
                )
                checkpoint()
                _emit_owned(
                    db,
                    run_id,
                    token,
                    "evidence_investigator",
                    82 if settings.enable_character_consistency else 78,
                    (
                        "证据调查已完成受控检索"
                        if investigator_diagnostics.get("outcome") == "completed"
                        else "证据调查已安全跳过或降级"
                    ),
                )

                accepted_candidates = 0
                added_issues = 0
                if (
                    investigator_runtime_result is not None
                    and investigator_runtime_result.applied
                    and investigator_runtime_result.promotion is not None
                ):
                    promotion = investigator_runtime_result.promotion
                    try:
                        promoted_directives = list(promotion.directives)
                        promoted_issues = list(promotion.issues)
                        promoted_provenance = build_result_provenance(
                            promoted_directives,
                            promoted_issues,
                            documents,
                        )
                        # Compute every replacement before mutating the
                        # PipelineResult. The reviewer below can therefore see
                        # the complete promoted issue set, or the exact
                        # baseline—never a partially applied candidate.
                        promoted_diagnostics = dict(result.diagnostics)
                        promoted_diagnostics["provenance"] = promoted_provenance
                        promoted_diagnostics[
                            "evidence_investigator"
                        ] = investigator_diagnostics
                        accepted_candidates = promotion.accepted_candidates
                        added_issues = len(promotion.added_issues)
                    except (AnalysisCancelled, WorkerLeaseLost, AnalysisDeadlineExceeded):
                        raise
                    except Exception:
                        investigator_diagnostics.update(
                            {
                                "outcome": "degraded",
                                "reason_code": "promotion_failed",
                                "promotion": None,
                            }
                        )
                    else:
                        result.directives = promoted_directives
                        result.issues = promoted_issues
                        result.diagnostics = promoted_diagnostics

                result.diagnostics[
                    "evidence_investigator"
                ] = investigator_diagnostics
                result.prompt_tokens += investigator_usage.prompt_tokens
                result.completion_tokens += (
                    investigator_usage.completion_tokens
                )
                checkpoint()
                _emit_owned(
                    db,
                    run_id,
                    token,
                    "evidence_investigator",
                    85 if settings.enable_character_consistency else 81,
                    (
                        f"确定性复核接受 {accepted_candidates} 条候选，新增 "
                        f"{added_issues} 条问题"
                        if accepted_candidates
                        else "确定性复核未追加问题，基线结果保持原样"
                    ),
                )
                checkpoint()

            _enforce_draft_issue_boundary(
                result,
                batch_mode=(run.batch_mode if run is not None else "full_review"),
                input_metadata=input_metadata,
                documents=documents,
            )
            if run is not None and run.batch_mode == "draft_review":
                draft_target_ids = {
                    str(row.get("document_id"))
                    for row in input_metadata
                    if row.get("batch_role") == "target"
                }
                character_review_clues = tuple(
                    clue for clue in character_review_clues
                    if any(
                        span.document_id in draft_target_ids
                        for span in clue.evidence
                    )
                )
            confirmed_trait_evidence_by_candidate = (
                _character_review_snapshot_evidence_index(
                    db, run_id,
                    excluded_revisions=frozenset(
                        (row["document_id"], row["document_version"], row["content_sha256"])
                        for row in structured_exclusions
                    ),
                )
                if character_review_clues else {}
            )
            character_review_clues, rejected_review_clues = (
                _verified_character_review_clues(
                    character_review_clues,
                    documents,
                    confirmed_trait_evidence_by_candidate=(
                        confirmed_trait_evidence_by_candidate
                    ),
                )
            )
            result.diagnostics["character_review_clues"] = {
                "stored": len(character_review_clues),
                "rejected_unbound": rejected_review_clues,
            }

            if settings.enable_issue_evidence_review:
                checkpoint()
                _emit_owned(
                    db,
                    run_id,
                    token,
                    "evidence_review",
                    (
                        86
                        if settings.enable_character_consistency
                        and settings.enable_evidence_investigator
                        else 82
                    ),
                    "正在用冻结版本的检索证据复核规则问题",
                )
                try:
                    if frozen_bundle is None:
                        raise ValueError("review snapshot bundle unavailable")
                    review_result = IssueEvidenceReviewer(
                        session_factory=SessionLocal,
                        settings=settings,
                        checkpoint=lambda: checkpoint(),
                        usage_accounting=issue_review_usage.record,
                    ).review(
                        documents=frozen_bundle.evidence_documents,
                        issues=tuple(result.issues),
                        remaining_run_tokens=max(
                            0,
                            settings.per_run_token_budget
                            - pipeline_budget_debit
                            - historical_charged_tokens
                            - character_charged_tokens
                            - investigator_usage.charged_tokens,
                        ),
                    )
                except (AnalysisCancelled, WorkerLeaseLost, AnalysisDeadlineExceeded):
                    raise
                except Exception:
                    # The reviewer is an optional annotation path.  Its own
                    # unexpected defect must be explicit, content-free and
                    # unable to erase the deterministic report.
                    review_result = failed_issue_evidence_review()
                result.diagnostics["ai_evidence_review"] = review_result.diagnostics
                completed_usage = issue_review_usage.safe_dict(
                    terminal_status="completed"
                )
                if completed_usage is not None:
                    result.diagnostics["ai_evidence_review"][
                        "usage_accounting"
                    ] = completed_usage
                    result.prompt_tokens += issue_review_usage.prompt_tokens
                    result.completion_tokens += issue_review_usage.completion_tokens
                else:
                    # Compatibility for injected legacy/test reviewers that do
                    # not expose the immediate accounting callback.
                    result.prompt_tokens += review_result.prompt_tokens
                    result.completion_tokens += review_result.completion_tokens
                checkpoint()
                _emit_owned(
                    db,
                    run_id,
                    token,
                    "evidence_review",
                    (
                        90
                        if settings.enable_character_consistency
                        and settings.enable_evidence_investigator
                        else 88
                    ),
                    (
                        f"证据复核已注释 {len(review_result.annotations)} 条规则问题"
                        if review_result.annotations
                        else "证据复核未生成注释，规则问题保持原样"
                    ),
                )
                checkpoint()
            current_optional_usage = _merge_usage_accounting(
                character_usage,
                _merge_usage_accounting(
                    investigator_usage.safe_dict(terminal_status="completed"),
                    issue_review_usage.safe_dict(terminal_status="completed"),
                    terminal_status="completed",
                ),
                terminal_status="completed",
            )
            cumulative_usage = _merge_usage_accounting(
                previous_usage,
                current_optional_usage,
                terminal_status="completed",
            )
            if cumulative_usage is not None:
                result.diagnostics["usage_accounting"] = cumulative_usage
                if previous_usage is not None:
                    result.prompt_tokens += int(previous_usage["prompt_tokens"])
                    result.completion_tokens += int(
                        previous_usage["completion_tokens"]
                    )
            checkpoint()
            report_started = perf_counter()
            record_rows = [AnalysisRecordRow(
                id=str(uuid4()), run_id=run_id, kind=directive.kind,
                attrs=directive.attrs, evidence=directive.evidence.model_dump(),
            ) for directive in result.directives]
            state_refs = semantic_state_storage_payload(
                db, run=run, records=record_rows, directives=result.directives,
            )
            result.diagnostics.pop(SEMANTIC_STATE_REFS_KEY, None)
            if state_refs is not None:
                result.diagnostics[SEMANTIC_STATE_REFS_KEY] = state_refs
            wording_refs = tentative_source_wording_storage_payload(
                db, run=run, records=record_rows, state_refs=state_refs,
            )
            result.diagnostics.pop(TENTATIVE_SOURCE_WORDING_REFS_KEY, None)
            if wording_refs is not None:
                result.diagnostics[TENTATIVE_SOURCE_WORDING_REFS_KEY] = wording_refs
            time_scope_refs = time_scope_storage_payload(
                db, run=run, records=record_rows, directives=result.directives,
            )
            result.diagnostics.pop(TIME_SCOPE_REFS_KEY, None)
            if time_scope_refs is not None:
                result.diagnostics[TIME_SCOPE_REFS_KEY] = time_scope_refs
            db.execute(delete(IssueRow).where(IssueRow.run_id == run_id))
            db.execute(
                delete(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)
            )
            if not rules_only:
                db.execute(
                    delete(AnalysisDiagnosticRow).where(
                        AnalysisDiagnosticRow.run_id == run_id
                    )
                )
            db.add_all(record_rows)
            for issue in result.issues:
                extra = dict(issue.metadata)
                if review_result is not None:
                    annotation = review_result.annotations.get(str(issue.id))
                    if annotation is not None:
                        extra["ai_evidence_review"] = annotation
                db.add(
                    IssueRow(
                        run_id=run_id,
                        report_class="formal",
                        category=issue.category.value,
                        severity=issue.severity.value,
                        confidence=issue.confidence,
                        title=issue.title,
                        explanation=issue.explanation,
                        evidence=[span.model_dump() for span in issue.evidence],
                        suggestion=issue.suggestion,
                        extra=extra,
                    )
                )
            for clue in character_review_clues:
                db.add(
                    IssueRow(
                        run_id=run_id,
                        report_class="review_clue",
                        category=clue.category.value,
                        severity=clue.severity.value,
                        confidence=clue.confidence,
                        title=clue.title,
                        explanation=clue.explanation,
                        evidence=[span.model_dump() for span in clue.evidence],
                        suggestion=clue.suggestion,
                        extra=dict(clue.metadata),
                    )
                )

            timings = result.diagnostics.setdefault("timings", {})
            timings["report_ms"] = round(
                float(timings.get("report_ms", 0))
                + (perf_counter() - report_started) * 1000,
                3,
            )
            timings["total_ms"] = round(
                (perf_counter() - service_started) * 1000, 3
            )
            mode, partial_fallback = analysis_mode(result)
            result.diagnostics.setdefault("model", {}).update(
                {
                    "used": result.model_used,
                    "partial_fallback": partial_fallback,
                    "mode": mode,
                }
            )
            result.diagnostics["input_snapshot"] = {
                "immutable": True,
                "documents": frozen_metadata,
                "narrative_context_snapshot_sha256": payload_sha256(
                    [
                        {
                            "document_id": row["document_id"],
                            "narrative_context_sha256": row[
                                "narrative_context_sha256"
                            ],
                            "ordinal": row["ordinal"],
                        }
                        for row in frozen_metadata
                    ]
                ),
                **run_trait_snapshot_metadata(db, run_id),
            }
            # The worker includes this run's authorized protocol selection;
            # health has no run context and describes deployment defaults.
            if rules_only:
                result.diagnostics["rules_only_execution"] = {
                    "profile": RULES_ONLY_EXECUTION,
                    "model_requested": False,
                }
            else:
                result.diagnostics["runtime_provenance"] = safe_runtime_provenance(
                    character_stage_settings
                )
            persisted_diagnostics = dict(result.diagnostics)
            character_diagnostics = persisted_diagnostics.get("character_consistency")
            if (
                character_diagnostics is character_stage_result.diagnostics
                and character_diagnostics.get("outcome") in {"partial", "degraded"}
                and character_diagnostics.get("material_coverage") == "partial"
                and character_stage_result.provisional_draft_clues
            ):
                persisted_diagnostics[PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY] = {
                    "items": [
                        clue.model_dump(mode="json")
                        for clue in character_stage_result.provisional_draft_clues
                    ],
                    "truncated": (
                        character_stage_result.provisional_draft_clues_truncated
                    ),
                }
            db.add(AnalysisDiagnosticRow(
                run_id=run_id, payload=persisted_diagnostics
            ))
            cost = 0 if rules_only else configured_cost_usd(
                result.prompt_tokens, result.completion_tokens, get_settings()
            )
            if execution_deadline is not None:
                execution_deadline.checkpoint()
            rules_only_completion = (
                AnalysisRunRow.provider_config_id.is_(None), AnalysisRunRow.prompt_tokens == 0,
                AnalysisRunRow.completion_tokens == 0, AnalysisRunRow.estimated_cost_usd == 0,
            ) if rules_only else ()
            completed = db.execute(
                update(AnalysisRunRow)
                .where(
                    AnalysisRunRow.id == run_id,
                    AnalysisRunRow.status == "running",
                    AnalysisRunRow.cancel_requested.is_(False),
                    _owned_run_clause(run_id, token),
                    *rules_only_completion,
                )
                .values(
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    estimated_cost_usd=cost if cost is not None else 0,
                    status="completed",
                    completed_at=utc_now_naive(),
                )
            ).rowcount
            if completed != 1:
                db.rollback()
                checkpoint()
                if rules_only:
                    raise RulesOnlyReviewUnavailable()
                raise WorkerLeaseLost("run could not be completed by this worker")

            # Comparison depends on the final diagnostics and on the guarded
            # completed transition above. A matcher defect must not discard a
            # valid analysis, but it must also never leave a completed recheck
            # looking silently pending: roll back its savepoint and persist an
            # explicit all-unverifiable comparison instead.
            if not rules_only:
                try:
                    with db.begin_nested():
                        materialize_run_comparison(db, run_id)
                except Exception:
                    with db.begin_nested():
                        mark_comparison_unverifiable(db, run_id)

            last_progress = db.scalar(
                select(func.max(RunEventRow.progress)).where(
                    RunEventRow.run_id == run_id
                )
            ) or 0
            if result.warnings:
                db.add(
                    RunEventRow(
                        run_id=run_id,
                        stage="warning",
                        progress=max(last_progress, 90),
                        message="；".join(result.warnings[:5]),
                    )
                )
                last_progress = max(last_progress, 90)
            db.add(
                RunEventRow(
                    run_id=run_id,
                    stage="extract",
                    progress=max(last_progress, 92),
                    message=f"本次使用{mode}，保存 {len(result.directives)} 条记录",
                )
            )
            db.add(
                RunEventRow(
                    run_id=run_id,
                    stage="completed",
                    progress=100,
                    message="证据化报告生成完成",
                )
            )
            db.execute(
                update(AnalysisRunExecutionRow)
                .where(
                    AnalysisRunExecutionRow.run_id == run_id,
                    AnalysisRunExecutionRow.worker_token == token,
                )
                .values(worker_token=None, lease_expires_at=None)
            )
            if execution_deadline is not None:
                execution_deadline.checkpoint()
            db.commit()
    except AnalysisCancelled:
        interrupted_usage = None if rules_only else _combined_interrupted_usage(
            pipeline,
            investigator_usage,
            issue_review_usage,
            terminal_status="cancelled",
            character_usage=character_usage_tracker,
        )
        _finalize_terminal(
            run_id,
            token,
            "cancelled",
            error=None,
            message="任务已按取消请求停止",
            interrupted_usage=interrupted_usage,
            preserve_diagnostics=rules_only,
        )
    except WorkerLeaseHeartbeatError:
        if raise_on_failure:
            raise
        return
    except WorkerLeaseLost:
        return
    except Exception as exc:
        try:
            _checkpoint(run_id, token, heartbeat)
        except AnalysisCancelled:
            interrupted_usage = None if rules_only else _combined_interrupted_usage(
                pipeline,
                investigator_usage,
                issue_review_usage,
                terminal_status="cancelled",
                character_usage=character_usage_tracker,
            )
            _finalize_terminal(
                run_id,
                token,
                "cancelled",
                error=None,
                message="任务已按取消请求停止",
                interrupted_usage=interrupted_usage,
                preserve_diagnostics=rules_only,
            )
            return
        except WorkerLeaseHeartbeatError:
            # A provider error can race with a renewal database failure.  Do
            # not collapse that observable coordination failure into the
            # ordinary ownership-loss path used for a legitimate takeover.
            if raise_on_failure:
                raise
            return
        except WorkerLeaseLost:
            return
        timed_out = isinstance(exc, AnalysisDeadlineExceeded) or (
            execution_deadline is not None and execution_deadline.remaining_seconds() <= 0
        )
        public_error = ANALYSIS_TIMEOUT_ERROR if timed_out else safe_analysis_error(exc)
        if rules_only:
            # Stop without auto-retry or lowering the contract, even if an old
            # attempt left corrupt or positive usage/accounting fields.
            if not _finalize_terminal(
                run_id, token, "failed", error=public_error, message=public_error,
                preserve_diagnostics=True,
            ):
                try:
                    _checkpoint(run_id, token, heartbeat)
                except AnalysisCancelled:
                    _finalize_terminal(
                        run_id, token, "cancelled", error=None,
                        message="任务已按取消请求停止", preserve_diagnostics=True,
                    )
                except WorkerLeaseLost:
                    pass
            return
        if finalize_failure or timed_out:
            interrupted_usage = _combined_interrupted_usage(
                None if timed_out and completed_pipeline_usage is not None else pipeline,
                investigator_usage,
                issue_review_usage,
                terminal_status="failed",
                character_usage=character_usage_tracker,
            )
            if timed_out and completed_pipeline_usage is not None:
                # Pipeline totals already include its Agent; add optional usage once.
                interrupted_usage = _merge_usage_accounting(
                    completed_pipeline_usage,
                    interrupted_usage, terminal_status="failed",
                )
            _finalize_terminal(
                run_id,
                token,
                "failed",
                error=public_error,
                message=public_error if (timed_out or isinstance(exc, ReviewInputFormatUnavailable))
                else "分析失败，可调用重试接口恢复",
                interrupted_usage=interrupted_usage,
                structured_input_exclusions=(
                    structured_exclusions if format_plan is not None and isinstance(exc, ReviewInputFormatUnavailable)
                    else None
                ),
            )
        else:
            interrupted_usage = _combined_interrupted_usage(
                pipeline,
                investigator_usage,
                issue_review_usage,
                terminal_status="running",
                character_usage=character_usage_tracker,
            )
            _release_failed_attempt(
                run_id,
                token,
                public_error,
                interrupted_usage=interrupted_usage,
            )
        if timed_out:
            return
        if raise_on_failure:
            raise
    finally:
        heartbeat.stop()
