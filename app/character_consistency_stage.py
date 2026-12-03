from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Any, Callable, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .aliases import build_alias_map
from .character_draft_actor_review import (
    CONTEXT_SECRET_OR_URL as _CONTEXT_SECRET_OR_URL,
    valid_habit_contexts,
)
from .character_drift import (
    CHARACTER_REVIEW_POLICY_VERSION,
    CHARACTER_REVIEW_SCHEMA_VERSION,
    CHARACTER_REVIEWED_EVENTS_SCHEMA_VERSION,
    CharacterConsistencyReviewer,
    CharacterDriftCase,
    CharacterReviewResult,
    ConfirmedTraitSnapshot,
    PreparedCharacterDrift,
    SupportEvidence,
    _evidence_rows,
    _normalized_evidence_text,
    habit_prior_scene_for_observation,
    with_habit_prior_scenes,
    validated_prior_scene_checks,
    _validate_decision,
    prepare_character_drift,
    promote_character_drift,
    validated_reviewed_events,
    target_focus_review_receipt,
    with_target_focus,
)
from .character_target_focus import TARGET_FOCUS_POLICY_V1, TARGET_FOCUS_REVIEW_KEY, build_target_focus
from .character_material_coverage import MATERIAL_REVIEW_KEY, MaterialGapLedger
from .character_claim_resolution import CLAIM_RESOLUTION_KEY, ClaimResolutionManager
from .character_habit_scope_review import habit_scope_windows, review_habit_scope
from .character_habit_scope_review_v2 import habit_scope_windows_v2, review_habit_scope_v2
from .character_explanation_review import (
    ExplanationBaselineSummary,
    ExplanationCandidate,
    ExplanationObservationSummary,
    run_character_explanation_review,
)
from .character_explanation_assertions import (
    EXPLANATION_ASSERTION_REFS_KEY, MAX_ASSERTION_RECEIPTS,
    GROWTH_DIRECTION_REFS_KEY, MAX_GROWTH_DIRECTION_RECEIPTS,
    assertion_receipt_payload, growth_direction_receipt_payload, valid_assertion_binding,
)
from .character_habit_prior_scene_storage import (
    HABIT_PRIOR_SCENE_REFS_KEY, MAX_HABIT_PRIOR_SCENE_REFS, habit_prior_scene_receipt_payload,
)
from .config import CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1, CHARACTER_GROWTH_DIRECTION_POLICY_V1, HABIT_PRIOR_SCENE_POLICY_V1
from .character_scope_failure import ScopeProviderFailureSeriesV1
from .character_verification_trace import MAX_VERIFICATION_TRACE_CHUNKS, verification_trace_chunk
from .character_scope_review import (
    SCOPE_REVIEW_BASIS_INVALID_SUBTYPES,
    SCOPE_REVIEW_SLOT_CONFLICT_KINDS,
    ScopeReviewSourceIdentity,
    ScopeSlotComparisonsV1,
)
from .character_history_semantic_review import HistoryReviewSourceIdentity
from .character_trait_extraction import (
    habit_certificate_matches_contexts,
    MAX_CHARACTER_SIGNAL_BASELINE_HINT_CHARS,
    MAX_CHARACTER_SIGNAL_SERVER_CONTEXT_CHARS,
    MAX_TARGETED_CHARACTER_SIGNAL_CANDIDATE_LINES,
    BaselineSignalTraceV1,
    CharacterSignal,
    CharacterSignalChunk,
    CharacterDimension,
    CharacterSignalExtractor,
    CharacterSignalFailureDiagnosticsV1,
    CharacterSignalTarget,
    DraftSignalTraceV1,
    PendingTraitCandidate,
    SupportTraceV1,
    TARGET_BOUND_SLOT_CONFLICT_KINDS,
    _draft_axes_may_match,
    _draft_preference_proves_direct,
    _matching_target as _extractor_matching_target,
    build_pending_trait_candidates,
    draft_actor_review_evidence_range,
    draft_preference_context_is_relevant,
    draft_preference_context_requires_review,
    is_unsafe_target_actor_literal,
    preference_modifier_bridge,
    safe_pronoun_evidence_range,
    scoped_axis_object_identity,
    stable_trait_identity,
    target_bound_signal_matches_frozen_baseline,
    trait_keys_compatible,
    _RawCharacterSignal,
    _character_attribution_supported,
    _statement_supported,
)
from .character_traits import (
    TraitCandidateInput,
    TraitEvidenceInput,
    normalize_character_key,
    upsert_character_trait_candidate,
)
from .character_observations import (
    CharacterObservationRecorder,
    MatchReason,
    ObservationMatchDecision,
    ObservationRecordingCoverage,
    ValidatedCharacterObservation,
)
from .character_support_bindings import TraitSupportRef
from .chunking import chunk_character_profile_document, chunk_document
from .config import HABIT_SCOPE_POLICY_V2, Settings, get_settings
from .db import (
    AnalysisRunCharacterTraitInputRow,
    AnalysisRunInputRow,
)
from .domain import ConsistencyIssue, EvidenceSpan, IssueCategory, Severity
from .narrative_context import (
    NarrativeScopeV1,
    classify_character_source_kind,
    payload_sha256,
    scope_relation,
)
from .pipeline import DocumentInput


CHARACTER_CONSISTENCY_CHECKER_VERSION = "character-consistency-stage-v5"
PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY = "_provisional_draft_clues_v1"
_SUGGESTION = "请核对是否存在尚未记录的成长、伪装或情境依据"
_BRIDGE_PATTERN = re.compile(
    r"成长|训练|逐渐|渐渐|变得|学会|克服|改变|转变|经历.{0,24}(?:后|之后)|"
    r"受到.{0,24}影响"
)
_EXCEPTION_PATTERN = re.compile(
    r"伪装|假装|佯装|撒谎|说谎|演戏|潜伏|梦境|梦中|幻觉|"
    r"被操控|受到控制"
)
_NEGATED_OR_UNCERTAIN = re.compile(
    r"没有|并未|未曾|从未|尚未|尚无|未发布|未发生|未形成|不存在|不是|并非|毫无|无任何|没提到|未提到|"
    r"没有提到|未说明|可能|也许|或许|疑似|似乎|假如|如果|是否|"
    r"不能|不得|不会|不再|不曾|无法|难以|禁止|否认|拒绝|没|"
    r"不(?:会|能|再|曾|是|愿|想|肯|要|可|应|得)?(?:进行|发生|存在|选择)?"
    r"(?:伪装|假装|佯装|撒谎|说谎|演戏|成长|训练|改变|转变|变得|学会)"
)
_CONDITIONAL_OR_RULE = re.compile(
    r"除非|倘若|假设|前提是|仅当|仅在|只有.{0,16}才|只在|"
    r"只要|一旦|(?:^|[，,。；;：:\s])若|"
    r"若(?:在|有|被|遇|需|要|能|可|将|启动|完成|接受)|"
    r"规则(?:规定|说明|要求)?|按照规则|依据规则|"
    r"规定中|条款|守则|可能|也许|或许|疑似|似乎|如果|假如"
)
_TEMPORARY_CHARACTER_STATE_OR_BEHAVIOR = re.compile(
    r"(?:临时|暂时)(?:地)?(?:"
    r"表现|显得|变得|处于|伪装|假装|装作|扮作|扮演|"
    r"担任|充当|保持|改变|改用|隐藏|隐瞒|回避|沉默|失语|"
    r"失忆|昏迷|失控|受伤|生病|离开|停留|拒绝|接受|喜欢|"
    r"讨厌|信任|敌对|合作|服从)"
)
_MEDICAL_NONFACTUAL = re.compile(
    r"如果|假如|若(?:在|有|被|遇|需|要|能|可|将)|假设|除非|"
    r"可能|也许|或许|疑似|似乎|据说|传闻|"
    r"没有|并未|未曾|从未|不曾|尚未|未执行|"
    r"计划|打算|准备|应该|应当|将会|拒绝照做|"
    r"规则|守则|条款|[？?「」『』“”]"
)
_MEDICAL_CONTEXT = re.compile(
    r"(?:医师|医生|大夫).{0,120}(?:热|辛辣|辣)"
)
_RETROSPECTIVE_NONFACTUAL = re.compile(
    r"排练|演练|戏本|剧本|台词|假装|梦境|梦中|据说|传闻|"
    r"并未(?:说|表示|发言|承认)|没有(?:说|表示|发言|承认)|"
    r"准备(?:说|表示|发言)|打算(?:说|表示|发言)|计划(?:说|表示|发言)"
)
_HARMFUL_COMPLIANCE_NONFACTUAL = re.compile(
    r"如果|假如|若(?:在|有|被|遇|需|要|能|可|将)|假设|除非|"
    r"可能|也许|或许|疑似|似乎|据说|传闻|排练|演练|"
    r"戏本|剧本|台词|假装|梦境|梦中|"
    r"并未照办|没有照办|未曾照办|并未服从|没有服从|未曾服从|"
    r"没有(?:造成|导致|伤到|伤害)|并未(?:造成|导致|伤到|伤害)|"
    r"(?:没有|并未|未曾).{0,20}(?:被迫转移|受伤|被抬走|死亡|伤亡)"
)
_GENERIC_OTHER_ACTOR_OR_OBSERVER = re.compile(
    r"看见|看到|看着|目睹|见到|见证|听见|听说|听到|听闻|"
    r"发现|观察|察觉|获悉|得知|知道|旁观|围观|在场|在旁|身旁|旁边|"
    r"认为|觉得|声称|宣称|说(?!谎)|介绍|记下|记录|提醒|支持|"
    r"命令|要求|指示|迫使|让|使|叫|请|教|指导|帮助|协助|"
    r"陪同|带着|牵着|替|把|和|与|同|跟|及|、|"
    r"(?:的)?(?:同伴|伙伴|朋友|助手|学生|师父|队员|其他人|另一人|别人)|"
    r"被.{0,16}(?:要求|命令|迫使|劝|使)"
)
_GENERIC_OBJECT_PREFIX = re.compile(
    r"(?:看见|目睹|见到|听见|听说|发现|观察|命令|要求|指示|"
    r"迫使|让|使|叫|请|教|指导|帮助|协助|陪同|带着|牵着|替)$"
)
_GENERIC_SELF_ACTION_LEAD = re.compile(
    r"^(?:的确|确实|曾经|曾|已经|正在|始终|一直|逐渐|渐渐|"
    r"暂时|临时|当时|随后|主动|自愿|独自|亲自|因|经|受|"
    r"完成|参加|接受|遭遇|克服|改变|变得|学会|训练|"
    r"伪装|假装|佯装|撒谎|说谎|演戏|潜伏|梦中|失忆|"
    r"昏迷|失控|回避|拒绝|被操控|被控制)"
)
_UNPUBLISHED_GROWTH_CLAIM = re.compile(
    r"(?:尚未|尚无|并未|没有|未曾|未)(?:发布|记录|发生|形成|出现)"
    r".{0,120}(?:成长|改变|转变|训练)"
)
_MAX_CONFIRMED_TRAITS_IN_SERVER_CONTEXT = 12
_MAX_CASE_TRACE_OBSERVATION_REFS = 12
_MAX_CASE_TRACE_CITATION_REFS = 8
_MAX_CASE_TRACE_LINE = 10_000_000
_CASE_TRACE_CITATION_HANDLE = re.compile(r"^[BCGXP][0-9]{2}$")
_CASE_MATERIAL_PARTIAL_REASONS = frozenset(
    {
        "case_baseline_context_incomplete",
        "case_comparison_identity_unavailable",
        "case_draft_package_incomplete",
        "case_observation_direction_ambiguous",
        "case_observation_limit",
        "case_observation_source_unavailable",
        "case_release_unknown",
        "case_relevant_draft_release_unknown",
        "case_relevant_draft_scope_unknown",
        "case_scope_unknown",
        "draft_preference_coverage_incomplete",
        "targeted_candidate_lines_truncated",
        "targeted_package_incomplete",
        "semantic_binding_unresolved",
        "targeted_signal_binding_incomplete",
        "targeted_target_limit",
        "targeted_token_budget",
    }
)
_MAX_ACCEPTED_DRAFT_OBSERVATION_REFS = 64
_MAX_PROVISIONAL_DRAFT_CLUES = 64
_MAX_PROVISIONAL_CLUE_SPAN_LINES = 32
_MAX_PROVISIONAL_LINE_PEERS = 64
_MAX_TOKEN_ADMISSION_EVENTS = 24
_MAX_EVIDENCE_MISMATCH_CHUNKS = 128
_MAX_SUPPORT_TRACE_CHUNKS = 128
_MAX_DRAFT_TRACE_CHUNKS = 128
_MAX_BASELINE_TRACE_CHUNKS = 128
_DRAFT_TRACE_PHASES = frozenset({
    "primary_extraction", "targeted_recall", "targeted_verification",
})
_SAFE_SIGNAL_OUTCOMES = frozenset(
    {"disabled", "completed", "partial", "degraded", "skipped"}
)
_EVIDENCE_MISMATCH_KINDS = frozenset(
    {
        "presentation_difference", "unique_other_line", "multiline_omission",
        "source_excerpt", "other",
    }
)
_CORE_LABEL_SCOPE_KINDS = frozenset(
    {
        "selected_other_assertion", "selected_literal_unbound",
        "anchor_unresolved", "other",
    }
)


def _safe_target_bound_slot_conflict_counts(
    raw_counts: object,
    raw_reasons: object,
) -> dict[str, int] | None:
    """Validate a content-free evaluator histogram before publication.

    One failed decision can carry several independent slot conflicts, so the
    histogram total is bounded between the number of ``slot_conflict``
    decisions and that count multiplied by the fixed enum width.  No unknown
    key, boolean-as-integer, partial histogram, or unbounded count is exposed.
    """

    if not isinstance(raw_counts, dict) or not isinstance(raw_reasons, dict):
        return None
    conflict_total = raw_reasons.get("target_bound_slot_conflict", 0)
    if (
        type(conflict_total) is not int
        or not 0 <= conflict_total <= 1_000_000
        or not set(raw_counts) <= TARGET_BOUND_SLOT_CONFLICT_KINDS
    ):
        return None
    if not raw_counts:
        return {} if conflict_total == 0 else None
    if conflict_total == 0 or not all(
        type(value) is int and 0 < value <= conflict_total
        for value in raw_counts.values()
    ):
        return None
    classified_total = sum(raw_counts.values())
    if not (
        conflict_total <= classified_total
        <= conflict_total * len(TARGET_BOUND_SLOT_CONFLICT_KINDS)
    ):
        return None
    return dict(sorted(raw_counts.items()))


_SAFE_DOCUMENT_ROLES = frozenset(
    {"chapter", "canon", "character_profile", "reference"}
)
_OBJECT_BEARING_TRAIT_DIMENSIONS = frozenset(
    {
        "preference",
        "value",
        "relationship_attitude",
        "motivation_goal",
        "behavior_boundary",
        "current_state",
    }
)
_CONTEXT_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class _ChatProvider(Protocol):
    def complete(self, system: str, user: str): ...


class ProvisionalDraftClue(BaseModel):
    """A bounded source-bound suggestion, never an accepted observation."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: str = Field(pattern=r"^pc_[a-f0-9]{32}$")
    input_id: str = Field(min_length=1, max_length=200)
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    document_id: str = Field(min_length=1, max_length=200)
    document_version: int = Field(ge=1, strict=True)
    document_name: str = Field(min_length=1, max_length=255)
    line_start: int = Field(ge=1, le=10_000_000, strict=True)
    line_end: int = Field(ge=1, le=10_000_000, strict=True)
    evidence: str = Field(min_length=1, max_length=2_000)
    character: str = Field(min_length=1, max_length=64)
    dimension: CharacterDimension
    proposed_statement: str = Field(min_length=2, max_length=300)
    reason: Literal["partial_model_package"]


class ProvisionalCluesUnavailable(ValueError):
    """The saved clue set no longer matches the immutable run input."""


class CharacterConsistencyStageResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Only a final, evidence-bound conflict enters the formal issue pipeline.
    issues: tuple[ConsistencyIssue, ...] = ()
    review_clues: tuple[ConsistencyIssue, ...] = Field(default=(), exclude=True)
    diagnostics: dict[str, Any]
    # Contentful review suggestions are persisted separately from diagnostics.
    provisional_draft_clues: tuple[ProvisionalDraftClue, ...] = Field(
        default=(), exclude=True
    )
    provisional_draft_clues_truncated: bool = Field(default=False, exclude=True)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    charged_tokens: int = Field(default=0, ge=0)
    model_used: bool = False

    def usage_accounting(self, *, terminal_status: str) -> dict[str, Any] | None:
        logical_calls = self.diagnostics.get("usage", {}).get("attempted_calls")
        if type(logical_calls) is not int or logical_calls <= 0:
            return None
        return {
            "completeness": "completed_calls",
            "scope": "character_consistency",
            "terminal_status": terminal_status,
            "logical_calls": logical_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "charged_tokens": max(
                self.charged_tokens,
                self.prompt_tokens + self.completion_tokens,
            ),
            "charged_token_semantics": "heuristic_or_reported_internal_debit",
            "provider_calls": None,
        }


@dataclass(frozen=True, slots=True)
class _FrozenDocument:
    input_id: str
    document: DocumentInput
    document_version: int
    content_sha256: str
    ordinal: int
    source_kind: str | None
    source_reason: str
    scope: NarrativeScopeV1 | None
    resolution_state: str
    publication_status: str
    authority_tier: str


@dataclass(frozen=True, slots=True)
class _ExplanationWindowSpec:
    """Server-owned frozen source window offered to semantic relation review."""

    source_kind: str
    publication_status: str
    authority_tier: str
    resolution_state: str
    source_ordinal: int
    eligible_draft_document_ids: tuple[str, ...]
    evidence: EvidenceSpan
    promotion_cap: Literal["definitive", "possible_only", "assertion_bound"] = "definitive"
    compound_observation_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _ExplanationWindowCoverage:
    """Separate hard source gaps from line-level compound observation debt.

    Legacy compound C lines are removed as one provenance unit. Unlike
    a missing/cropped source range, however, that structural debt can later be
    closed by independently cited, non-overlapping semantic G/X evidence for
    every observation in the case. The assertion policy can instead review
    the full shared source and bind distinct semantic fragments within it.
    """

    hard_incomplete: bool = False
    compound_observation_ids: tuple[str, ...] = ()

    @property
    def incomplete(self) -> bool:
        return self.hard_incomplete or bool(self.compound_observation_ids)


BaselineEntry = tuple[
    AnalysisRunCharacterTraitInputRow,
    ConfirmedTraitSnapshot,
    NarrativeScopeV1,
    str,
]


@dataclass(frozen=True, slots=True)
class ObservationMatchAssessment:
    """The legacy tri-state identity result, with its actual decision path."""

    result: bool | None
    reason_code: MatchReason
    match_method: str | None = None


class _ObservationJournal:
    """Keep admitted identities before aliases or comparison-time rewrites.

    Only actual branches add decisions. Unvisited pairs remain explicitly
    unevaluated, including when an exception interrupts the stage.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.sources: dict[str, _FrozenDocument] = {}
        self.baselines: dict[str, BaselineEntry] = {}
        self.baseline_total = 0
        self.excluded: dict[str, MatchReason] = {}
        self.observations: dict[str, CharacterSignal] = {}
        self.resolved: dict[str, str] = {}
        self.decisions: dict[str, dict[str | None, ObservationMatchDecision]] = defaultdict(dict)
        self.incomplete = False

    def capture(self, signal: CharacterSignal) -> None:
        if self.enabled and signal.source_kind == "draft":
            self.observations.setdefault(signal.id, signal)

    def exclude(self, entry: BaselineEntry, reason: MatchReason) -> None:
        if self.enabled:
            self.excluded.setdefault(entry[0].id, reason)

    def decide(
        self, observation: CharacterSignal, entry: BaselineEntry | None,
        reason: MatchReason, *, status: str = "not_matched",
        assessment: ObservationMatchAssessment | None = None,
    ) -> None:
        if not self.enabled:
            return
        baseline_id = entry[0].id if entry is not None else None
        self.decisions[observation.id][baseline_id] = ObservationMatchDecision(
            baseline_input_id=baseline_id, status=status, reason_code=reason,
            identity_match=assessment.result if assessment else None,
            match_method=assessment.match_method if assessment else None,
        )

    def resolve(self, observation: CharacterSignal, keys: tuple[str, ...]) -> None:
        if not self.enabled:
            return
        if len(keys) != 1:
            reason: MatchReason = (
                "ambiguous_character_alias" if keys else "unmatched_character_alias"
            )
            for entry in self.baselines.values():
                if entry[0].id in self.excluded:
                    continue
                self.decide(observation, entry, reason, status="unresolved")
            if not self.baselines:
                self.decide(observation, None, reason, status="unresolved")
            return
        self.resolved[observation.id] = keys[0]
        for entry in self.baselines.values():
            if entry[0].id in self.excluded:
                continue
            if entry[3] != keys[0]:
                self.decide(observation, entry, "character_mismatch")

    def coverage(self) -> ObservationRecordingCoverage:
        summarized = {
            key: reason for key, reason in self.excluded.items()
            if key not in self.baselines
        }
        return ObservationRecordingCoverage(
            baseline_not_evaluated_count=max(
                0, self.baseline_total - len(self.baselines) - len(summarized),
            ),
            excluded_baseline_counts=dict(Counter(summarized.values())),
        )

    def snapshots(self) -> tuple[ValidatedCharacterObservation, ...]:
        result = []
        for signal in self.observations.values():
            decisions = dict(self.decisions[signal.id])
            for baseline_id, entry in self.baselines.items():
                if baseline_id not in decisions:
                    reason = self.excluded.get(baseline_id, "baseline_not_evaluated")
                    decisions[baseline_id] = ObservationMatchDecision(
                        baseline_input_id=baseline_id,
                        status="unresolved" if reason == "baseline_not_evaluated" else "not_matched",
                        reason_code=reason,
                    )
            if not decisions:
                decisions[None] = ObservationMatchDecision(
                    status="unresolved", reason_code=(
                        "baseline_not_evaluated" if self.baseline_total
                        else "no_confirmed_baseline"
                    ),
                )
            source = self.sources.get(signal.evidence.document_id)
            if source is None:
                raise ValueError("admitted observation frozen source is unavailable")
            # The frozen source mapping is authoritative even for legacy signals
            # whose optional source_run_input_id was never populated.
            result.append(ValidatedCharacterObservation(
                observation_id=signal.id, source_run_input_id=source.input_id,
                character=signal.character,
                resolved_character_key=self.resolved.get(signal.id),
                dimension=signal.dimension, trait_key=signal.trait_key,
                key_object=signal.key_object,
                comparison_key=(
                    None if signal.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS
                    and not signal.key_object.strip()
                    else stable_trait_identity(
                        signal.dimension, signal.trait_key, signal.key_object,
                    )
                ),
                statement=signal.statement, polarity=signal.polarity,
                stability=signal.stability, observation_kind=signal.observation_kind,
                context=signal.context, evidence=signal.evidence,
                **({"selected_action_origin": signal.selected_action_origin} if signal.selected_action_origin is not None else {}),
                preference_continuation_origin=signal.preference_continuation_origin,
                target_bound_target_digest=signal.target_bound_target_digest,
                target_bound_target=(
                    signal.target_bound_target
                    if signal.target_bound_target is not None else None
                ),
                target_bound_target_ordinal=signal.target_bound_target_ordinal,
                target_bound_object_relation=signal.target_bound_object_relation,
                target_bound_object_basis_id=signal.target_bound_object_basis_id,
                matches=tuple(decisions.values()),
            ))
        return tuple(result)


@dataclass(slots=True)
class _Usage:
    attempted_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    charged_tokens: int = 0

    def add(self, diagnostics: object) -> None:
        attempted = getattr(diagnostics, "attempted_calls", 0)
        prompt = getattr(diagnostics, "prompt_tokens", 0)
        completion = getattr(diagnostics, "completion_tokens", 0)
        charged = getattr(diagnostics, "charged_tokens", 0)
        self.attempted_calls += attempted if type(attempted) is int else 0
        self.prompt_tokens += prompt if type(prompt) is int else 0
        self.completion_tokens += completion if type(completion) is int else 0
        self.charged_tokens += charged if type(charged) is int else 0

    def safe_dict(self) -> dict[str, int]:
        return {
            "attempted_calls": self.attempted_calls,
            "input_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "charged_tokens": self.charged_tokens,
        }


@dataclass(frozen=True, slots=True)
class _SafeServerContext:
    payload: str
    eligible_traits: int = 0
    included_traits: int = 0
    ambiguous_traits: int = 0
    targets: tuple[CharacterSignalTarget, ...] = ()

    @property
    def truncated(self) -> bool:
        return self.included_traits + self.ambiguous_traits < self.eligible_traits

    @property
    def omitted_traits(self) -> int:
        return max(
            0,
            self.eligible_traits - self.included_traits - self.ambiguous_traits,
        )


class CharacterConsistencyStage:
    """Optional, fail-closed character signal and drift stage.

    The caller supplies the already verified immutable document projection.
    This class re-binds it to the corresponding ``AnalysisRunInputRow`` rows
    and reads only the run's frozen confirmed-trait payloads.  It never reads a
    live ``DocumentRow`` or a live character candidate.
    """

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        provider: _ChatProvider | None = None,
        checkpoint: Callable[[], None] | None = None,
        observation_recorder: CharacterObservationRecorder | None = None,
        observation_applicable: bool = True,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider = provider
        self.checkpoint = checkpoint or (lambda: None)
        self.observation_recorder = observation_recorder
        self.observation_applicable = observation_applicable
        self.observation_recording_failed = False

    def run(
        self,
        db,
        *,
        run_id: str,
        project_id: str,
        documents: list[DocumentInput],
        metadata: list[dict[str, Any]],
        remaining_run_tokens: int,
        excluded_document_ids: frozenset[str] = frozenset(),
    ) -> CharacterConsistencyStageResult:
        recorder = self.observation_recorder
        journal = _ObservationJournal(enabled=recorder is not None)
        self.observation_recording_failed = False

        def persist(status: str) -> None:
            if recorder is None:
                return
            try:
                # The service adapter owns this short, worker-fenced transaction.
                with db.begin_nested():
                    recorder.record(
                        db, run_id=run_id, project_id=project_id,
                        observations=journal.snapshots(),
                    )
                    recorder.finish(
                        db, run_id=run_id, project_id=project_id, status=status,
                        coverage=journal.coverage(),
                    )
            except Exception:
                self.observation_recording_failed = True
                raise

        try:
            if recorder is not None:
                with db.begin_nested():
                    recorder.begin(db, run_id=run_id, project_id=project_id)
        except Exception:
            self.observation_recording_failed = True
            raise
        try:
            result = self._run(
                db, run_id=run_id, project_id=project_id, documents=documents,
                metadata=metadata, remaining_run_tokens=remaining_run_tokens,
                observation_journal=journal,
                excluded_document_ids=excluded_document_ids,
            )
        except BaseException:
            try:
                persist("failed")
            except Exception:
                # Preserve the original stage exception, including cancellation.
                pass
            raise
        status = (
            "not_applicable" if not self.observation_applicable
            or not self.settings.enable_character_consistency
            else "partial" if journal.incomplete
            or journal.coverage().baseline_not_evaluated_count
            or journal.coverage().excluded_baseline_counts
            or result.diagnostics.get("outcome")
            in {"skipped", "degraded"} else "complete"
        )
        try:
            persist(status)
        except Exception:
            # A rollback leaves the durable header in progress. Seal it failed
            # where possible; service also exposes a fixed diagnostic on failure.
            if recorder is not None:
                try:
                    with db.begin_nested():
                        recorder.finish(db, run_id=run_id, project_id=project_id, status="failed")
                except Exception:
                    pass
            raise
        if recorder is not None:
            result.diagnostics["observation_recording"] = {"status": status}
        return result

    def _run(
        self, db, *, run_id: str, project_id: str,
        documents: list[DocumentInput], metadata: list[dict[str, Any]],
        remaining_run_tokens: int, observation_journal: _ObservationJournal,
        excluded_document_ids: frozenset[str] = frozenset(),
    ) -> CharacterConsistencyStageResult:
        settings = self.settings
        if not settings.enable_character_consistency:
            return _empty_stage_result("disabled", "feature_disabled")
        if type(remaining_run_tokens) is not int or remaining_run_tokens < 0:
            return _empty_stage_result(
                "degraded", "invalid_remaining_budget",
                support_trace_enabled=settings.character_signal_support_trace_v1,
                draft_trace_enabled=settings.character_signal_draft_trace_v1,
                baseline_trace_enabled=settings.character_signal_baseline_trace_v1,
            )

        stage_budget = min(
            settings.character_consistency_stage_token_budget,
            remaining_run_tokens,
        )
        if stage_budget < 256:
            return _empty_stage_result(
                "skipped", "run_token_budget",
                support_trace_enabled=settings.character_signal_support_trace_v1,
                draft_trace_enabled=settings.character_signal_draft_trace_v1,
                baseline_trace_enabled=settings.character_signal_baseline_trace_v1,
            )

        usage = _Usage()
        material_ledger = MaterialGapLedger(scoped_resolution=settings._character_claim_resolution_v1)
        claim_resolution = ClaimResolutionManager()
        reason_counts: Counter[str] = Counter()
        evidence_mismatch_counts: Counter[str] = Counter()
        scope_review_slot_conflict_counts: Counter[str] = Counter()
        scope_review_basis_invalid_counts: Counter[str] = Counter()
        target_bound_slot_conflict_counts: Counter[str] = Counter()
        core_label_scope_counts: Counter[str] = Counter()
        evidence_mismatch_chunks: list[dict[str, Any]] = []
        evidence_mismatch_chunks_omitted = 0
        failure_diagnostic_chunks: list[dict[str, Any]] = []
        failure_diagnostic_chunks_omitted = 0
        support_trace_chunks: list[dict[str, Any]] = []
        support_trace_chunks_omitted = 0
        draft_trace_chunks: list[dict[str, Any]] = []
        draft_trace_chunks_omitted = 0
        verification_trace_chunks: list[dict] = []
        verification_trace_omitted = 0
        baseline_trace_chunks: list[dict[str, Any]] = []
        baseline_trace_chunks_omitted = 0
        provisional_draft_candidates: list[
            tuple[_FrozenDocument, CharacterSignal]
        ] = []

        def record_target_bound_slot_conflicts(extraction: object) -> None:
            diagnostics = getattr(extraction, "diagnostics", None)
            safe_counts = _safe_target_bound_slot_conflict_counts(
                getattr(
                    diagnostics, "target_bound_slot_conflict_counts", None
                ),
                getattr(diagnostics, "reason_counts", None),
            )
            if safe_counts is not None:
                target_bound_slot_conflict_counts.update(safe_counts)

        frozen = self._bind_frozen_documents(
            db,
            run_id=run_id,
            documents=documents,
            metadata=metadata,
            reasons=reason_counts,
            excluded_document_ids=excluded_document_ids,
        )
        excluded_source_versions = {
            row["document_id"]: (row["document_version"], row["content_sha256"])
            for row in metadata if row["document_id"] in excluded_document_ids
        } if excluded_document_ids else {}
        observation_journal.sources = {row.document.id: row for row in frozen}
        eligible = [row for row in frozen if row.source_kind is not None]
        if not eligible:
            return CharacterConsistencyStageResult(
                diagnostics=_diagnostics(
                    outcome="skipped",
                    reason_code="no_eligible_frozen_documents",
                    usage=usage,
                    reasons=reason_counts,
                    source_total=len(frozen),
                    source_eligible=0,
                    material_coverage=("partial" if excluded_document_ids else "unknown"),
                    support_trace_enabled=settings.character_signal_support_trace_v1,
                    draft_trace_enabled=settings.character_signal_draft_trace_v1,
                    baseline_trace_enabled=settings.character_signal_baseline_trace_v1,
                )
            )

        # Load only the run's immutable confirmed-trait snapshots before model
        # extraction.  This lets draft extraction reuse an exact comparison key
        # without consulting mutable candidate rows or exposing evidence text.
        baselines = self._load_confirmed_traits(
            db,
            run_id=run_id,
            project_id=project_id,
            reasons=reason_counts,
            excluded_source_versions=excluded_source_versions,
        )
        if observation_journal.enabled:
            observation_journal.baseline_total = len(baselines)
            observation_journal.baselines = {
                entry[0].id: entry for entry in baselines[
                    :settings.character_consistency_max_candidates_per_run
                ]
            }
        # A pre-alignment confirmed axis is valid historical data, not a
        # corrupt snapshot.  It cannot be used for a new directional verdict.
        unaligned_axes = sum(
            baseline.approved_axis_identity is not None
            and not baseline.axis_direction_verified
            for _, baseline, _, _ in baselines
        )
        if unaligned_axes:
            reason_counts["author_alignment_required"] += unaligned_axes
        # Resolve authority while old bound axes are still present. Although
        # they cannot supply a directional verdict, an applicable one can
        # still shadow a lower-authority aligned peer on the same axis.
        authority_baselines, shadowed_baselines = _select_authoritative_baselines(
            baselines, on_excluded=lambda entry: observation_journal.exclude(
                entry, "lower_authority_baseline_shadowed"
            ),
        )
        for entry in authority_baselines:
            if entry[1].approved_axis_identity is not None and not entry[1].axis_direction_verified:
                observation_journal.exclude(entry, "author_alignment_required")
        baselines = [
            entry for entry in authority_baselines
            if entry[1].approved_axis_identity is None
            or entry[1].axis_direction_verified
        ]
        scoped_axis_review_disabled = 0
        if not settings.character_scoped_axis_drift_v1:
            for entry in baselines:
                if entry[1].approved_axis_identity is not None and entry[1].dimension in {"value", "behavior_boundary"}:
                    observation_journal.exclude(entry, "scoped_axis_review_disabled")
            scoped_axis_review_disabled = sum(
                entry[1].approved_axis_identity is not None
                and entry[1].dimension in {"value", "behavior_boundary"}
                for entry in baselines
            )
            baselines = [
                entry for entry in baselines
                if entry[1].approved_axis_identity is None
                or entry[1].dimension not in {"value", "behavior_boundary"}
            ]
            if scoped_axis_review_disabled:
                reason_counts["scoped_axis_review_disabled"] += (
                    scoped_axis_review_disabled
                )
        review_baselines, duplicate_axis_baselines = (
            _deduplicate_approved_review_baselines(
                baselines, on_excluded=lambda entry: observation_journal.exclude(
                    entry, "equivalent_axis_collapsed"
                ),
            )
        )
        if duplicate_axis_baselines:
            reason_counts["equivalent_approved_axis_baseline_collapsed"] += (
                duplicate_axis_baselines
            )
        if shadowed_baselines:
            reason_counts["lower_authority_baseline_shadowed"] += shadowed_baselines
        if observation_journal.enabled:
            observation_journal.baselines = {
                entry[0].id: entry for entry in review_baselines[
                    :settings.character_consistency_max_candidates_per_run
                ]
            }
        alias_map = _unique_alias_map(review_baselines, documents=frozen)
        aliases_by_character = _aliases_by_character(
            review_baselines, alias_map=alias_map, documents=frozen
        )
        actor_guard_alias_map = _unique_alias_map(
            authority_baselines, documents=frozen
        )
        actor_guard_aliases = _aliases_by_character(
            authority_baselines,
            alias_map=actor_guard_alias_map,
            documents=frozen,
        )
        actor_literals_by_character = _confirmed_actor_literals_by_character(
            authority_baselines,
            aliases_by_character=actor_guard_aliases,
        )

        planned_chunks: list[tuple[_FrozenDocument, object]] = []
        for source in sorted(eligible, key=lambda row: row.ordinal):
            if (
                source.source_kind == "formal_character_profile"
                and source.document.role == "character_profile"
            ):
                chunks = chunk_character_profile_document(
                    source.document, settings.character_signal_max_chunk_chars
                )
            else:
                chunks = chunk_document(
                    source.document,
                    settings.character_signal_max_chunk_chars,
                    overlap_lines=0,
                )
            for chunk in chunks:
                planned_chunks.append((source, chunk))
        document_chunk_counts: Counter[str] = Counter()
        planned_primary_chunks_by_document: Counter[str] = Counter()
        original_chunk_ordinals: dict[int, int] = {}
        for source, chunk in planned_chunks:
            document_chunk_counts[source.input_id] += 1
            planned_primary_chunks_by_document[source.document.id] += 1
            original_chunk_ordinals[id(chunk)] = document_chunk_counts[source.input_id]
        partial = (
            len(planned_chunks) > settings.character_consistency_max_chunks_per_run
            or bool(excluded_document_ids)
            or bool(reason_counts["invalid_confirmed_trait_snapshot"])
            or bool(unaligned_axes)
            or bool(scoped_axis_review_disabled)
        )
        chunk_cap = settings.character_consistency_max_chunks_per_run
        if partial and any(source.source_kind == "draft" for source, _ in planned_chunks):
            # Reserve the first chunk of each draft before filling remaining
            # slots in source order. Process those drafts first so an overlong
            # profile cannot consume the shared stage budget before review.
            reserved: list[int] = []
            seen_drafts: set[str] = set()
            for index, (source, _) in enumerate(planned_chunks):
                if (
                    source.source_kind != "draft"
                    or source.document.id in seen_drafts
                ):
                    continue
                reserved.append(index)
                seen_drafts.add(source.document.id)
                if len(reserved) == chunk_cap:
                    break
            reserved_set = set(reserved)
            fill = [
                index
                for index in range(len(planned_chunks))
                if index not in reserved_set
            ][: chunk_cap - len(reserved)]
            selected_chunks = [planned_chunks[index] for index in (*reserved, *fill)]
        else:
            selected_chunks = planned_chunks[:chunk_cap]
        if partial:
            reason_counts["chunk_limit"] += (
                len(planned_chunks) - len(selected_chunks)
            )

        server_contexts: dict[str, _SafeServerContext] = {}
        context_eligible_traits = 0
        context_included_traits = 0
        ambiguous_hint_traits = 0
        context_truncated_documents = 0
        for source, _ in selected_chunks:
            if source.document.id in server_contexts:
                continue
            context = _safe_server_context(
                source,
                baselines=review_baselines,
                authority_baselines=authority_baselines,
                authorized_aliases_by_character=aliases_by_character,
                target_focus_policy=settings._character_target_focus_policy,
            )
            server_contexts[source.document.id] = context
            context_eligible_traits += context.eligible_traits
            context_included_traits += context.included_traits
            ambiguous_hint_traits += context.ambiguous_traits
            if context.ambiguous_traits:
                partial = True
                reason_counts["confirmed_trait_hint_ambiguous"] += (
                    context.ambiguous_traits
                )
            if context.truncated:
                partial = True
                context_truncated_documents += 1
                reason_counts["confirmed_trait_context_truncated"] += (
                    context.omitted_traits
                )

        all_signals: dict[str, CharacterSignal] = {}
        target_material_gaps: defaultdict[
            tuple[str, tuple[str, str, str, str]], set[str]
        ] = defaultdict(set)

        def mark_target_material_gap(
            source: _FrozenDocument,
            target: CharacterSignalTarget,
            reason: str,
        ) -> None:
            target_material_gaps[
                (source.document.id, _target_hint_identity(target))
            ].add(reason)

        # A model record never carries an approved-axis ID. Only a clean,
        # validated one-target pass can bind its evidence to a frozen axis.
        axis_bindings_by_signal: dict[str, set[tuple[str, int, str]]] = defaultdict(set)
        axis_bindings_by_line: dict[
            tuple[str, str, int], set[tuple[str, int, str]]
        ] = defaultdict(set)
        axis_polarities_by_signal: dict[
            tuple[str, tuple[str, int, str]], set[str]
        ] = defaultdict(set)

        def bind_approved_axis(
            signal: CharacterSignal, target: CharacterSignalTarget,
            source: _FrozenDocument,
        ) -> None:
            nonlocal partial
            bound_signal = _signal_bound_to_target_character(
                signal, target=target, alias_map=alias_map
            )
            axis_key = target.approved_axis_identity
            if axis_key is None:
                return
            if (
                bound_signal.source_kind != "draft"
                or bound_signal.evidence.document_id != source.document.id
                or bound_signal.polarity != target.requested_polarity
                or not _signal_matches_target(bound_signal, target)
            ):
                partial = True
                reason_counts["approved_axis_target_signal_mismatch"] += 1
                mark_target_material_gap(
                    source, target, "targeted_signal_binding_incomplete"
                )
                return
            target_axis_polarity = _verified_target_axis_polarity(
                target, source=source, baselines=authority_baselines
            )
            if target_axis_polarity is None:
                partial = True
                reason_counts["approved_axis_target_direction_ambiguous"] += 1
                mark_target_material_gap(
                    source, target, "targeted_signal_binding_incomplete"
                )
                return
            # The targeted extractor's polarity is relative to this target's
            # raw label.  Translate only for this bound axis; never change the
            # shared CharacterSignal, which can bind other targets as well.
            observed_axis_polarity = (
                "negative" if target_axis_polarity == "positive" else "positive"
            )
            axis_polarities_by_signal[(bound_signal.id, axis_key)].add(
                observed_axis_polarity
            )
            axis_bindings_by_signal[bound_signal.id].add(axis_key)
            actor = _key(bound_signal.character)
            for line in range(
                bound_signal.evidence.line_start,
                bound_signal.evidence.line_end + 1,
            ):
                axis_bindings_by_line[
                    (actor, bound_signal.evidence.document_id, line)
                ].add(axis_key)

        def bound_observations(
            target: CharacterSignalTarget,
            observations: tuple[CharacterSignal, ...],
        ) -> tuple[CharacterSignal, ...]:
            observations = tuple(
                _signal_bound_to_target_character(
                    row, target=target, alias_map=alias_map
                )
                for row in observations
            )
            axis_key = target.approved_axis_identity
            if axis_key is None:
                return observations
            return tuple(
                row for row in observations
                if _trusted_axis_binding(
                    row,
                    axis_bindings_by_signal=axis_bindings_by_signal,
                    axis_bindings_by_line=axis_bindings_by_line,
                ) == axis_key
            )
        selected_draft_chunk_count = sum(
            source.source_kind == "draft" for source, _ in selected_chunks
        )
        processed_chunks = 0
        # `processed_chunks` is a legacy traversal count: a token-admission
        # skip still enters the extractor. Keep it for compatibility and
        # publish separate primary-call coverage counters below.
        model_called_chunks = 0
        model_completed_chunks = 0
        completed_primary_chunks_by_document: Counter[str] = Counter()
        successful_model_calls = 0
        baseline_recovery_attempted_documents: set[str] = set()
        signal_ignored_duplicates = 0
        targeted_eligible_targets = 0
        targeted_selected_targets = 0
        targeted_truncated_targets = 0
        targeted_passes_scheduled = 0
        targeted_passes_attempted = 0
        targeted_passes_completed = 0
        targeted_empty_passes = 0
        targeted_records_accepted = 0
        targeted_records_rejected = 0
        targeted_records_ignored_duplicates = 0
        targeted_signals_added = 0
        targeted_budget_exhausted_targets = 0
        targeted_fully_processed_draft_chunks = 0
        targeted_verification_first_empty_targets = 0
        targeted_verification_eligible_targets = 0
        targeted_verification_no_candidate_targets = 0
        targeted_verification_candidate_lines = 0
        targeted_verification_candidate_lines_truncated = 0
        targeted_verification_scheduled = 0
        targeted_verification_attempted = 0
        targeted_verification_completed = 0
        targeted_verification_empty = 0
        targeted_verification_signals_added = 0
        targeted_verification_budget_exhausted = 0
        targeted_reviewer_reserve_tokens = min(
            settings.character_drift_token_budget, stage_budget
        )
        draft_actor_sources: dict[str, ScopeReviewSourceIdentity] = {}
        if settings.character_draft_actor_review_v1:
            for source, _ in selected_chunks:
                if (
                    source.source_kind != "draft"
                    or source.input_id in draft_actor_sources
                ):
                    continue
                draft_actor_sources[source.input_id] = ScopeReviewSourceIdentity(
                    run_input_id=source.input_id,
                    document_id=source.document.id,
                    document_version=source.document_version,
                    content_sha256=source.content_sha256,
                )
        token_admission_events: list[dict[str, int | str | None]] = []
        token_admission_omitted = 0

        def record_extraction_failure_diagnostics(
            phase: str,
            extraction: object,
            *,
            source: _FrozenDocument,
            chunk: object,
            chunk_ordinal: int,
            target_ordinal: int | None = None,
            material_target: CharacterSignalTarget | None = None,
        ) -> None:
            if source.source_kind == "draft":
                material_ledger.add(
                    extraction, source, phase,
                    _target_hint_identity(material_target) if material_target is not None else None,
                )
            nonlocal evidence_mismatch_chunks_omitted
            nonlocal failure_diagnostic_chunks_omitted
            diagnostics = getattr(extraction, "diagnostics", None)
            raw_failure = getattr(diagnostics, "failure_diagnostics", None)
            safe_failure = _validated_failure_diagnostics_payload(
                raw_failure, expected_source_sha256=source.content_sha256
            )
            if raw_failure is not None and safe_failure is None:
                failure_diagnostic_chunks_omitted += 1
            if safe_failure is not None:
                failure_diagnostic_chunks_omitted += _append_failure_diagnostic_chunk(
                    failure_diagnostic_chunks, {
                        "source_document_ordinal": source.ordinal,
                        "document_chunk_ordinal": original_chunk_ordinals[id(chunk)],
                        "stage_chunk_ordinal": chunk_ordinal,
                        "phase": phase,
                        "target_ordinal": target_ordinal,
                        "diagnostics": safe_failure,
                    },
                )
            counts = getattr(diagnostics, "evidence_mismatch_counts", {})
            if not isinstance(counts, dict):
                return
            safe_counts = {
                key: value for key, value in counts.items()
                if key in _EVIDENCE_MISMATCH_KINDS
                and type(value) is int and 0 < value <= 1_000_000
            }
            if not safe_counts:
                return
            evidence_mismatch_counts.update(safe_counts)
            if len(evidence_mismatch_chunks) >= _MAX_EVIDENCE_MISMATCH_CHUNKS:
                evidence_mismatch_chunks_omitted += 1
                return
            if source.source_kind not in {
                "formal_character_profile", "published_history", "draft"
            }:
                return
            evidence_mismatch_chunks.append(
                {
                    "source_document_ordinal": source.ordinal,
                    "document_chunk_ordinal": original_chunk_ordinals[id(chunk)],
                    "stage_chunk_ordinal": chunk_ordinal,
                    "document_role": (
                        source.document.role
                        if source.document.role in _SAFE_DOCUMENT_ROLES
                        else "unknown"
                    ),
                    "source_kind": source.source_kind,
                    "phase": phase,
                    "target_ordinal": target_ordinal,
                    "outcome": diagnostics.outcome,
                    "counts": dict(sorted(safe_counts.items())),
                }
            )

        def record_support_trace(
            extraction: object, *, source: _FrozenDocument, chunk_ordinal: int
        ) -> None:
            nonlocal support_trace_chunks_omitted
            if (
                not settings.character_signal_support_trace_v1
                or source.source_kind != "formal_character_profile"
            ):
                return
            if len(support_trace_chunks) >= _MAX_SUPPORT_TRACE_CHUNKS:
                support_trace_chunks_omitted += 1
                return
            diagnostics = getattr(extraction, "diagnostics", None)
            raw_outcome = getattr(diagnostics, "outcome", None)
            outcome = (
                raw_outcome
                if type(raw_outcome) is str
                and raw_outcome in _SAFE_SIGNAL_OUTCOMES
                else "degraded"
            )
            trace = _validated_support_trace_payload(
                getattr(diagnostics, "support_trace", None)
            )
            support_trace_chunks.append(
                {
                    "stage_chunk_ordinal": chunk_ordinal,
                    "outcome": outcome,
                    "availability": "available" if trace is not None else "unavailable",
                    "trace": trace,
                }
            )

        def record_draft_trace(
            phase: str,
            extraction: object,
            *,
            source: _FrozenDocument,
            chunk: object,
            chunk_ordinal: int,
            target_ordinal: int | None = None,
        ) -> None:
            nonlocal draft_trace_chunks_omitted
            if (
                not settings.character_signal_draft_trace_v1
                or source.source_kind != "draft"
                or phase not in _DRAFT_TRACE_PHASES
            ):
                return
            if len(draft_trace_chunks) >= _MAX_DRAFT_TRACE_CHUNKS:
                draft_trace_chunks_omitted += 1
                return
            diagnostics = getattr(extraction, "diagnostics", None)
            raw_outcome = getattr(diagnostics, "outcome", None)
            outcome = (
                raw_outcome
                if type(raw_outcome) is str and raw_outcome in _SAFE_SIGNAL_OUTCOMES
                else "degraded"
            )
            trace = _validated_draft_trace_payload(
                getattr(diagnostics, "draft_trace", None)
            )
            draft_trace_chunks.append({
                "source_document_ordinal": source.ordinal,
                "document_chunk_ordinal": original_chunk_ordinals[id(chunk)],
                "stage_chunk_ordinal": chunk_ordinal,
                "phase": phase,
                "target_ordinal": target_ordinal,
                "outcome": outcome,
                "availability": "available" if trace is not None else "unavailable",
                "trace": trace,
            })

        def record_baseline_trace(
            extraction: object,
            *,
            source: _FrozenDocument,
            chunk: object,
            chunk_ordinal: int,
        ) -> None:
            nonlocal baseline_trace_chunks_omitted
            if (
                not settings.character_signal_baseline_trace_v1
                or source.source_kind not in {
                    "formal_character_profile", "published_history"
                }
            ):
                return
            if len(baseline_trace_chunks) >= _MAX_BASELINE_TRACE_CHUNKS:
                baseline_trace_chunks_omitted += 1
                return
            diagnostics = getattr(extraction, "diagnostics", None)
            raw_outcome = getattr(diagnostics, "outcome", None)
            outcome = (
                raw_outcome
                if type(raw_outcome) is str and raw_outcome in _SAFE_SIGNAL_OUTCOMES
                else "degraded"
            )
            trace = _validated_baseline_trace_payload(
                getattr(diagnostics, "baseline_trace", None)
            )
            baseline_trace_chunks.append({
                "source_document_ordinal": source.ordinal,
                "document_chunk_ordinal": original_chunk_ordinals[id(chunk)],
                "stage_chunk_ordinal": chunk_ordinal,
                "source_kind": source.source_kind,
                "outcome": outcome,
                "availability": "available" if trace is not None else "unavailable",
                "trace": trace,
            })

        def record_token_admission(
            phase: str,
            extraction: object,
            *,
            chunk_ordinal: int,
            target_ordinal: int | None = None,
            stage_remaining_before: int,
            reviewer_reserve: int = 0,
        ) -> None:
            nonlocal token_admission_omitted
            diagnostics = getattr(extraction, "diagnostics", None)
            admission = getattr(diagnostics, "token_admission", None)
            if admission is None:
                return
            if len(token_admission_events) >= _MAX_TOKEN_ADMISSION_EVENTS:
                token_admission_omitted += 1
                return
            token_admission_events.append(
                {
                    "stage_phase": phase,
                    "signal_phase": admission.phase,
                    "chunk_ordinal": chunk_ordinal,
                    "target_ordinal": target_ordinal,
                    "estimated_tokens": admission.estimated_tokens,
                    "available_tokens": admission.available_tokens,
                    "stage_remaining_before": stage_remaining_before,
                    "reviewer_reserve_tokens": reviewer_reserve,
                    # Logical package generations, not transport retries.
                    "model_calls_before_failure": diagnostics.attempted_calls,
                }
            )

        for chunk_ordinal, (source, chunk) in enumerate(selected_chunks, start=1):
            self.checkpoint()
            remaining = stage_budget - usage.charged_tokens
            if remaining < 256:
                partial = True
                reason_counts["stage_token_budget"] += 1
                break
            scope_review_v1 = (
                settings.character_signal_scope_review_v1
                and source.source_kind == "formal_character_profile"
            )
            history_review_v1 = (
                settings.character_history_semantic_review_v1
                and source.source_kind == "published_history"
            )
            draft_actor_review_v1 = (
                settings.character_draft_actor_review_v1
                and source.source_kind == "draft"
            )
            draft_actor_source = draft_actor_sources.get(source.input_id)
            # Source-semantic review shares this logical signal allowance.
            # Preserve the stage's drift-review reserve before assigning it.
            signal_available = (
                max(0, remaining - targeted_reviewer_reserve_tokens)
                if scope_review_v1
                or history_review_v1
                or draft_actor_review_v1
                else remaining
            )
            call_settings = settings.model_copy(
                update={
                    "character_signal_token_budget": min(
                        settings.character_signal_token_budget, signal_available
                    )
                }
            )
            scope_source = (
                ScopeReviewSourceIdentity(
                    run_input_id=source.input_id,
                    document_id=source.document.id,
                    document_version=source.document_version,
                    content_sha256=source.content_sha256,
                )
                if scope_review_v1 else None
            )
            history_source = (
                HistoryReviewSourceIdentity(
                    run_input_id=source.input_id,
                    document_id=source.document.id,
                    document_version=source.document_version,
                    content_sha256=source.content_sha256,
                    source_kind="published_history",
                )
                if history_review_v1 else None
            )
            baseline_coverage_enabled = (
                scope_review_v1
                and settings.character_signal_support_id_v4
                and settings.character_signal_semantic_scope_v5
            )
            baseline_coverage_kwargs = (
                {
                    "baseline_coverage_recovery": True,
                    "baseline_coverage_recovery_already_used": (
                        source.document.id in baseline_recovery_attempted_documents
                    ),
                }
                if baseline_coverage_enabled else {}
            )
            extraction = CharacterSignalExtractor(
                self.provider, settings=call_settings
            ).extract(
                CharacterSignalChunk(
                    document_id=source.document.id,
                    document_name=source.document.name,
                    content=chunk.content,
                    global_line_start=chunk.global_line_start,
                    source_kind=source.source_kind,  # type: ignore[arg-type]
                    server_context=server_contexts[source.document.id].payload,
                ),
                source_identity=(
                    scope_source or history_source or draft_actor_source
                ),
                frozen_content=(
                    source.document.content
                    if scope_review_v1
                    or history_review_v1
                    or draft_actor_review_v1
                    else None
                ),
                **({"primary_value_targets": server_contexts[source.document.id].targets}
                   if draft_actor_review_v1 and settings.character_target_bound_draft_review_v3 else {}),
                **baseline_coverage_kwargs,
            )
            for signal in extraction.signals:
                observation_journal.capture(signal)
            if settings._character_claim_resolution_v1 and source.source_kind == "draft":
                claim_resolution.capture_primary(source, chunk, extraction)
            if baseline_coverage_enabled:
                coverage = extraction.diagnostics.baseline_coverage_trace
                if coverage is not None and coverage.attempted_calls > 0:
                    baseline_recovery_attempted_documents.add(source.document.id)
                if coverage is None or coverage.status not in {"covered", "audited"}:
                    partial = True
                    reason_counts[
                        "baseline_coverage_unavailable" if coverage is None
                        else f"baseline_coverage_{coverage.status}"
                    ] += 1
            if (
                source.source_kind == "draft"
                and extraction.diagnostics.attempted_calls > 0
                and extraction.provisional_draft_clues
                and (
                    extraction.diagnostics.outcome == "partial"
                    or (
                        extraction.diagnostics.outcome == "degraded"
                        and not extraction.signals
                        and not extraction.draft_observations
                        and not extraction.pending_candidates
                    )
                )
            ):
                provisional_draft_candidates.extend(
                    (source, signal)
                    for signal in extraction.provisional_draft_clues
                )
            processed_chunks += 1
            primary_called = extraction.diagnostics.attempted_calls > 0
            if primary_called:
                model_called_chunks += 1
            if primary_called and extraction.diagnostics.outcome == "completed":
                model_completed_chunks += 1
                completed_primary_chunks_by_document[source.document.id] += 1
            record_support_trace(
                extraction, source=source, chunk_ordinal=chunk_ordinal
            )
            record_baseline_trace(
                extraction, source=source, chunk=chunk,
                chunk_ordinal=chunk_ordinal,
            )
            record_draft_trace(
                "primary_extraction", extraction,
                source=source, chunk=chunk, chunk_ordinal=chunk_ordinal,
            )
            record_token_admission(
                "primary_extraction",
                extraction,
                chunk_ordinal=chunk_ordinal,
                stage_remaining_before=remaining,
                reviewer_reserve=(
                    targeted_reviewer_reserve_tokens
                    if scope_review_v1
                    or history_review_v1
                    or draft_actor_review_v1
                    else 0
                ),
            )
            usage.add(extraction.diagnostics)
            record_extraction_failure_diagnostics(
                "primary_extraction", extraction,
                source=source, chunk=chunk, chunk_ordinal=chunk_ordinal,
            )
            record_target_bound_slot_conflicts(extraction)
            raw_slot_counts = getattr(
                extraction.diagnostics, "scope_review_slot_conflict_counts", {}
            )
            if isinstance(raw_slot_counts, dict):
                scope_review_slot_conflict_counts.update({
                    key: value for key, value in raw_slot_counts.items()
                    if key in SCOPE_REVIEW_SLOT_CONFLICT_KINDS
                    and type(value) is int and 0 < value <= 1_000_000
                })
            raw_basis_counts = getattr(
                extraction.diagnostics, "scope_review_basis_invalid_counts", {}
            )
            basis_total = extraction.diagnostics.reason_counts.get(
                "scope_review_basis_invalid", 0
            )
            if (
                isinstance(raw_basis_counts, dict)
                and type(basis_total) is int
                and 0 <= basis_total <= 1_000_000
                and set(raw_basis_counts) <= SCOPE_REVIEW_BASIS_INVALID_SUBTYPES
                and all(
                    type(value) is int and 0 < value <= basis_total
                    for value in raw_basis_counts.values()
                )
                and sum(raw_basis_counts.values()) <= basis_total
            ):
                scope_review_basis_invalid_counts.update(raw_basis_counts)
            raw_core_counts = getattr(
                extraction.diagnostics, "core_label_scope_counts", {}
            )
            if isinstance(raw_core_counts, dict):
                core_label_scope_counts.update({
                    key: value for key, value in raw_core_counts.items()
                    if key in _CORE_LABEL_SCOPE_KINDS
                    and type(value) is int and 0 < value <= 1_000_000
                })
            signal_ignored_duplicates += (
                extraction.diagnostics.ignored_duplicate_records
            )
            reason_counts.update(extraction.diagnostics.reason_counts)
            if extraction.diagnostics.outcome in {"completed", "partial"}:
                successful_model_calls += 1
            if extraction.diagnostics.outcome != "completed":
                # Keeping valid records from a mixed response is useful, but
                # rejected or malformed records mean the chunk was not fully
                # processed and can never support a clean coverage claim.
                partial = True
            for signal in extraction.signals:
                all_signals.setdefault(signal.id, signal)

            # Recall is isolated to one confirmed trait per model call. This
            # prevents an empty or malformed answer for one semantic axis from
            # suppressing another target in the same draft chunk. Every call
            # retains the same polarity/evidence binder and shared stage cap.
            if source.source_kind != "draft":
                continue
            undercovered: list[CharacterSignalTarget] = []
            for target in server_contexts[source.document.id].targets:
                if not _character_appears_in_chunk(
                    target.character,
                    chunk.content,
                    aliases=target.authorized_aliases,
                ):
                    continue
                if _target_has_sufficient_recall_evidence(
                    target,
                    bound_observations(target, extraction.draft_observations),
                ):
                    continue
                undercovered.append(
                    _target_with_existing_evidence_ranges(
                        target,
                        bound_observations(target, extraction.draft_observations),
                    )
                )
            targeted_eligible_targets += len(undercovered)
            target_limit = settings.character_signal_targeted_max_targets_per_chunk
            selected_targets = tuple(undercovered[:target_limit])
            targeted_selected_targets += len(selected_targets)
            if len(undercovered) > len(selected_targets):
                omitted = len(undercovered) - len(selected_targets)
                targeted_truncated_targets += omitted
                reason_counts["targeted_target_limit"] += omitted
                partial = True
                for omitted_target in undercovered[len(selected_targets) :]:
                    mark_target_material_gap(
                        source, omitted_target, "targeted_target_limit"
                    )
            if not selected_targets:
                preference_gaps = _draft_preference_coverage_gaps(
                    chunk,
                    server_contexts[source.document.id].targets,
                    extraction.draft_observations,
                )
                if preference_gaps:
                    partial = True
                    reason_counts.update(preference_gaps)
                    for target in server_contexts[source.document.id].targets:
                        if _draft_preference_coverage_gaps(
                            chunk, (target,), extraction.draft_observations
                        ):
                            mark_target_material_gap(
                                source,
                                target,
                                "draft_preference_coverage_incomplete",
                            )
                continue

            targeted_passes_scheduled += len(selected_targets)
            chunk_targets_complete = True
            initial_round_finished = True
            first_empty_targets: list[CharacterSignalTarget] = []
            completed_targets: list[tuple[int, CharacterSignalTarget]] = []
            chunk_observations = list(extraction.draft_observations)
            targeted_chunk = CharacterSignalChunk(
                document_id=source.document.id,
                document_name=source.document.name,
                content=chunk.content,
                global_line_start=chunk.global_line_start,
                source_kind="draft",
            )
            for target_index, target in enumerate(selected_targets):
                self.checkpoint()
                remaining = stage_budget - usage.charged_tokens
                # Targeted recall is secondary to adjudicating observations
                # already found. Preserve one full reviewer call across every
                # focused target so recall cannot consume the last review.
                targeted_budget = remaining - targeted_reviewer_reserve_tokens
                if targeted_budget < 256:
                    exhausted = len(selected_targets) - target_index
                    reason_counts["targeted_reviewer_budget_reserve"] += exhausted
                    targeted_budget_exhausted_targets += exhausted
                    partial = True
                    chunk_targets_complete = False
                    initial_round_finished = False
                    for pending_target in selected_targets[target_index:]:
                        mark_target_material_gap(
                            source,
                            pending_target,
                            "targeted_token_budget",
                        )
                    break
                targeted_settings = settings.model_copy(
                    update={
                        "character_signal_token_budget": min(
                            settings.character_signal_token_budget,
                            targeted_budget,
                        ),
                        "character_signal_max_completion_tokens": (
                            _targeted_completion_reserve(
                                settings, targeted_chunk
                            )
                        ),
                    }
                )
                targeted = CharacterSignalExtractor(
                    self.provider, settings=targeted_settings
                ).extract_targeted(
                    targeted_chunk,
                    (target,),
                    **({"checkpoint": self.checkpoint} if settings._character_habit_action_selection_v1 else {}),
                    **(
                        {"target_ordinal": target_index + 1}
                        if (
                            settings.character_target_bound_draft_review_v2
                            or settings.character_target_bound_draft_review_v3
                        )
                        else {}
                    ),
                    **(
                        {
                            "source_identity": draft_actor_source,
                            "frozen_content": source.document.content,
                        }
                        if draft_actor_review_v1
                        else {}
                    ),
                )
                for signal in targeted.signals:
                    observation_journal.capture(signal)
                if settings._character_claim_resolution_v1:
                    claim_resolution.capture_targeted(source, chunk, target, targeted)
                record_draft_trace(
                    "targeted_recall", targeted,
                    source=source, chunk=chunk, chunk_ordinal=chunk_ordinal,
                    target_ordinal=target_index + 1,
                )
                record_token_admission(
                    "targeted_recall",
                    targeted,
                    chunk_ordinal=chunk_ordinal,
                    target_ordinal=target_index + 1,
                    stage_remaining_before=remaining,
                    reviewer_reserve=targeted_reviewer_reserve_tokens,
                )
                usage.add(targeted.diagnostics)
                record_extraction_failure_diagnostics(
                    "targeted_recall", targeted,
                    source=source, chunk=chunk, chunk_ordinal=chunk_ordinal,
                    target_ordinal=target_index + 1, material_target=target,
                )
                record_target_bound_slot_conflicts(targeted)
                targeted_passes_attempted += targeted.diagnostics.attempted_calls
                targeted_records_accepted += targeted.diagnostics.accepted_records
                targeted_records_rejected += targeted.diagnostics.rejected_records
                targeted_records_ignored_duplicates += (
                    targeted.diagnostics.ignored_duplicate_records
                )
                for reason, count in targeted.diagnostics.reason_counts.items():
                    reason_counts[f"targeted_pass_{reason}"] += count
                    # Target-bound failures are a closed, privacy-safe enum.
                    # Preserve the concrete cause at stage level as well as
                    # the pass-scoped aggregate so operators can distinguish
                    # timeout/budget/contract failures without error text.
                    if reason.startswith("target_bound_"):
                        reason_counts[reason] += count
                if targeted.diagnostics.outcome == "completed":
                    targeted_passes_completed += 1
                    successful_model_calls += 1
                    if not targeted.selection_only:
                        completed_targets.append((target_index, target))
                    if not targeted.signals:
                        targeted_empty_passes += 1
                        first_empty_targets.append(target)
                else:
                    # A partial response is also incomplete: accepted records
                    # may be retained, but coverage remains explicitly partial.
                    chunk_targets_complete = False
                    if targeted.diagnostics.outcome == "partial":
                        successful_model_calls += 1
                    partial = True
                    mark_target_material_gap(
                        source, target, "targeted_package_incomplete"
                    )
                    if targeted.diagnostics.reason_counts.get(
                        "semantic_binding_unresolved", 0
                    ):
                        mark_target_material_gap(
                            source, target, "semantic_binding_unresolved"
                        )
                if targeted.selection_only:
                    # A bounded discovery is not an exhaustive recall certificate.
                    # Keep actual claim debts with their original owners; do not
                    # manufacture a permanent target debt from selection itself.
                    chunk_targets_complete = False
                    partial = True
                    reason_counts["habit_selection_not_exhaustive"] += 1
                for signal in targeted.signals:
                    signal = _signal_bound_to_target_character(
                        signal, target=target, alias_map=alias_map
                    )
                    if targeted.diagnostics.outcome == "completed":
                        bind_approved_axis(signal, target, source)
                    if all(existing.id != signal.id for existing in chunk_observations):
                        chunk_observations.append(signal)
                    if signal.id not in all_signals:
                        all_signals[signal.id] = signal
                        targeted_signals_added += 1

            # Only after every selected target has received its initial focused
            # pass may a still-undercovered target receive one candidate-line
            # verification. This includes a clean non-empty pass whose sole
            # result is still only one concrete behavior. The second pass
            # excludes every already-bound span, so it cannot turn repetition
            # into artificial coverage. This ordering also prevents an early
            # target from consuming a later target's first-pass budget.
            verification_queue: list[
                tuple[
                    int,
                    CharacterSignalTarget,
                    tuple[tuple[int, int], ...],
                    int,
                ]
            ] = []
            targeted_verification_first_empty_targets += len(first_empty_targets)

            def record_verification(target_index, target, ranges, omitted, status, result=None):
                nonlocal verification_trace_omitted
                if not settings.character_target_bound_draft_review_v3:
                    return
                if len(verification_trace_chunks) < MAX_VERIFICATION_TRACE_CHUNKS:
                    try:
                        row = verification_trace_chunk(
                            draft_actor_source, source.document.content, targeted_chunk, target,
                            stage_chunk_ordinal=chunk_ordinal, target_ordinal=target_index + 1,
                            selected=ranges, omitted_lines=omitted, selection_status=status, result=result,
                        )
                    except (AttributeError, TypeError, ValueError):
                        row = None  # Optional diagnostics cannot change review decisions.
                    if row is not None:
                        row["source_document_ordinal"] = source.ordinal
                        row["document_chunk_ordinal"] = original_chunk_ordinals[id(chunk)]
                        verification_trace_chunks.append(row)
                        return
                verification_trace_omitted += 1

            if initial_round_finished:
                for target_index, target in completed_targets:
                    target = _target_with_existing_evidence_ranges(
                        target,
                        bound_observations(target, tuple(chunk_observations)),
                    )
                    if _target_has_sufficient_recall_evidence(
                        target,
                        bound_observations(target, tuple(chunk_observations)),
                    ):
                        continue
                    candidate_ranges, truncated_lines = (
                        _target_candidate_line_ranges(
                            targeted_chunk,
                            target,
                            draft_actor_review_v1=draft_actor_review_v1,
                            source_identity=draft_actor_source,
                            frozen_content=(
                                source.document.content
                                if draft_actor_review_v1 else None
                            ),
                        )
                    )
                    if not candidate_ranges:
                        record_verification(target_index, target, (), truncated_lines, "no_candidates")
                        targeted_verification_no_candidate_targets += 1
                        continue
                    targeted_verification_eligible_targets += 1
                    targeted_verification_candidate_lines += sum(
                        end - start + 1 for start, end in candidate_ranges
                    )
                    if truncated_lines:
                        targeted_verification_candidate_lines_truncated += (
                            truncated_lines
                        )
                        reason_counts[
                            "targeted_verification_candidate_line_limit"
                        ] += truncated_lines
                        chunk_targets_complete = False
                        partial = True
                        mark_target_material_gap(
                            source,
                            target,
                            "targeted_candidate_lines_truncated",
                        )
                    verification_queue.append(
                        (target_index, target, candidate_ranges, truncated_lines)
                    )

            targeted_verification_scheduled += len(verification_queue)
            targeted_passes_scheduled += len(verification_queue)
            for verification_index, (
                target_index,
                target,
                candidate_ranges,
                truncated_lines,
            ) in enumerate(verification_queue):
                self.checkpoint()
                remaining = stage_budget - usage.charged_tokens
                verification_budget = (
                    remaining - targeted_reviewer_reserve_tokens
                )
                if verification_budget < 256:
                    exhausted = len(verification_queue) - verification_index
                    reason_counts[
                        "targeted_verification_reviewer_budget_reserve"
                    ] += exhausted
                    targeted_budget_exhausted_targets += exhausted
                    targeted_verification_budget_exhausted += exhausted
                    partial = True
                    chunk_targets_complete = False
                    for pending_index, pending_target, ranges, omitted in verification_queue[
                        verification_index:
                    ]:
                        record_verification(pending_index, pending_target, ranges, omitted, "stage_budget")
                        mark_target_material_gap(
                            source,
                            pending_target,
                            "targeted_token_budget",
                        )
                    break
                verification_settings = settings.model_copy(
                    update={
                        "character_signal_token_budget": min(
                            settings.character_signal_token_budget,
                            verification_budget,
                        ),
                        "character_signal_max_completion_tokens": (
                            _targeted_completion_reserve(
                                settings,
                                targeted_chunk,
                                candidate_ranges=candidate_ranges,
                            )
                        ),
                    }
                )
                verification = CharacterSignalExtractor(
                    self.provider, settings=verification_settings
                ).extract_targeted(
                    targeted_chunk,
                    (target,),
                    **(
                        {"target_ordinal": target_index + 1}
                        if (
                            settings.character_target_bound_draft_review_v2
                            or settings.character_target_bound_draft_review_v3
                        )
                        else {}
                    ),
                    candidate_evidence_ranges=candidate_ranges,
                    **(
                        {
                            "source_identity": draft_actor_source,
                            "frozen_content": source.document.content,
                        }
                        if draft_actor_review_v1
                        else {}
                    ),
                )
                for signal in verification.signals:
                    observation_journal.capture(signal)
                if settings._character_claim_resolution_v1:
                    claim_resolution.capture_targeted(source, chunk, target, verification)
                record_verification(target_index, target, candidate_ranges, truncated_lines, "extractor", verification)
                record_draft_trace(
                    "targeted_verification", verification,
                    source=source, chunk=chunk, chunk_ordinal=chunk_ordinal,
                    target_ordinal=target_index + 1,
                )
                record_token_admission(
                    "targeted_verification",
                    verification,
                    chunk_ordinal=chunk_ordinal,
                    target_ordinal=target_index + 1,
                    stage_remaining_before=remaining,
                    reviewer_reserve=targeted_reviewer_reserve_tokens,
                )
                usage.add(verification.diagnostics)
                record_extraction_failure_diagnostics(
                    "targeted_verification", verification,
                    source=source, chunk=chunk, chunk_ordinal=chunk_ordinal,
                    target_ordinal=target_index + 1, material_target=target,
                )
                record_target_bound_slot_conflicts(verification)
                targeted_passes_attempted += verification.diagnostics.attempted_calls
                targeted_verification_attempted += (
                    verification.diagnostics.attempted_calls
                )
                targeted_records_accepted += (
                    verification.diagnostics.accepted_records
                )
                targeted_records_rejected += (
                    verification.diagnostics.rejected_records
                )
                targeted_records_ignored_duplicates += (
                    verification.diagnostics.ignored_duplicate_records
                )
                for reason, count in verification.diagnostics.reason_counts.items():
                    reason_counts[f"targeted_verification_{reason}"] += count
                    if reason.startswith("target_bound_"):
                        reason_counts[reason] += count
                if verification.diagnostics.outcome == "completed":
                    targeted_passes_completed += 1
                    targeted_verification_completed += 1
                    successful_model_calls += 1
                    if not verification.signals:
                        targeted_empty_passes += 1
                        targeted_verification_empty += 1
                else:
                    chunk_targets_complete = False
                    if verification.diagnostics.outcome == "partial":
                        successful_model_calls += 1
                    partial = True
                    mark_target_material_gap(
                        source, target, "targeted_package_incomplete"
                    )
                    if verification.diagnostics.reason_counts.get(
                        "semantic_binding_unresolved", 0
                    ):
                        mark_target_material_gap(
                            source, target, "semantic_binding_unresolved"
                        )
                for signal in verification.signals:
                    signal = _signal_bound_to_target_character(
                        signal, target=target, alias_map=alias_map
                    )
                    if verification.diagnostics.outcome == "completed":
                        bind_approved_axis(signal, target, source)
                    if all(existing.id != signal.id for existing in chunk_observations):
                        chunk_observations.append(signal)
                    if signal.id not in all_signals:
                        all_signals[signal.id] = signal
                        targeted_signals_added += 1
                        targeted_verification_signals_added += 1
            if chunk_targets_complete:
                targeted_fully_processed_draft_chunks += 1
            preference_gaps = _draft_preference_coverage_gaps(
                chunk,
                server_contexts[source.document.id].targets,
                tuple(chunk_observations),
            )
            if preference_gaps:
                partial = True
                reason_counts.update(preference_gaps)
                for target in server_contexts[source.document.id].targets:
                    if _draft_preference_coverage_gaps(
                        chunk, (target,), tuple(chunk_observations)
                    ):
                        mark_target_material_gap(
                            source,
                            target,
                            "draft_preference_coverage_incomplete",
                        )

        if settings._character_claim_resolution_v1:
            def admit_resolved_claim(signal, source, target):
                signal = _signal_bound_to_target_character(signal, target=target, alias_map=alias_map)
                observation_journal.capture(signal)
                if signal.id not in all_signals:
                    all_signals[signal.id] = signal
                    reason_counts["claim_resolution_observation_added"] += 1
                return all_signals.get(signal.id) == signal

            claim_resolution.reconcile(
                baselines=review_baselines, provider=self.provider, settings=settings,
                budget=lambda: max(0, stage_budget - usage.charged_tokens - targeted_reviewer_reserve_tokens),
                charge=usage.add, checkpoint=self.checkpoint, admit=admit_resolved_claim,
                ledger=material_ledger, reasons=reason_counts,
                origin_admitted=lambda signal: all_signals.get(signal.id) == signal,
            )
        signals = tuple(all_signals.values())
        # Count final server-deduplicated signals, not per-chunk clean model
        # records. The extractor's local observation count remains diagnostic.
        accepted_model_core_without_literal_label_count = sum(
            signal.source_kind == "formal_character_profile"
            and (
                signal.dimension == "core_personality"
                or signal.stability == "core"
            )
            and re.search(r"核心(?:性格|人格)", signal.evidence.text) is None
            for signal in signals
        )
        ambiguous_axis_evidence = sum(
            len(keys) > 1 for keys in axis_bindings_by_line.values()
        )
        if ambiguous_axis_evidence:
            partial = True
            reason_counts["approved_axis_ambiguous_evidence"] += (
                ambiguous_axis_evidence
            )
        pending = list(build_pending_trait_candidates(signals))
        prelimit_candidates = len(pending)
        accepted_signal_buckets = Counter(
            (signal.source_kind, signal.stability, signal.dimension)
            for signal in signals
        )
        accepted_signal_histogram = [
            {
                "source_kind": source_kind,
                "stability": stability,
                "dimension": dimension,
                "count": count,
            }
            for (source_kind, stability, dimension), count in sorted(
                accepted_signal_buckets.items()
            )
        ]
        candidate_eligibility = {
            "stable_or_core_formal_signals": sum(
                signal.source_kind == "formal_character_profile"
                and signal.stability in {"stable", "core"}
                for signal in signals
            ),
            "stable_or_core_history_signals": sum(
                signal.source_kind == "published_history"
                and signal.stability in {"stable", "core"}
                for signal in signals
            ),
            "prelimit_candidates": prelimit_candidates,
        }
        if len(pending) > settings.character_consistency_max_candidates_per_run:
            reason_counts["candidate_limit"] += len(pending) - (
                settings.character_consistency_max_candidates_per_run
            )
            pending = pending[: settings.character_consistency_max_candidates_per_run]
            partial = True

        frozen_by_document = {row.document.id: row for row in frozen}
        persisted_created = 0
        persisted_reused = 0
        persisted_failed = 0
        persisted_scope_skipped = 0
        for candidate in pending:
            self.checkpoint()
            try:
                mapped = _trait_candidate_input(
                    candidate,
                    frozen_by_document=frozen_by_document,
                    require_support_bindings=settings.character_signal_scope_review_v1,
                )
                if mapped is None:
                    persisted_scope_skipped += 1
                    reason_counts["candidate_scope"] += 1
                    continue
                with db.begin_nested():
                    _, created = upsert_character_trait_candidate(
                        db,
                        project_id=project_id,
                        source_run_id=run_id,
                        candidate=mapped,
                        allow_running_source=True,
                    )
                if created:
                    persisted_created += 1
                else:
                    persisted_reused += 1
            except Exception:
                persisted_failed += 1
                reason_counts["candidate_persistence"] += 1
                partial = True

        draft_signals = tuple(
            row for row in signals if row.source_kind == "draft"
        )
        (
            accepted_draft_observation_refs,
            accepted_draft_observation_total,
            accepted_draft_observation_refs_truncated,
        ) = _safe_accepted_draft_observation_refs(draft_signals)
        eligible_draft_count = sum(row.source_kind == "draft" for row in eligible)
        if eligible_draft_count and not draft_signals:
            # A completed targeted pass is allowed to say that the named
            # character has no supported behavior on the requested axes.  It
            # leaves each baseline trace unverifiable, but the processing
            # itself is complete.  Without such a pass, an entirely empty
            # primary extraction remains an explicit coverage gap.
            targeted_empty_was_complete = (
                selected_draft_chunk_count > 0
                and targeted_passes_completed == targeted_passes_scheduled
                and targeted_empty_passes == targeted_passes_completed
                and targeted_fully_processed_draft_chunks
                == selected_draft_chunk_count
            )
            if targeted_empty_was_complete:
                reason_counts["targeted_no_supported_observation"] += 1
            else:
                partial = True
                reason_counts["no_draft_signals"] += eligible_draft_count
        if draft_signals and not baselines:
            partial = True
            reason_counts["no_confirmed_character_traits"] += 1
        resolved_drafts: dict[str, list[CharacterSignal]] = defaultdict(list)
        ambiguous_aliases = 0
        partial_before_alias_resolution = partial
        unresolved_alias_observations: list[tuple[CharacterSignal, tuple[str, ...]]] = []
        for observation in draft_signals:
            alias = _key(observation.character)
            character_keys = alias_map.get(alias, ())
            observation_journal.resolve(observation, character_keys)
            if len(character_keys) != 1:
                ambiguous_aliases += 1
                unresolved_alias_observations.append((observation, character_keys))
                reason_counts[
                    "ambiguous_character_alias"
                    if character_keys
                    else "unmatched_character_alias"
                ] += 1
                continue
            resolved_drafts[character_keys[0]].append(observation)
        if ambiguous_aliases:
            partial = True

        # Keep later non-alias gaps independent of this already-true global
        # flag. Otherwise an unrelated alias could conceal a later failure.
        post_alias_non_alias_partial = False

        issues: list[ConsistencyIssue] = []
        review_clues: list[ConsistencyIssue] = []
        drift_considered = 0
        drift_reviewed = 0
        drift_correction_attempts = 0
        drift_correction_recoveries = 0
        drift_unverifiable = 0
        drift_no_issue = 0
        drift_scope_skipped = 0
        explanation_review_candidate_count = 0
        explanation_review_attempted_calls = 0
        explanation_review_completed_batches = 0
        explanation_review_failed_batches = 0
        explanation_review_emitted_support = 0
        explanation_contract_regeneration_attempted_calls = 0
        explanation_contract_regeneration_recovered_batches = 0
        explanation_citation_order_normalized_batches = 0
        explanation_review_partial_cases = 0
        explanation_review_truncated_cases = 0
        explanation_review_required_cases = 0
        explanation_review_complete_cases = 0
        assertion_receipts: list[dict] = []
        assertion_receipts_omitted = 0
        growth_direction_receipts: dict[tuple, dict] = {}
        prior_scene_references: list[dict[str, Any]] = []
        conflicted_growth_links: set[tuple] = set()
        growth_direction_omitted = 0
        assertion_policy = settings._character_explanation_assertions_policy == CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
        growth_direction_policy = (
            assertion_policy and settings._character_growth_direction_policy == CHARACTER_GROWTH_DIRECTION_POLICY_V1
        )
        explanation_stage_partial = False
        explanation_partial_candidate_ids: set[str] = set()
        case_material_complete_count = 0
        case_material_partial_count = 0
        case_material_partial_reason_counts: Counter[str] = Counter()
        explanation_segment_cache: dict[
            tuple[str, str], tuple[tuple[EvidenceSpan, ...], bool]
        ] = {}
        scope_chunk_ids = ({id(chunk) for _, chunk in selected_chunks}
            if settings._character_habit_scope_review_v1 or settings._character_habit_scope_review_policy == HABIT_SCOPE_POLICY_V2
            else set())
        habit_scope_job = None
        habit_scope_refs = []
        case_trace: list[dict[str, Any]] = []
        for entry in review_baselines[settings.character_consistency_max_candidates_per_run:]:
            observation_journal.exclude(entry, "baseline_limit")
            observation_journal.incomplete = True
        for baseline_row, baseline, baseline_scope, character_key in review_baselines[
            : settings.character_consistency_max_candidates_per_run
        ]:
            self.checkpoint()
            baseline_entry = (
                baseline_row, baseline, baseline_scope, character_key
            )
            case_material_reasons: set[str] = set()
            if excluded_document_ids:
                # The missing source was not read as narrative, so it cannot
                # establish complete baseline/support coverage for any case.
                case_material_reasons.add("case_baseline_context_incomplete")
            matches: list[CharacterSignal] = []
            axis_observation_polarities: list[tuple[str, str]] = []
            draft_scopes: list[NarrativeScopeV1] = []
            draft_ordinals: list[int] = []
            draft_document_ids: list[str] = []
            for observation in resolved_drafts.get(character_key, ()):
                assessment = _assess_observation_match(
                    baseline_entry,
                    observation,
                    approved_axis_binding=_trusted_axis_binding(
                        observation,
                        axis_bindings_by_signal=axis_bindings_by_signal,
                        axis_bindings_by_line=axis_bindings_by_line,
                    ),
                )
                axis_match = assessment.result
                if axis_match is not True:
                    observation_journal.decide(
                        observation, baseline_entry, assessment.reason_code,
                        status="unresolved" if axis_match is None else "not_matched",
                        assessment=assessment,
                    )
                if axis_match is None:
                    partial = True
                    post_alias_non_alias_partial = True
                    reason_counts["object_baseline_identity_unavailable"] += 1
                    case_material_reasons.add(
                        "case_comparison_identity_unavailable"
                    )
                    continue
                if not axis_match:
                    continue
                if baseline.approved_axis_identity is not None:
                    axis_directions = axis_polarities_by_signal.get(
                        (observation.id, baseline.approved_axis_identity), set()
                    )
                    if len(axis_directions) != 1:
                        observation_journal.decide(
                            observation, baseline_entry, "axis_direction_ambiguous",
                            status="unresolved", assessment=assessment,
                        )
                        partial = True
                        post_alias_non_alias_partial = True
                        reason_counts["approved_axis_observation_direction_ambiguous"] += 1
                        case_material_reasons.add(
                            "case_observation_direction_ambiguous"
                        )
                        continue
                source = frozen_by_document.get(observation.evidence.document_id)
                if source is None or source.scope is None:
                    observation_journal.decide(
                        observation, baseline_entry, "source_scope_unavailable",
                        status="unresolved", assessment=assessment,
                    )
                    drift_scope_skipped += 1
                    reason_counts["drift_scope_unknown"] += 1
                    case_material_reasons.add(
                        "case_observation_source_unavailable"
                    )
                    continue
                if _baseline_shadowed_at_scope(
                    baseline_entry,
                    authority_baselines,
                    source.scope,
                    observation_context=observation.context,
                ):
                    reason_counts["lower_authority_draft_scope_shadowed"] += 1
                    observation_journal.decide(
                        observation, baseline_entry, "lower_authority_shadowed",
                        status="not_matched", assessment=assessment,
                    )
                    continue
                release_applicability = _trait_applies_to_release(
                    baseline, source.scope
                )
                if release_applicability is None:
                    observation_journal.decide(
                        observation, baseline_entry, "release_unknown",
                        status="unresolved", assessment=assessment,
                    )
                    partial = True
                    post_alias_non_alias_partial = True
                    reason_counts["drift_release_unknown"] += 1
                    case_material_reasons.add("case_release_unknown")
                    continue
                if not release_applicability:
                    observation_journal.decide(
                        observation, baseline_entry, "release_inapplicable",
                        status="not_matched", assessment=assessment,
                    )
                    reason_counts["drift_release_inapplicable"] += 1
                    continue
                relation = scope_relation(
                    baseline_scope,
                    source.scope,
                    first_resolution="confirmed",
                    second_resolution=source.resolution_state,
                )
                if relation != "compatible":
                    observation_journal.decide(
                        observation, baseline_entry,
                        "scope_unknown" if relation == "unknown" else "scope_incompatible",
                        status="unresolved" if relation == "unknown" else "not_matched",
                        assessment=assessment,
                    )
                    drift_scope_skipped += 1
                    reason_counts[f"drift_scope_{relation}"] += 1
                    if relation == "unknown":
                        partial = True
                        post_alias_non_alias_partial = True
                        case_material_reasons.add("case_scope_unknown")
                    continue
                observation_journal.decide(
                    observation, baseline_entry, "matched", status="matched",
                    assessment=assessment,
                )
                matches.append(
                    observation.model_copy(
                        update={
                            "character": baseline.character,
                            **(
                                {} if baseline.approved_axis_identity is not None
                                else {"trait_key": baseline.trait_key}
                            ),
                        }
                    )
                )
                if baseline.approved_axis_identity is not None:
                    axis_observation_polarities.append(
                        (observation.id, next(iter(axis_directions)))
                    )
                draft_scopes.append(source.scope)
                draft_ordinals.append(source.ordinal)
                draft_document_ids.append(source.document.id)
            if len(matches) > 24:
                for omitted in matches[24:]:
                    previous = observation_journal.decisions.get(omitted.id, {}).get(baseline_row.id) if observation_journal.enabled else None
                    if previous is not None:
                        observation_journal.decide(
                            omitted, baseline_entry, "observation_limit",
                            assessment=ObservationMatchAssessment(previous.identity_match, "observation_limit", previous.match_method),
                        )
                observation_journal.incomplete = True
                reason_counts["observation_limit"] += len(matches) - 24
                matches = matches[:24]
                axis_observation_polarities = axis_observation_polarities[:24]
                draft_scopes = draft_scopes[:24]
                draft_ordinals = draft_ordinals[:24]
                draft_document_ids = draft_document_ids[:24]
                partial = True
                post_alias_non_alias_partial = True
                case_material_reasons.add("case_observation_limit")

            case_target_identity = _baseline_hint_identity(baseline_entry)
            observation_document_ids = {
                row.evidence.document_id for row in matches
            }
            relevant_draft_document_ids = set(observation_document_ids)
            for source, chunk in planned_chunks:
                chunk_content = getattr(chunk, "content", None)
                if (
                    source.source_kind != "draft"
                    or not isinstance(chunk_content, str)
                    or not _character_appears_in_chunk(
                        baseline.character,
                        chunk_content,
                        aliases=aliases_by_character.get(_key(character_key), ()),
                    )
                ):
                    continue
                if source.scope is None:
                    relevant_draft_document_ids.add(source.document.id)
                    case_material_reasons.add(
                        "case_relevant_draft_scope_unknown"
                    )
                    continue
                if _baseline_shadowed_at_scope(
                    baseline_entry, authority_baselines, source.scope
                ):
                    continue
                release_applicability = _trait_applies_to_release(
                    baseline, source.scope
                )
                relation = scope_relation(
                    baseline_scope,
                    source.scope,
                    first_resolution="confirmed",
                    second_resolution=source.resolution_state,
                )
                if release_applicability is False or relation == "incompatible":
                    continue
                relevant_draft_document_ids.add(source.document.id)
                # Reserve at most one independent excerpt review for AFTER the
                # normal cases. Its references cannot clear their evidence debt.
                if (
                    self.observation_applicable and (settings._character_habit_scope_review_v1
                        or settings._character_habit_scope_review_policy == HABIT_SCOPE_POLICY_V2)
                    and habit_scope_job is None and baseline.dimension == "contextual_behavior"
                    and release_applicability is True and relation == "compatible"
                    and id(chunk) in scope_chunk_ids and source.input_id in draft_actor_sources
                    and actor_guard_alias_map.get(_key(baseline.character)) == (character_key,)
                    and len(baseline.evidence[0].text) <= 600
                ):
                    context_targets = server_contexts[source.document.id].targets
                    target = next((t for t in context_targets if _target_hint_identity(t) == case_target_identity
                                   and t.habit_contexts == baseline.contexts and t.baseline_hint == baseline.statement), None)
                    if target is not None:
                        excluded_lines = {
                            n for obs in matches if obs.evidence.document_id == source.document.id
                            for n in range(obs.evidence.line_start, obs.evidence.line_end + 1)
                        }
                        window_builder = (habit_scope_windows_v2
                            if settings._character_habit_scope_review_policy == HABIT_SCOPE_POLICY_V2 else habit_scope_windows)
                        windows = window_builder(target, draft_actor_sources[source.input_id], source.document.content,
                                                 start=chunk.global_line_start, chunk_text=chunk_content,
                                                 excluded_lines=excluded_lines)
                        if windows:
                            habit_scope_job = (windows, baseline_entry, source)
                if release_applicability is None:
                    case_material_reasons.add(
                        "case_relevant_draft_release_unknown"
                    )
                if relation == "unknown":
                    case_material_reasons.add(
                        "case_relevant_draft_scope_unknown"
                    )
            for document_id in relevant_draft_document_ids:
                source = frozen_by_document.get(document_id)
                planned_count = planned_primary_chunks_by_document.get(
                    document_id, 0
                )
                completed_count = completed_primary_chunks_by_document.get(
                    document_id, 0
                )
                if source is None or source.source_kind != "draft":
                    case_material_reasons.add(
                        "case_observation_source_unavailable"
                    )
                    continue
                if planned_count <= 0 or (completed_count != planned_count and not claim_resolution.repairs_document(
                    document_id, baseline_row.candidate_id, planned_count - completed_count,
                )):
                    case_material_reasons.add(
                        "case_draft_package_incomplete"
                    )
                context = server_contexts.get(document_id)
                if baseline.polarity in {"positive", "negative"} and (
                    context is None
                    or case_target_identity
                    not in {
                        _target_hint_identity(target)
                        for target in context.targets
                    }
                ):
                    case_material_reasons.add(
                        "case_baseline_context_incomplete"
                    )
                targeted_reasons = set(target_material_gaps.get((document_id, case_target_identity), set()))
                if claim_resolution.repairs_targeted(source.input_id, baseline_row.candidate_id):
                    targeted_reasons -= {"targeted_package_incomplete", "semantic_binding_unresolved"}
                case_material_reasons.update(targeted_reasons)
            case_material_coverage: Literal["complete", "partial"] = (
                "partial" if case_material_reasons else "complete"
            )
            case_material_assessed = bool(
                matches or relevant_draft_document_ids
            )
            if case_material_assessed:
                if case_material_coverage == "complete":
                    case_material_complete_count += 1
                else:
                    case_material_partial_count += 1
                    case_material_partial_reason_counts.update(
                        sorted(case_material_reasons)
                    )
            if not matches:
                case_trace.append(
                    _safe_case_trace(
                        character_key=character_key,
                        baseline=baseline,
                        baseline_entry=baseline_entry,
                        matched_observation_count=0,
                        matched_observations=(),
                        prepare_reason="no_matching_observation",
                        material_coverage=(
                            case_material_coverage
                            if case_material_assessed else "not_applicable"
                        ),
                        material_coverage_reasons=tuple(
                            sorted(case_material_reasons)
                        ),
                        review=None,
                        final_outcome="unverifiable",
                        visible=False,
                        promote_reason="no_matching_observation",
                    )
                )
                continue
            legacy_support = _find_support_evidence(
                baseline=baseline,
                baseline_scope=baseline_scope,
                draft_scopes=tuple(draft_scopes),
                draft_ordinals=tuple(draft_ordinals),
                draft_document_ids=tuple(draft_document_ids),
                documents=frozen,
                limit=settings.character_drift_max_support_evidence,
            )
            case_id = "cdc_" + hashlib.sha256(
                (
                    baseline_row.candidate_id
                    + "|"
                    + "|".join(row.id for row in matches)
                ).encode("utf-8")
            ).hexdigest()[:32]
            case = CharacterDriftCase(
                id=case_id,
                baseline=baseline,
                observations=tuple(matches),
                support_evidence=legacy_support,
                scope_compatibility="compatible",
                material_coverage=case_material_coverage,
                explanation_coverage="not_run",
                approved_axis_bound_observation_ids=(
                    tuple(row.id for row in matches)
                    if baseline.approved_axis_identity is not None else ()
                ),
                approved_axis_observation_polarities=(
                    tuple(axis_observation_polarities)
                    if baseline.approved_axis_identity is not None else ()
                ),
            )
            prepared = prepare_character_drift(
                case, review_policy=CHARACTER_REVIEW_POLICY_VERSION
            )
            prepared = with_target_focus(prepared, settings._character_target_focus_policy)
            if prepared.matching_observations:
                explanation_review_required_cases += 1
                if not settings.character_explanation_review_v1:
                    # A disabled semantic explanation pass is an explicit
                    # coverage gap, not proof that no growth, disguise or
                    # temporary-state explanation exists. The case remains a
                    # review clue and the stage cannot claim full coverage.
                    explanation_stage_partial = True
                    explanation_review_partial_cases += 1
                    reason_counts["explanation_review_not_run"] += 1
            if (
                settings.character_explanation_review_v1
                and prepared.matching_observations
            ):
                # The legacy regex path is useful as a default-off fallback,
                # but it must not certify explanations once semantic review is
                # enabled.  The new path exhaustively segments eligible frozen
                # sources when bounded, then returns only relation-reviewed
                # G/X/P evidence.  Ranking never upgrades partial coverage.
                explanation_coverage: Literal["complete", "partial"] = "complete"
                semantic_support: tuple[SupportEvidence, ...] = ()
                explanation_window_coverage = _ExplanationWindowCoverage()
                selected_sources = tuple(
                    frozen_by_document.get(row.evidence.document_id)
                    for row in prepared.matching_observations
                )
                if any(source is None or source.scope is None for source in selected_sources):
                    explanation_coverage = "partial"
                    explanation_stage_partial = True
                    reason_counts["explanation_source_unavailable"] += 1
                else:
                    explanation_specs, explanation_window_coverage = (
                        _explanation_window_specs_with_coverage(
                            baseline=baseline,
                            baseline_scope=baseline_scope,
                            observations=prepared.matching_observations,
                            draft_scopes=tuple(
                                source.scope  # type: ignore[union-attr]
                                for source in selected_sources
                            ),
                            draft_ordinals=tuple(
                                source.ordinal  # type: ignore[union-attr]
                                for source in selected_sources
                            ),
                            draft_document_ids=tuple(
                                source.document.id  # type: ignore[union-attr]
                                for source in selected_sources
                            ),
                            documents=frozen,
                            limit=(
                                settings.character_explanation_max_windows_per_case
                            ),
                            segment_cache=explanation_segment_cache,
                            assertion_policy=assertion_policy,
                        )
                    )
                    if explanation_window_coverage.hard_incomplete:
                        explanation_coverage = "partial"
                        explanation_stage_partial = True
                        explanation_review_truncated_cases += 1
                        reason_counts["explanation_candidate_window_truncated"] += 1
                    retained_specs: list[_ExplanationWindowSpec] = []
                    prefiltered_other_actor = 0
                    for spec in explanation_specs:
                        actors = _explicit_confirmed_actor_keys(
                            spec.evidence.text,
                            actor_literals_by_character=actor_literals_by_character,
                        )
                        if (
                            spec.promotion_cap == "definitive"
                            and len(actors) == 1
                            and _key(character_key) not in actors
                        ):
                            prefiltered_other_actor += 1
                            continue
                        retained_specs.append(spec)
                    explanation_specs = tuple(retained_specs)
                    if prefiltered_other_actor:
                        reason_counts[
                            "explanation_other_actor_window_prefiltered"
                        ] += prefiltered_other_actor
                    explanation_review_candidate_count += len(explanation_specs)
                    if explanation_specs:
                        remaining = stage_budget - usage.charged_tokens
                        final_review_reserve = (
                            settings.character_drift_token_budget
                            if prepared.reviewer_eligible else 0
                        )
                        explanation_available = max(
                            0, remaining - final_review_reserve
                        )
                        if explanation_available < 512:
                            explanation_coverage = "partial"
                            explanation_stage_partial = True
                            reason_counts["explanation_token_budget"] += 1
                        else:
                            explanation_settings = settings.model_copy(
                                update={
                                    "character_explanation_token_budget": min(
                                        settings.character_explanation_token_budget,
                                        explanation_available,
                                    )
                                }
                            )
                            explanation_candidates = tuple(
                                ExplanationCandidate(
                                    citation=f"E{index:02d}",
                                    source_kind=spec.source_kind,  # type: ignore[arg-type]
                                    publication_status=spec.publication_status,  # type: ignore[arg-type]
                                    authority_tier=spec.authority_tier,  # type: ignore[arg-type]
                                    resolution_state="confirmed",
                                    source_ordinal=spec.source_ordinal,
                                    eligible_draft_document_ids=(
                                        spec.eligible_draft_document_ids
                                    ),
                                    promotion_cap=spec.promotion_cap,
                                    evidence=spec.evidence.model_copy(deep=True),
                                )
                                for index, spec in enumerate(
                                    explanation_specs, start=1
                                )
                            )
                            explanation_observations = tuple(
                                ExplanationObservationSummary(
                                    citation=f"C{index:02d}",
                                    observation_id=observation.id,
                                    statement=observation.statement,
                                    key_object=_explanation_observation_key_object(
                                        baseline_entry, observation
                                    ),
                                    document_id=observation.evidence.document_id,
                                    source_ordinal=(
                                        selected_sources[index - 1].ordinal  # type: ignore[union-attr]
                                    ),
                                    evidence=observation.evidence.model_copy(
                                        deep=True
                                    ),
                                )
                                for index, observation in enumerate(
                                    prepared.matching_observations, start=1
                                )
                            )
                            self.checkpoint()
                            checkpoint_failure: BaseException | None = None

                            def explanation_checkpoint() -> None:
                                """Tag only failures raised by the checkpoint channel."""

                                nonlocal checkpoint_failure
                                try:
                                    self.checkpoint()
                                except BaseException as exc:
                                    checkpoint_failure = exc
                                    raise

                            try:
                                explanation_result = (
                                    run_character_explanation_review(
                                        explanation_candidates,
                                        baseline=ExplanationBaselineSummary(
                                            character=baseline.character,
                                            dimension=baseline.dimension,
                                            trait_key=baseline.trait_key,
                                            key_object=baseline.key_object,
                                            statement=baseline.statement,
                                            approved_axis_definition=(
                                                baseline.approved_axis_definition
                                            ),
                                            axis_positive_proposition=(
                                                baseline.axis_positive_proposition
                                            ),
                                        ),
                                        observations=explanation_observations,
                                        provider=self.provider,
                                        settings=explanation_settings,
                                        checkpoint=explanation_checkpoint,
                                    )
                                )
                            except Exception as exc:
                                # The semantic reviewer is fail-closed for its
                                # own provider/response failures.  An exception
                                # that came specifically from the supplied
                                # checkpoint is different: it is the caller's
                                # cooperative stop signal and must retain both
                                # its type and object identity on propagation.
                                if exc is checkpoint_failure:
                                    raise
                                explanation_coverage = "partial"
                                explanation_stage_partial = True
                                reason_counts["explanation_internal_failure"] += 1
                            else:
                                usage.add(explanation_result.diagnostics)
                                explanation_review_attempted_calls += (
                                    explanation_result.diagnostics.attempted_calls
                                )
                                explanation_review_completed_batches += (
                                    explanation_result.diagnostics.completed_batches
                                )
                                explanation_review_failed_batches += (
                                    explanation_result.diagnostics.failed_batches
                                )
                                for code, count in (
                                    explanation_result.diagnostics
                                    .contract_failure_counts.items()
                                ):
                                    if count:
                                        reason_counts[
                                            f"explanation_contract_{code}"
                                        ] += count
                                explanation_contract_regeneration_attempted_calls += (
                                    explanation_result.diagnostics
                                    .contract_regeneration_attempted_calls
                                )
                                explanation_contract_regeneration_recovered_batches += (
                                    explanation_result.diagnostics
                                    .contract_regeneration_recovered_batches
                                )
                                explanation_citation_order_normalized_batches += (
                                    explanation_result.diagnostics
                                    .citation_order_normalized_batches
                                )
                                successful_model_calls += (
                                    explanation_result.diagnostics.completed_batches
                                )
                                if growth_direction_policy:
                                    unresolved_growth = explanation_result.diagnostics.unresolved_growth_direction_count
                                    if unresolved_growth:
                                        reason_counts["explanation_growth_direction_unresolved"] += unresolved_growth
                                    for identity, receipt in _published_growth_direction_receipts(
                                        explanation_result.growth_directions,
                                        observations=explanation_observations,
                                        frozen_by_document=frozen_by_document,
                                        character_key=character_key,
                                        actor_literals_by_character=actor_literals_by_character,
                                        case_id=case_id,
                                        confirmed_candidate_id=baseline_row.candidate_id,
                                        baseline_payload_sha256=baseline_row.payload_sha256,
                                    ):
                                        if identity in conflicted_growth_links:
                                            continue
                                        existing = growth_direction_receipts.get(identity)
                                        if existing is not None:
                                            if existing["direction"] != receipt["direction"]:
                                                growth_direction_receipts.pop(identity)
                                                conflicted_growth_links.add(identity)
                                                growth_direction_omitted += 1
                                            continue
                                        if len(growth_direction_receipts) >= MAX_GROWTH_DIRECTION_RECEIPTS:
                                            growth_direction_omitted += 1
                                            continue
                                        growth_direction_receipts[identity] = receipt
                                for failure_reason in (
                                    explanation_result.diagnostics.failure_reasons
                                ):
                                    reason_counts[
                                        f"explanation_{failure_reason}"
                                    ] += 1
                                scoped_support, cross_actor_rejected = (
                                    _without_cross_actor_definitive_support(
                                        explanation_result.support_evidence,
                                        target_character_key=character_key,
                                        actor_literals_by_character=(
                                            actor_literals_by_character
                                        ),
                                    )
                                )
                                if cross_actor_rejected:
                                    reason_counts[
                                        "explanation_cross_actor_support_rejected"
                                    ] += cross_actor_rejected
                                semantic_support, support_truncated = (
                                    _select_semantic_explanation_support(
                                        scoped_support,
                                        limit=(
                                            settings.character_drift_max_support_evidence
                                        ),
                                    )
                                )
                                explanation_review_emitted_support += len(
                                    semantic_support
                                )
                                kept_support = []
                                for support in semantic_support:
                                    if support.assertion_binding_v1 is not None:
                                        if len(assertion_receipts) >= MAX_ASSERTION_RECEIPTS:
                                            assertion_receipts_omitted += 1
                                            support_truncated = True
                                            continue
                                        assertion_receipts.append({
                                            "case_id": case_id, "confirmed_candidate_id": baseline_row.candidate_id,
                                            "baseline_payload_sha256": baseline_row.payload_sha256,
                                            "support_id": support.id, "kind": support.kind,
                                            "binding": support.assertion_binding_v1,
                                        })
                                    kept_support.append(support)
                                semantic_support = tuple(kept_support)
                                if (
                                    explanation_result.coverage != "complete"
                                    or support_truncated
                                ):
                                    explanation_coverage = "partial"
                                    explanation_stage_partial = True
                                    if support_truncated:
                                        reason_counts[
                                            "explanation_support_limit"
                                        ] += 1
                if explanation_window_coverage.compound_observation_ids:
                    reviewed_possible_only_ids = {
                        observation_id
                        for spec in explanation_specs
                        if spec.promotion_cap in {"possible_only", "assertion_bound"}
                        for observation_id in spec.compound_observation_ids
                    }
                    compound_debt_closed = (
                        explanation_coverage == "complete"
                        and (
                            set(
                                explanation_window_coverage
                                .compound_observation_ids
                            ) <= reviewed_possible_only_ids
                            or _compound_explanation_debt_is_closed(
                                observations=prepared.matching_observations,
                                compound_observation_ids=(
                                    explanation_window_coverage
                                    .compound_observation_ids
                                ),
                                support_evidence=semantic_support,
                            )
                        )
                    )
                    if not compound_debt_closed:
                        explanation_coverage = "partial"
                        explanation_stage_partial = True
                        reason_counts[
                            "explanation_compound_line_unresolved"
                        ] += 1
                if explanation_coverage != "complete":
                    explanation_review_partial_cases += 1
                else:
                    explanation_review_complete_cases += 1
                case = case.model_copy(
                    update={
                        "support_evidence": semantic_support,
                        "explanation_coverage": explanation_coverage,
                    }
                )
                prepared = prepare_character_drift(
                    case, review_policy=CHARACTER_REVIEW_POLICY_VERSION
                )
                prepared = with_target_focus(prepared, settings._character_target_focus_policy)
            drift_considered += 1
            if prepared.unreviewed_observation_count > 0:
                partial = True
                post_alias_non_alias_partial = True
                reason_counts["review_observation_pool_incomplete"] += 1
            if (prepared.matching_observations
                    and prepared.case.explanation_coverage != "complete"):
                explanation_partial_candidate_ids.add(baseline_row.candidate_id)
            review: CharacterReviewResult | None = None
            if (
                prepared.reviewer_eligible and prepared.case.baseline.dimension == "contextual_behavior"
                and settings._character_habit_prior_scene_policy == HABIT_PRIOR_SCENE_POLICY_V1
            ):
                remaining_references = MAX_HABIT_PRIOR_SCENE_REFS - len(prior_scene_references)
                prior_scenes = []
                for observation in prepared.matching_observations:
                    if len(prior_scenes) >= remaining_references:
                        break
                    source = frozen_by_document.get(observation.evidence.document_id)
                    if source is None or source.source_kind != "draft" or source.scope is None:
                        continue
                    if _frozen_source_ref(observation.evidence, frozen_by_document) is None:
                        continue
                    scene = habit_prior_scene_for_observation(observation, frozen_content=source.document.content)
                    if scene is not None and _frozen_source_ref(scene.evidence, frozen_by_document) is not None:
                        prior_scenes.append(scene)
                if prior_scenes:
                    prepared = with_habit_prior_scenes(prepared, HABIT_PRIOR_SCENE_POLICY_V1, tuple(prior_scenes))
            if prepared.reviewer_eligible:
                remaining = stage_budget - usage.charged_tokens
                if remaining >= 256:
                    review_settings = settings.model_copy(
                        update={
                            "character_drift_token_budget": min(
                                settings.character_drift_token_budget,
                                remaining,
                            )
                        }
                    )
                    review = CharacterConsistencyReviewer(
                        self.provider,
                        settings=review_settings,
                        checkpoint=self.checkpoint,
                    ).review(prepared)
                    usage.add(review.diagnostics)
                    drift_reviewed += review.diagnostics.attempted_calls
                    if review.diagnostics.contract_failure is not None:
                        drift_correction_attempts += int(review.diagnostics.attempted_calls == 2)
                        drift_correction_recoveries += int(review.diagnostics.correction_status == "recovered")
                    if review.diagnostics.outcome == "completed":
                        successful_model_calls += 1
                    elif review.diagnostics.outcome in {"degraded", "skipped"}:
                        partial = True
                        post_alias_non_alias_partial = True
                        reason_counts[
                            f"review_{review.diagnostics.reason}"
                        ] += 1
                else:
                    partial = True
                    post_alias_non_alias_partial = True
                    reason_counts["stage_token_budget"] += 1

            review_for_promotion = review
            if (
                review is not None
                and review.diagnostics.outcome == "completed"
                and review.decision is not None
                and (
                    not _review_citation_binding_complete(prepared, review)
                    or (
                        prepared.review_policy == CHARACTER_REVIEW_POLICY_VERSION
                        and _reviewed_events_receipt(
                            prepared, review, candidate_id=baseline_row.candidate_id,
                            comparison_key=_case_trace_comparison_key(baseline, baseline_entry),
                            frozen_by_document=frozen_by_document,
                        ) is None
                    )
                )
            ):
                # A verdict whose handles cannot be projected back to the
                # frozen B/C table must not become a formal issue or silently
                # fall back to arbitrary first evidence rows.
                partial = True
                post_alias_non_alias_partial = True
                reason_counts["review_citation_binding_invalid"] += 1
                review_for_promotion = CharacterReviewResult(
                    diagnostics=review.diagnostics.model_copy(
                        update={
                            "outcome": "degraded",
                            "reason": "citation_binding_invalid",
                        }
                    )
                )

            prior_scene_references.extend(_habit_prior_scene_references(
                prepared, review_for_promotion, baseline_row, frozen_by_document,
            ))
            promoted = promote_character_drift(
                prepared,
                review_for_promotion,
                sensitivity=settings.character_consistency_sensitivity,
            )
            baseline_spans = prepared.case.baseline.evidence
            current_spans = prepared.matching_observations
            evidence_pair_reason = None
            if not baseline_spans or not current_spans:
                evidence_pair_reason = "drift_evidence_pair_missing"
            elif not _review_has_exact_citation_binding(
                prepared, review_for_promotion
            ):
                # Completed reviews and safely retained first-pass decisions
                # are checked against the exact B/C handles they cite.  Only a
                # server-selected clue with no usable review citations relies
                # on the first minimum evidence pair.
                baseline_ref = baseline_spans[0]
                current_ref = current_spans[0].evidence
                if _character_evidence_identity(
                    baseline_ref
                ) == _character_evidence_identity(current_ref):
                    evidence_pair_reason = "drift_evidence_pair_not_distinct"
            scoped_review_clue = (
                promoted.outcome == "unverifiable"
                and promoted.reason in {
                    "scoped_axis_applicability_not_proven",
                    "scoped_axis_applicability_unclear",
                    "scoped_axis_event_independence_unproven",
                }
            )
            case_trace.append(
                _safe_case_trace(
                    character_key=character_key,
                    baseline=baseline,
                    baseline_entry=baseline_entry,
                    matched_observation_count=len(prepared.matching_observations),
                    matched_observations=prepared.matching_observations,
                    prepared=prepared,
                    prepare_reason=prepared.reason,
                    material_coverage=prepared.case.material_coverage,
                    material_coverage_reasons=tuple(
                        sorted(case_material_reasons)
                    ),
                    review=review_for_promotion,
                    final_outcome=promoted.outcome,
                    visible=(
                        promoted.visible
                        or promoted.outcome == "needs_confirmation"
                        or scoped_review_clue
                    ) and evidence_pair_reason is None,
                    promote_reason=evidence_pair_reason or promoted.reason,
                    frozen_by_document=frozen_by_document,
                    target_observations=tuple(matches),
                )
            )
            if promoted.outcome == "unverifiable":
                drift_unverifiable += 1
                partial = True
                post_alias_non_alias_partial = True
                reason_counts[f"drift_{promoted.reason}"] += 1
            if promoted.outcome == "no_issue":
                drift_no_issue += 1
                continue
            if (
                promoted.outcome == "unverifiable"
                and not promoted.visible
                and not scoped_review_clue
            ):
                continue
            if promoted.outcome not in {"conflict", "needs_confirmation", "unverifiable"}:
                continue
            if promoted.outcome != "conflict" and not promoted.visible:
                reason_counts["review_clue_formal_threshold_not_met"] += 1
            if evidence_pair_reason is not None:
                partial = True
                post_alias_non_alias_partial = True
                reason_counts[evidence_pair_reason] += 1
                continue
            finding = _to_issue(
                promoted=promoted,
                prepared=prepared,
                review=review_for_promotion,
                confirmed_candidate_id=baseline_row.candidate_id,
                judgement=(
                    review_for_promotion.decision.verdict
                    if (
                        review_for_promotion is not None
                        and review_for_promotion.decision is not None
                    )
                    else (
                        "deterministic_conflict"
                        if prepared.deterministic_conflict
                        else promoted.outcome
                    )
                ),
                frozen_by_document=frozen_by_document,
                comparison_key=_case_trace_comparison_key(baseline, baseline_entry),
            )
            if finding.metadata.get("reviewed_events") is not None:
                finding.metadata[MATERIAL_REVIEW_KEY] = material_ledger.for_case(
                    case_id=case_id, candidate_id=baseline_row.candidate_id,
                    reviewed_events=finding.metadata["reviewed_events"],
                    target_key=case_target_identity,
                    draft_document_ids=relevant_draft_document_ids,
                    case_reasons=case_material_reasons,
                )
            if promoted.outcome == "conflict":
                issues.append(finding)
            else:
                review_clues.append(finding)

        if len(review_baselines) > settings.character_consistency_max_candidates_per_run:
            partial = True
            post_alias_non_alias_partial = True
            reason_counts["baseline_limit"] += len(review_baselines) - (
                settings.character_consistency_max_candidates_per_run
            )

        # A stage-wide partial remains true.  A separate, source-bound record
        # describes whether one confirmed comparison was completely processed;
        # consumers must not manufacture this from old material_coverage alone.
        baseline_by_digest = {
            hashlib.sha256(entry[0].candidate_id.encode("utf-8")).hexdigest(): entry
            for entry in review_baselines
        }
        for trace in case_trace:
            entry = baseline_by_digest.get(trace.get("confirmed_candidate_id_sha256"))
            if entry is None:
                continue
            trace["target_coverage"] = _target_coverage_certificate(
                trace,
                baseline=entry[1],
                unresolved_alias_observations=tuple(unresolved_alias_observations),
                formal_signals=signals,
                frozen_by_document=frozen_by_document,
                target_aliases=aliases_by_character.get(_key(entry[3]), ()),
                processing={
                    "planned_chunks": len(planned_chunks),
                    "processed_chunks": processed_chunks,
                    "model_completed_chunks": model_completed_chunks,
                    "model_incomplete_chunks": len(planned_chunks) - model_completed_chunks,
                    "model_uncalled_chunks": len(planned_chunks) - model_called_chunks,
                },
                pre_alias_partial=partial_before_alias_resolution,
                baseline_limit=bool(reason_counts["baseline_limit"]),
                post_alias_non_alias_partial=post_alias_non_alias_partial,
                explanation_processing_partial=explanation_stage_partial,
                other_explanation_processing_partial=(
                    bool(explanation_partial_candidate_ids - {entry[0].candidate_id})
                    or explanation_stage_partial and not explanation_partial_candidate_ids
                ),
            )

        stage_partial = partial or explanation_stage_partial
        if explanation_review_required_cases == 0:
            explanation_coverage_summary = "not_applicable"
        elif (
            explanation_review_complete_cases
            == explanation_review_required_cases
        ):
            explanation_coverage_summary = "complete"
        elif not settings.character_explanation_review_v1:
            explanation_coverage_summary = "not_run"
        else:
            explanation_coverage_summary = "partial"
        if usage.attempted_calls and successful_model_calls == 0:
            outcome = "degraded"
            reason_code = "model_stage_unavailable"
        else:
            outcome = "partial" if stage_partial else "completed"
            reason_code = "bounded_partial" if stage_partial else "completed"
        if habit_scope_job is not None:
            self.checkpoint()
            windows, (trait_row, trait, _, _), source = habit_scope_job
            scope_reviewer = (review_habit_scope_v2
                if settings._character_habit_scope_review_policy == HABIT_SCOPE_POLICY_V2 else review_habit_scope)
            offsets, scope_diagnostics = scope_reviewer(
                windows, trait, provider=self.provider, settings=settings, budget=stage_budget - usage.charged_tokens,
            )
            usage.add(scope_diagnostics)
            reason_counts[f"habit_scope_{scope_diagnostics.reason}"] += 1
            for positions in offsets:
                ref = dict(candidate_id=trait_row.candidate_id, baseline_input_id=trait_row.id,
                           baseline_payload_sha256=trait_row.payload_sha256, baseline_evidence_index=0,
                           draft_input_id=source.input_id, draft_document_id=source.document.id,
                           draft_content_sha256=source.content_sha256, **positions)
                habit_scope_refs.append({**ref, "ref_sha256": payload_sha256(ref)})

        diagnostics = _diagnostics(
            outcome=outcome,
            reason_code=reason_code,
            usage=usage,
            reasons=reason_counts,
            source_total=len(frozen),
            source_eligible=len(eligible),
            planned_chunks=len(planned_chunks),
            processed_chunks=processed_chunks,
            model_called_chunks=model_called_chunks,
            model_completed_chunks=model_completed_chunks,
            model_uncalled_chunks=len(planned_chunks) - model_called_chunks,
            model_incomplete_chunks=len(planned_chunks) - model_completed_chunks,
            chunk_limit=settings.character_consistency_max_chunks_per_run,
            signal_count=len(signals),
            signal_ignored_duplicate_count=signal_ignored_duplicates,
            draft_observation_count=len(draft_signals),
            pending_candidate_count=len(pending),
            persisted_created=persisted_created,
            persisted_reused=persisted_reused,
            persisted_failed=persisted_failed,
            persisted_scope_skipped=persisted_scope_skipped,
            confirmed_trait_count=len(baselines),
            context_eligible_trait_count=context_eligible_traits,
            context_included_trait_count=context_included_traits,
            ambiguous_hint_trait_count=ambiguous_hint_traits,
            context_truncated_document_count=context_truncated_documents,
            targeted_eligible_target_count=targeted_eligible_targets,
            targeted_selected_target_count=targeted_selected_targets,
            targeted_truncated_target_count=targeted_truncated_targets,
            targeted_pass_scheduled_count=targeted_passes_scheduled,
            targeted_pass_attempted_count=targeted_passes_attempted,
            targeted_pass_completed_count=targeted_passes_completed,
            targeted_empty_pass_count=targeted_empty_passes,
            targeted_record_accepted_count=targeted_records_accepted,
            targeted_record_rejected_count=targeted_records_rejected,
            targeted_record_ignored_duplicate_count=(
                targeted_records_ignored_duplicates
            ),
            targeted_signal_added_count=targeted_signals_added,
            targeted_budget_exhausted_target_count=(
                targeted_budget_exhausted_targets
            ),
            targeted_fully_processed_chunk_count=(
                targeted_fully_processed_draft_chunks
            ),
            targeted_verification_first_empty_target_count=(
                targeted_verification_first_empty_targets
            ),
            targeted_verification_eligible_target_count=(
                targeted_verification_eligible_targets
            ),
            targeted_verification_no_candidate_target_count=(
                targeted_verification_no_candidate_targets
            ),
            targeted_verification_candidate_line_count=(
                targeted_verification_candidate_lines
            ),
            targeted_verification_candidate_line_truncated_count=(
                targeted_verification_candidate_lines_truncated
            ),
            targeted_verification_scheduled_count=(
                targeted_verification_scheduled
            ),
            targeted_verification_attempted_count=(
                targeted_verification_attempted
            ),
            targeted_verification_completed_count=(
                targeted_verification_completed
            ),
            targeted_verification_empty_count=targeted_verification_empty,
            targeted_verification_signal_added_count=(
                targeted_verification_signals_added
            ),
            targeted_verification_budget_exhausted_count=(
                targeted_verification_budget_exhausted
            ),
            targeted_reviewer_reserve_tokens=targeted_reviewer_reserve_tokens,
            token_admission_omitted_count=token_admission_omitted,
            ambiguous_alias_count=ambiguous_aliases,
            drift_considered=drift_considered,
            drift_reviewed=drift_reviewed,
            drift_correction_attempted_call_count=drift_correction_attempts,
            drift_correction_recovered_case_count=drift_correction_recoveries,
            drift_unverifiable=drift_unverifiable,
            drift_no_issue=drift_no_issue,
            drift_scope_skipped=drift_scope_skipped,
            explanation_review_enabled=(
                settings.character_explanation_review_v1
            ),
            explanation_review_candidate_count=(
                explanation_review_candidate_count
            ),
            explanation_review_attempted_call_count=(
                explanation_review_attempted_calls
            ),
            explanation_review_completed_batch_count=(
                explanation_review_completed_batches
            ),
            explanation_review_failed_batch_count=(
                explanation_review_failed_batches
            ),
            explanation_review_emitted_support_count=(
                explanation_review_emitted_support
            ),
            explanation_contract_regeneration_attempted_call_count=(
                explanation_contract_regeneration_attempted_calls
            ),
            explanation_contract_regeneration_recovered_batch_count=(
                explanation_contract_regeneration_recovered_batches
            ),
            explanation_citation_order_normalized_batch_count=(
                explanation_citation_order_normalized_batches
            ),
            explanation_review_partial_case_count=(
                explanation_review_partial_cases
            ),
            explanation_review_truncated_case_count=(
                explanation_review_truncated_cases
            ),
            explanation_review_required_case_count=(
                explanation_review_required_cases
            ),
            explanation_review_complete_case_count=(
                explanation_review_complete_cases
            ),
            case_material_complete_count=case_material_complete_count,
            case_material_partial_count=case_material_partial_count,
            issue_count=len(issues),
            review_clue_count=len(review_clues),
            stage_token_budget=stage_budget,
            configured_stage_token_budget=(
                settings.character_consistency_stage_token_budget
            ),
            remaining_run_tokens_at_stage_start=remaining_run_tokens,
            sensitivity=settings.character_consistency_sensitivity,
            material_coverage="partial" if partial else "complete",
            explanation_coverage=explanation_coverage_summary,
            case_material_partial_reason_counts=(
                case_material_partial_reason_counts
            ),
            case_trace=case_trace,
            accepted_signal_histogram=accepted_signal_histogram,
            candidate_eligibility=candidate_eligibility,
            accepted_draft_observation_refs=accepted_draft_observation_refs,
            accepted_draft_observation_total=accepted_draft_observation_total,
            accepted_draft_observation_refs_truncated=(
                accepted_draft_observation_refs_truncated
            ),
            token_admission_events=token_admission_events,
            evidence_mismatch_counts=evidence_mismatch_counts,
            failure_diagnostic_chunks=failure_diagnostic_chunks,
            failure_diagnostic_chunks_omitted_count=failure_diagnostic_chunks_omitted,
            scope_review_slot_conflict_counts=scope_review_slot_conflict_counts,
            scope_review_basis_invalid_counts=scope_review_basis_invalid_counts,
            target_bound_slot_conflict_counts=target_bound_slot_conflict_counts,
            evidence_mismatch_chunks=evidence_mismatch_chunks,
            evidence_mismatch_chunks_omitted_count=(
                evidence_mismatch_chunks_omitted
            ),
            core_label_scope_counts=core_label_scope_counts,
            accepted_model_core_without_literal_label_count=(
                accepted_model_core_without_literal_label_count
            ),
            support_trace_enabled=settings.character_signal_support_trace_v1,
            support_trace_chunks=support_trace_chunks,
            support_trace_chunks_omitted_count=support_trace_chunks_omitted,
            draft_trace_enabled=settings.character_signal_draft_trace_v1,
            draft_trace_chunks=draft_trace_chunks,
            draft_trace_chunks_omitted_count=draft_trace_chunks_omitted,
            baseline_trace_enabled=settings.character_signal_baseline_trace_v1,
            baseline_trace_chunks=baseline_trace_chunks,
            baseline_trace_chunks_omitted_count=baseline_trace_chunks_omitted,
        )
        if habit_scope_refs:
            diagnostics["habit_scope_refs_v1"] = habit_scope_refs
        if assertion_receipts or assertion_receipts_omitted:
            diagnostics[EXPLANATION_ASSERTION_REFS_KEY] = assertion_receipt_payload(
                assertion_receipts, assertion_receipts_omitted)
        if growth_direction_receipts or growth_direction_omitted:
            diagnostics[GROWTH_DIRECTION_REFS_KEY] = growth_direction_receipt_payload(
                list(growth_direction_receipts.values()), growth_direction_omitted,
            )
        if prior_scene_references:
            diagnostics[HABIT_PRIOR_SCENE_REFS_KEY] = habit_prior_scene_receipt_payload(prior_scene_references)
        if claim_payload := claim_resolution.payload():
            diagnostics[CLAIM_RESOLUTION_KEY] = claim_payload
        if settings.character_target_bound_draft_review_v3 and eligible_draft_count:
            diagnostics["targeted_verification_trace_v1"] = {
                "schema_version": "targeted-verification-trace-v1",
                "chunks": verification_trace_chunks,
                "omitted_count": verification_trace_omitted,
            }
        if (
            self.observation_applicable and eligible_draft_count
            and not reason_counts["invalid_confirmed_trait_snapshot"]
        ):
            diagnostics["target_assessment_summary_v1"] = _target_assessment_summary(
                case_trace, eligible_targets=set(baseline_by_digest),
            )
        observation_journal.incomplete = observation_journal.incomplete or (
            model_completed_chunks != len(planned_chunks)
            or bool(excluded_document_ids)
            or targeted_passes_completed != targeted_passes_scheduled
            or bool(targeted_truncated_targets)
            or bool(targeted_budget_exhausted_targets)
            or bool(targeted_verification_budget_exhausted)
            or bool(reason_counts["draft_preference_coverage_incomplete"])
            or bool(reason_counts["invalid_confirmed_trait_snapshot"])
        )
        provisional_clues, provisional_truncated = _safe_provisional_draft_clues(
            provisional_draft_candidates, accepted_signals=signals
        )
        return CharacterConsistencyStageResult(
            issues=tuple(issues),
            review_clues=tuple(review_clues),
            diagnostics=diagnostics,
            provisional_draft_clues=provisional_clues,
            provisional_draft_clues_truncated=provisional_truncated,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            charged_tokens=usage.charged_tokens,
            model_used=successful_model_calls > 0,
        )

    def _bind_frozen_documents(
        self,
        db,
        *,
        run_id: str,
        documents: list[DocumentInput],
        metadata: list[dict[str, Any]],
        reasons: Counter[str],
        excluded_document_ids: frozenset[str] = frozenset(),
    ) -> list[_FrozenDocument]:
        rows = list(
            db.scalars(
                select(AnalysisRunInputRow)
                .where(AnalysisRunInputRow.run_id == run_id)
                .order_by(AnalysisRunInputRow.ordinal, AnalysisRunInputRow.id)
            ).all()
        )
        if len(rows) != len(documents) or len(rows) != len(metadata):
            raise ValueError("frozen document projection is incomplete")
        documents_by_id = {row.id: row for row in documents}
        metadata_by_id = {str(row.get("document_id")): row for row in metadata}
        if len(documents_by_id) != len(documents) or len(metadata_by_id) != len(metadata):
            raise ValueError("frozen document projection contains duplicate ids")
        if (
            type(excluded_document_ids) is not frozenset
            or not excluded_document_ids <= documents_by_id.keys()
        ):
            raise ValueError("frozen document exclusion is misbound")

        result: list[_FrozenDocument] = []
        for row in rows:
            document = documents_by_id.get(row.document_id)
            item = metadata_by_id.get(row.document_id)
            if document is None or item is None:
                raise ValueError("frozen document projection is misbound")
            content_hash = hashlib.sha256(document.content.encode("utf-8")).hexdigest()
            if (
                content_hash != row.content_sha256
                or item.get("content_sha256") != row.content_sha256
                or item.get("document_version") != row.document_version
                or item.get("ordinal") != row.ordinal
                or document.name != row.document_name
            ):
                raise ValueError("frozen document projection hash mismatch")
            context = item.get("narrative_context")
            if not isinstance(context, dict):
                raise ValueError("frozen narrative context is missing")
            source_kind, source_reason, scope, resolution, publication, authority = (
                _classify_frozen_source(item, context)
            )
            if row.document_id in excluded_document_ids:
                reasons["source_structured_input_excluded"] += 1
                continue
            reasons[f"source_{source_reason}"] += 1
            result.append(
                _FrozenDocument(
                    input_id=row.id,
                    document=document,
                    document_version=row.document_version,
                    content_sha256=row.content_sha256,
                    ordinal=row.ordinal,
                    source_kind=source_kind,
                    source_reason=source_reason,
                    scope=scope,
                    resolution_state=resolution,
                    publication_status=publication,
                    authority_tier=authority,
                )
            )
        return result

    def _load_confirmed_traits(
        self,
        db,
        *,
        run_id: str,
        project_id: str,
        reasons: Counter[str],
        excluded_source_versions: dict[str, tuple[int, str]] | None = None,
    ) -> list[
        tuple[
            AnalysisRunCharacterTraitInputRow,
            ConfirmedTraitSnapshot,
            NarrativeScopeV1,
            str,
        ]
    ]:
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
        result = []
        for row in rows:
            try:
                payload = row.payload
                if (
                    row.project_id != project_id
                    or not isinstance(payload, dict)
                    or payload_sha256(payload) != row.payload_sha256
                    or payload.get("candidate_id") != row.candidate_id
                ):
                    raise ValueError("snapshot identity")
                scope = NarrativeScopeV1.model_validate(payload.get("scope"))
                if excluded_source_versions:
                    same_source_excluded = False
                    for item in payload.get("evidence", ()):
                        if not isinstance(item, dict):
                            raise ValueError("snapshot evidence identity")
                        excluded = excluded_source_versions.get(item.get("document_id"))
                        if excluded is None:
                            continue
                        reference = TraitEvidenceInput.model_validate(item)
                        if reference.document_version == excluded[0]:
                            if reference.content_sha256 != excluded[1]:
                                raise ValueError("snapshot source version hash mismatch")
                            same_source_excluded = True
                    if same_source_excluded:
                        # Do not strip one quote and treat a different version
                        # or proof as authorization for the whole trait.
                        reasons["confirmed_trait_structured_input_excluded"] += 1
                        continue
                evidence = tuple(
                    EvidenceSpan.model_validate(item)
                    for item in payload.get("evidence", ())
                )
                raw_origin = payload.get("origin")
                if raw_origin == "explicit_setting":
                    origin = "explicit_setting"
                elif raw_origin == "history_inference":
                    origin = "confirmed_history_inference"
                else:
                    raise ValueError("snapshot origin")
                character_key = normalize_character_key(
                    str(payload.get("character_key", ""))
                )
                baseline = ConfirmedTraitSnapshot(
                    id=f"ct_{row.candidate_id}",
                    character=payload.get("character_display_name"),
                    dimension=payload.get("trait_type"),
                    trait_key=payload.get("trait_key"),
                    key_object=payload.get("key_object", ""),
                    statement=payload.get("value"),
                    polarity=payload.get("polarity"),
                    stability=payload.get("stability"),
                    contexts=tuple(payload.get("contexts") or ()),
                    origin=origin,
                    authority_tier=(
                        payload.get("authority_tier")
                        if payload.get("authority_tier")
                        in {"core_canon", "formal_record"}
                        else "formal_record"
                    ),
                    valid_from_release_ordinal=payload.get(
                        "valid_from_release_ordinal"
                    ),
                    valid_until_release_ordinal=payload.get(
                        "valid_until_release_ordinal"
                    ),
                    evidence=evidence,
                    target_support_bindings_v1=payload.get("target_support_bindings_v1"),
                    approved_axis_id=payload.get("approved_axis_id"),
                    approved_axis_version=payload.get("approved_axis_version"),
                    approved_axis_display_name=payload.get("approved_axis_display_name"),
                    approved_axis_definition=payload.get("approved_axis_definition"),
                    approved_axis_definition_sha256=payload.get(
                        "approved_axis_definition_sha256"
                    ),
                    approved_axis_comparison_key=payload.get(
                        "approved_axis_comparison_key"
                    ),
                    approved_axis_applicability_scope=payload.get(
                        "approved_axis_applicability_scope"
                    ),
                    approved_axis_applicability_scope_sha256=payload.get(
                        "approved_axis_applicability_scope_sha256"
                    ),
                    axis_positive_proposition=payload.get(
                        "axis_positive_proposition"
                    ),
                    axis_positive_proposition_sha256=payload.get(
                        "axis_positive_proposition_sha256"
                    ),
                    axis_alignment=payload.get("axis_alignment"),
                    axis_polarity=payload.get("axis_polarity"),
                )
            except Exception:
                reasons["invalid_confirmed_trait_snapshot"] += 1
                continue
            result.append((row, baseline, scope, character_key))
        return result


def _classify_frozen_source(
    metadata: dict[str, Any], context: dict[str, Any]
) -> tuple[str | None, str, NarrativeScopeV1 | None, str, str, str]:
    resolution = context.get("resolution_state")
    publication = context.get("publication_status")
    role = metadata.get("document_role")
    if resolution not in {"unresolved", "inferred", "confirmed"}:
        return None, "invalid_resolution", None, "unresolved", "unknown", "unresolved"
    if not isinstance(publication, str) or publication not in (
        "draft", "in_review", "published", "retired", "unknown"
    ):
        return None, "invalid_publication", None, resolution, "unknown", "unresolved"
    try:
        scope = NarrativeScopeV1.model_validate(context.get("scope"))
    except Exception:
        return None, "invalid_scope", None, resolution, publication, "unresolved"
    if resolution != "confirmed":
        return None, str(resolution), scope, str(resolution), publication, "unresolved"
    authority = context.get("authority_tier")
    source_kind = classify_character_source_kind(role, resolution, publication)
    if source_kind == "formal_character_profile" and role == "canon":
        return (
            source_kind,
            "formal",
            scope,
            resolution,
            publication,
            "core_canon" if authority in {None, "core_canon"} else str(authority),
        )
    if source_kind == "formal_character_profile":
        return (
            source_kind,
            "formal",
            scope,
            resolution,
            publication,
            "formal_record",
        )
    if source_kind == "published_history":
        return "published_history", "history", scope, resolution, publication, "formal_record"
    if source_kind == "draft":
        return "draft", "draft", scope, resolution, publication, "draft"
    if publication == "retired":
        return None, "retired", scope, resolution, publication, "reference"
    if role in ("canon", "character_profile"):
        return None, "nonformal_publication", scope, resolution, publication, "reference"
    return None, "reference", scope, resolution, publication, "reference"


def _character_appears_in_chunk(
    character: str,
    content: str,
    *,
    aliases: tuple[str, ...] = (),
) -> bool:
    character_keys = {
        key for value in (character, *aliases) if (key := _key(value))
    }
    return bool(character_keys) and any(
        any(key in _key(line) for key in character_keys)
        for line in content.splitlines()
    )


def _signal_matches_target(
    signal: CharacterSignal, target: CharacterSignalTarget
) -> bool:
    if signal.target_bound_target_digest is not None:
        return _extractor_matching_target(signal, (target,)) is target
    if target.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS:
        scoped_axis = (
            target.dimension in {"value", "behavior_boundary"}
            and target.approved_axis_identity is not None
        )
        return (
            _key(signal.character) == _key(target.character)
            and signal.dimension == target.dimension
            and (
                scoped_axis
                or target.dimension == "preference"
                or stable_trait_identity(signal.dimension, signal.trait_key)
                == stable_trait_identity(target.dimension, target.trait_key)
            )
            and bool(signal.key_object.strip())
            and (
                scoped_axis_object_identity(
                    signal.dimension, signal.key_object
                ) == target.approved_axis_comparison_key
                if scoped_axis else (
                    stable_trait_identity(
                        signal.dimension, signal.trait_key, signal.key_object
                    ) == target.comparison_key
                    or preference_modifier_bridge(
                        baseline_comparison_key=target.comparison_key,
                        baseline_polarity=target.baseline_polarity,
                        observation=signal,
                    )
                )
            )
        )
    return (
        _key(signal.character) == _key(target.character)
        and signal.dimension == target.dimension
        and trait_keys_compatible(
            dimension=target.dimension,
            baseline_key=target.trait_key,
            observation_key=signal.trait_key,
            observation_object=signal.key_object,
        )
    )


_REVERSE_PROPOSITION_RELATION = {"positive": "contradicts", "negative": "supports"}


def _verified_target_axis_polarity(
    target: CharacterSignalTarget,
    *,
    source: _FrozenDocument,
    baselines: list[BaselineEntry],
) -> str | None:
    """Resolve a targeted pass to one frozen author direction, never a label guess."""

    if target.approved_axis_identity is None or source.scope is None:
        return None
    directions: set[str] = set()
    for entry in baselines:
        _, baseline, baseline_scope, _ = entry
        scoped_axis = target.dimension in {"value", "behavior_boundary"}
        if (
            baseline.approved_axis_identity != target.approved_axis_identity
            or not baseline.axis_direction_verified
            or baseline.dimension != target.dimension
            or baseline.trait_key != target.trait_key
            or baseline.polarity != target.baseline_polarity
            or _key(baseline.character) != _key(target.character)
            or (
                baseline.approved_axis_comparison_key
                if scoped_axis
                else stable_trait_identity(baseline.dimension, baseline.trait_key)
            ) != target.comparison_key
            or (
                scoped_axis
                and (
                    baseline.approved_axis_applicability_scope
                    != target.approved_axis_applicability_scope
                    or baseline.approved_axis_applicability_scope_sha256
                    != target.approved_axis_applicability_scope_sha256
                    or baseline.axis_positive_proposition
                    != target.axis_positive_proposition
                    or baseline.axis_positive_proposition_sha256
                    != target.axis_positive_proposition_sha256
                    or _frozen_comparison_identity(entry) != target.comparison_key
                )
            )
            or _trait_applies_to_release(baseline, source.scope) is not True
            or _baseline_shadowed_at_scope(entry, baselines, source.scope)
            or scope_relation(
                baseline_scope,
                source.scope,
                first_resolution="confirmed",
                second_resolution=source.resolution_state,
            ) != "compatible"
        ):
            continue
        directions.add(baseline.axis_polarity)
    if len(directions) != 1:
        return None
    direction = directions.pop()
    if target.approved_axis_comparison_key is not None and (
        target.requested_proposition_relation != _REVERSE_PROPOSITION_RELATION[direction]
    ):
        return None
    return direction


def _trusted_axis_binding(
    signal: CharacterSignal,
    *,
    axis_bindings_by_signal: dict[str, set[tuple[str, int, str]]],
    axis_bindings_by_line: dict[
        tuple[str, str, int], set[tuple[str, int, str]]
    ],
) -> tuple[str, int, str] | None:
    by_signal = axis_bindings_by_signal.get(signal.id, set())
    # The model may quote different substrings of one line for two targets.
    # Keying by the whole source line, not trait_key/statement/text, makes
    # such cross-axis reuse explicitly ambiguous. Overlapping ranges share a
    # line and are ambiguous too, at a conservative recall cost.
    by_line: set[tuple[str, int, str]] = set()
    actor = _key(signal.character)
    for line in range(signal.evidence.line_start, signal.evidence.line_end + 1):
        by_line.update(
            axis_bindings_by_line.get(
                (actor, signal.evidence.document_id, line), set()
            )
        )
    if len(by_signal) != 1 or by_signal != by_line:
        return None
    return next(iter(by_signal))


def _target_has_sufficient_recall_evidence(
    target: CharacterSignalTarget,
    observations: tuple[CharacterSignal, ...],
) -> bool:
    """One grounded opposing observation is enough to request semantic review.

    This is recall admission, not a conclusion that the action contradicts
    the baseline. Actor/axis/object binding remains in _signal_matches_target;
    actual conflict and explanations are decided by the versioned reviewer.
    """

    matching = tuple(
        signal
        for signal in observations
        if _signal_matches_target(signal, target)
        and signal.polarity == target.requested_polarity
    )
    return any(
        signal.observation_kind in {
            "explicit_declaration", "state_description", "preference_expression",
            "action", "decision", "interaction", "dialogue", "speech_sample",
        }
        for signal in matching
    )


def _target_with_existing_evidence_ranges(
    target: CharacterSignalTarget,
    observations: tuple[CharacterSignal, ...],
) -> CharacterSignalTarget:
    """Attach bounded, exact spans already seen in the requested direction."""

    ranges = tuple(
        sorted(
            {
                (signal.evidence.line_start, signal.evidence.line_end)
                for signal in observations
                if _signal_matches_target(signal, target)
                and signal.polarity == target.requested_polarity
            }
        )[:3]
    )
    return CharacterSignalTarget.model_validate(
        {
            **target.model_dump(),
            "existing_evidence_ranges": ranges,
        }
    )


def _frozen_preference_target_object(
    target: CharacterSignalTarget,
) -> str | None:
    """Return a canonical, frozen object anchor, never a guessed trait label."""

    if target.dimension != "preference":
        return None
    prefix = "preference:"
    if not target.comparison_key.startswith(prefix):
        return None
    anchor = target.comparison_key[len(prefix):]
    if (
        not anchor
        or _key(anchor) != anchor
        or stable_trait_identity("preference", "", anchor)
        != target.comparison_key
    ):
        return None
    return anchor


def _draft_preference_coverage_gaps(
    chunk: CharacterSignalChunk,
    targets: tuple[CharacterSignalTarget, ...],
    observations: tuple[CharacterSignal, ...],
) -> Counter[str]:
    """Conservatively flag frozen preference material with no proven coverage.

    This is a bounded static warning, not a conflict classifier. We inspect
    individual original lines so an unrelated quotation elsewhere in a long
    draft cannot contaminate a direct preference statement. A complex line
    stays uncertain even if another clause on it produced an observation:
    today's signal has no clause-level semantic-review certificate.
    """

    gaps: Counter[str] = Counter()
    for target in targets:
        object_anchor = _frozen_preference_target_object(target)
        if object_anchor is None:
            continue
        for line_number, line in enumerate(
            chunk.content.splitlines(), start=chunk.global_line_start
        ):
            matched = any(
                _signal_matches_target(observation, target)
                and observation.evidence.document_id == chunk.document_id
                and observation.evidence.line_start <= line_number
                <= observation.evidence.line_end
                for observation in observations
            )
            if not draft_preference_context_is_relevant(
                line, character=target.character, key_object=object_anchor
            ):
                if not matched and _direct_frozen_preference_bridge_source(
                    chunk, target, object_anchor, line_number, line
                ):
                    gaps["draft_preference_modifier_bridge_unextracted"] += 1
                continue
            if draft_preference_context_requires_review(
                line, character=target.character, key_object=object_anchor
            ):
                if any(
                    _target_bound_preference_certificate_covers_line(
                        observation,
                        target=target,
                        document_id=chunk.document_id,
                        line_number=line_number,
                    )
                    for observation in observations
                ):
                    continue
                gaps["draft_preference_semantic_coverage_uncertain"] += 1
                continue
            if not matched:
                gaps["draft_preference_direct_evidence_unextracted"] += 1
    return gaps


def _target_bound_preference_certificate_covers_line(
    observation: CharacterSignal,
    *,
    target: CharacterSignalTarget,
    document_id: str,
    line_number: int,
) -> bool:
    """Accept only a complete V3 certificate bound to this exact source line."""

    basis_id = observation.target_bound_object_basis_id
    basis_match = (
        re.fullmatch(r"L([1-9][0-9]{0,7}):A[1-9][0-9]{0,2}", basis_id)
        if isinstance(basis_id, str) else None
    )
    return bool(
        target.dimension == "preference"
        # A continuation certifies one action, not the other claims on its line.
        and observation.preference_continuation_origin is None
        and observation.evidence.document_id == document_id
        and observation.evidence.line_start <= line_number
        <= observation.evidence.line_end
        and basis_match is not None
        and int(basis_match.group(1)) == line_number
        and target_bound_signal_matches_frozen_baseline(
            observation,
            baseline_character=target.character,
            baseline_dimension=target.dimension,
            baseline_trait_key=target.trait_key,
            baseline_comparison_key=target.comparison_key,
            baseline_polarity=target.baseline_polarity,
        )
    )


def _direct_frozen_preference_bridge_source(
    chunk: CharacterSignalChunk,
    target: CharacterSignalTarget,
    object_anchor: str,
    line_number: int,
    line: str,
) -> bool:
    """Ask the existing narrow 冰镇 bridge about a proven opposite claim.

    The temporary signal is only a static relevance probe. It never enters
    extraction, persistence, review, or an issue. Direction comes from the
    extractor's independent direct-assertion binder, not our probe fields.
    """

    if not object_anchor.startswith("冰镇"):
        return False
    general = object_anchor[len("冰镇"):]
    if len(general) < 2 or not _draft_preference_proves_direct(
        line,
        character=target.character,
        key_object=general,
        polarity=target.requested_polarity,
        record=None,
    ):
        return False
    probe = CharacterSignal(
        id="cs_" + "0" * 32,
        character=target.character,
        dimension="preference",
        trait_key=target.trait_key,
        statement="static bridge coverage probe",
        polarity=target.requested_polarity,
        stability="temporary",
        observation_kind="explicit_declaration",
        key_object=general,
        source_kind="draft",
        evidence=EvidenceSpan(
            document_id=chunk.document_id,
            document_name=chunk.document_name,
            line_start=line_number,
            line_end=line_number,
            text=line,
        ),
    )
    return preference_modifier_bridge(
        baseline_comparison_key=target.comparison_key,
        baseline_polarity=target.baseline_polarity,
        observation=probe,
    )


def _target_candidate_line_ranges(
    chunk: CharacterSignalChunk,
    target: CharacterSignalTarget,
    *,
    draft_actor_review_v1: bool = False,
    source_identity: ScopeReviewSourceIdentity | None = None,
    frozen_content: str | None = None,
) -> tuple[tuple[tuple[int, int], ...], int]:
    """Select bounded, exact named lines or strictly proven adjacent spans.

    Returned ranges retain the original global line numbers. An adjacent
    pronoun line is included only when the extraction binder's same structural
    proof accepts that pair. The extractor still binds output against ``chunk``
    and applies the tuple as an exact server-owned allowlist.
    """

    actor_literals = (target.character, *target.authorized_aliases)
    actor_keys = tuple(
        key for actor in actor_literals if (key := _key(actor))
    )
    candidates: list[tuple[int, int]] = []
    used_lines: set[int] = set()
    for line_number, line in enumerate(
        chunk.content.splitlines(), start=chunk.global_line_start
    ):
        if (
            not actor_keys
            or not any(actor_key in _key(line) for actor_key in actor_keys)
            or line_number in used_lines
        ):
            continue
        present_actors = tuple(
            actor
            for actor in actor_literals
            if _key(actor) and _key(actor) in _key(line)
        )
        paired = next(
            (
                evidence_range
                for actor in present_actors
                if (
                    evidence_range := safe_pronoun_evidence_range(
                        chunk, actor, line_number
                    )
                )
                is not None
            ),
            None,
        )
        if paired is None and draft_actor_review_v1:
            paired = next(
                (
                    evidence_range
                    for actor in present_actors
                    if (
                        evidence_range := draft_actor_review_evidence_range(
                            chunk,
                            actor,
                            line_number,
                            source_identity=source_identity,
                            frozen_content=frozen_content,
                        )
                    )
                    is not None
                ),
                None,
            )
        candidate = paired or (line_number, line_number)
        if any(
            not (candidate[1] < start or candidate[0] > end)
            for start, end in target.existing_evidence_ranges
        ):
            # A pair could overlap an already-bound following line while the
            # named antecedent remains unused. Keep only that exact named line.
            candidate = (line_number, line_number)
            if any(
                not (candidate[1] < start or candidate[0] > end)
                for start, end in target.existing_evidence_ranges
            ):
                continue
        candidates.append(candidate)
        used_lines.update(range(candidate[0], candidate[1] + 1))
    selected: list[tuple[int, int]] = []
    selected_line_count = 0
    for candidate in candidates:
        span_lines = candidate[1] - candidate[0] + 1
        if selected_line_count + span_lines > MAX_TARGETED_CHARACTER_SIGNAL_CANDIDATE_LINES:
            break
        selected.append(candidate)
        selected_line_count += span_lines
    omitted_lines = sum(
        end - start + 1 for start, end in candidates[len(selected) :]
    )
    return tuple(selected), omitted_lines


def _targeted_completion_reserve(
    settings: Settings,
    chunk: CharacterSignalChunk,
    *,
    candidate_ranges: tuple[tuple[int, int], ...] = (),
) -> int:
    """Reserve for at most three focused records, not a full extraction batch.

    The signal extractor charges its entire completion allowance on admission,
    even when the provider returns a short response. Reusing the 12-record
    allowance for each one-target pass can starve later targets. Keep a generous
    floor for JSON fields and short statements; grow with the three longest
    eligible evidence lines and retain the configured full cap for long prose.
    This changes only capacity planning, never evidence or issue thresholds.
    """

    lines = chunk.content.splitlines()
    if candidate_ranges:
        eligible_indexes = {
            line_number - chunk.global_line_start
            for start, end in candidate_ranges
            for line_number in range(start, end + 1)
            if chunk.global_line_start <= line_number <= chunk.global_line_end
        }
        eligible_lines = (lines[index] for index in sorted(eligible_indexes))
        max_span_lines = max(end - start + 1 for start, end in candidate_ranges)
    else:
        eligible_lines = iter(lines)
        # The binder can accept a strictly proven two-line pronoun span in a
        # full targeted pass. Reserve for up to three such records.
        max_span_lines = 2
    longest_evidence_lines = sorted(
        (min(len(line), 2_000) for line in eligible_lines), reverse=True
    )[: 3 * max_span_lines]
    requested = max(2_048, 1_024 + 2 * sum(longest_evidence_lines))
    return min(settings.character_signal_max_completion_tokens, requested)


def _confirmed_boundary_target_object(entry: BaselineEntry) -> str:
    """Restore an object for the temporary review target, not for its snapshot."""
    _, baseline, _, _ = entry
    if (
        baseline.dimension != "behavior_boundary"
        or baseline.origin != "explicit_setting"
        or baseline.approved_axis_identity is not None
        or baseline.target_support_bindings_v1 is None
    ):
        return ""
    comparison_key = _frozen_comparison_identity(entry)
    if not comparison_key:
        return ""
    object_value = baseline.key_object
    if not object_value:
        # The candidate producer uses the admitted signal's object in this
        # key, but an older key can also just encode a label. Only recover the
        # part that is demonstrably not that label, and never guess from prose.
        if comparison_key == stable_trait_identity(baseline.dimension, baseline.trait_key):
            return ""
        object_value = comparison_key.removeprefix("behavior_boundary:")
    if (
        not _safe_context_label(object_value)
        or len(object_value) > 80
        or object_value != object_value.strip()
        or stable_trait_identity(baseline.dimension, baseline.trait_key, object_value) != comparison_key
    ):
        return ""
    try:
        # The frozen payload includes these coordinates only after the source
        # assertion and the candidate fingerprint (including its key) verify.
        # Rebuild the exact assertion; neighboring claims are never witnesses.
        focus = build_target_focus(
            candidate_id=baseline.id, statement=baseline.statement, contexts=baseline.contexts,
            evidence=baseline.evidence, support_bindings=baseline.target_support_bindings_v1,
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return ""
    if len(focus.target_assertions) != 1:
        return ""
    source_text = unicodedata.normalize("NFKC", focus.target_assertions[0].text).casefold()
    literal = unicodedata.normalize("NFKC", object_value).casefold()
    return object_value if literal in source_text else ""


def _safe_server_context(
    source: _FrozenDocument,
    *,
    baselines: list[BaselineEntry] | tuple[BaselineEntry, ...] = (),
    authority_baselines: list[BaselineEntry] | tuple[BaselineEntry, ...] | None = None,
    authorized_aliases_by_character: dict[str, tuple[str, ...]] | None = None,
    target_focus_policy: str | None = None,
) -> _SafeServerContext:
    """Build a bounded, content-free alignment hint for draft extraction.

    The primary pass receives only short comparison identifiers, not baseline
    evidence or provenance. For an approved value/boundary axis, the targeted
    pass also receives its author-frozen applicability and positive proposition
    as untrusted semantic hints, never as draft evidence. Narrative release
    validity remains server-side. Older unaligned axes can participate in
    authority checks without becoming hints.
    """

    base_payload: dict[str, Any] = {
        "publication_status": source.publication_status,
    }
    if source.source_kind != "draft" or source.scope is None:
        return _SafeServerContext(payload=_compact_context_json(base_payload))

    shadow_entries = (
        authority_baselines if authority_baselines is not None else baselines
    )
    authorized_aliases_by_character = authorized_aliases_by_character or {}
    eligible_entries: list[BaselineEntry] = []
    for entry in sorted(
        baselines,
        key=lambda item: (
            item[3],
            item[1].dimension,
            item[1].trait_key,
            item[0].candidate_id,
        ),
    ):
        _, baseline, baseline_scope, character_key = entry
        if _trait_applies_to_release(baseline, source.scope) is not True:
            continue
        if _baseline_shadowed_at_scope(entry, shadow_entries, source.scope):
            continue
        if scope_relation(
            baseline_scope,
            source.scope,
            first_resolution="confirmed",
            second_resolution=source.resolution_state,
        ) != "compatible":
            continue
        eligible_entries.append(entry)

    # For a contextual habit, an entire frozen context set belongs to one
    # target. Do not select the first of two differently scoped baselines.
    hint_variants: dict[
        tuple[str, str, str, str],
        set[tuple[tuple[str, ...], str, tuple[str, str, str]]],
    ] = defaultdict(set)
    unsafe_hint_keys: set[tuple[str, str, str, str]] = set()
    for entry in eligible_entries:
        _, baseline, _, character_key = entry
        identity = _baseline_hint_identity(entry)
        if baseline.dimension == "contextual_behavior":
            contexts = baseline.contexts
            if not valid_habit_contexts(contexts):
                unsafe_hint_keys.add(identity)
        else:
            contexts = ()
        if (
            baseline.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS
            and not _frozen_comparison_identity(entry)
        ):
            unsafe_hint_keys.add(identity)
        scoped_axis = (
            baseline.dimension in {"value", "behavior_boundary"}
            and baseline.approved_axis_identity is not None
        )
        if scoped_axis and (
            _frozen_comparison_identity(entry)
            != baseline.approved_axis_comparison_key
            or not all(_safe_context_label(value) for value in (
                baseline.approved_axis_applicability_scope,
                baseline.axis_positive_proposition,
            ))
        ):
            unsafe_hint_keys.add(identity)
        hint_variants[identity].add((
            contexts,
            baseline.axis_polarity
            if baseline.axis_direction_verified else baseline.polarity,
            (
                baseline.approved_axis_comparison_key or "",
                baseline.approved_axis_applicability_scope_sha256 or "",
                baseline.axis_positive_proposition_sha256 or "",
            ) if scoped_axis else ("", "", ""),
        ))
    ambiguous_hint_keys = {
        identity for identity, variants in hint_variants.items() if len(variants) > 1
    } | unsafe_hint_keys

    applicable: list[
        tuple[
            str, str, str, str, str, str, str,
            tuple[str, int, str] | None, str | None, dict[str, Any],
        ]
    ] = []
    seen: set[tuple[str, str, str, str]] = set()
    for entry in eligible_entries:
        _, baseline, _, character_key = entry
        identity = _baseline_hint_identity(entry)
        if identity in seen:
            continue
        seen.add(identity)
        if identity in ambiguous_hint_keys:
            applicable.append(
                ("", "", "", "", "", "", "", None, None, {})
            )
            continue
        # The approved ID is internal. Core axes retain a neutral label key;
        # scoped axes use the exact frozen author object key. Neither lets a
        # model claim an axis ID in its output. A second raw label on the same
        # approved axis collapses to this first safe hint.
        axis_key = baseline.approved_axis_identity
        scoped_axis = (
            baseline.dimension in {"value", "behavior_boundary"}
            and axis_key is not None
        )
        comparison_key = (
            baseline.approved_axis_comparison_key
            if scoped_axis
            else stable_trait_identity(baseline.dimension, baseline.trait_key)
            if axis_key is not None else identity[2]
        )
        key_object = (
            baseline.key_object
            if baseline.dimension
            in {"relationship_attitude", "motivation_goal"}
            else ""
        )
        labels = (
            baseline.character,
            baseline.dimension,
            baseline.trait_key,
            comparison_key,
            baseline.polarity,
        )
        axis_definition = baseline.approved_axis_definition if axis_key else None
        if not all(_safe_context_label(value) for value in labels) or (
            axis_definition is not None
            and not _safe_context_label(axis_definition)
        ) or (
            key_object and not _safe_context_label(key_object)
        ):
            # Count the applicable baseline but never serialize a suspicious
            # label.  The resulting partial marker prevents a false clean bill.
            applicable.append(
                ("", "", "", "", "", "", "", None, None, {})
            )
            continue
        scoped_fields = (
            {
                "approved_axis_comparison_key": comparison_key,
                "approved_axis_applicability_scope": (
                    baseline.approved_axis_applicability_scope
                ),
                "approved_axis_applicability_scope_sha256": (
                    baseline.approved_axis_applicability_scope_sha256
                ),
                "axis_positive_proposition": baseline.axis_positive_proposition,
                "requested_proposition_relation": _REVERSE_PROPOSITION_RELATION[baseline.axis_polarity],
                "axis_positive_proposition_sha256": (
                    baseline.axis_positive_proposition_sha256
                ),
            }
            if scoped_axis else {}
        )
        if baseline.dimension == "contextual_behavior":
            scoped_fields["habit_contexts"] = baseline.contexts
        elif baseline.dimension == "behavior_boundary" and not scoped_axis:
            target_object = _confirmed_boundary_target_object(entry)
            if target_object:
                # Only the focused recall target needs this object. Preserve
                # the existing primary context and its evidence requirements.
                scoped_fields["key_object"] = target_object
        applicable.append(
            (*labels, key_object, _safe_baseline_hint(baseline.statement), axis_key,
             axis_definition, scoped_fields)
        )

    eligible_count = len(applicable)
    selected = [row for row in applicable if row[0]][
        :_MAX_CONFIRMED_TRAITS_IN_SERVER_CONTEXT
    ]
    items = [
        {
            "character": character,
            "dimension": dimension,
            "trait_key": trait_key,
            "comparison_key": comparison_key,
            **({"key_object": key_object} if key_object else {}),
            **({"confirmed_target_statement": baseline_hint}
               if target_focus_policy == TARGET_FOCUS_POLICY_V1 else {}),
        }
        for (
            character, dimension, trait_key, comparison_key, _, key_object,
            baseline_hint, _, _, _,
        ) in selected
    ]

    while True:
        state = "complete" if len(items) == eligible_count else "partial"
        payload = {
            **base_payload,
            "confirmed_traits": items,
            "confirmed_traits_coverage": {
                "state": state,
                "included": len(items),
                "eligible": eligible_count,
            },
        }
        serialized = _compact_context_json(payload)
        if len(serialized) <= MAX_CHARACTER_SIGNAL_SERVER_CONTEXT_CHARS:
            targets = tuple(
                CharacterSignalTarget.model_validate(
                    {
                        "character": character,
                        "dimension": dimension,
                        "trait_key": trait_key,
                        "comparison_key": comparison_key,
                        **({"key_object": key_object} if key_object else {}),
                        "authorized_aliases": tuple(
                            alias
                            for alias in authorized_aliases_by_character.get(
                                _key(character), ()
                            )
                            if len(alias) <= 64
                            and _safe_context_label(alias)
                            and _key(alias) != _key(character)
                            and not is_unsafe_target_actor_literal(alias)
                        ),
                        "baseline_polarity": baseline_polarity,
                        "requested_polarity": (
                            "negative" if baseline_polarity == "positive" else "positive"
                        ),
                        "baseline_hint": baseline_hint,
                        **scoped_fields,
                        **(
                            {
                                "approved_axis_id": axis_key[0],
                                "approved_axis_version": axis_key[1],
                                "approved_axis_definition_sha256": axis_key[2],
                                "approved_axis_definition": axis_definition,
                            }
                            if axis_key is not None else {}
                        ),
                    }
                )
                for (
                    character, dimension, trait_key, comparison_key,
                    baseline_polarity, key_object, baseline_hint, axis_key,
                    axis_definition, scoped_fields,
                ) in selected
                if baseline_polarity in {"positive", "negative"} and baseline_hint
            )
            return _SafeServerContext(
                payload=serialized,
                eligible_traits=eligible_count,
                included_traits=len(items),
                ambiguous_traits=len(ambiguous_hint_keys),
                targets=targets,
            )
        if not items:
            # The fixed envelope is intentionally tiny; this is a defensive
            # guard in case future fields make even that envelope exceed the
            # CharacterSignalChunk hard limit.
            fallback = {
                "publication_status": "draft",
                "confirmed_traits": [],
                "confirmed_traits_coverage": {
                    "state": "partial",
                    "included": 0,
                    "eligible": eligible_count,
                },
            }
            fallback_payload = _compact_context_json(fallback)
            if len(fallback_payload) > MAX_CHARACTER_SIGNAL_SERVER_CONTEXT_CHARS:
                raise ValueError("fixed character server context exceeds hard limit")
            return _SafeServerContext(
                payload=fallback_payload,
                eligible_traits=eligible_count,
                included_traits=0,
                ambiguous_traits=len(ambiguous_hint_keys),
            )
        items.pop()
        selected.pop()


def _safe_context_label(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and len(value) <= 200
        and _CONTEXT_CONTROL.search(value) is None
        and _CONTEXT_SECRET_OR_URL.search(value) is None
    )


def _safe_baseline_hint(value: str) -> str:
    """Create a bounded semantic hint that can never alter prompt structure."""

    cleaned = "".join(
        " "
        if unicodedata.category(character).startswith("C")
        or unicodedata.category(character) in {"Zl", "Zp"}
        else character
        for character in value
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= MAX_CHARACTER_SIGNAL_BASELINE_HINT_CHARS:
        return cleaned
    marker = "…[语义提示已截断]"
    boundary = MAX_CHARACTER_SIGNAL_BASELINE_HINT_CHARS - len(marker)
    return f"{cleaned[:boundary].rstrip()}{marker}"


def _compact_context_json(payload: dict[str, Any]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _trait_candidate_input(
    candidate: PendingTraitCandidate,
    *,
    frozen_by_document: dict[str, _FrozenDocument],
    require_support_bindings: bool = False,
) -> TraitCandidateInput | None:
    sources: list[_FrozenDocument] = []
    evidence_rows: list[TraitEvidenceInput] = []
    for evidence in candidate.evidence:
        source = frozen_by_document.get(evidence.document_id)
        if (
            source is None
            or source.scope is None
            or source.resolution_state != "confirmed"
            or source.source_kind not in {
                "formal_character_profile",
                "published_history",
            }
        ):
            return None
        sources.append(source)
        evidence_rows.append(
            TraitEvidenceInput(
                input_id=source.input_id,
                document_id=source.document.id,
                document_name=source.document.name,
                document_version=source.document_version,
                content_sha256=source.content_sha256,
                line_start=evidence.line_start,
                line_end=evidence.line_end,
                text=evidence.text,
            )
        )
    support_refs: list[TraitSupportRef] = []
    if candidate.origin == "explicit_setting":
        for evidence_index, (evidence, source) in enumerate(
            zip(candidate.evidence, sources)
        ):
            matched = [
                ref for ref in candidate.support_refs
                if ref.run_input_id == source.input_id
                and ref.document_id == source.document.id
                and ref.line_number == evidence.line_start == evidence.line_end
            ]
            for ref in matched:
                support_refs.append(TraitSupportRef(
                    evidence_index=evidence_index,
                    support_id=ref.support_id,
                    actor_anchor_id=ref.actor_anchor_id,
                    label_anchor_id=ref.label_anchor_id,
                    scope_relation=ref.scope_relation,
                ))
            if require_support_bindings and not matched:
                raise ValueError("reviewed formal candidate lacks sub-line support")
        if require_support_bindings and (
            len(candidate.evidence) != 1 or len(support_refs) != 1
        ):
            raise ValueError("reviewed formal candidate must bind one target")
    scope = _merge_compatible_scopes(sources)
    if scope is None:
        return None
    release_ordinals = [
        source.scope.release.ordinal
        for source in sources
        if source.scope is not None and source.scope.release is not None
    ]
    authority_tier = (
        "core_canon"
        if any(source.authority_tier == "core_canon" for source in sources)
        else "formal_record"
    )
    return TraitCandidateInput(
        character_key=normalize_character_key(candidate.character),
        character_display_name=candidate.character,
        trait_type=candidate.dimension,
        trait_key=candidate.trait_key,
        comparison_key=candidate.comparison_key,
        key_object=candidate.key_object,
        value=candidate.statement,
        polarity=candidate.polarity,
        stability=candidate.stability,
        contexts=list(candidate.contexts),
        origin=candidate.origin,
        authority_tier=authority_tier,
        confidence=0.9 if candidate.origin == "explicit_setting" else 0.7,
        scope=scope,
        valid_from_release_ordinal=max(release_ordinals) if release_ordinals else None,
        valid_until_release_ordinal=None,
        evidence=evidence_rows,
        support_refs=support_refs,
        generator_version=CHARACTER_CONSISTENCY_CHECKER_VERSION,
        provenance={
            "schema_version": 1,
            "stage": "character_signal_extraction",
            "evidence_count": len(evidence_rows),
            "source_kind": (
                "formal_character_profile"
                if candidate.origin == "explicit_setting"
                else "published_history"
            ),
        },
    )


def _merge_compatible_scopes(
    sources: list[_FrozenDocument],
) -> NarrativeScopeV1 | None:
    if not sources or any(source.scope is None for source in sources):
        return None
    for index, left in enumerate(sources):
        for right in sources[index + 1 :]:
            if (
                scope_relation(
                    left.scope,
                    right.scope,
                    first_resolution=left.resolution_state,
                    second_resolution=right.resolution_state,
                )
                != "compatible"
            ):
                return None
    scopes = [source.scope for source in sources if source.scope is not None]
    timeline = scopes[0].timeline_key
    activities = {row.activity_key for row in scopes if row.activity_key is not None}
    if len(activities) > 1:
        return None
    branches = [row.branch for row in scopes if row.branch is not None]
    branch = max(branches, key=lambda row: len(row.path)) if branches else None
    releases = [row.release for row in scopes if row.release is not None]
    release = max(releases, key=lambda row: row.ordinal) if releases else None
    return NarrativeScopeV1(
        timeline_key=timeline,
        activity_key=next(iter(activities), None),
        branch=branch,
        release=release,
    )


def _trait_applies_to_release(
    baseline: ConfirmedTraitSnapshot,
    target_scope: NarrativeScopeV1,
) -> bool | None:
    """Return None when a bounded trait cannot be placed on the target release."""

    lower = baseline.valid_from_release_ordinal
    upper = baseline.valid_until_release_ordinal
    if lower is None and upper is None:
        return True
    if target_scope.release is None:
        return None
    ordinal = target_scope.release.ordinal
    if lower is not None and ordinal < lower:
        return False
    if upper is not None and ordinal > upper:
        return False
    return True


def _release_range_covers(
    higher: ConfirmedTraitSnapshot, lower: ConfirmedTraitSnapshot
) -> bool:
    """Only discard a lower baseline when no release can still need it."""

    higher_start = higher.valid_from_release_ordinal or 0
    lower_start = lower.valid_from_release_ordinal or 0
    higher_end = (
        higher.valid_until_release_ordinal
        if higher.valid_until_release_ordinal is not None
        else 2_147_483_647
    )
    lower_end = (
        lower.valid_until_release_ordinal
        if lower.valid_until_release_ordinal is not None
        else 2_147_483_647
    )
    return higher_start <= lower_start and higher_end >= lower_end


def _scope_covers(higher: NarrativeScopeV1, lower: NarrativeScopeV1) -> bool:
    """A branch or activity-specific setting cannot erase global history."""

    if higher.timeline_key != lower.timeline_key:
        return False
    if higher.activity_key is not None and higher.activity_key != lower.activity_key:
        return False
    if higher.branch is None:
        return True
    if lower.branch is None:
        return False
    if (
        higher.branch.exclusive_group is not None
        and higher.branch.exclusive_group != lower.branch.exclusive_group
    ):
        return False
    return tuple(lower.branch.path[: len(higher.branch.path)]) == tuple(
        higher.branch.path
    )


def _higher_authority_on_axis(
    lower: BaselineEntry, higher: BaselineEntry
) -> bool:
    _, baseline, _, character_key = lower
    _, other, _, other_character_key = higher
    return (
        (
            other.authority_tier == "core_canon"
            or (
                baseline.authority_tier == "formal_record"
                and baseline.origin == "confirmed_history_inference"
                and other.authority_tier == "formal_record"
                and other.origin == "explicit_setting"
            )
        )
        and other_character_key == character_key
        and other.dimension == baseline.dimension
        and _same_shadow_axis(lower, higher)
    )


def _same_shadow_axis(
    lower: BaselineEntry, higher: BaselineEntry
) -> bool:
    """Require a stable identity before removing a confirmed baseline."""

    lower_baseline = lower[1]
    higher_baseline = higher[1]
    if (
        lower_baseline.approved_axis_identity is not None
        or higher_baseline.approved_axis_identity is not None
    ):
        return (
            lower_baseline.approved_axis_identity is not None
            and lower_baseline.approved_axis_identity
            == higher_baseline.approved_axis_identity
        )
    if lower_baseline.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS:
        frozen_key = _frozen_comparison_identity(lower)
        return (
            bool(frozen_key)
            and frozen_key == _frozen_comparison_identity(higher)
            and (
                lower_baseline.dimension == "preference"
                or stable_trait_identity(
                    lower_baseline.dimension, lower_baseline.trait_key
                ) == stable_trait_identity(
                    higher_baseline.dimension, higher_baseline.trait_key
                )
            )
        )
    return stable_trait_identity(
        lower_baseline.dimension, lower_baseline.trait_key
    ) == stable_trait_identity(higher_baseline.dimension, higher_baseline.trait_key)


def _observation_matches_baseline(
    entry: BaselineEntry,
    observation: CharacterSignal,
    *,
    approved_axis_binding: tuple[str, int, str] | None = None,
) -> bool | None:
    return _assess_observation_match(
        entry, observation, approved_axis_binding=approved_axis_binding,
    ).result


def _assess_observation_match(
    entry: BaselineEntry,
    observation: CharacterSignal,
    *,
    approved_axis_binding: tuple[str, int, str] | None = None,
) -> ObservationMatchAssessment:
    baseline = entry[1]
    if observation.dimension != baseline.dimension:
        return ObservationMatchAssessment(False, "dimension_mismatch")
    if not habit_certificate_matches_contexts(observation, baseline.contexts):
        return ObservationMatchAssessment(False, "comparison_mismatch")
    if baseline.approved_axis_identity is not None:
        # Only validated server-owned recall creates an approved axis binding.
        matched = approved_axis_binding == baseline.approved_axis_identity
        return ObservationMatchAssessment(
            matched, "matched" if matched else "approved_axis_binding_mismatch",
            "approved_axis",
        )
    if baseline.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS:
        frozen_key = _frozen_comparison_identity(entry)
        if not frozen_key:
            return ObservationMatchAssessment(None, "comparison_identity_unavailable")
        if target_bound_signal_matches_frozen_baseline(
            observation,
            baseline_character=baseline.character,
            baseline_dimension=baseline.dimension,
            baseline_trait_key=baseline.trait_key,
            baseline_comparison_key=frozen_key,
            baseline_polarity=baseline.polarity,
        ):
            return ObservationMatchAssessment(True, "matched", "target_bound")
        if (
            baseline.dimension != "preference"
            and stable_trait_identity(baseline.dimension, baseline.trait_key)
            != stable_trait_identity(observation.dimension, observation.trait_key)
        ):
            return ObservationMatchAssessment(False, "trait_identity_mismatch")
        if not observation.key_object.strip():
            return ObservationMatchAssessment(False, "object_identity_unavailable")
        if stable_trait_identity(
            observation.dimension, observation.trait_key, observation.key_object
        ) == frozen_key:
            return ObservationMatchAssessment(True, "matched", "comparison_identity")
        if preference_modifier_bridge(
            baseline_comparison_key=frozen_key,
            baseline_polarity=baseline.polarity,
            observation=observation,
        ):
            return ObservationMatchAssessment(True, "matched", "preference_modifier")
        return ObservationMatchAssessment(False, "comparison_mismatch")
    matched = trait_keys_compatible(
        dimension=baseline.dimension,
        baseline_key=baseline.trait_key,
        observation_key=observation.trait_key,
        observation_object=observation.key_object,
    )
    return ObservationMatchAssessment(
        matched, "matched" if matched else "trait_identity_mismatch", "trait_identity",
    )


def _frozen_comparison_identity(entry: BaselineEntry) -> str:
    """Read only a validated, hash-bound comparison key from the run snapshot."""

    row, baseline, _, _ = entry
    payload = getattr(row, "payload", None)
    if not isinstance(payload, dict):
        return ""
    value = payload.get("comparison_key")
    if not _safe_context_label(value) or len(value) > 160:
        return ""
    prefix = f"{baseline.dimension}:"
    if not value.startswith(prefix):
        return ""
    anchor = value[len(prefix) :]
    if (
        not anchor
        or ":" in anchor
        or _key(anchor) != anchor
        or _CONTEXT_CONTROL.search(anchor)
    ):
        return ""
    return value


def _baseline_hint_identity(
    entry: BaselineEntry,
) -> tuple[str, str, str, str]:
    _, baseline, _, character_key = entry
    frozen_key = (
        _frozen_comparison_identity(entry)
        if baseline.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS
        else ""
    )
    return (
        character_key,
        baseline.dimension,
        (
            f"approved-axis:{baseline.approved_axis_identity}"
            if baseline.approved_axis_identity is not None
            else frozen_key or stable_trait_identity(
                baseline.dimension, baseline.trait_key
            )
        ),
        (
            stable_trait_identity(baseline.dimension, baseline.trait_key)
            if (
                frozen_key
                and baseline.dimension != "preference"
                and baseline.approved_axis_identity is None
            )
            else ""
        ),
    )


def _target_hint_identity(
    target: CharacterSignalTarget,
) -> tuple[str, str, str, str]:
    """Project a server-owned recall target onto its frozen baseline key."""

    return (
        _key(target.character),
        target.dimension,
        (
            f"approved-axis:{target.approved_axis_identity}"
            if target.approved_axis_identity is not None
            else target.comparison_key
        ),
        (
            stable_trait_identity(target.dimension, target.trait_key)
            if (
                target.approved_axis_identity is None
                and target.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS
                and target.dimension != "preference"
            )
            else ""
        ),
    )


def _deduplicate_approved_review_baselines(
    baselines: list[BaselineEntry],
    *, on_excluded: Callable[[BaselineEntry], None] | None = None,
) -> tuple[list[BaselineEntry], int]:
    """Review one equivalent author axis once while retaining raw traits elsewhere.

    Different scope, release range, authority, author object/situation, or
    direction never collapse. This is a report-level coalescing decision, not
    a mutation of confirmed character facts or their frozen run snapshots.
    """

    selected: list[BaselineEntry] = []
    seen: set[tuple[Any, ...]] = set()
    collapsed = 0
    for entry in baselines:
        _, baseline, scope, character_key = entry
        axis = baseline.approved_axis_identity
        if axis is None:
            selected.append(entry)
            continue
        identity = (
            character_key, baseline.dimension, axis,
            baseline.axis_polarity, baseline.authority_tier, baseline.origin,
            baseline.valid_from_release_ordinal,
            baseline.valid_until_release_ordinal,
            tuple(baseline.contexts),
            baseline.approved_axis_comparison_key,
            baseline.approved_axis_applicability_scope_sha256,
            baseline.axis_positive_proposition_sha256,
            payload_sha256(scope.model_dump(mode="json")),
        )
        if identity in seen:
            if on_excluded is not None:
                on_excluded(entry)
            collapsed += 1
            continue
        seen.add(identity)
        selected.append(entry)
    return selected, collapsed


def _context_coverage(
    lower: ConfirmedTraitSnapshot,
    higher: ConfirmedTraitSnapshot,
    *,
    observation_context: str | None = None,
) -> bool:
    if lower.dimension != "contextual_behavior":
        return True
    lower_contexts = {value.strip() for value in lower.contexts if value.strip()}
    higher_contexts = {value.strip() for value in higher.contexts if value.strip()}
    if not lower_contexts or not higher_contexts:
        return False
    if observation_context is not None:
        target = observation_context.strip()
        return bool(target) and target in lower_contexts and target in higher_contexts
    return lower_contexts <= higher_contexts


def _baseline_shadowed_at_scope(
    entry: BaselineEntry,
    baselines: list[BaselineEntry] | tuple[BaselineEntry, ...],
    target_scope: NarrativeScopeV1,
    *,
    observation_context: str | None = None,
) -> bool:
    """Resolve authority for one draft's known release and scope."""

    _, baseline, baseline_scope, _ = entry
    if baseline.authority_tier == "core_canon":
        return False
    if _trait_applies_to_release(baseline, target_scope) is not True:
        return False
    if scope_relation(
        baseline_scope,
        target_scope,
        first_resolution="confirmed",
        second_resolution="confirmed",
    ) != "compatible":
        return False
    for other_entry in baselines:
        _, other, other_scope, _ = other_entry
        if (
            _higher_authority_on_axis(entry, other_entry)
            and _trait_applies_to_release(other, target_scope) is True
            and _scope_covers(other_scope, target_scope)
            and _context_coverage(
                baseline, other, observation_context=observation_context
            )
        ):
            return True
    return False


def _select_authoritative_baselines(
    baselines: list[BaselineEntry],
    *, on_excluded: Callable[[BaselineEntry], None] | None = None,
) -> tuple[list[BaselineEntry], int]:
    """Keep the strongest applicable baseline on a character's trait axis.

    A confirmed character profile is an explicit setting, while a trait
    inferred from published chapters is historical evidence. The latter may
    explain a change later, but it cannot silently replace an overlapping
    explicit setting as the baseline for draft review.
    """

    selected: list[BaselineEntry] = []
    shadowed = 0
    for entry in baselines:
        _, baseline, scope, character_key = entry
        if baseline.authority_tier == "core_canon":
            selected.append(entry)
            continue
        dominated = False
        for other_entry in baselines:
            _, other, other_scope, _ = other_entry
            if (
                not _higher_authority_on_axis(entry, other_entry)
                or not _release_range_covers(other, baseline)
                or not _scope_covers(other_scope, scope)
                or not _context_coverage(baseline, other)
            ):
                continue
            dominated = True
            break
        if dominated:
            if on_excluded is not None:
                on_excluded(entry)
            shadowed += 1
        else:
            selected.append(entry)
    return selected, shadowed


def _unique_alias_map(
    baselines: list[BaselineEntry],
    *,
    documents: list[_FrozenDocument] | tuple[_FrozenDocument, ...] = (),
) -> dict[str, tuple[str, ...]]:
    """Bind explicit formal-profile aliases to unique frozen character keys.

    Draft text and published-history text are intentionally excluded: a new
    manuscript cannot grant itself an alias, and a later chapter cannot
    retroactively change who an earlier draft signal belongs to. Ambiguous or
    cyclic declarations are already removed by ``build_alias_map``; a name
    collision here stays multi-valued and therefore fails closed downstream.
    """

    values: dict[str, set[str]] = defaultdict(set)
    for _, baseline, _, character_key in baselines:
        values[_key(character_key)].add(character_key)
        values[_key(baseline.character)].add(character_key)
    formal_documents = [
        source.document
        for source in documents
        if source.source_kind == "formal_character_profile"
        and source.resolution_state == "confirmed"
        and source.authority_tier in {"core_canon", "formal_record"}
    ]
    explicit_aliases, _, _ = build_alias_map(formal_documents)
    for alias, canonical in explicit_aliases.items():
        canonical_keys = values.get(_key(canonical), set())
        if len(canonical_keys) == 1:
            values[_key(alias)].update(canonical_keys)
    return {alias: tuple(sorted(keys)) for alias, keys in values.items()}


def _aliases_by_character(
    baselines: list[BaselineEntry],
    *,
    alias_map: dict[str, tuple[str, ...]],
    documents: list[_FrozenDocument] | tuple[_FrozenDocument, ...] = (),
) -> dict[str, tuple[str, ...]]:
    literal_aliases: dict[str, set[str]] = defaultdict(set)
    if documents:
        formal_documents = [
            source.document
            for source in documents
            if source.source_kind == "formal_character_profile"
            and source.resolution_state == "confirmed"
            and source.authority_tier in {"core_canon", "formal_record"}
        ]
        explicit_aliases, _, _ = build_alias_map(formal_documents)
        for alias in explicit_aliases:
            literal_aliases[_key(alias)].add(alias)

    aliases_for_key: dict[str, set[str]] = defaultdict(set)
    for alias, character_keys in alias_map.items():
        if len(character_keys) == 1:
            character_key = character_keys[0]
            for literal in literal_aliases.get(alias, {alias}):
                if (
                    _key(literal) != _key(character_key)
                    and not is_unsafe_target_actor_literal(literal)
                ):
                    aliases_for_key[character_key].add(literal)

    result: dict[str, tuple[str, ...]] = {}
    for _, baseline, _, character_key in baselines:
        aliases = tuple(sorted(aliases_for_key.get(character_key, ())))
        result[_key(character_key)] = aliases
        result[_key(baseline.character)] = aliases
    return result


def _confirmed_actor_literals_by_character(
    baselines: list[BaselineEntry],
    *,
    aliases_by_character: dict[str, tuple[str, ...]],
) -> dict[str, tuple[str, ...]]:
    """Build unique normalized actor literals from confirmed server state.

    Draft prose cannot create a character alias.  A literal shared by more
    than one confirmed character is omitted, because it cannot safely prove
    that an explanation block belongs only to one of them.
    """

    proposed: dict[str, set[str]] = defaultdict(set)
    literal_owners: dict[str, set[str]] = defaultdict(set)
    for _, baseline, _, character_key in baselines:
        owner = _key(character_key)
        if not owner:
            continue
        for value in (
            character_key,
            baseline.character,
            *aliases_by_character.get(owner, ()),
            *aliases_by_character.get(_key(baseline.character), ()),
        ):
            literal = _key(value)
            if literal:
                proposed[owner].add(literal)
                literal_owners[literal].add(owner)
    return {
        owner: tuple(
            sorted(
                (
                    literal for literal in literals
                    if len(literal_owners[literal]) == 1
                ),
                key=lambda value: (-len(value), value),
            )
        )
        for owner, literals in proposed.items()
    }


def _signal_bound_to_target_character(
    signal: CharacterSignal,
    *,
    target: CharacterSignalTarget,
    alias_map: dict[str, tuple[str, ...]],
) -> CharacterSignal:
    """Canonicalize only a uniquely authorised alias for recall accounting.

    The evidence and signal ID remain untouched. This does not infer an actor
    from prose; it merely applies the explicit formal-profile alias map after
    the extractor has already bound the literal alias to frozen source text.
    """

    signal_keys = alias_map.get(_key(signal.character), ())
    target_keys = alias_map.get(_key(target.character), ())
    if (
        len(signal_keys) == 1
        and signal_keys == target_keys
        and _key(signal.character) != _key(target.character)
    ):
        return signal.model_copy(update={"character": target.character})
    return signal


_EXPLANATION_RETRIEVAL_CUE = re.compile(
    r"成长|改变|转变|克服|康复|恢复|治疗|训练|学会|意识到|得知|"
    r"伪装|假装|佯装|潜伏|卧底|扮演|身份|被迫|胁迫|压力|"
    r"暂时|临时|当时|失忆|受伤|生病|药物|操控|控制|梦境|幻觉|"
    r"伏笔|暗示|承诺|约定|逐渐|开始"
)
_EXPLANATION_WINDOW_MAX_CHARS = 2_000
_EXPLANATION_WINDOW_MAX_EVIDENCE_CHARS = 16_000
_EXPLANATION_WINDOW_MAX_LINES = 12
_EXPLANATION_WINDOW_OVERLAP_LINES = 2


def _segment_explanation_source(
    document: DocumentInput,
) -> tuple[tuple[EvidenceSpan, ...], bool]:
    """Cover one frozen document with exact paragraph/section-local spans.

    Blank lines and Markdown headings are structural boundaries, not licence
    to combine unrelated character sections into one semantic candidate.  A
    heading may travel with only its immediately following local paragraph so
    the reviewer keeps useful section context.  Oversized *single* structural
    blocks retain the previous bounded, overlapping splitter and its exact
    provenance/coverage behaviour.
    """

    lines = document.content.splitlines()
    if not lines:
        return (), False

    heading_pattern = re.compile(r"^\s{0,3}#{1,6}(?:\s+|$)")
    blocks: list[tuple[int, int]] = []
    pending_heading: int | None = None
    cursor = 0
    while cursor < len(lines):
        if not lines[cursor].strip():
            cursor += 1
            continue
        if heading_pattern.match(lines[cursor]):
            if pending_heading is not None:
                # Two headings with no intervening prose must never be folded
                # into one candidate. Preserve the first as its own exact row.
                blocks.append((pending_heading, pending_heading + 1))
            pending_heading = cursor
            cursor += 1
            continue

        paragraph_start = cursor
        while (
            cursor < len(lines)
            and lines[cursor].strip()
            and heading_pattern.match(lines[cursor]) is None
        ):
            cursor += 1
        blocks.append(
            (
                pending_heading
                if pending_heading is not None else paragraph_start,
                cursor,
            )
        )
        pending_heading = None

    if pending_heading is not None:
        blocks.append((pending_heading, pending_heading + 1))

    windows: list[EvidenceSpan] = []
    incomplete = False
    for block_start, block_end in blocks:
        cursor = block_start
        while cursor < block_end:
            first_line = lines[cursor]
            if len(first_line) > _EXPLANATION_WINDOW_MAX_EVIDENCE_CHARS:
                # Evidence coordinates must continue to identify the exact
                # frozen line. Cropping it would create a convincing but
                # unverifiable citation, so omit it and fail coverage closed.
                incomplete = True
                cursor += 1
                continue

            end = cursor
            char_count = 0
            while (
                end < block_end
                and end - cursor < _EXPLANATION_WINDOW_MAX_LINES
            ):
                line = lines[end]
                added = len(line) + (1 if end > cursor else 0)
                if (
                    end > cursor
                    and char_count + added > _EXPLANATION_WINDOW_MAX_CHARS
                ):
                    break
                if (
                    end == cursor
                    and len(line) > _EXPLANATION_WINDOW_MAX_CHARS
                ):
                    # Preserve one long line whole up to the evidence schema's
                    # hard ceiling. Admission control may still decline the
                    # resulting prompt, which also leaves coverage partial.
                    char_count = len(line)
                    end += 1
                    break
                char_count += added
                end += 1

            if end <= cursor:
                incomplete = True
                cursor += 1
                continue
            text = "\n".join(lines[cursor:end])
            if text.strip():
                windows.append(
                    EvidenceSpan(
                        document_id=document.id,
                        document_name=document.name,
                        line_start=cursor + 1,
                        line_end=end,
                        text=text,
                    )
                )
            if end == block_end:
                break
            width = end - cursor
            cursor = (
                end
                if width <= _EXPLANATION_WINDOW_OVERLAP_LINES
                else end - _EXPLANATION_WINDOW_OVERLAP_LINES
            )
    return tuple(windows), incomplete


def _without_baseline_explanation_spans(
    document: DocumentInput,
    spans: tuple[EvidenceSpan, ...],
    *,
    baseline: ConfirmedTraitSnapshot,
) -> tuple[tuple[EvidenceSpan, ...], bool]:
    """Remove the frozen B block without losing neighbouring explanation text.

    The final drift reviewer already receives every baseline span as a ``B`` row.
    Feeding the same profile line again inside a broad ``E`` window lets a model
    mistake the trait definition itself for foreshadowing or a weak explanation;
    that synthetic ``P`` then blocks an otherwise fully reviewed contradiction.

    Only exact, source-verified baseline coordinates are removed.  The window is
    split around them so adjacent history remains reviewable.  A matching
    character section heading and surrounding blank separator lines are removed
    with the baseline because they carry no event evidence and otherwise leave a
    misleading actor-only fragment.  A coordinate/text mismatch is reported as
    incomplete rather than silently subtracting the wrong source material.
    """

    baseline_rows = tuple(
        row for row in baseline.evidence if row.document_id == document.id
    )
    if not baseline_rows or not spans:
        return spans, False

    lines = document.content.splitlines()
    excluded: list[tuple[int, int]] = []
    actor = unicodedata.normalize("NFKC", baseline.character).strip()
    for row in baseline_rows:
        if (
            row.line_start < 1
            or row.line_end < row.line_start
            or row.line_end > len(lines)
            or "\n".join(lines[row.line_start - 1 : row.line_end]).strip()
            != row.text.strip()
        ):
            return spans, True

        start = row.line_start
        while start > 1 and not lines[start - 2].strip():
            start -= 1
        if start > 1:
            heading = unicodedata.normalize("NFKC", lines[start - 2]).strip()
            match = re.fullmatch(r"#{1,6}\s*(.*?)\s*", heading)
            if match is not None and match.group(1).strip() == actor:
                start -= 1

        end = row.line_end
        while end < len(lines) and not lines[end].strip():
            end += 1
        excluded.append((start, end))

    merged: list[tuple[int, int]] = []
    for start, end in sorted(excluded):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    result: list[EvidenceSpan] = []
    for span in spans:
        remaining = [(span.line_start, span.line_end)]
        for excluded_start, excluded_end in merged:
            next_remaining: list[tuple[int, int]] = []
            for start, end in remaining:
                if excluded_end < start or excluded_start > end:
                    next_remaining.append((start, end))
                    continue
                if start < excluded_start:
                    next_remaining.append((start, excluded_start - 1))
                if excluded_end < end:
                    next_remaining.append((excluded_end + 1, end))
            remaining = next_remaining
        for start, end in remaining:
            text = "\n".join(lines[start - 1 : end])
            if text.strip():
                result.append(
                    EvidenceSpan(
                        document_id=document.id,
                        document_name=document.name,
                        line_start=start,
                        line_end=end,
                        text=text,
                    )
                )
    return tuple(result), False


def _line_has_multiple_assertions(value: str) -> bool:
    """Return whether one physical line contains multiple sentence assertions.

    This is deliberately only a structural uncertainty check.  It does not
    decide whether either assertion is a growth event, excuse, or even about
    the current character.  When a current observation occupies such a line,
    line-level evidence cannot remove C while retaining a neighbouring
    explanation assertion with trustworthy coordinates, so coverage must stay
    partial instead of guessing an assertion subspan.
    """

    assertions = [
        part for part in re.split(r"[。！？!?；;]+", value)
        if any(character.isalnum() for character in part)
    ]
    return len(assertions) > 1


def _without_observation_explanation_spans(
    document: DocumentInput,
    spans: tuple[EvidenceSpan, ...],
    *,
    observations: tuple[CharacterSignal, ...],
    assertion_policy: bool = False,
) -> tuple[tuple[EvidenceSpan, ...], _ExplanationWindowCoverage]:
    """Remove applicable current C lines from explanation candidates.

    A current behaviour is supplied separately as a frozen ``C`` row.  Letting
    the same line re-enter a broad ``E`` window lets the semantic pass mistake
    the behaviour itself (or its immediate purpose) for an independent growth
    or exception event.  Remove only exact, source-verified observation line
    ranges and split windows around them so genuinely separate neighbouring
    explanation material remains reviewable.

    Legacy evidence coordinates are line based. If C shares a physical line with a
    second assertion, the service cannot retain that assertion without making
    an unverified sub-line attribution.  The whole line is therefore removed
    and its observation id is retained as a distinct compound-line debt.  The
    stage may close only that debt later when independent definitive evidence
    covers every C in the case.  A coordinate/text mismatch is a hard gap and
    fails closed rather than subtracting an unrelated line. Under the new
    policy every valid C range is offered to the same reviewer for bounded
    assertion selection, including an unpunctuated cause/action sentence.
    """

    applicable = tuple(
        observation for observation in observations
        if observation.evidence.document_id == document.id
    )
    if not applicable:
        return spans, _ExplanationWindowCoverage()

    lines = document.content.splitlines()
    excluded: list[tuple[int, int]] = []
    hard_incomplete = False
    compound_observation_ids: set[str] = set()
    for observation in applicable:
        evidence = observation.evidence
        if (
            evidence.line_start < 1
            or evidence.line_end < evidence.line_start
            or evidence.line_end > len(lines)
            or "\n".join(
                lines[evidence.line_start - 1 : evidence.line_end]
            ).strip() != evidence.text.strip()
        ):
            # Valid coordinates are still excluded so C cannot become E, but
            # the mismatch prevents a claim of exhaustive coverage.
            hard_incomplete = True
            if (
                1 <= evidence.line_start
                <= evidence.line_end
                <= len(lines)
            ):
                excluded.append((evidence.line_start, evidence.line_end))
            continue
        if assertion_policy:
            compound_observation_ids.add(observation.id)
        elif evidence.line_start != evidence.line_end:
            hard_incomplete = True
        elif _line_has_multiple_assertions(lines[evidence.line_start - 1]):
            compound_observation_ids.add(observation.id)
        excluded.append((evidence.line_start, evidence.line_end))

    if not excluded:
        return spans, _ExplanationWindowCoverage(
            hard_incomplete=hard_incomplete,
            compound_observation_ids=tuple(sorted(compound_observation_ids)),
        )
    merged: list[tuple[int, int]] = []
    for start, end in sorted(excluded):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))

    result: list[EvidenceSpan] = []
    for span in spans:
        remaining = [(span.line_start, span.line_end)]
        for excluded_start, excluded_end in merged:
            next_remaining: list[tuple[int, int]] = []
            for start, end in remaining:
                if excluded_end < start or excluded_start > end:
                    next_remaining.append((start, end))
                    continue
                if start < excluded_start:
                    next_remaining.append((start, excluded_start - 1))
                if excluded_end < end:
                    next_remaining.append((excluded_end + 1, end))
            remaining = next_remaining
        for start, end in remaining:
            text = "\n".join(lines[start - 1 : end])
            if text.strip():
                result.append(
                    EvidenceSpan(
                        document_id=document.id,
                        document_name=document.name,
                        line_start=start,
                        line_end=end,
                        text=text,
                    )
                )
    return tuple(result), _ExplanationWindowCoverage(
        hard_incomplete=hard_incomplete,
        compound_observation_ids=tuple(sorted(compound_observation_ids)),
    )


def _explanation_window_specs_with_coverage(
    *,
    baseline: ConfirmedTraitSnapshot,
    baseline_scope: NarrativeScopeV1,
    observations: tuple[CharacterSignal, ...],
    draft_scopes: tuple[NarrativeScopeV1, ...],
    draft_ordinals: tuple[int, ...],
    draft_document_ids: tuple[str, ...],
    documents: list[_FrozenDocument],
    limit: int = 48,
    assertion_policy: bool = False,
    segment_cache: dict[
        tuple[str, str], tuple[tuple[EvidenceSpan, ...], bool]
    ] | None = None,
) -> tuple[tuple[_ExplanationWindowSpec, ...], _ExplanationWindowCoverage]:
    """Exhaustively segment eligible frozen sources without deciding meaning.

    Every explanation-eligible non-empty source line other than the frozen B
    block and applicable current C ranges is included in at least one candidate
    whenever ``truncated`` is false.  B and C are supplied separately to the
    final reviewer and cannot explain their own contradiction.  This
    distinction is important: lexical actor-name
    windows are useful for ranking, but cannot prove that aliases, pronouns or
    a later retrospective explanation were absent.  Therefore only complete
    source segmentation may open the formal-conflict path; a candidate cap or
    an overlong source line makes the case partial and keeps it review-only.

    The lexical channels below rank already-segmented evidence only.  They
    never certify that a span is a growth event or an exception; the separate
    semantic relation reviewer must do that from exact frozen text.
    """

    if (
        type(limit) is not int
        or not 1 <= limit <= 64
        or not observations
        or not draft_scopes
        or len(draft_scopes) != len(draft_ordinals)
        or len(draft_scopes) != len(draft_document_ids)
        or any(type(value) is not int or value < 0 for value in draft_ordinals)
    ):
        return (), _ExplanationWindowCoverage(hard_incomplete=True)
    actor = unicodedata.normalize("NFKC", baseline.character).strip()
    if not actor:
        return (), _ExplanationWindowCoverage(hard_incomplete=True)
    observation_ranges: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for observation in observations:
        observation_ranges[observation.evidence.document_id].append(
            (observation.evidence.line_start, observation.evidence.line_end)
        )

    raw: list[_ExplanationWindowSpec] = []
    hard_incomplete = False
    compound_observation_ids: set[str] = set()
    for source in sorted(documents, key=lambda row: row.ordinal):
        eligible_source_draft_ids: tuple[str, ...] = ()
        earlier_other_draft_ids: list[str] = []
        other_draft_order_uncertain = False
        is_current_draft = (
            source.source_kind == "draft"
            and source.document.id in observation_ranges
            and source.publication_status in {"draft", "in_review"}
            and source.authority_tier == "draft"
            and source.resolution_state == "confirmed"
        )
        is_other_target_draft = (
            source.source_kind == "draft"
            and source.document.id not in observation_ranges
            and source.publication_status in {"draft", "in_review"}
            and source.authority_tier == "draft"
            and source.resolution_state == "confirmed"
        )
        if is_other_target_draft and source.document.content.strip():
            # Import ordinal is not narrative chronology.  Only confirmed
            # release ordinals may prove that another target draft precedes a
            # C source.  A proven-later draft cannot explain an earlier C and
            # is safely ignored; equal or missing order remains fail-closed.
            if source.scope is None:
                other_draft_order_uncertain = True
            else:
                for draft_scope, draft_document_id in zip(
                    draft_scopes, draft_document_ids, strict=True
                ):
                    relation = scope_relation(
                        draft_scope,
                        source.scope,
                        first_resolution="confirmed",
                        second_resolution=source.resolution_state,
                    )
                    source_release = source.scope.release
                    draft_release = draft_scope.release
                    source_is_proven_later = (
                        source_release is not None
                        and draft_release is not None
                        and source_release.ordinal > draft_release.ordinal
                    )
                    if source_is_proven_later or relation == "incompatible":
                        continue
                    if (
                        relation == "unknown"
                        or source_release is None
                        or draft_release is None
                        or source_release.ordinal == draft_release.ordinal
                    ):
                        other_draft_order_uncertain = True
                        continue
                    # The only remaining state is a scope-compatible source
                    # with a strictly earlier confirmed release.
                    earlier_other_draft_ids.append(draft_document_id)
            if other_draft_order_uncertain:
                hard_incomplete = True
        prior_metadata_eligible = (
            (
                source.source_kind == "formal_character_profile"
                and source.publication_status in {"published", "unknown"}
                or source.source_kind == "published_history"
                and source.publication_status == "published"
            )
            and source.authority_tier in {"core_canon", "formal_record"}
            and source.resolution_state == "confirmed"
            and source.scope is not None
        )
        if (
            source.document.content.strip()
            and source.source_kind
            in {"formal_character_profile", "published_history", "draft"}
            and source.resolution_state == "confirmed"
            and not (
                is_current_draft
                or is_other_target_draft
                or prior_metadata_eligible
            )
        ):
            # The stage classifier said this is a usable character source,
            # but its frozen metadata cannot be represented safely by the
            # explanation-review protocol. Never turn that omission into a
            # false claim of exhaustive explanation coverage.
            hard_incomplete = True
        baseline_relation = (
            scope_relation(
                baseline_scope,
                source.scope,
                first_resolution="confirmed",
                second_resolution=source.resolution_state,
            )
            if prior_metadata_eligible else "incompatible"
        )
        compatible_authority_draft_ids: list[str] = []
        source_scope_uncertain = baseline_relation == "unknown"
        if prior_metadata_eligible and baseline_relation == "compatible":
            for draft_scope, draft_document_id in zip(
                draft_scopes, draft_document_ids, strict=True
            ):
                if source.scope.release is None:  # type: ignore[union-attr]
                    release_applicable: bool | None = True
                elif draft_scope.release is None:
                    release_applicable = None
                else:
                    release_applicable = (
                        source.scope.release.ordinal  # type: ignore[union-attr]
                        <= draft_scope.release.ordinal
                    )
                relation = scope_relation(
                    draft_scope,
                    source.scope,
                    first_resolution="confirmed",
                    second_resolution=source.resolution_state,
                )
                if release_applicable is None or relation == "unknown":
                    source_scope_uncertain = True
                if release_applicable is True and relation == "compatible":
                    compatible_authority_draft_ids.append(draft_document_id)
        if source_scope_uncertain:
            # An unresolved release/scope relation means the source may be an
            # explanation for an observation we cannot safely bind. Keep any
            # proven-compatible rows, but formal conflict coverage is partial.
            hard_incomplete = True
        is_prior_authority = bool(compatible_authority_draft_ids)
        if is_current_draft:
            eligible_source_draft_ids = (source.document.id,)
        elif earlier_other_draft_ids:
            eligible_source_draft_ids = tuple(
                sorted(set(earlier_other_draft_ids))
            )
        elif is_prior_authority:
            eligible_source_draft_ids = tuple(
                sorted(set(compatible_authority_draft_ids))
            )
        if not (
            is_current_draft
            or earlier_other_draft_ids
            or is_prior_authority
        ):
            continue
        if not eligible_source_draft_ids:
            hard_incomplete = True
            continue
        cache_key = (source.document.id, source.content_sha256)
        cached = segment_cache.get(cache_key) if segment_cache is not None else None
        if cached is None:
            cached = _segment_explanation_source(source.document)
            if segment_cache is not None:
                segment_cache[cache_key] = cached
        spans, source_incomplete = cached
        spans, baseline_exclusion_incomplete = _without_baseline_explanation_spans(
            source.document,
            spans,
            baseline=baseline,
        )
        spans, observation_exclusion_coverage = (
            _without_observation_explanation_spans(
                source.document,
                spans,
                observations=tuple(
                    observation for observation in observations
                    if observation.evidence.document_id
                    in eligible_source_draft_ids
                ),
                assertion_policy=assertion_policy,
            )
        )
        hard_incomplete = hard_incomplete or source_incomplete
        hard_incomplete = hard_incomplete or baseline_exclusion_incomplete
        hard_incomplete = (
            hard_incomplete or observation_exclusion_coverage.hard_incomplete
        )
        compound_observation_ids.update(
            observation_exclusion_coverage.compound_observation_ids
        )
        raw.extend(
            _ExplanationWindowSpec(
                source_kind=source.source_kind,
                publication_status=source.publication_status,
                authority_tier=source.authority_tier,
                resolution_state=source.resolution_state,
                source_ordinal=source.ordinal,
                eligible_draft_document_ids=eligible_source_draft_ids,
                evidence=span.model_copy(deep=True),
            )
            for span in spans
        )
        compound_ids = set(
            observation_exclusion_coverage.compound_observation_ids
        )
        raw.extend(
            _ExplanationWindowSpec(
                source_kind=source.source_kind,
                publication_status=source.publication_status,
                authority_tier=source.authority_tier,
                resolution_state=source.resolution_state,
                source_ordinal=source.ordinal,
                eligible_draft_document_ids=eligible_source_draft_ids,
                evidence=observation.evidence.model_copy(deep=True),
                promotion_cap="assertion_bound" if assertion_policy else "possible_only",
                compound_observation_ids=(observation.id,),
            )
            for observation in observations
            if observation.id in compound_ids
            and observation.evidence.document_id == source.document.id
        )

    unique: dict[tuple[str, int, int, str, str], _ExplanationWindowSpec] = {}
    for row in raw:
        span = row.evidence
        identity = (
                span.document_id,
                span.line_start,
                span.line_end,
                span.text,
                row.promotion_cap,
            )
        if assertion_policy and identity in unique:
            existing = unique[identity]
            unique[identity] = replace(existing, compound_observation_ids=tuple(sorted(
                set(existing.compound_observation_ids) | set(row.compound_observation_ids))))
        else:
            unique.setdefault(identity, row)
    candidates = tuple(unique.values())
    coverage = _ExplanationWindowCoverage(
        hard_incomplete=hard_incomplete,
        compound_observation_ids=tuple(sorted(compound_observation_ids)),
    )
    if len(candidates) <= limit:
        return candidates, coverage

    query_text = " ".join(
        value
        for value in (
            baseline.statement,
            baseline.approved_axis_definition or "",
            baseline.axis_positive_proposition or "",
            *(row.statement for row in observations),
        )
        if value
    )

    def bigrams(value: str) -> set[str]:
        normalized = unicodedata.normalize("NFKC", value)
        return {
            run[index:index + 2]
            for run in re.findall(r"[\u4e00-\u9fff]{2,}", normalized)
            for index in range(len(run) - 1)
        }

    query_terms = bigrams(query_text)
    axis_rank = sorted(
        range(len(candidates)),
        key=lambda index: (
            -len(query_terms & bigrams(candidates[index].evidence.text)),
            -candidates[index].source_ordinal,
            candidates[index].evidence.document_id,
            candidates[index].evidence.line_start,
        ),
    )
    cue_rank = sorted(
        range(len(candidates)),
        key=lambda index: (
            -len(_EXPLANATION_RETRIEVAL_CUE.findall(candidates[index].evidence.text)),
            -candidates[index].source_ordinal,
            candidates[index].evidence.document_id,
            candidates[index].evidence.line_start,
        ),
    )
    actor_rank = sorted(
        range(len(candidates)),
        key=lambda index: (
            -unicodedata.normalize("NFKC", candidates[index].evidence.text).count(actor),
            -candidates[index].source_ordinal,
            candidates[index].evidence.document_id,
            candidates[index].evidence.line_start,
        ),
    )
    local_rank = sorted(
        range(len(candidates)),
        key=lambda index: (
            candidates[index].source_kind != "draft",
            -candidates[index].source_ordinal,
            candidates[index].evidence.document_id,
            candidates[index].evidence.line_start,
        ),
    )
    scores: dict[int, float] = defaultdict(float)
    for ranking in (axis_rank, cue_rank, actor_rank, local_rank):
        for rank, index in enumerate(ranking, start=1):
            scores[index] += 1.0 / (60 + rank)
    ranked = sorted(
        range(len(candidates)),
        key=lambda index: (
            -scores[index],
            candidates[index].evidence.document_id,
            candidates[index].evidence.line_start,
        ),
    )
    selected: list[int] = []
    seen_documents: set[str] = set()
    for index in ranked:
        document_id = candidates[index].evidence.document_id
        if document_id in seen_documents:
            continue
        selected.append(index)
        seen_documents.add(document_id)
        if len(selected) == limit:
            break
    if len(selected) < limit:
        selected_set = set(selected)
        selected.extend(
            index for index in ranked
            if index not in selected_set
        )
    return (
        tuple(candidates[index] for index in selected[:limit]),
        _ExplanationWindowCoverage(
            hard_incomplete=True,
            compound_observation_ids=coverage.compound_observation_ids,
        ),
    )


def _explanation_window_specs(
    **kwargs: Any,
) -> tuple[tuple[_ExplanationWindowSpec, ...], bool]:
    """Compatibility wrapper exposing the historical aggregate gap flag."""

    candidates, coverage = _explanation_window_specs_with_coverage(**kwargs)
    return candidates, coverage.incomplete


def _explicit_confirmed_actor_keys(
    value: str,
    *,
    actor_literals_by_character: dict[str, tuple[str, ...]],
) -> set[str]:
    """Return unambiguous named actors, preferring a containing longer name."""

    normalized = _key(value)
    if not normalized:
        return set()
    matches: list[tuple[int, int, str, str]] = []
    for owner, literals in actor_literals_by_character.items():
        owner_key = _key(owner)
        if not owner_key:
            continue
        for value in literals:
            literal = _key(value)
            if not literal:
                continue
            start = normalized.find(literal)
            while start >= 0:
                matches.append(
                    (start, start + len(literal), owner_key, literal)
                )
                start = normalized.find(literal, start + 1)
    retained = [
        match
        for match in matches
        if not any(
            other[0] <= match[0]
            and match[1] <= other[1]
            and len(other[3]) > len(match[3])
            for other in matches
        )
    ]
    return {owner for _, _, owner, _ in retained}


def _without_cross_actor_definitive_support(
    values: tuple[SupportEvidence, ...],
    *,
    target_character_key: str,
    actor_literals_by_character: dict[str, tuple[str, ...]],
) -> tuple[tuple[SupportEvidence, ...], int]:
    """Reject only G/X blocks explicitly scoped to another known character.

    Pronoun-only or otherwise actor-implicit text remains reviewable: absence
    of a name is not proof of a different actor.  The hard gate applies when
    the exact local evidence names one or more confirmed *other* characters
    and does not name the current target at all.
    """

    target = _key(target_character_key)
    retained: list[SupportEvidence] = []
    rejected = 0
    for support in values:
        if support.kind not in {"causal_bridge", "exception"}:
            retained.append(support)
            continue
        actors = _explicit_confirmed_actor_keys(
            support.evidence.text,
            actor_literals_by_character=actor_literals_by_character,
        )
        if len(actors) == 1 and target not in actors:
            rejected += 1
            continue
        retained.append(support)
    return tuple(retained), rejected


def _published_growth_direction_receipts(
    values, *, observations, frozen_by_document, character_key,
    actor_literals_by_character, case_id, confirmed_candidate_id, baseline_payload_sha256,
):
    """Keep only a matched B/C and a compatible, immutable, published E."""
    observation_evidence = {row.observation_id: row.evidence for row in observations}
    for value in values:
        current = observation_evidence.get(value.observation_id)
        history = frozen_by_document.get(value.evidence.document_id)
        draft = frozen_by_document.get(current.document_id) if current is not None else None
        links = value.binding.get("links")
        if (
            not isinstance(links, list) or len(links) != 1
            or links[0].get("observation_id") != value.observation_id
            or history is None or history.scope is None or history.source_kind != "published_history"
            or history.resolution_state != "confirmed" or history.publication_status != "published"
            or draft is None or draft.scope is None or draft.source_kind != "draft"
            or scope_relation(
                history.scope, draft.scope, first_resolution=history.resolution_state,
                second_resolution=draft.resolution_state,
            ) != "compatible"
            or not valid_assertion_binding(value.binding, value.evidence, observation_evidence)
        ):
            continue
        reference = links[0]["explanation"]
        local_quote = value.evidence.text[reference["start"]:reference["end"]]
        actors = _explicit_confirmed_actor_keys(
            local_quote, actor_literals_by_character=actor_literals_by_character,
        )
        if actors and _key(character_key) not in actors:
            continue
        yield (
            (case_id, value.observation_id, reference["document_id"],
             reference["line_start"], reference["line_end"], reference["start"],
             reference["end"], reference["text_sha256"]),
            {"case_id": case_id, "confirmed_candidate_id": confirmed_candidate_id,
             "baseline_payload_sha256": baseline_payload_sha256, "direction": value.direction,
             "binding": value.binding},
        )


def _explanation_observation_key_object(
    baseline_entry: BaselineEntry,
    observation: CharacterSignal,
) -> str:
    """Project only a verified V3 object binding into explanation comparison.

    The observation's source-bound object and its certificate stay untouched.
    This function changes only the read-only summary sent to the explanation
    reviewer, whose object-bearing protocol compares against the frozen target
    object.  Missing or invalid certificates retain the raw object and thus
    preserve the existing fail-closed mismatch behaviour.
    """

    _, baseline, _, _ = baseline_entry
    if baseline.dimension not in _OBJECT_BEARING_TRAIT_DIMENSIONS:
        return observation.key_object
    frozen_key = _frozen_comparison_identity(baseline_entry)
    if not frozen_key or not target_bound_signal_matches_frozen_baseline(
        observation,
        baseline_character=baseline.character,
        baseline_dimension=baseline.dimension,
        baseline_trait_key=baseline.trait_key,
        baseline_comparison_key=frozen_key,
        baseline_polarity=baseline.polarity,
    ):
        return observation.key_object
    target = observation.target_bound_target
    if baseline.key_object.strip():
        return baseline.key_object
    if target is not None and target.key_object.strip():
        return target.key_object
    return observation.key_object


def _compound_explanation_debt_is_closed(
    *,
    observations: tuple[CharacterSignal, ...],
    compound_observation_ids: tuple[str, ...],
    support_evidence: tuple[SupportEvidence, ...],
) -> bool:
    """Close line-structure debt only with independent G/X for every C."""

    observation_by_id = {row.id: row for row in observations}
    required = set(observation_by_id)
    if (
        not required
        or not compound_observation_ids
        or not set(compound_observation_ids) <= required
    ):
        return False
    covered: set[str] = set()
    for support in support_evidence:
        if (
            support.kind not in {"causal_bridge", "exception"}
            or not support.explicit
            or support.selection_basis != "semantic_relation_v1"
        ):
            continue
        applicable = {
            observation_id for observation_id in support.applicable_observation_ids
            if observation_id in observation_by_id
        }
        if not applicable:
            continue
        if any(
            observation_by_id[observation_id].evidence.document_id
            == support.evidence.document_id
            and observation_by_id[observation_id].evidence.line_start
            <= support.evidence.line_end
            and support.evidence.line_start
            <= observation_by_id[observation_id].evidence.line_end
            for observation_id in applicable
        ):
            # This duplicates the promotion trust-boundary gate intentionally:
            # callers and future refactors cannot use overlapping C/E rows to
            # erase compound-line debt.
            if not valid_assertion_binding(support.assertion_binding_v1, support.evidence,
                                           {row.id: row.evidence for row in observations}):
                continue
        covered.update(applicable)
    return required <= covered


def _select_semantic_explanation_support(
    values: tuple[SupportEvidence, ...], *, limit: int
) -> tuple[tuple[SupportEvidence, ...], bool]:
    """Keep the strongest exact semantic rows and report every omission.

    A possible explanation is deliberately lower priority than a reviewed
    causal bridge or exception, but dropping even a P row makes explanation
    coverage partial: otherwise the final reviewer could publish a conflict
    without seeing an ambiguity that the first semantic pass found.
    """

    if type(limit) is not int or limit < 0:
        return (), bool(values)
    unique: dict[tuple[object, ...], SupportEvidence] = {}
    order: list[tuple[object, ...]] = []
    for row in values:
        span = row.evidence
        identity = (
            span.document_id,
            span.line_start,
            span.line_end,
            span.text,
            row.kind,
            row.applicable_observation_ids,
        )
        existing = unique.get(identity)
        if existing is None:
            unique[identity] = row
            order.append(identity)
    position = {identity: index for index, identity in enumerate(order)}
    ranked = sorted(
        unique.items(),
        key=lambda item: (
            item[1].kind == "possible_explanation",
            not item[1].explicit,
            item[1].source_kind == "draft",
            -(
                item[1].source_ordinal
                if item[1].source_ordinal is not None else -1
            ),
            position[item[0]],
        ),
    )
    selected = tuple(row for _, row in ranked[:limit])
    return selected, len(ranked) > len(selected)


def _find_support_evidence(
    *,
    baseline: ConfirmedTraitSnapshot,
    baseline_scope: NarrativeScopeV1,
    draft_scopes: tuple[NarrativeScopeV1, ...],
    draft_ordinals: tuple[int, ...],
    draft_document_ids: tuple[str, ...],
    documents: list[_FrozenDocument],
    limit: int,
) -> tuple[SupportEvidence, ...]:
    if (
        limit <= 0 or not draft_scopes
        or len(draft_scopes) != len(draft_ordinals)
        or len(draft_scopes) != len(draft_document_ids)
        or any(type(ordinal) is not int or ordinal < 0 for ordinal in draft_ordinals)
        or any(not isinstance(document_id, str) or not document_id for document_id in draft_document_ids)
    ):
        return ()
    character = _key(baseline.character)
    baseline_ranges = tuple(
        (row.document_id, row.line_start, row.line_end)
        for row in baseline.evidence
    )
    result: list[SupportEvidence] = []
    seen: set[tuple[str, int]] = set()
    for source in sorted(documents, key=lambda row: row.ordinal):
        if (
            source.source_kind not in {"formal_character_profile", "published_history"}
            or source.publication_status != "published"
            or source.authority_tier not in {"core_canon", "formal_record"}
            or source.scope is None or source.resolution_state != "confirmed"
            or any(source.ordinal >= draft_ordinal for draft_ordinal in draft_ordinals)
            or (
                source.scope.release is not None
                and any(
                    draft_scope.release is None
                    or source.scope.release.ordinal > draft_scope.release.ordinal
                    for draft_scope in draft_scopes
                )
            )
        ):
            continue
        if (
            scope_relation(
                baseline_scope,
                source.scope,
                first_resolution="confirmed",
                second_resolution=source.resolution_state,
            )
            != "compatible"
        ):
            continue
        if any(
            scope_relation(
                draft_scope,
                source.scope,
                first_resolution="confirmed",
                second_resolution=source.resolution_state,
            )
            != "compatible"
            for draft_scope in draft_scopes
        ):
            continue
        source_lines = source.document.content.splitlines()
        public_retrospective_lines = tuple(
            line_number
            for line_number, line in enumerate(source_lines, start=1)
            if 0 < len(line.strip()) <= 2_000 and _actual_public_retrospective_statement(
                line.strip(), character=baseline.character
            )
        )
        for line_number, line in enumerate(source_lines, start=1):
            stripped = line.strip()
            if not stripped or len(stripped) > 2_000 or character not in _key(stripped):
                continue
            # A baseline line proves the trait, not a later event that explains
            # an apparent change.  Reusing it as G/X would let a conditional or
            # introductory setting sentence explain its own contradiction.
            if any(
                document_id == source.document.id
                and line_start <= line_number <= line_end
                for document_id, line_start, line_end in baseline_ranges
            ):
                continue
            kind = _explicit_support_kind(stripped, character=baseline.character)
            if (
                kind is None
                and _actual_harmful_compliance(
                    stripped, character=baseline.character
                )
                # The accident is only a causal background, not growth by
                # itself. Require the same character's later, actual public
                # retrospective statement in this published source.
                and any(
                    line_number < later <= line_number + 6
                    for later in public_retrospective_lines
                )
            ):
                kind = "causal_bridge"
            if kind is None or (source.document.id, line_number) in seen:
                continue
            seen.add((source.document.id, line_number))
            identity = hashlib.sha256(
                f"{source.document.id}:{line_number}:{kind}".encode("utf-8")
            ).hexdigest()[:32]
            result.append(
                SupportEvidence(
                    id=f"se_{identity}",
                    kind=kind,
                    summary=(
                        "原文明示可能存在成长或因果依据"
                        if kind == "causal_bridge"
                        else "原文明示可能存在伪装或临时情境"
                    ),
                    explicit=True,
                    source_kind=source.source_kind,
                    publication_status=source.publication_status,
                    authority_tier=source.authority_tier,
                    resolution_state=source.resolution_state,
                    source_ordinal=source.ordinal,
                    eligible_draft_document_ids=tuple(sorted(set(draft_document_ids))),
                    evidence=EvidenceSpan(
                        document_id=source.document.id,
                        document_name=source.document.name,
                        line_start=line_number,
                        line_end=line_number,
                        text=stripped,
                    ),
                )
            )
            if len(result) >= limit:
                return tuple(result)
    return tuple(result)


def _explicit_support_kind(line: str, *, character: str | None = None) -> str | None:
    """Return support only for an affirmative clause, never a lexical hit.

    Narrative prose often says that no growth or disguise was described.  A
    raw keyword search would invert that absence statement into an exception
    and suppress a real finding.  Splitting at ordinary Chinese/ASCII clause
    punctuation keeps the conservative filter local and intentionally accepts
    false negatives over unsupported explanations.
    """

    if _UNPUBLISHED_GROWTH_CLAIM.search(line):
        return None

    # This checks an already delivered public retrospective statement. Its
    # embedded future pledge is not treated as a performed future action.
    if character and _actual_public_retrospective_statement(
        line, character=character
    ):
        return "causal_bridge"

    if character and _actual_same_actor_training_bridge(
        line, character=character
    ):
        return "causal_bridge"

    # Conditions and rules often span comma-delimited clauses ("if X, then
    # Y"). Reject the whole line so the consequent cannot masquerade as an
    # event that actually occurred.
    if _has_unresolved_support_condition(line):
        return None

    if character and _MEDICAL_CONTEXT.search(line):
        # A prescription is not itself an exception. Do not let the generic
        # temporary-behavior pattern accept an unperformed medical instruction.
        return "exception" if _explicit_medical_exception(
            line, character=character
        ) else None

    previous_clause = ""
    for clause in re.split(r"[，,。；;！？!?\n]+", line):
        candidate = clause.strip()
        if not candidate or _NEGATED_OR_UNCERTAIN.search(candidate):
            previous_clause = ""
            continue
        for pattern, kind in (
            (_TEMPORARY_CHARACTER_STATE_OR_BEHAVIOR, "exception"),
            (_EXCEPTION_PATTERN, "exception"),
            (_BRIDGE_PATTERN, "causal_bridge"),
        ):
            for hit in pattern.finditer(candidate):
                if character is None or _actor_owns_generic_support(
                    candidate, character=character, support_start=hit.start(),
                    support_end=hit.end(),
                ):
                    return kind
        if character:
            purpose = re.fullmatch(
                rf"{re.escape(character)}为(?:接替|潜入|躲避|掩护|侦查|执行任务).{{0,24}}",
                previous_clause,
            )
            if purpose and re.match(
                r"^(?:自愿|主动|亲自)?(?:完成|参加|接受).{0,50}训练",
                candidate,
            ):
                return "causal_bridge"
            if purpose and re.match(
                r"^(?:暂时|临时)?(?:假装|伪装|佯装)", candidate
            ):
                return "exception"
        previous_clause = candidate
    return None


def _has_unresolved_support_condition(line: str) -> bool:
    """Only a bounded elapsed-time `只在前两周` is not a hypothetical rule."""

    for match in _CONDITIONAL_OR_RULE.finditer(line):
        if match.group() == "只在" and re.match(
            r"(?:前|头|最初|第一).{0,6}(?:周|天|月|年)",
            line[match.end():],
        ):
            continue
        return True
    return False


def _actual_same_actor_training_bridge(line: str, *, character: str) -> bool:
    """Narrowly retain completed training and its observed outcome for one actor."""

    actor_name = character.strip()
    if (
        not actor_name
        or _has_unresolved_support_condition(line)
        or re.search(r"排练|演练|戏本|剧本|台词|打算|计划|准备|可能|也许|或许", line)
    ):
        return False
    actor = re.escape(actor_name)
    prior_state_and_training = re.search(
        rf"(?:^|[，,。；;])\s*{actor}(?:的确|确实)?"
        r"(?:不敢|不肯|无法|回避).{0,80}。"
        r"(?:[^。；，,]{1,12}(?:之前|之后|过后|以后|当日|那天|时|后|前)[，,])?"
        r"[他她](?:自愿|主动|亲自)(?:参加|完成|接受)"
        r"[^。；;]{0,60}训练",
        line,
    )
    if prior_state_and_training is not None:
        return True
    observed_outcome = re.search(
        r"^\s*(?:训练末日|训练结束|训练完成|完成训练).{0,24}[，,]"
        rf"{actor}(?:独自|主动|亲自).{{0,85}}"
        r"(?:讲解|通报|说明|主持|回答|回应|发言)",
        line,
    )
    return observed_outcome is not None


def _actor_owns_generic_support(
    clause: str, *, character: str, support_start: int, support_end: int,
) -> bool:
    """Keep a lexical G/X hit only when the named character is its agent."""

    actor_name = character.strip()
    if not actor_name:
        return False
    for match in re.finditer(re.escape(actor_name), clause[:support_end]):
        if match.end() > support_start:
            continue
        prefix = clause[:match.start()].strip()
        if prefix and (
            len(prefix) > 30
            or _GENERIC_OBJECT_PREFIX.search(prefix)
            or not re.search(r"(?:时|后|中|前|日|期间|之后|之际)$", prefix)
        ):
            continue
        between = clause[match.end():support_end]
        if (
            _GENERIC_SELF_ACTION_LEAD.match(between)
            and not _GENERIC_OTHER_ACTOR_OR_OBSERVER.search(between)
        ):
            return True
    return False


def _actual_public_retrospective_statement(line: str, *, character: str) -> bool:
    """Recognize an actual public admission of changed stance, not a pledge's act."""

    actor_name = character.strip()
    if not actor_name:
        return False
    match = re.search(r"(?P<prefix>.*?)：「(?P<speech>[^」]{1,300})」", line)
    if match is None:
        return False
    prefix = match.group("prefix")
    speech = match.group("speech")
    actor = re.escape(actor_name)
    if (
        _RETROSPECTIVE_NONFACTUAL.search(prefix)
        or _CONDITIONAL_OR_RULE.search(prefix)
        or not re.search(r"复盘会|听证会|议事会|公开会议|公听会", prefix)
        or not re.search(r"当众|公开|当着.{1,32}的面", prefix)
        or not re.search(
            rf"{actor}(?:当着.{{1,32}}的面|当众|公开)"
            r".{0,16}(?:说|表示|声明|指出|承认|反驳)$",
            prefix,
        )
    ):
        return False
    past = re.search(
        r"(?:以前|过去|此前|原先).{0,28}(?:不敢|未敢|不愿|没有勇气)"
        r".{0,22}(?:反对|反驳|提出异议|质疑)", speech
    )
    harm = re.search(
        r"(?:这次|此次|那次|当时).{0,36}(?:服从|照办|执行)"
        r".{0,32}(?:伤到|伤害|伤及|害了|造成.{0,12}伤)", speech
    )
    public_pledge = re.search(
        r"(?:以后|今后|从此).{0,90}(?:我会|我将|我要)"
        r".{0,32}(?:提出反对|反对|反驳|质疑|提出异议)", speech
    )
    if not (
        past and harm and public_pledge
        and past.end() <= harm.start() < public_pledge.start()
    ):
        return False
    if re.search(
        r"没有|并非|不是|未曾|不曾|假如|如果|可能|也许|或许|"
        r"据说|传闻|只是演练|只是排练",
        speech[:past.start()] + speech[past.end():harm.end()],
    ):
        return False
    if re.search(r"并非|不是|未曾|不曾|假如|如果|只是演练|只是排练", speech[:harm.end()]):
        return False
    if re.search(r"不会|不反对|并不反对|只是排练|只是演练", speech[harm.end():]):
        return False
    # A future condition is permitted only after the affirmative past
    # admission. It never establishes that the promised opposition happened.
    return _CONDITIONAL_OR_RULE.search(speech[:harm.end()]) is None


def _actual_harmful_compliance(line: str, *, character: str) -> bool:
    """Identify a completed harmful obedience event only as paired context."""

    actor_name = character.strip()
    if not actor_name or _HARMFUL_COMPLIANCE_NONFACTUAL.search(line):
        return False
    actor = re.escape(actor_name)
    obedience = re.search(
        rf"(?:命令|要求|指示).{{0,40}}{actor}.{{0,80}}"
        rf"{actor}.{{0,12}}(?:照办|服从|照做|执行)",
        line,
    )
    if obedience is None:
        return False
    return re.search(
        r"(?:结果|导致|造成|致使).{0,80}"
        r"(?:居民|群众|旁人|人员|孩子|旅客|工人|[一二三四五六七八九十百千万0-9余多名个]{1,8}人)"
        r".{0,36}(?:被迫转移|受伤|被抬走|死亡|伤亡|失去意识|呼吸困难)",
        line[obedience.end():],
    ) is not None


def _explicit_medical_exception(line: str, *, character: str) -> bool:
    """Require one patient's actual temporary hot/spicy food restriction."""

    actor_name = character.strip()
    if not actor_name or re.search(r"[「」『』“”]|戏本|台词|引语", line):
        return False
    actor = re.escape(actor_name)
    clinician = re.search(r"医师|医生|大夫", line)
    if clinician is None or not re.search(
        rf"{actor}.{{0,40}}(?:高烧|发烧|灼伤|受伤|病倒|患病|治疗|复诊)",
        line[:clinician.start()],
    ):
        return False
    order_text = line[clinician.start():clinician.start() + 160]
    directive = re.search(r"要求|嘱咐|叮嘱|明确写下|明确记录|医嘱|规定", order_text)
    if directive is None:
        return False
    restriction = re.search(
        r"(?:暂停|停止|停喝|停吃|避开|暂避|禁食|禁饮|禁用|禁热|禁辣|不吃|不喝)"
        r"[^，,。；;！？!?、\n]{0,28}",
        order_text[directive.end():],
    )
    if restriction is None:
        return False
    restricted = restriction.group()
    if not (
        re.search(r"热|辛辣|辣", restricted)
        and (re.search(r"饮|喝|食|吃|饼|茶|汤|露|辣", restricted)
             or "禁热禁辣" in restricted)
    ):
        return False
    restriction_end = clinician.start() + directive.end() + restriction.end()
    instruction = line[clinician.start():restriction_end]
    direct_patient = actor_name in instruction
    passive_patient = re.search(
        rf"{actor}.{{0,14}}(?:高烧|发烧|灼伤|受伤|病倒|患病)"
        r"[，,\s]{0,2}被(?:医师|医生|大夫)",
        line[:clinician.end()],
    ) is not None
    if not (direct_patient or passive_patient):
        return False
    if not re.search(
        r"当日|当天|今天|暂时|临时|三天内|三日内|治疗期|复查前|退烧前",
        line[clinician.start():restriction_end],
    ):
        return False
    compliance_window = line[restriction_end:restriction_end + 96]
    compliance = re.search(
        rf"{actor}.{{0,14}}(?:照做|遵照医嘱|遵从医嘱|"
        rf"按医嘱(?:执行|避开|暂停|停止|停喝|停吃)|"
        rf"停喝热饮|停止喝热饮|改喝常温水|"
        rf"(?:依医嘱|遵医嘱|按医嘱).{{0,24}}(?:热|辛辣|辣)"
        rf".{{0,12}}(?:放回|退回|避开|停吃|停喝))",
        compliance_window,
    )
    if compliance is None:
        return False
    following = compliance_window[compliance.end():compliance.end() + 24]
    if re.search(r"的说法|被否认|未证实|并未发生|只是传闻|不实", following):
        return False
    relevant = line[
        line.rfind(actor_name, 0, clinician.start()):
        restriction_end + compliance.end()
    ]
    return _MEDICAL_NONFACTUAL.search(relevant) is None


def _frozen_source_ref(
    span: EvidenceSpan, frozen_by_document: dict[str, _FrozenDocument],
) -> dict[str, Any] | None:
    """Bind a diagnostic reference to exact, immutable source bytes."""
    source = frozen_by_document.get(span.document_id)
    if (
        source is None
        or source.document.name != span.document_name
        or sum(row.document.name == span.document_name for row in frozen_by_document.values()) != 1
        or _safe_trace_document_name(span.document_name) != span.document_name
        or type(span.line_start) is not int
        or type(span.line_end) is not int
        or not 1 <= span.line_start <= span.line_end <= _MAX_CASE_TRACE_LINE
        or type(source.document_version) is not int
        or source.document_version < 1
        or hashlib.sha256(source.document.content.encode("utf-8")).hexdigest()
        != source.content_sha256
    ):
        return None
    lines = source.document.content.splitlines()
    if span.line_end > len(lines):
        return None
    text = "\n".join(lines[span.line_start - 1:span.line_end])
    if not text.strip() or text != span.text:
        return None
    return {
        "document_name": span.document_name,
        "document_version": source.document_version,
        "content_sha256": source.content_sha256,
        "line_start": span.line_start,
        "line_end": span.line_end,
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def _habit_prior_scene_references(prepared, review, baseline_row, frozen_by_document):
    current = {row.id: row for row in prepared.matching_observations}
    for observation_id, relation, evidence in validated_prior_scene_checks(prepared, review):
        observation = current.get(observation_id)
        if observation is None or evidence.document_id != observation.evidence.document_id:
            continue
        source = frozen_by_document.get(evidence.document_id)
        bound = _frozen_source_ref(evidence, frozen_by_document)
        if source is None or source.source_kind != "draft" or bound is None:
            continue
        yield {
            "observation_id": observation_id, "baseline_input_id": baseline_row.id,
            "baseline_sha256": baseline_row.payload_sha256, "input_id": source.input_id,
            "content_sha256": source.content_sha256,
            "action_sha256": payload_sha256(observation.evidence.model_dump(mode="json")),
            "scene_line": bound["line_start"], "scene_sha256": bound["text_sha256"],
            "relation": relation,
        }


def _server_evidence_pair_binding(
    prepared: PreparedCharacterDrift,
    *,
    candidate_id: str,
    frozen_by_document: dict[str, _FrozenDocument],
) -> dict[str, Any] | None:
    """Describe a server-selected clue; this never certifies model review."""
    try:
        if str(UUID(candidate_id)) != candidate_id:
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    if not prepared.case.baseline.evidence or not prepared.matching_observations:
        return None
    spans = (
        prepared.case.baseline.evidence[0],
        prepared.matching_observations[0].evidence,
    )
    current_source = frozen_by_document.get(spans[1].document_id)
    if current_source is None or current_source.source_kind != "draft":
        return None
    if _character_evidence_identity(spans[0]) == _character_evidence_identity(spans[1]):
        return None
    refs = [_frozen_source_ref(span, frozen_by_document) for span in spans]
    if any(ref is None for ref in refs):
        return None
    return {
        "schema_version": "character-server-evidence-pair-v1",
        "confirmed_candidate_id_sha256": hashlib.sha256(candidate_id.encode("utf-8")).hexdigest(),
        "report_class": "review_clue",
        "evidence_refs": [
            {"evidence_index": index, "role": role, **ref}
            for index, (role, ref) in enumerate(zip(("B", "C"), refs))
        ],
    }


def _alias_disposition_for_target(
    baseline: ConfirmedTraitSnapshot,
    observations: tuple[tuple[CharacterSignal, tuple[str, ...]], ...],
    *,
    formal_signals: tuple[CharacterSignal, ...],
    frozen_by_document: dict[str, _FrozenDocument],
    target_aliases: tuple[str, ...],
) -> dict[str, Any]:
    """Require an independently frozen identity and source actor binding.

    An unconfirmed nickname or merely different model-authored name is not
    proof of another actor. Formal accepted signals can establish identity
    without requiring every supporting character's trait to be confirmed.
    """
    target_keys = {_key(baseline.character), *(_key(v) for v in target_aliases)}
    formal_sources = [source.document for source in frozen_by_document.values()
                      if source.source_kind == "formal_character_profile"
                      and source.resolution_state == "confirmed"
                      and source.authority_tier in {"core_canon", "formal_record"}]
    aliases, _, alias_warnings = build_alias_map(formal_sources)
    alias_keys = {_key(alias): _key(owner) for alias, owner in aliases.items()}
    target_keys.update(alias for alias, owner in alias_keys.items() if owner in target_keys)
    identities: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for signal in formal_signals:
        source = frozen_by_document.get(signal.evidence.document_id)
        if (
            signal.source_kind != "formal_character_profile"
            or source is None
            or source.source_kind != "formal_character_profile"
            or source.resolution_state != "confirmed"
            or source.authority_tier not in {"core_canon", "formal_record"}
            or signal.source_run_input_id != source.input_id
            or signal.support_id is None
            or signal.scope_relation not in {"local", "same_actor_continuation", "labelled_elaboration"}
            or is_unsafe_target_actor_literal(signal.character)
        ):
            continue
        ref = _frozen_source_ref(signal.evidence, frozen_by_document)
        if ref is not None:
            actor = alias_keys.get(_key(signal.character), _key(signal.character))
            identities[actor].append(ref)
    counts: dict[str, Any] = {
        "total": len(observations), "proven_outside_target": 0,
        "possibly_target": 0, "unknown": 0, "outside_proofs": [],
    }
    for index, (signal, possible_keys) in enumerate(observations):
        actor = alias_keys.get(_key(signal.character), _key(signal.character))
        if actor in target_keys or any(_key(key) in target_keys for key in possible_keys):
            counts["possibly_target"] += 1
            continue
        ref = _frozen_source_ref(signal.evidence, frozen_by_document)
        if (
            index >= _MAX_ACCEPTED_DRAFT_OBSERVATION_REFS
            or alias_warnings
            or possible_keys
            or is_unsafe_target_actor_literal(signal.character)
            or not identities.get(actor)
            or ref is None
        ):
            counts["unknown"] += 1
            continue
        try:
            # Reuse the established actor validator rather than inventing a
            # weaker name-presence check for the coverage exception.
            record = _RawCharacterSignal(
                character=signal.character, dimension=signal.dimension,
                trait_key=signal.trait_key, statement=signal.statement,
                polarity=signal.polarity, stability=signal.stability,
                observation_kind=signal.observation_kind, context=signal.context,
                key_object=signal.key_object, evidence=signal.evidence.text,
                source_line_start=signal.evidence.line_start,
                source_line_end=signal.evidence.line_end,
            )
            actor_bound = _character_attribution_supported(
                record, signal.evidence.text, source_kind="draft"
            ) and _statement_supported(record, signal.evidence.text, skip_lexical_polarity=True)
        except (TypeError, ValueError):
            actor_bound = False
        if not actor_bound:
            counts["unknown"] += 1
            continue
        counts["proven_outside_target"] += 1
        counts["outside_proofs"].append({
            "proof_kind": "formal_actor_and_draft_binding_v1",
            "observation_id_sha256": hashlib.sha256(signal.id.encode("utf-8")).hexdigest(),
            "actor_key": _safe_trace_identifier(actor, max_chars=64),
            "source_refs": [identities[actor][0], ref],
        })
    return counts


def _target_observation_pool(
    observations: tuple[CharacterSignal, ...],
    frozen_by_document: dict[str, _FrozenDocument],
) -> dict[str, Any] | None:
    """Record the full related pool before the bounded review selection."""
    if not observations or len(observations) > 24:
        return None
    refs = []
    for observation in observations:
        source = frozen_by_document.get(observation.evidence.document_id)
        ref = _frozen_source_ref(observation.evidence, frozen_by_document)
        if (ref is None or source is None or source.source_kind != "draft"
                or not source.input_id):
            return None
        refs.append({
            **ref,
            "observation_id_sha256": hashlib.sha256(observation.id.encode("utf-8")).hexdigest(),
            "source_input_id_sha256": hashlib.sha256(source.input_id.encode("utf-8")).hexdigest(),
        })
    if len({ref["observation_id_sha256"] for ref in refs}) != len(refs):
        return None
    return {
        "schema_version": "character-target-observation-pool-v1",
        "observation_count": len(observations),
        "observation_refs": sorted(refs, key=lambda ref: ref["observation_id_sha256"]),
    }


def _outside_scope_explanation_requirement(trace: dict[str, Any]) -> dict[str, str] | None:
    """Only a complete, reviewed outside-comparison pool has no explanation debt.

    This changes dependency, never the recorded explanation processing state.
    Consumers still independently verify the frozen receipt and full pool.
    """
    receipt = trace.get("reviewed_events")
    pool = trace.get("target_observation_pool")
    if not (
        trace.get("review_policy") == CHARACTER_REVIEW_POLICY_VERSION
        and trace.get("review_outcome") == "completed"
        and trace.get("review_verdict") == "explained"
        and trace.get("final_outcome") == "no_issue"
        and trace.get("unreviewed_observation_count", 0) == 0
        and trace.get("material_coverage") == "complete"
        and trace.get("material_coverage_reasons") == []
        and trace.get("citation_refs_incomplete") is False
        and trace.get("matched_observation_refs_truncated") is False
        and type(receipt) is dict and type(pool) is dict
        and receipt.get("schema_version") == CHARACTER_REVIEWED_EVENTS_SCHEMA_VERSION
        and receipt.get("assessment_policy") == CHARACTER_REVIEW_POLICY_VERSION
        and receipt.get("review_schema_version") == CHARACTER_REVIEW_SCHEMA_VERSION
        and receipt.get("confirmed_candidate_id_sha256") == trace.get("confirmed_candidate_id_sha256")
        and receipt.get("comparison_key") == trace.get("comparison_key")
        and pool.get("schema_version") == "character-target-observation-pool-v1"
        and type(pool.get("observation_count")) is int
        and type(pool.get("observation_refs")) is list
        and type(receipt.get("events")) is list
        and type(receipt.get("evidence_refs")) is list
    ):
        return None
    events, refs = receipt["events"], receipt["evidence_refs"]
    if not events or any(type(row) is not dict for row in (*events, *refs)):
        return None
    current = [row for row in refs if row.get("role") == "C"]
    pool_refs = pool["observation_refs"]
    count = pool["observation_count"]
    if not (0 < count <= 24 and count == len(current) == len(pool_refs)
            and count == trace.get("matched_observation_count")
            and len(trace.get("matched_observation_refs", ())) == count):
        return None
    members = []
    for event in events:
        handles = event.get("current_citations")
        if (type(handles) is not list or not handles
                or event.get("verdict") != "explained"
                or not (
                    event.get("actor_match") == "different"
                    or event.get("trait_match") == "different"
                    or event.get("actuality") == "non_actual"
                    or event.get("object_match") == "different"
                    or event.get("situation_match") == "different"
                )):
            return None
        members.extend(handles)
    handles = [row.get("handle") for row in current]
    if (any(type(handle) is not str or re.fullmatch(r"C[0-9]{2}", handle) is None for handle in (*members, *handles))
            or len(members) != count or len(set(members)) != count or set(members) != set(handles)):
        return None
    required_ref_keys = {
        "document_name", "document_version", "content_sha256", "line_start", "line_end",
        "text_sha256", "source_input_id_sha256", "observation_id_sha256",
    }
    if any(type(ref) is not dict or set(ref) != required_ref_keys for ref in pool_refs):
        return None
    if any(not required_ref_keys <= set(ref) for ref in current):
        return None
    selected_refs = [{key: ref[key] for key in required_ref_keys} for ref in current]
    if any(type(ref.get("observation_id_sha256")) is not str for ref in selected_refs + pool_refs):
        return None
    if sorted(selected_refs, key=lambda ref: ref["observation_id_sha256"]) != pool_refs:
        return None
    if len({ref["observation_id_sha256"] for ref in pool_refs}) != count:
        return None
    by_handle = {ref["handle"]: ref for ref in current}
    if any(event.get("event_group_id") != _reviewed_event_group_id(
        receipt["confirmed_candidate_id_sha256"], receipt["comparison_key"],
        [by_handle[handle] for handle in event["current_citations"]],
    ) for event in events):
        return None
    return {
        "schema_version": "character-explanation-requirement-v1",
        "state": "not_required_by_scope",
        "reviewed_events_sha256": payload_sha256(receipt),
        "target_observation_pool_sha256": payload_sha256(pool),
    }


def _target_coverage_certificate(
    trace: dict[str, Any],
    *,
    baseline: ConfirmedTraitSnapshot,
    unresolved_alias_observations: tuple[tuple[CharacterSignal, tuple[str, ...]], ...],
    formal_signals: tuple[CharacterSignal, ...],
    frozen_by_document: dict[str, _FrozenDocument],
    target_aliases: tuple[str, ...],
    processing: dict[str, int],
    pre_alias_partial: bool,
    baseline_limit: bool,
    post_alias_non_alias_partial: bool = False,
    explanation_processing_partial: bool = False,
    other_explanation_processing_partial: bool = False,
) -> dict[str, Any]:
    alias = _alias_disposition_for_target(
        baseline, unresolved_alias_observations, formal_signals=formal_signals,
        frozen_by_document=frozen_by_document, target_aliases=target_aliases,
    )
    blockers: set[str] = set()
    explanation_requirement = _outside_scope_explanation_requirement(trace)
    if pre_alias_partial:
        blockers.add("pre_alias_processing_gap")
    if (post_alias_non_alias_partial or (
            explanation_requirement is None
            and (explanation_processing_partial or other_explanation_processing_partial))):
        blockers.add("post_alias_processing_gap")
    if explanation_requirement is not None and other_explanation_processing_partial:
        blockers.add("other_case_explanation_incomplete")
    if baseline_limit:
        blockers.add("baseline_limit")
    planned = processing["planned_chunks"]
    if (planned <= 0 or processing["processed_chunks"] != planned
            or processing["model_completed_chunks"] != planned
            or processing["model_incomplete_chunks"] != 0
            or processing["model_uncalled_chunks"] != 0):
        blockers.add("primary_processing_incomplete")
    if trace.get("material_coverage") != "complete" or trace.get("material_coverage_reasons"):
        blockers.add("case_material_incomplete")
    if trace.get("explanation_coverage") != "complete" and explanation_requirement is None:
        blockers.add("case_explanation_incomplete")
    if not trace.get("matched_observation_count") or trace.get("prepare_reason") == "no_matching_observation":
        blockers.add("no_matching_observation")
    if trace.get("matched_observation_refs_truncated") is not False:
        blockers.add("observation_refs_incomplete")
    if trace.get("unreviewed_observation_count", 0) != 0:
        blockers.add("review_observation_pool_incomplete")
    if trace.get("citation_refs_incomplete") is not False:
        blockers.add("citation_refs_incomplete")
    if trace.get("review_required") and trace.get("review_outcome") != "completed":
        blockers.add("required_review_incomplete")
    if trace.get("review_outcome") in {"degraded", "partial", "skipped"}:
        blockers.add("review_processing_incomplete")
    if trace.get("promote_reason", "").startswith("drift_evidence_pair"):
        blockers.add("evidence_pair_incomplete")
    if trace.get("confirmed_candidate_id_sha256") is None:
        blockers.add("target_identity_unavailable")
    if trace.get("final_outcome") not in {"conflict", "needs_confirmation", "unverifiable", "no_issue"}:
        blockers.add("case_outcome_unavailable")
    if trace.get("final_outcome") == "unverifiable":
        blockers.add("case_outcome_unverifiable")
    return {
        "schema_version": (
            "character-target-coverage-v2" if explanation_requirement is not None
            else "character-target-coverage-v1"
        ),
        **({"explanation_requirement": explanation_requirement}
           if explanation_requirement is not None else {}),
        **{key: trace.get(key) for key in (
            "confirmed_candidate_id_sha256", "character_key", "dimension", "comparison_key",
            "material_coverage", "explanation_coverage", "matched_observation_count",
        )},
        "status": "partial" if blockers or alias["possibly_target"] or alias["unknown"] else "complete",
        "processing": dict(processing), "alias_disposition": alias,
        "non_alias_blockers": sorted(blockers),
    }


def _target_assessment_summary(
    case_trace: list[dict[str, Any]], *, eligible_targets: set[str],
) -> dict[str, str | int]:
    """Summarize this run's eligible frozen targets before the processing limit."""
    by_target: dict[str, str] = {}
    for trace in case_trace:
        target = trace["confirmed_candidate_id_sha256"]
        if target not in eligible_targets:
            continue
        if target in by_target:
            # A target with conflicting or duplicate records has no unique decision.
            by_target[target] = "needs_review"
        else:
            by_target[target] = _target_assessment_bucket(trace)
    counts = Counter(by_target.values())
    return {
        "schema_version": "character-target-assessment-summary-v1",
        "total_targets": len(eligible_targets),
        "conflict": counts["conflict"],
        "no_issue": counts["no_issue"],
        "no_matching_observation": counts["no_matching_observation"],
        "needs_review": counts["needs_review"],
        "unprocessed": len(eligible_targets) - len(by_target),
    }


def _target_assessment_bucket(trace: dict[str, Any]) -> str:
    """Use the product's newly generated coverage and source-bound receipts."""
    cert = trace.get("target_coverage")
    if (
        not cert
        or cert["confirmed_candidate_id_sha256"] != trace["confirmed_candidate_id_sha256"]
        or cert["comparison_key"] != trace["comparison_key"]
    ):
        return "needs_review"
    if trace["prepare_reason"] == "no_matching_observation":
        # This target cannot have a complete decision certificate. These three
        # blockers describe the absent comparison itself. Any other blocker
        # means we cannot claim the relevant material was searched completely.
        alias = cert["alias_disposition"]
        if (
            trace["matched_observation_count"] == 0
            and trace["material_coverage"] == "complete"
            and trace["final_outcome"] == "unverifiable"
            and not alias["possibly_target"] and not alias["unknown"]
            and set(cert["non_alias_blockers"]) == {
                "case_explanation_incomplete", "case_outcome_unverifiable",
                "no_matching_observation",
            }
        ):
            return "no_matching_observation"
        return "needs_review"

    outcome = trace["final_outcome"]
    receipt = trace.get("reviewed_events")
    if (
        outcome in {"conflict", "no_issue"}
        and (outcome != "conflict" or trace["visible"])
        and cert["status"] == "complete"
        and receipt
        and receipt["confirmed_candidate_id_sha256"] == trace["confirmed_candidate_id_sha256"]
        and receipt["comparison_key"] == trace["comparison_key"]
        and {"B", "C"} <= {ref["role"] for ref in receipt["evidence_refs"]}
    ):
        return outcome
    return "needs_review"


def _case_trace_comparison_key(
    baseline: ConfirmedTraitSnapshot, baseline_entry: BaselineEntry | None = None,
) -> str:
    frozen_key = (
        _frozen_comparison_identity(baseline_entry)
        if baseline_entry is not None
        and baseline.dimension in _OBJECT_BEARING_TRAIT_DIMENSIONS
        else ""
    )
    if baseline.approved_axis_identity is not None:
        value = f"approved_axis:{baseline.approved_axis_id}:{baseline.approved_axis_version}"
    elif frozen_key:
        value = frozen_key
    elif _CONTEXT_SECRET_OR_URL.search(baseline.trait_key):
        value = "redacted_" + hashlib.sha256(baseline.trait_key.encode("utf-8")).hexdigest()[:16]
    else:
        value = stable_trait_identity(baseline.dimension, baseline.trait_key)
    return _safe_trace_identifier(value, max_chars=128)


def _reviewed_event_group_id(
    candidate_sha256: str, comparison_key: str, members: list[dict[str, Any]],
) -> str:
    """Hash one reviewed group, never one arbitrary C fragment.

    The canonical JSON object below is the wire algorithm. Members are exact
    receipt evidence_refs sorted by handle; no verdict, explanation or caller
    generated event number participates. JSON is UTF-8, sorted keys, no ASCII
    escaping and separators (',', ':'). All fragments in a group share the id.
    """
    return payload_sha256({
        "schema_version": CHARACTER_REVIEWED_EVENTS_SCHEMA_VERSION,
        "confirmed_candidate_id_sha256": candidate_sha256,
        "comparison_key": comparison_key,
        "members": sorted(members, key=lambda row: row["handle"]),
    })


def _reviewed_events_receipt(
    prepared: PreparedCharacterDrift,
    review: CharacterReviewResult | None,
    *,
    candidate_id: str,
    comparison_key: str,
    frozen_by_document: dict[str, _FrozenDocument],
) -> dict[str, Any] | None:
    """Bind the actually cited whole events to model review and frozen bytes."""
    events = validated_reviewed_events(prepared, review)
    if not events or review is None or review.decision is None:
        return None
    try:
        if str(UUID(candidate_id)) != candidate_id:
            return None
    except (TypeError, ValueError, AttributeError):
        return None
    if prepared.case.baseline.id != f"ct_{candidate_id}" or not comparison_key:
        return None
    evidence, citation_refs = _review_cited_evidence(prepared, review)
    if not evidence or not _review_citation_binding_complete(prepared, review):
        return None
    current = {
        f"C{index:02d}": observation
        for index, observation in enumerate(prepared.matching_observations, 1)
    }
    bound_refs = []
    for ref in citation_refs:
        span = evidence[ref["evidence_index"]]
        source_ref = _frozen_source_ref(span, frozen_by_document)
        source = frozen_by_document.get(span.document_id)
        if source_ref is None or source is None or not source.input_id:
            return None
        row = {
            **ref, **source_ref,
            "source_input_id_sha256": hashlib.sha256(source.input_id.encode("utf-8")).hexdigest(),
        }
        if ref["role"] == "C":
            observation = current.get(ref["handle"])
            if (observation is None or source.source_kind != "draft"
                    or _character_evidence_identity(observation.evidence)
                    != _character_evidence_identity(span)):
                return None
            row["observation_id_sha256"] = hashlib.sha256(observation.id.encode("utf-8")).hexdigest()
        bound_refs.append(row)
    by_handle = {ref["handle"]: ref for ref in bound_refs}
    cited_current = {handle for handle in by_handle if handle.startswith("C")}
    selected = []
    covered: set[str] = set()
    candidate_hash = hashlib.sha256(candidate_id.encode("utf-8")).hexdigest()
    for event in events:
        handles = set(event.current_citations)
        if not handles & cited_current:
            continue
        # A model cannot cite only a convenient fragment of the same event.
        if not handles <= cited_current or covered & handles:
            return None
        members = [by_handle[handle] for handle in event.current_citations]
        selected.append({
            "event_group_id": _reviewed_event_group_id(candidate_hash, comparison_key, members),
            "current_citations": list(event.current_citations),
            "verdict": event.verdict,
            "actor_match": event.actor_match,
            "trait_match": event.trait_match,
            "actuality": event.actuality,
            "object_match": event.object_match,
            "situation_match": event.situation_match,
        })
        covered.update(handles)
    if not selected or covered != cited_current:
        return None
    return {
        "schema_version": CHARACTER_REVIEWED_EVENTS_SCHEMA_VERSION,
        "assessment_policy": CHARACTER_REVIEW_POLICY_VERSION,
        "review_schema_version": CHARACTER_REVIEW_SCHEMA_VERSION,
        "confirmed_candidate_id_sha256": candidate_hash,
        "comparison_key": comparison_key,
        "events": selected,
        "evidence_refs": bound_refs,
    }


def _to_issue(
    *,
    promoted,
    prepared,
    review: CharacterReviewResult | None,
    confirmed_candidate_id: str,
    judgement: str,
    frozen_by_document: dict[str, _FrozenDocument] | None = None,
    comparison_key: str | None = None,
) -> ConsistencyIssue:
    baseline_spans = list(prepared.case.baseline.evidence)
    current_spans = [row.evidence for row in prepared.matching_observations]
    if not baseline_spans or not current_spans:
        raise ValueError("character drift issue requires baseline and current evidence")
    cited_evidence, cited_refs = _review_cited_evidence(prepared, review)
    first_pass_evidence, first_pass_refs = _first_pass_review_cited_evidence(
        prepared, review
    )
    baseline_keys = {_character_evidence_identity(row) for row in baseline_spans}
    current_keys = {_character_evidence_identity(row) for row in current_spans}
    cited_keys = {_character_evidence_identity(row) for row in cited_evidence}
    completed_review = (
        review is not None
        and review.diagnostics.outcome == "completed"
        and review.decision is not None
    )
    if (
        cited_evidence
        and cited_keys & baseline_keys
        and cited_keys & current_keys
        and _citation_refs_have_distinct_pair(cited_refs)
    ):
        # A completed model review must display the exact frozen spans named by
        # its validated B/C/G/X handles.  Showing the first baseline/current
        # rows instead can make an otherwise correct verdict cite the wrong
        # scene when a case contains multiple evidence spans.
        evidence = list(cited_evidence)
        evidence_binding = "review_citations_v1"
    elif (
        first_pass_evidence
        and {
            _character_evidence_identity(row) for row in first_pass_evidence
        }
        & baseline_keys
        and {
            _character_evidence_identity(row) for row in first_pass_evidence
        }
        & current_keys
        and _citation_refs_have_distinct_pair(first_pass_refs)
    ):
        # The first role/OOC verdict was structurally validated before the
        # dedicated event-identity pass failed.  Its exact B/C selection is
        # still safer evidence for a review clue than an arbitrary C01
        # fallback.  This binding is deliberately distinct from a completed
        # two-pass review and never carries event-identity metadata.
        evidence = list(first_pass_evidence)
        evidence_binding = "first_pass_review_citations_v1"
        cited_refs = first_pass_refs
    elif completed_review:
        raise ValueError("completed character review has no exact B/C citation binding")
    else:
        # No model decision exists for conservative server-side clues such as a
        # single reverse behaviour.  Keep the minimum two-sided evidence pair
        # and label it as server-selected rather than implying model citation.
        if _character_evidence_identity(
            baseline_spans[0]
        ) == _character_evidence_identity(current_spans[0]):
            raise ValueError("character drift evidence pair must be distinct")
        # Without a completed model verdict there is no trustworthy citation
        # telling us which optional growth/exception rows are relevant.  A
        # server-only clue therefore exposes only the minimum B/C comparison;
        # appending every support row would imply a relation the reviewer did
        # not establish and would corrupt provenance labels.
        evidence = [baseline_spans[0], current_spans[0]]
        evidence_binding = "server_evidence_pair_v1"
        cited_refs = ()
    selection_metadata_bound = (
        completed_review
        and evidence_binding == "review_citations_v1"
        and review is not None
        and _review_citation_binding_complete(prepared, review)
    )
    conflict = promoted.outcome == "conflict"
    severity = Severity.high if conflict else (
        Severity.medium if promoted.confidence_band == "medium" else Severity.low
    )
    confidence = 0.92 if conflict else (
        0.68 if promoted.confidence_band == "medium" else 0.52
    )
    server_pair = (
        _server_evidence_pair_binding(
            prepared, candidate_id=confirmed_candidate_id,
            frozen_by_document=frozen_by_document or {},
        )
        if evidence_binding == "server_evidence_pair_v1" and not conflict else None
    )
    reviewed_events = _reviewed_events_receipt(
        prepared, review, candidate_id=confirmed_candidate_id,
        comparison_key=comparison_key or _case_trace_comparison_key(prepared.case.baseline),
        frozen_by_document=frozen_by_document or {},
    ) if evidence_binding == "review_citations_v1" else None
    if (completed_review and prepared.review_policy == CHARACTER_REVIEW_POLICY_VERSION
            and reviewed_events is None):
        raise ValueError("completed character review has no frozen reviewed-event receipt")
    focus_receipt = target_focus_review_receipt(prepared, review)
    return ConsistencyIssue(
        category=IssueCategory.character_drift,
        severity=severity,
        confidence=confidence,
        title=(
            f"{prepared.case.baseline.character}的角色设定可能冲突"
            if conflict
            else f"{prepared.case.baseline.character}的角色表现需要确认"
        ),
        explanation=(
            f"本次对照设定：{prepared.case.baseline.statement}\n{promoted.explanation}"
            if prepared.target_focus is not None else promoted.explanation
        ),
        evidence=evidence,
        suggestion=_SUGGESTION,
        metadata={
            "character_key": normalize_character_key(
                prepared.case.baseline.character
            ),
            "dimension": prepared.case.baseline.dimension,
            "trait_key": prepared.case.baseline.trait_key,
            **(
                {"key_object": prepared.case.baseline.key_object}
                if prepared.case.baseline.dimension
                in {"relationship_attitude", "motivation_goal"}
                else {}
            ),
            **(
                {
                    "approved_axis_id": prepared.case.baseline.approved_axis_id,
                    "approved_axis_version": (
                        prepared.case.baseline.approved_axis_version
                    ),
                    "approved_axis_definition_sha256": (
                        prepared.case.baseline.approved_axis_definition_sha256
                    ),
                    "axis_positive_proposition_sha256": (
                        prepared.case.baseline.axis_positive_proposition_sha256
                    ),
                    "axis_alignment": prepared.case.baseline.axis_alignment,
                    "axis_baseline_polarity": prepared.case.baseline.axis_polarity,
                    "observation_axis_binding": "server_targeted_evidence",
                }
                if prepared.case.baseline.approved_axis_identity is not None
                else {}
            ),
            "confirmed_candidate_id": confirmed_candidate_id,
            "subtype": promoted.subtype,
            "judgement": judgement,
            "final_outcome": promoted.outcome,
            "review_reason": promoted.reason,
            "evidence_binding": evidence_binding,
            **({"unreviewed_observation_count": prepared.unreviewed_observation_count}
               if prepared.unreviewed_observation_count > 0 else {}),
            **({"review_policy": prepared.review_policy} if prepared.review_policy is not None else {}),
            **({"reviewed_events": reviewed_events} if reviewed_events is not None else {}),
            **({TARGET_FOCUS_REVIEW_KEY: focus_receipt} if focus_receipt is not None else {}),
            **({"server_evidence_pair": server_pair} if server_pair is not None else {}),
            **(
                {"review_citation_refs": list(cited_refs)}
                if cited_refs else {}
            ),
            **(
                {"event_independence": review.decision.event_independence}
                if selection_metadata_bound
                and review is not None
                and review.decision is not None
                and review.decision.event_independence
                in {"yes", "no", "unclear"}
                else {}
            ),
            **(
                {
                    "independent_event_citations": list(
                        review.decision.independent_event_citations
                    )
                }
                if selection_metadata_bound
                and review is not None
                and review.decision is not None
                and review.decision.event_independence == "yes"
                and review.decision.independent_event_citations is not None
                else {}
            ),
            **(
                {
                    "event_identity_verification": (
                        review.event_identity_verification.relation
                    )
                }
                if selection_metadata_bound
                and review is not None
                and review.event_identity_verification is not None
                else {}
            ),
            "checker_version": CHARACTER_CONSISTENCY_CHECKER_VERSION,
            "scope_relation": prepared.case.scope_compatibility,
            "material_coverage": prepared.case.material_coverage,
            "explanation_coverage": prepared.case.explanation_coverage,
            "explanation_review_executed": (
                prepared.case.explanation_coverage == "complete"
            ),
            "sensitivity": promoted.sensitivity,
        },
    )


def _review_cited_evidence(
    prepared: PreparedCharacterDrift,
    review: CharacterReviewResult | None,
) -> tuple[tuple[EvidenceSpan, ...], tuple[dict[str, Any], ...]]:
    """Resolve validated reviewer handles to their exact frozen spans.

    The provider never supplies coordinates.  Handles are resolved only
    against the same server-owned table used to construct the review prompt;
    any inconsistency fails closed.  A server-selected fallback is reserved
    for clues that never had a completed model decision.
    """

    if (
        review is None
        or review.diagnostics.outcome != "completed"
        or review.decision is None
    ):
        return (), ()
    return _resolve_review_citations(prepared, review.decision.citations)


def _resolve_review_citations(
    prepared: PreparedCharacterDrift,
    citations: tuple[str, ...],
) -> tuple[tuple[EvidenceSpan, ...], tuple[dict[str, Any], ...]]:
    """Resolve a structurally validated handle list against one frozen packet."""

    if not citations or len(set(citations)) != len(citations):
        return (), ()

    by_handle: dict[str, EvidenceSpan] = {}
    for index, evidence in enumerate(prepared.case.baseline.evidence, start=1):
        by_handle[f"B{index:02d}"] = evidence
    for index, observation in enumerate(prepared.matching_observations, start=1):
        by_handle[f"C{index:02d}"] = observation.evidence
    bridge_index = exception_index = possible_index = 0
    for support in prepared.case.support_evidence:
        if support.kind == "causal_bridge":
            bridge_index += 1
            by_handle[f"G{bridge_index:02d}"] = support.evidence
        elif support.kind == "exception":
            exception_index += 1
            by_handle[f"X{exception_index:02d}"] = support.evidence
        else:
            possible_index += 1
            by_handle[f"P{possible_index:02d}"] = support.evidence

    resolved: list[EvidenceSpan] = []
    seen: set[tuple[str, str, int, int, str]] = set()
    ordered_handles = sorted(
        citations,
        key=lambda handle: (
            "BCGXP".index(handle[0])
            if isinstance(handle, str)
            and handle
            and handle[0] in "BCGXP"
            else 99,
            int(handle[1:])
            if isinstance(handle, str) and handle[1:].isdigit()
            else 999,
        ),
    )
    for handle in ordered_handles:
        if (
            not isinstance(handle, str)
            or not _CASE_TRACE_CITATION_HANDLE.fullmatch(handle)
            or handle not in by_handle
        ):
            return (), ()
        evidence = by_handle[handle]
        key = _character_evidence_identity(evidence)
        if key not in seen:
            resolved.append(evidence)
            seen.add(key)

    resolved_refs: list[dict[str, Any]] = []
    for response_index, handle in enumerate(citations):
        evidence = by_handle[handle]
        key = _character_evidence_identity(evidence)
        evidence_index = next(
            index
            for index, row in enumerate(resolved)
            if _character_evidence_identity(row) == key
        )
        resolved_refs.append(
            {
                "handle": handle,
                "role": handle[0],
                "evidence_index": evidence_index,
                "response_index": response_index,
            }
        )
    if len(resolved) > 12:
        return (), ()
    return tuple(resolved), tuple(resolved_refs)


def _first_pass_review_cited_evidence(
    prepared: PreparedCharacterDrift,
    review: CharacterReviewResult | None,
) -> tuple[tuple[EvidenceSpan, ...], tuple[dict[str, Any], ...]]:
    """Bind only validated first-pass B/C handles after event review degrades.

    The reviewer retains its first decision only after the main response has
    passed the strict schema and citation contract.  Revalidate that contract
    here because stage results can also be injected by tests or alternate
    runtimes.  G/X rows are intentionally omitted: an unavailable second pass
    cannot make the overall two-pass conclusion complete, and the review clue
    needs only the exact baseline/current comparison that prompted review.
    """

    if not _first_pass_event_identity_binding_complete(prepared, review):
        return (), ()
    assert review is not None and review.decision is not None
    citations = tuple(
        handle
        for handle in review.decision.citations
        if handle.startswith(("B", "C"))
    )
    return _resolve_review_citations(prepared, citations)


def _first_pass_event_identity_binding_complete(
    prepared: PreparedCharacterDrift,
    review: CharacterReviewResult | None,
) -> bool:
    if (
        review is None
        or review.diagnostics.outcome != "degraded"
        or not review.diagnostics.reason.startswith("event_identity_")
        or not 1 <= review.diagnostics.attempted_calls <= 2
        or review.decision is None
        or review.event_identity_verification is not None
        or prepared.reason != "two_independent_behaviors"
        or prepared.case.material_coverage != "complete"
        or review.decision.verdict != "contradicts"
    ):
        return False
    scoped_axis = (
        prepared.case.baseline.approved_axis_identity is not None
        and prepared.case.baseline.dimension in {"value", "behavior_boundary"}
    )
    try:
        _, allowed = _evidence_rows(prepared)
        _validate_decision(
            review.decision,
            allowed,
            scoped_axis=scoped_axis,
            current_count=len(prepared.matching_observations),
            require_independent_events=not scoped_axis,
        )
    except (AttributeError, TypeError, ValueError):
        return False
    if scoped_axis:
        applicability = review.decision.scope_applicability
        if (
            applicability is None
            or applicability.independent_events != "yes"
            or any(
                row.object_match != "same" or row.situation_match != "same"
                for row in applicability.observations
            )
        ):
            return False
        selected = {row.citation for row in applicability.observations}
    else:
        if review.decision.event_independence != "yes":
            return False
        selected = set(review.decision.independent_event_citations or ())
    cited_current = {
        handle for handle in review.decision.citations if handle.startswith("C")
    }
    if len(selected) != 2 or selected != cited_current:
        return False
    evidence, refs = _resolve_review_citations(
        prepared,
        tuple(
            handle
            for handle in review.decision.citations
            if handle.startswith(("B", "C"))
        ),
    )
    return (
        bool(evidence)
        and {row.get("role") for row in refs} >= {"B", "C"}
        and _citation_refs_have_distinct_pair(refs)
    )


def _review_has_exact_citation_binding(
    prepared: PreparedCharacterDrift,
    review: CharacterReviewResult | None,
) -> bool:
    if review is None or review.decision is None:
        return False
    if review.diagnostics.outcome == "completed":
        return _review_citation_binding_complete(prepared, review)
    return _first_pass_event_identity_binding_complete(prepared, review)


def _character_evidence_identity(
    evidence: EvidenceSpan,
) -> tuple[str, str, int, int, str]:
    """Distinguish frozen versions that reuse one document coordinate.

    EvidenceSpan does not yet carry a document-version field.  A published
    snapshot and a later draft can therefore legitimately share document_id
    and line numbers while containing different text.  Including the frozen
    text prevents a current C citation from being aliased to an older B span.
    """

    return (
        evidence.document_id,
        evidence.document_name,
        evidence.line_start,
        evidence.line_end,
        evidence.text,
    )


def _review_citation_binding_complete(
    prepared: PreparedCharacterDrift,
    review: CharacterReviewResult,
) -> bool:
    """Require a lossless, two-sided mapping for a completed model verdict."""

    if review.diagnostics.outcome != "completed" or review.decision is None:
        return False
    evidence, refs = _review_cited_evidence(prepared, review)
    if not evidence or len(refs) != len(review.decision.citations):
        return False
    roles = {row.get("role") for row in refs}
    if not {"B", "C"} <= roles:
        return False
    if not _citation_refs_have_distinct_pair(refs):
        return False
    if prepared.review_policy is not None:
        return bool(validated_reviewed_events(prepared, review))
    if review.decision.verdict == "explained" and not roles & {"G", "X"}:
        return False
    if prepared.reason == "two_independent_behaviors":
        cited = {row["handle"] for row in refs if row.get("role") == "C"}
        selected_for_verification: set[str] | None = None
        if review.decision.event_independence == "yes":
            selected_pair = review.decision.independent_event_citations
            if (
                selected_pair is None
                or len(selected_pair) != 2
                or cited != set(selected_pair)
            ):
                return False
            selected_for_verification = set(selected_pair)
        elif review.decision.independent_event_citations:
            return False
        applicability = review.decision.scope_applicability
        if (
            applicability is not None
            and applicability.independent_events == "yes"
        ):
            selected_for_verification = {
                row.citation for row in applicability.observations
            }
        if (
            review.decision.verdict == "contradicts"
            and prepared.case.material_coverage == "complete"
            and selected_for_verification is not None
        ):
            verification = review.event_identity_verification
            if (
                verification is None
                or set(verification.citations) != selected_for_verification
            ):
                return False
    return True


def _citation_refs_have_distinct_pair(
    refs: tuple[dict[str, Any], ...],
) -> bool:
    baseline_indexes = {
        row.get("evidence_index") for row in refs if row.get("role") == "B"
    }
    current_indexes = {
        row.get("evidence_index") for row in refs if row.get("role") == "C"
    }
    return any(
        baseline_index != current_index
        for baseline_index in baseline_indexes
        for current_index in current_indexes
        if type(baseline_index) is int and type(current_index) is int
    )


def _key(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()


def _safe_trace_identifier(value: str, *, max_chars: int) -> str:
    """Keep trace labels bounded while redacting URL/credential-shaped data."""

    normalized = unicodedata.normalize("NFKC", value).strip()
    if (
        not normalized
        or len(normalized) > max_chars
        or _CONTEXT_CONTROL.search(normalized)
        or _CONTEXT_SECRET_OR_URL.search(normalized)
    ):
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
        return f"redacted_{digest}"
    return normalized


def _safe_trace_document_name(value: str) -> str:
    """Expose a file label, never a path, URL, credential or source prose."""

    normalized = unicodedata.normalize("NFKC", value).strip()
    if "/" in normalized or "\\" in normalized:
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
        return f"redacted_{digest}"
    return _safe_trace_identifier(normalized, max_chars=128)


def _safe_observation_refs(
    observations: tuple[CharacterSignal, ...],
    *,
    axis_polarities: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Only source coordinates and validated signal labels leave the stage."""

    return [
        {
            "document_name": _safe_trace_document_name(row.evidence.document_name),
            "line_start": row.evidence.line_start,
            "line_end": row.evidence.line_end,
            "observation_kind": row.observation_kind,
            "polarity": row.polarity,
            **(
                {"axis_polarity": axis_polarities[row.id]}
                if axis_polarities is not None and row.id in axis_polarities
                else {}
            ),
            "key_object_sha256": (
                hashlib.sha256(_key(row.key_object).encode("utf-8")).hexdigest()
                if _key(row.key_object)
                else None
            ),
        }
        for row in observations[:_MAX_CASE_TRACE_OBSERVATION_REFS]
    ]


def _safe_accepted_draft_observation_refs(
    signals: tuple[CharacterSignal, ...],
) -> tuple[list[dict[str, Any]], int, bool]:
    """Summarize every unique, validated draft signal before alias matching.

    Only the stage's accepted signal set reaches this function. Suspicious
    identifiers are omitted rather than exposing a redacted alias as if it
    were an exact actor/document match for later evaluation.
    """

    draft_signals = tuple(row for row in signals if row.source_kind == "draft")
    refs: list[dict[str, Any]] = []
    for row in draft_signals:
        if len(refs) >= _MAX_ACCEPTED_DRAFT_OBSERVATION_REFS:
            break
        character_key = _safe_trace_identifier(_key(row.character), max_chars=64)
        document_name = _safe_trace_document_name(row.evidence.document_name)
        start, end = row.evidence.line_start, row.evidence.line_end
        if (
            character_key.startswith("redacted_")
            or document_name != row.evidence.document_name
            or type(start) is not int
            or type(end) is not int
            or not 1 <= start <= end <= _MAX_CASE_TRACE_LINE
        ):
            continue
        refs.append(
            {
                "character_key": character_key,
                "dimension": row.dimension,
                "polarity": row.polarity,
                "observation_kind": row.observation_kind,
                "document_name": document_name,
                "line_start": start,
                "line_end": end,
            }
        )
    return refs, len(draft_signals), len(refs) < len(draft_signals)


def _provisional_clue_id(clue: ProvisionalDraftClue) -> str:
    identity = json.dumps(
        [
            clue.input_id, clue.content_sha256, clue.document_id,
            clue.document_version, clue.line_start, clue.line_end,
            clue.evidence, clue.character, clue.dimension,
            clue.proposed_statement,
        ],
        ensure_ascii=False, separators=(",", ":"),
    )
    return "pc_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]


def _source_bound_provisional_clue(
    source: _FrozenDocument, signal: CharacterSignal,
) -> ProvisionalDraftClue | None:
    if (
        source.source_kind != "draft"
        or signal.source_kind != "draft"
        or signal.evidence.document_id != source.document.id
        or signal.evidence.document_name != source.document.name
        or hashlib.sha256(source.document.content.encode("utf-8")).hexdigest()
        != source.content_sha256
    ):
        return None
    evidence = signal.evidence
    lines = source.document.content.splitlines()
    if (
        type(evidence.line_start) is not int
        or type(evidence.line_end) is not int
        or not 1 <= evidence.line_start <= evidence.line_end
        <= min(len(lines), _MAX_CASE_TRACE_LINE)
        or evidence.line_end - evidence.line_start + 1
        > _MAX_PROVISIONAL_CLUE_SPAN_LINES
        or "\n".join(lines[evidence.line_start - 1:evidence.line_end]).strip()
        != evidence.text
    ):
        return None
    try:
        clue = ProvisionalDraftClue(
            id="pc_" + "0" * 32,
            input_id=source.input_id,
            content_sha256=source.content_sha256,
            document_id=source.document.id,
            document_version=source.document_version,
            document_name=source.document.name,
            line_start=evidence.line_start,
            line_end=evidence.line_end,
            evidence=evidence.text,
            character=signal.character,
            dimension=signal.dimension,
            proposed_statement=signal.statement,
            reason="partial_model_package",
        )
        return clue.model_copy(update={"id": _provisional_clue_id(clue)})
    except (TypeError, ValueError):
        return None


def _safe_provisional_draft_clues(
    candidates: list[tuple[_FrozenDocument, CharacterSignal]],
    *,
    accepted_signals: tuple[CharacterSignal, ...] = (),
) -> tuple[tuple[ProvisionalDraftClue, ...], bool]:
    """Bind each suggestion to frozen input and suppress ambiguous peers."""

    bound: list[tuple[ProvisionalDraftClue, CharacterSignal]] = []
    line_peers: dict[tuple[str, str, int], list[int]] = defaultdict(list)
    for source, signal in candidates:
        clue = _source_bound_provisional_clue(source, signal)
        if clue is None:
            continue
        index = len(bound)
        bound.append((clue, signal))
        for line in range(clue.line_start, clue.line_end + 1):
            line_peers[(clue.document_id, _key(clue.character), line)].append(index)

    blocked: set[int] = set()
    for peers in line_peers.values():
        if len(peers) > _MAX_PROVISIONAL_LINE_PEERS:
            blocked.update(peers)
            continue
        for offset, left_index in enumerate(peers):
            left_signal = bound[left_index][1]
            for right_index in peers[offset + 1:]:
                right_signal = bound[right_index][1]
                if not _draft_axes_may_match(left_signal, right_signal) or {
                    left_signal.polarity, right_signal.polarity
                } == {"positive", "negative"}:
                    blocked.update((left_index, right_index))

    # Accepted observations on overlapping source lines either cover the
    # clue's axis or make that actor/line ambiguous. Merge intervals so long
    # accepted spans do not require expanding every line.
    accepted_ranges: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    accepted_by_actor: dict[str, list[CharacterSignal]] = defaultdict(list)
    for accepted in accepted_signals:
        if accepted.source_kind != "draft":
            continue
        actor = _key(accepted.character)
        owner = (accepted.evidence.document_id, actor)
        accepted_ranges[owner].append((
            accepted.evidence.line_start, accepted.evidence.line_end
        ))
        accepted_by_actor[actor].append(accepted)
    accepted_intervals: dict[
        tuple[str, str], tuple[list[int], list[tuple[int, int]]]
    ] = {}
    for owner, ranges in accepted_ranges.items():
        merged: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        accepted_intervals[owner] = ([start for start, _ in merged], merged)

    unique: dict[str, ProvisionalDraftClue] = {}
    for index, (clue, _signal) in enumerate(bound):
        if index in blocked:
            continue
        actor = _key(clue.character)
        intervals = accepted_intervals.get((clue.document_id, actor))
        if intervals is not None:
            starts, merged = intervals
            position = bisect_right(starts, clue.line_end) - 1
            if position >= 0 and merged[position][1] >= clue.line_start:
                continue
        if any(
            {accepted.polarity, _signal.polarity} == {"positive", "negative"}
            and _draft_axes_may_match(_signal, accepted)
            for accepted in accepted_by_actor.get(actor, ())
        ):
            continue
        unique.setdefault(clue.id, clue)
    return (
        tuple(list(unique.values())[:_MAX_PROVISIONAL_DRAFT_CLUES]),
        len(unique) > _MAX_PROVISIONAL_DRAFT_CLUES,
    )


def project_provisional_draft_clues(
    payload: object, frozen_inputs: list[AnalysisRunInputRow],
) -> dict[str, Any]:
    """Strict public projection of the private, source-bound run payload."""

    if not isinstance(payload, dict) or set(payload) != {"items", "truncated"}:
        raise ProvisionalCluesUnavailable("invalid provisional clue envelope")
    raw_items, truncated = payload["items"], payload["truncated"]
    if (
        not isinstance(raw_items, list)
        or len(raw_items) > _MAX_PROVISIONAL_DRAFT_CLUES
        or type(truncated) is not bool
        or truncated and len(raw_items) != _MAX_PROVISIONAL_DRAFT_CLUES
    ):
        raise ProvisionalCluesUnavailable("invalid provisional clue count")
    by_input = {row.id: row for row in frozen_inputs}
    projected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_items:
        try:
            clue = ProvisionalDraftClue.model_validate(raw)
            source = by_input[clue.input_id]
            lines = source.content.splitlines()
            if (
                clue.id != _provisional_clue_id(clue)
                or clue.id in seen
                or source.document_id != clue.document_id
                or source.document_version != clue.document_version
                or source.document_name != clue.document_name
                or source.content_sha256 != clue.content_sha256
                or hashlib.sha256(source.content.encode("utf-8")).hexdigest()
                != clue.content_sha256
                or not clue.line_start <= clue.line_end <= len(lines)
                or clue.line_end - clue.line_start + 1
                > _MAX_PROVISIONAL_CLUE_SPAN_LINES
                or "\n".join(lines[clue.line_start - 1:clue.line_end]).strip()
                != clue.evidence
            ):
                raise ProvisionalCluesUnavailable("provisional clue source mismatch")
            seen.add(clue.id)
            projected.append(clue.model_dump(
                mode="json", exclude={"input_id", "content_sha256"}
            ))
        except (AttributeError, KeyError, TypeError, UnicodeError, ValueError) as exc:
            raise ProvisionalCluesUnavailable(
                "provisional clue cannot be verified"
            ) from exc
    return {"items": projected, "truncated": truncated}


def _safe_citation_refs(
    prepared: PreparedCharacterDrift | None,
    review: CharacterReviewResult | None,
) -> tuple[list[dict[str, Any]], bool]:
    """Resolve reviewed handles against the *same* bounded evidence table.

    Never derive a coordinate from a model explanation or from a guessed handle.
    The reviewer builds B/C/G/X/P labels through ``_evidence_rows``; this trace
    copies only the citation handle, role, safe file label, and line numbers.
    """

    decision = review.decision if review is not None else None
    if decision is None:
        return [], bool(
            review is not None
            and review.diagnostics.reason == "invalid_model_response"
        )
    if prepared is None or review.diagnostics.outcome != "completed":
        return [], True
    try:
        citations = decision.citations
        if not citations or len(set(citations)) != len(citations):
            return [], True
        evidence_rows, _ = _evidence_rows(prepared)
        by_handle = {row["id"]: row for row in evidence_rows}
        refs: list[dict[str, Any]] = []
        for handle in citations:
            if not isinstance(handle, str) or not _CASE_TRACE_CITATION_HANDLE.fullmatch(handle):
                return [], True
            row = by_handle.get(handle)
            if row is None:
                return [], True
            if row.get("role") != {
                "B": "baseline",
                "C": "current",
                "G": "bridge",
                "X": "exception",
                "P": "possible_explanation",
            }[handle[0]]:
                return [], True
            document_name = row.get("document")
            line_start = row.get("line_start")
            line_end = row.get("line_end")
            if (
                not isinstance(document_name, str)
                or _safe_trace_document_name(document_name) != document_name
                or type(line_start) is not int
                or type(line_end) is not int
                or not 1 <= line_start <= line_end <= _MAX_CASE_TRACE_LINE
            ):
                return [], True
            refs.append(
                {
                    "handle": handle,
                    "role": handle[0],
                    "document_name": document_name,
                    "line_start": line_start,
                    "line_end": line_end,
                }
            )
        return refs[:_MAX_CASE_TRACE_CITATION_REFS], (
            len(refs) > _MAX_CASE_TRACE_CITATION_REFS
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return [], True


def _safe_case_trace(
    *,
    character_key: str,
    baseline: ConfirmedTraitSnapshot,
    baseline_entry: BaselineEntry | None = None,
    matched_observation_count: int,
    matched_observations: tuple[CharacterSignal, ...] = (),
    prepared: PreparedCharacterDrift | None = None,
    prepare_reason: str,
    material_coverage: str = "not_applicable",
    material_coverage_reasons: tuple[str, ...] = (),
    review: CharacterReviewResult | None,
    final_outcome: str,
    visible: bool,
    promote_reason: str,
    frozen_by_document: dict[str, _FrozenDocument] | None = None,
    target_observations: tuple[CharacterSignal, ...] | None = None,
) -> dict[str, Any]:
    safe_material_coverage = (
        material_coverage
        if material_coverage in {"complete", "partial", "not_applicable"}
        else "not_applicable"
    )
    safe_material_reasons = (
        sorted(
            set(material_coverage_reasons) & _CASE_MATERIAL_PARTIAL_REASONS
        )
        if safe_material_coverage == "partial"
        else []
    )
    decision = review.decision if review is not None else None
    citation_refs, citation_refs_incomplete = _safe_citation_refs(prepared, review)
    scoped_review: dict[str, Any] | None = None
    if (
        baseline.approved_axis_identity is not None
        and baseline.dimension in {"value", "behavior_boundary"}
        and prepared is not None
        and review is not None
        and review.diagnostics.outcome == "completed"
        and decision is not None
        and decision.scope_applicability is not None
    ):
        rows = decision.scope_applicability.observations
        expected = {
            f"C{index:02d}"
            for index in range(1, len(prepared.matching_observations) + 1)
        }
        if (
            0 < len(rows) <= 8
            and {row.citation for row in rows} == expected
            and len({row.citation for row in rows}) == len(rows)
        ):
            scoped_review = {
                "observations": [
                    {
                        "citation": row.citation,
                        "object_match": row.object_match,
                        "situation_match": row.situation_match,
                    }
                    for row in rows
                ],
                "independent_events": (
                    decision.scope_applicability.independent_events
                ),
            }
    roles = (
        sorted(
            {
                citation[0]
                for citation in decision.citations
                if citation and citation[0] in {"B", "C", "G", "X", "P"}
            },
            key="BCGXP".index,
        )
        if decision is not None
        else []
    )
    comparison_key = _case_trace_comparison_key(baseline, baseline_entry)
    candidate_id_sha256 = None
    candidate_id: str | None = None
    if baseline_entry is not None:
        candidate_id = getattr(baseline_entry[0], "candidate_id", None)
        try:
            if (
                isinstance(candidate_id, str)
                and str(UUID(candidate_id)) == candidate_id
                and baseline.id == f"ct_{candidate_id}"
            ):
                candidate_id_sha256 = hashlib.sha256(
                    candidate_id.encode("utf-8")
                ).hexdigest()
        except ValueError:
            pass
    server_pair = None
    if (
        prepared is not None and candidate_id_sha256 is not None
        and visible and final_outcome in {"needs_confirmation", "unverifiable"}
        and not promote_reason.startswith("drift_evidence_pair")
        and not _review_has_exact_citation_binding(prepared, review)
        and not (review is not None and review.diagnostics.outcome == "completed")
    ):
        server_pair = _server_evidence_pair_binding(
            prepared, candidate_id=candidate_id,
            frozen_by_document=frozen_by_document or {},
        )
    reviewed_events = (
        _reviewed_events_receipt(
            prepared, review, candidate_id=candidate_id,
            comparison_key=comparison_key,
            frozen_by_document=frozen_by_document or {},
        )
        if prepared is not None and candidate_id_sha256 is not None else None
    )
    target_pool = (
        _target_observation_pool(target_observations, frozen_by_document or {})
        if prepared is not None and prepared.review_policy == CHARACTER_REVIEW_POLICY_VERSION
        and target_observations is not None else None
    )
    focus_receipt = target_focus_review_receipt(prepared, review) if prepared is not None else None
    return {
        "character_key": _safe_trace_identifier(character_key, max_chars=64),
        "dimension": baseline.dimension,
        "comparison_key": _safe_trace_identifier(comparison_key, max_chars=128),
        **(
            {
                "approved_axis_definition_sha256": (
                    baseline.approved_axis_definition_sha256
                ),
                "axis_positive_proposition_sha256": (
                    baseline.axis_positive_proposition_sha256
                ),
                "axis_alignment": baseline.axis_alignment,
                "axis_baseline_polarity": baseline.axis_polarity,
                "observation_axis_binding": "server_targeted_evidence",
            }
            if baseline.approved_axis_identity is not None else {}
        ),
        "confirmed_candidate_id_sha256": candidate_id_sha256,
        "matched_observation_count": max(0, min(matched_observation_count, 24)),
        "matched_observation_refs": _safe_observation_refs(
            matched_observations,
            axis_polarities=(
                dict(prepared.case.approved_axis_observation_polarities)
                if prepared is not None and baseline.axis_direction_verified
                else None
            ),
        ),
        "matched_observation_refs_truncated": (
            len(matched_observations) > _MAX_CASE_TRACE_OBSERVATION_REFS
        ),
        "prepare_reason": prepare_reason,
        "material_coverage": safe_material_coverage,
        "material_coverage_reasons": safe_material_reasons,
        "explanation_coverage": (
            prepared.case.explanation_coverage
            if prepared is not None else "not_run"
        ),
        "support_count": (
            len(prepared.case.support_evidence)
            if prepared is not None else 0
        ),
        "review_outcome": (
            review.diagnostics.outcome if review is not None else "not_run"
        ),
        **({
            "review_contract_failure": review.diagnostics.contract_failure,
            "review_correction_status": review.diagnostics.correction_status,
        } if review is not None and review.diagnostics.contract_failure is not None else {}),
        "review_required": prepared.reviewer_eligible if prepared is not None else None,
        **({"unreviewed_observation_count": prepared.unreviewed_observation_count}
           if prepared is not None and prepared.unreviewed_observation_count > 0 else {}),
        **({"review_policy": prepared.review_policy}
           if prepared is not None and prepared.review_policy is not None else {}),
        **({"reviewed_events": reviewed_events} if reviewed_events is not None else {}),
        **({TARGET_FOCUS_REVIEW_KEY: focus_receipt} if focus_receipt is not None else {}),
        **({"target_observation_pool": target_pool} if target_pool is not None else {}),
        "review_verdict": decision.verdict if decision is not None else None,
        "citation_roles": roles,
        "citation_refs": citation_refs,
        "citation_refs_incomplete": citation_refs_incomplete,
        **({"server_evidence_pair": server_pair} if server_pair is not None else {}),
        **(
            {"event_independence": decision.event_independence}
            if decision is not None
            and decision.event_independence in {"yes", "no", "unclear"}
            else {}
        ),
        **(
            {
                "independent_event_citations": list(
                    decision.independent_event_citations
                )
            }
            if decision is not None
            and decision.event_independence == "yes"
            and decision.independent_event_citations is not None
            else {}
        ),
        **(
            {
                "event_identity_verification": (
                    review.event_identity_verification.relation
                )
            }
            if review is not None
            and review.event_identity_verification is not None
            else {}
        ),
        **({"scoped_axis_review": scoped_review} if scoped_review is not None else {}),
        "final_outcome": final_outcome,
        "visible": bool(visible),
        "promote_reason": promote_reason,
    }


def _validated_support_trace_payload(trace: object) -> dict[str, Any] | None:
    """Expose only the extractor's bounded, validated content-free schema."""

    if not isinstance(trace, SupportTraceV1):
        return None
    try:
        return SupportTraceV1.model_validate(trace.model_dump()).model_dump(
            mode="json"
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _validated_draft_trace_payload(trace: object) -> dict[str, Any] | None:
    """Export only the fixed anonymous schema; never inspect model text."""

    if not isinstance(trace, DraftSignalTraceV1):
        return None
    try:
        return DraftSignalTraceV1.model_validate(trace.model_dump()).model_dump(
            mode="json"
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _validated_baseline_trace_payload(trace: object) -> dict[str, Any] | None:
    """Export only bounded enum/ordinal facts from a typed extractor trace."""

    if not isinstance(trace, BaselineSignalTraceV1):
        return None
    try:
        return BaselineSignalTraceV1.model_validate(trace.model_dump()).model_dump(
            mode="json"
        )
    except (AttributeError, TypeError, ValueError):
        return None


def _failure_chunk_priority(chunk: dict[str, Any]) -> int:
    diagnostics = chunk["diagnostics"]
    series = diagnostics.get("scope_provider_failures")
    if any(value for key, value in diagnostics.items() if key != "scope_provider_failures"):
        return 2  # Existing failure details.
    if series is None:
        return 0
    return 2 if series["events"] or series["omitted"] else 1


def _append_failure_diagnostic_chunk(
    chunks: list[dict[str, Any]], chunk: dict[str, Any],
) -> int:
    """Count every omission, retaining failures before coverage-only chunks."""
    if len(chunks) < _MAX_EVIDENCE_MISMATCH_CHUNKS:
        chunks.append(chunk)
        return 0
    if chunks:
        # Evict the latest lowest-priority chunk, keeping stage order among survivors.
        weakest = min(reversed(range(len(chunks))), key=lambda i: _failure_chunk_priority(chunks[i]))
        if _failure_chunk_priority(chunk) > _failure_chunk_priority(chunks[weakest]):
            del chunks[weakest]
            chunks.append(chunk)
    return 1


def _validated_failure_diagnostics_payload(
    value: object, *, expected_source_sha256: str | None = None,
) -> dict[str, Any] | None:
    if not isinstance(value, CharacterSignalFailureDiagnosticsV1):
        return None
    try:
        # Keep independent failure counts even if the optional series is corrupt.
        validated = CharacterSignalFailureDiagnosticsV1.model_validate(
            value.model_dump(mode="python", exclude={"scope_provider_failures", "scope_slot_comparisons_v1"}, warnings=False)
        )
    except (AttributeError, TypeError, ValueError):
        return None
    payload = validated.model_dump(mode="json", exclude={"scope_slot_comparisons_v1"})
    comparisons = value.scope_slot_comparisons_v1
    if isinstance(comparisons, ScopeSlotComparisonsV1) and comparisons.source_sha256 == expected_source_sha256:
        try:
            payload["scope_slot_comparisons_v1"] = ScopeSlotComparisonsV1.model_validate(
                comparisons.model_dump(mode="python", warnings=False)
            ).model_dump(mode="json")
        except (AttributeError, TypeError, ValueError):
            pass  # Keep independently validated diagnostics.
    series = value.scope_provider_failures
    if isinstance(series, ScopeProviderFailureSeriesV1):
        try:
            series = ScopeProviderFailureSeriesV1.model_validate(
                series.model_dump(mode="python", warnings=False)
            )
            if expected_source_sha256 is None or all(
                event.source_sha256 == expected_source_sha256 for event in series.events
            ):
                payload["scope_provider_failures"] = series.model_dump(mode="json")
        except (AttributeError, TypeError, ValueError):
            pass  # None means this series is unavailable.
    return payload


def _diagnostics(
    *,
    outcome: str,
    reason_code: str,
    usage: _Usage,
    reasons: Counter[str],
    material_coverage: str = "unknown",
    explanation_coverage: str = "unknown",
    case_material_partial_reason_counts: Counter[str] | None = None,
    case_trace: list[dict[str, Any]] | None = None,
    accepted_signal_histogram: list[dict[str, str | int]] | None = None,
    candidate_eligibility: dict[str, int] | None = None,
    accepted_draft_observation_refs: list[dict[str, Any]] | None = None,
    accepted_draft_observation_total: int = 0,
    accepted_draft_observation_refs_truncated: bool = False,
    token_admission_events: list[dict[str, int | str | None]] | None = None,
    evidence_mismatch_counts: Counter[str] | None = None,
    failure_diagnostic_chunks: list[dict[str, Any]] | None = None,
    failure_diagnostic_chunks_omitted_count: int = 0,
    scope_review_slot_conflict_counts: Counter[str] | None = None,
    scope_review_basis_invalid_counts: Counter[str] | None = None,
    target_bound_slot_conflict_counts: Counter[str] | None = None,
    evidence_mismatch_chunks: list[dict[str, Any]] | None = None,
    evidence_mismatch_chunks_omitted_count: int = 0,
    core_label_scope_counts: Counter[str] | None = None,
    accepted_model_core_without_literal_label_count: int = 0,
    support_trace_enabled: bool = False,
    support_trace_chunks: list[dict[str, Any]] | None = None,
    support_trace_chunks_omitted_count: int = 0,
    draft_trace_enabled: bool = False,
    draft_trace_chunks: list[dict[str, Any]] | None = None,
    draft_trace_chunks_omitted_count: int = 0,
    baseline_trace_enabled: bool = False,
    baseline_trace_chunks: list[dict[str, Any]] | None = None,
    baseline_trace_chunks_omitted_count: int = 0,
    **counts: Any,
) -> dict[str, Any]:
    diagnostics = {
        "enabled": True,
        "outcome": outcome,
        "reason_code": reason_code,
        "checker_version": CHARACTER_CONSISTENCY_CHECKER_VERSION,
        "snapshot_bound": True,
        "material_coverage": material_coverage,
        "explanation_coverage": explanation_coverage,
        "counts": counts,
        "case_material_partial_reason_counts": dict(
            sorted((case_material_partial_reason_counts or {}).items())
        ),
        "case_trace": list(case_trace or ()),
        "accepted_signal_histogram": list(accepted_signal_histogram or ()),
        "candidate_eligibility": candidate_eligibility or {
            "stable_or_core_formal_signals": 0,
            "stable_or_core_history_signals": 0,
            "prelimit_candidates": 0,
        },
        "accepted_draft_observation_refs": list(
            accepted_draft_observation_refs or ()
        ),
        "accepted_draft_observation_total": accepted_draft_observation_total,
        "accepted_draft_observation_refs_truncated": bool(
            accepted_draft_observation_refs_truncated
        ),
        "token_admission_events": list(token_admission_events or ()),
        "reason_counts": dict(sorted(reasons.items())),
        "evidence_mismatch_counts": dict(
            sorted((evidence_mismatch_counts or {}).items())
        ),
        "scope_review_slot_conflict_counts": dict(
            sorted((scope_review_slot_conflict_counts or {}).items())
        ),
        "scope_review_basis_invalid_counts": dict(
            sorted((scope_review_basis_invalid_counts or {}).items())
        ),
        "target_bound_slot_conflict_counts": dict(
            sorted((target_bound_slot_conflict_counts or {}).items())
        ),
        "evidence_mismatch_chunks": list(evidence_mismatch_chunks or ()),
        "evidence_mismatch_chunks_omitted_count": (
            evidence_mismatch_chunks_omitted_count
        ),
        "core_label_scope_counts": dict(
            sorted((core_label_scope_counts or {}).items())
        ),
        "accepted_model_core_without_literal_label_count": (
            accepted_model_core_without_literal_label_count
        ),
        "usage": usage.safe_dict(),
        "boundary": (
            "Optional frozen-input stage; model output cannot decide authority, "
            "scope, branch compatibility or confirmation state."
        ),
    }
    if failure_diagnostic_chunks or failure_diagnostic_chunks_omitted_count:
        diagnostics["failure_diagnostics_v1"] = {
            "chunks": list(failure_diagnostic_chunks or ()),
            "chunks_omitted_count": failure_diagnostic_chunks_omitted_count,
        }
    if support_trace_enabled:
        diagnostics["support_trace_chunks"] = list(support_trace_chunks or ())
        diagnostics["support_trace_chunks_omitted_count"] = (
            support_trace_chunks_omitted_count
        )
    if draft_trace_enabled:
        diagnostics["draft_trace_chunks"] = list(draft_trace_chunks or ())
        diagnostics["draft_trace_chunks_omitted_count"] = (
            draft_trace_chunks_omitted_count
        )
    if baseline_trace_enabled:
        diagnostics["baseline_trace_chunks"] = list(baseline_trace_chunks or ())
        diagnostics["baseline_trace_chunks_omitted_count"] = (
            baseline_trace_chunks_omitted_count
        )
    return diagnostics


def _empty_stage_result(
    outcome: str, reason_code: str, *, support_trace_enabled: bool = False,
    draft_trace_enabled: bool = False, baseline_trace_enabled: bool = False,
) -> CharacterConsistencyStageResult:
    enabled = outcome != "disabled"
    diagnostics = {
        "enabled": enabled,
        "outcome": outcome,
        "reason_code": reason_code,
        "checker_version": CHARACTER_CONSISTENCY_CHECKER_VERSION,
        "snapshot_bound": True,
        "material_coverage": "unknown",
        "explanation_coverage": "unknown",
        "counts": {},
        "case_material_partial_reason_counts": {},
        "case_trace": [],
        "accepted_signal_histogram": [],
        "candidate_eligibility": {
            "stable_or_core_formal_signals": 0,
            "stable_or_core_history_signals": 0,
            "prelimit_candidates": 0,
        },
        "accepted_draft_observation_refs": [],
        "accepted_draft_observation_total": 0,
        "accepted_draft_observation_refs_truncated": False,
        "token_admission_events": [],
        "reason_counts": {},
        "evidence_mismatch_counts": {},
        "scope_review_slot_conflict_counts": {},
        "scope_review_basis_invalid_counts": {},
        "target_bound_slot_conflict_counts": {},
        "evidence_mismatch_chunks": [],
        "evidence_mismatch_chunks_omitted_count": 0,
        "core_label_scope_counts": {},
        "accepted_model_core_without_literal_label_count": 0,
        "usage": _Usage().safe_dict(),
        "boundary": (
            "Optional frozen-input stage; model output cannot decide authority, "
            "scope, branch compatibility or confirmation state."
        ),
    }
    if support_trace_enabled:
        diagnostics["support_trace_chunks"] = []
        diagnostics["support_trace_chunks_omitted_count"] = 0
    if draft_trace_enabled:
        diagnostics["draft_trace_chunks"] = []
        diagnostics["draft_trace_chunks_omitted_count"] = 0
    if baseline_trace_enabled:
        diagnostics["baseline_trace_chunks"] = []
        diagnostics["baseline_trace_chunks_omitted_count"] = 0
    return CharacterConsistencyStageResult(
        diagnostics=diagnostics
    )


def failed_character_consistency_stage() -> CharacterConsistencyStageResult:
    """Content-free optional-stage failure used by the service boundary."""

    return _empty_stage_result("degraded", "internal_failure")
