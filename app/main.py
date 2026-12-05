from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Thread
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Response, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, or_, select, union, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from .config import CHARACTER_TARGET_FOCUS_POLICY_V1, CLAIM_RESOLUTION_POLICY_V1, HABIT_ACTION_SELECTION_POLICY_V1, HABIT_OBJECT_CHAIN_POLICY_V1, HABIT_SCENE_POLICY_V1, HABIT_SCOPE_POLICY_V2, SELECTED_CLAIM_RESOLUTION_POLICY_V3, get_settings
from .character_claim_resolution import CLAIM_RESOLUTION_KEY
from .config import (
    BOUNDED_CHINESE_CUSTODY_POLICY_KEY, BOUNDED_CHINESE_CUSTODY_POLICY_V1,
    EXPLICIT_RULE_EXCEPTION_POLICY_V1,
    NARRATIVE_TIME_KNOWLEDGE_POLICY_V1, SEMANTIC_STATE_POLICY_V1, NARRATIVE_TIME_SCOPE_POLICY_V1,
    bounded_chinese_custody_scope, freeze_explicit_rule_exception_policy,
    frozen_explicit_rule_exception_policy,
)
from .config import KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2
from .config import CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1, CHARACTER_GROWTH_DIRECTION_POLICY_V1, HABIT_PRIOR_SCENE_POLICY_V1, PREFERENCE_CONTINUATION_POLICY_V1
from .auth import (
    AuthContext,
    ExactOriginMiddleware,
    get_auth_context,
    require_csrf,
    router as auth_router,
)
from .account_provider import (
    NO_STORE_HEADERS as ACCOUNT_PROVIDER_NO_STORE_HEADERS,
    ProviderRuntime,
    account_provider_runtime,
    bind_account_provider_to_run,
    router as account_provider_router,
)
from .db import (
    AccountProviderConfigRow,
    AnalysisDiagnosticRow,
    AnalysisRecordRow,
    AnalysisRunCharacterTraitInputRow,
    AnalysisRunComparisonRow,
    AnalysisRunExecutionRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    CharacterTraitAxisRow,
    CharacterTraitCandidateRow,
    CharacterTraitReviewRow,
    DocumentContextRow,
    DocumentNarrativeContextRevisionRow,
    DocumentRow,
    DocumentUploadReceiptRow,
    FeedbackRow,
    IssueComparisonItemRow,
    IssueRow,
    ProjectRow,
    RunEventRow,
    SessionLocal,
    engine,
    init_db,
)
from .evaluation_isolation import (
    EvaluationIsolationUnavailable,
    read_live_identity,
)
from .provider_credentials import (
    ProviderCredentialError,
    ProviderEndpointRejected,
    validate_provider_security_configuration,
)
from .character_traits import (
    MAX_CANDIDATES_PER_SOURCE_RUN,
    _OBJECT_BEARING_TRAIT_DIMENSIONS,
    _verify_reused_review_chain,
    _validated_comparison_key,
    axis_polarity_for_alignment,
    candidate_snapshot_key_object,
    formal_target_fingerprint_matches,
    normalize_character_key,
    upsert_character_trait_candidate,
    validate_character_trait_supersession,
)
from .character_trait_extraction import stable_trait_identity, trait_keys_compatible
from .character_observations import (
    CharacterObservationIntegrityError,
    project_character_observations,
)
from .character_support_bindings import verify_stored_support_bindings
from .character_consistency_stage import (
    CHARACTER_CONSISTENCY_CHECKER_VERSION,
    PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY,
    ProvisionalCluesUnavailable,
    _safe_context_label as _safe_axis_author_text,
    project_provisional_draft_clues,
)
from .document_diff import build_document_diff
from .document_preview import build_document_preview
from .story_source_search import (
    StorySourceSearchActivityUnavailable, StorySourceSearchChanged, StorySourceSearchIn, search_story_sources,
)
from .story_samples import (
    SAMPLE_PATH as FOGGY_FERRY_PATH,
    StorySampleOperationConflict,
    StorySampleUnavailable,
    create_foggy_ferry_copy,
    foggy_ferry_file,
    foggy_ferry_info,
)
from .review_input_format import (
    REVIEW_FORMAT_INCOMPATIBLE, REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED, ReviewFormatPlan,
    ReviewInputFormatUnavailable, add_document_review_format, allows_review_format_repair_preview,
    has_unexecutable_review_format, load_run_review_format,
    require_ordinary_review_format, require_rules_only_settings, rules_only_authority,
    exact_rules_only_identity, has_rules_only_profile, RulesOnlyReviewUnavailable, RULES_ONLY_IDENTITY,
    RULES_ONLY_EXECUTION,
)
from .rules_only_confirmation import (
    RULES_ONLY_OFFER_SCHEMA, local_pro_rules_only_choice, offer_scope_sha256,
    preview_confirmation, verified_preview_confirmation, rules_only_source_lists,
)
from .review_input_plan import (
    build_explicit_format_review_input_plan,
    build_review_input_plan,
    structured_input_preflights,
    verified_review_format_repair_only,
)
from .report_evidence_preview import (
    HABIT_SCOPE_REFS_KEY,
    EvidencePreviewKind,
    EvidencePreviewUnavailable,
    NO_STORE_HEADERS as EVIDENCE_PREVIEW_NO_STORE_HEADERS,
    NOT_FOUND_MESSAGE as EVIDENCE_PREVIEW_NOT_FOUND_MESSAGE,
    build_report_evidence_preview,
    project_habit_scope_notes,
)
from .report_chapter_scope import CHAPTER_TARGET_DOCUMENT_IDS, load_report_chapter_scope
from .report_material_review import MATERIAL_REVIEW_KEY, project_material_review
from .docx_import import DocxImportError, extract_docx_text
from .document_upload_receipts import (
    find_upload_receipt,
    import_metadata,
    replay_upload_fields,
    replay_upload_receipt,
    upload_response_fields,
    upload_request_sha256,
)
from .domain import CertaintyLevel, ConsistencyIssue, DocumentRole, EvidenceSpan, GraphResponse, SemanticModality, SourceScope, TimelineResponse
from .evaluation import run_evaluation
from .observability import AnalysisMetricsUnavailable, render_analysis_metrics
from .narrative_context import (
    NarrativeContextInput,
    NarrativeContextRevisionConflict,
    NarrativeContextRevisionInput,
    NarrativeScopeV1,
    canonical_scope_payload,
    classify_character_source_kind,
    derive_authority_tier,
    add_context_revision,
    context_snapshot_payload,
    latest_context_revisions,
    payload_sha256,
    scope_relation,
)
from .narrative_context_inference import (
    MAX_INFERENCE_INPUT_CHARS,
    NarrativeContextInferenceInputError,
    NarrativeContextInferenceOutputError,
    infer_narrative_context,
)
from .projections import project_graph, project_timeline, record_sort_key
from .project_sort import project_name_sort_key
from .project_metadata import (
    NO_STORE_HEADERS as PROJECT_METADATA_NO_STORE_HEADERS,
    ProjectMetadataInput,
    get_project_metadata,
    update_project_metadata,
)
from .provider import (
    OpenAICompatibleProvider,
    ProviderError,
    RetryPolicy,
    safe_thinking_configuration,
    sanitize_request_id,
)
from .rate_limit import SlidingWindowLimiter, WriteRateLimitMiddleware
from .report_export import render_markdown_report
from .revision_packet_export import RevisionPacketIn, build_revision_packet_zip
from .source_materials_export import SOURCE_MATERIAL_HEADERS, SourceMaterialsUnavailable
from .runtime_provenance import safe_runtime_provenance
from .execution_timing import EXECUTION_LIMITS_KEY, execution_limits_payload
from .run_comparison import (
    COMPARISON_STRATEGY_KEY,
    LEGACY_V2_MATCHER_VERSION,
    SIGNED_ORDINARY_COMPARISON_STRATEGY,
    build_input_diff,
    mark_comparison_unverifiable,
    materialize_run_comparison,
    signed_ordinary_comparison_scope,
)
from .run_catalog import (
    NO_STORE_HEADERS as RUN_CATALOG_NO_STORE_HEADERS,
    NOT_FOUND_MESSAGE as RUN_CATALOG_NOT_FOUND_MESSAGE,
    RunCatalogNotFound,
    RunCatalogStatus,
    build_run_catalog,
)
from .service import (
    DEFAULT_DOCUMENT_ROLE,
    DEFAULT_STORY_SCOPE,
    DISPATCH_FAILED_ERROR,
    MISSING_SNAPSHOT_ERROR,
    capture_run_inputs,
    CharacterTraitSnapshotLimitExceeded,
    copy_run_inputs,
    current_project_source_signature,
    document_content_sha256,
    execute_analysis,
    _character_review_source_index,
    _character_review_snapshot_evidence_index,
    _load_verified_snapshot,
    _verified_character_review_clues,
    run_input_metadata,
    run_narrative_context_fingerprint,
    run_trait_snapshot_metadata,
    frozen_run_source_signature,
    safe_persisted_analysis_error,
    structured_input_exclusion_items,
)
from .tentative_source_wording import TENTATIVE_SOURCE_WORDING_REFS_KEY, project_tentative_source_wording
from .time_utils import utc_now_naive

@asynccontextmanager
async def lifespan(_: FastAPI):
    validate_provider_security_configuration(settings)
    if settings.eval_isolation_instance_id:
        # Prove the marker and the *connected* SQLite file before ordinary
        # migrations can write to a mistakenly targeted daily database.
        try:
            read_live_identity(
                engine, settings.eval_isolation_instance_id,
                require_product_schema=False,
            )
        except EvaluationIsolationUnavailable:
            raise RuntimeError("evaluation_isolation_unavailable") from None
    init_db()
    yield


app = FastAPI(title="LoreGuard API", version="0.1.0", lifespan=lifespan)


# These exact author routes accept a short-lived preview receipt. Validation
# can carry the whole submitted object, not just the value at a known field.
_REVIEW_VALIDATION_ROUTES = frozenset({
    "/api/v1/projects/{project_id}/analysis-runs",
    "/api/v1/projects/{project_id}/analysis-runs/input-plan",
})
_REVIEW_VALIDATION_BODY_FIELDS = frozenset({
    "mode", "target_document_ids", "no_formal_context_expected", "character_review_enabled",
    "character_baseline_run_id", "review_execution", "rules_only_offer_scope", "sensitivity",
    "expected_review_plan_signature", "rules_only_confirmation",
})
_REVIEW_VALIDATION_MESSAGES = {
    "missing": "Field required",
    "extra_forbidden": "Extra inputs are not permitted",
    "model_attributes_type": "Input should be an object",
    "model_type": "Input should be an object",
    "json_invalid": "Invalid JSON",
    "literal_error": "Input is not a supported value",
    "string_type": "Input should be a valid string",
    "string_pattern_mismatch": "Input does not match the required format",
    "string_too_short": "Input is too short",
    "string_too_long": "Input is too long",
    "bool_type": "Input should be a valid boolean",
    "list_type": "Input should be a valid list",
    "too_long": "Input contains too many items",
}


def _safe_review_validation_problem(problem: dict) -> dict:
    kind = problem.get("type")
    kind = kind if type(kind) is str and kind in _REVIEW_VALIDATION_MESSAGES else "value_error"
    raw = problem.get("loc")
    loc = ["body"]
    if isinstance(raw, (tuple, list)) and raw:
        if raw[0] == "body" and len(raw) >= 2 and kind != "extra_forbidden":
            field = raw[1]
            if type(field) is str and field in _REVIEW_VALIDATION_BODY_FIELDS:
                loc = ["body", field]
        elif tuple(raw) == ("path", "project_id"):
            loc = ["path", "project_id"]
        elif tuple(raw) == ("header", "Idempotency-Key"):
            loc = ["header", "Idempotency-Key"]
    return {"loc": loc, "type": kind, "msg": _REVIEW_VALIDATION_MESSAGES.get(kind, "Invalid request value")}


@app.exception_handler(RequestValidationError)
async def _review_confirmation_validation_error(request, exc):
    route = request.scope.get("route")
    if request.method == "POST" and getattr(route, "path", None) in _REVIEW_VALIDATION_ROUTES:
        return JSONResponse(status_code=422, content={
            "detail": [_safe_review_validation_problem(problem) for problem in exc.errors()],
        })
    return await request_validation_exception_handler(request, exc)


settings = get_settings()


write_limiter = SlidingWindowLimiter(settings.rate_limit_per_minute, settings.rate_limit_window_seconds)
app.add_middleware(WriteRateLimitMiddleware, limiter=write_limiter)
app.add_middleware(
    ExactOriginMiddleware,
    allowed_origins=settings.parsed_cors_origins(),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Content-Type", "X-CSRF-Token", "Idempotency-Key"],
    expose_headers=["X-CSRF-Token"],
)


# Register this last so Starlette places it outside origin and rate-limit
# middleware. Even an early 403/429 on this secret-adjacent path must be marked
# non-cacheable.
@app.middleware("http")
async def account_provider_no_store(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/v1/account/model-provider"):
        response.headers.update(ACCOUNT_PROVIDER_NO_STORE_HEADERS)
    if (
        request.url.path.startswith("/api/v1/projects/")
        and request.url.path.endswith("/run-catalog")
    ):
        response.headers.update(RUN_CATALOG_NO_STORE_HEADERS)
    if (
        request.url.path.startswith("/api/v1/projects/")
        and request.url.path.endswith("/metadata")
    ):
        response.headers.update(PROJECT_METADATA_NO_STORE_HEADERS)
    if (
        request.url.path.startswith("/api/v1/analysis-runs/")
        and request.url.path.endswith("/revision-packet.zip")
    ):
        response.headers.update(SOURCE_MATERIAL_HEADERS)
    return response


app.include_router(auth_router)
app.include_router(account_provider_router)


class SpaStaticFiles(StaticFiles):
    """Serve known client routes from ``index.html`` without hiding 404s.

    ``StaticFiles(html=True)`` only falls back to an index file for real
    directories. LoreGuard's browser routes are virtual, so a direct refresh
    of ``/login`` or ``/app/projects/...`` otherwise returns 404. The fallback
    is intentionally allow-listed: API paths, asset paths, file-like paths,
    unknown top-level paths, and traversal attempts retain normal static-file
    404 behaviour.
    """

    _LEGACY_WORKSPACE_ROUTES = frozenset(
        {
            "check", "projects", "characters", "diff", "revision",
            "visual", "audit", "report", "provider",
        }
    )

    @classmethod
    def _is_client_route(cls, path: str, request_path: str = "") -> bool:
        # Starlette builds nested static paths with the host OS separator, so
        # normalise Windows paths before applying URL-segment rules. Encoded
        # backslash traversal still becomes a ``..`` segment and is rejected.
        normalized_path = path.replace("\\", "/")
        normalized_request_path = request_path.replace("\\", "/")
        request_segments = [
            segment
            for segment in normalized_request_path.strip("/").split("/")
            if segment
        ]
        if any(segment in {".", ".."} for segment in request_segments):
            return False
        segments = [
            segment for segment in normalized_path.strip("/").split("/") if segment
        ]
        if any(segment in {".", ".."} for segment in segments):
            return False
        if not segments:
            return True
        if "." in segments[-1]:
            return False
        if len(segments) == 1:
            return segments[0] in {"login", "register", "app"} | cls._LEGACY_WORKSPACE_ROUTES
        return segments[0] == "app"

    async def get_response(self, path: str, scope: Scope) -> Response:
        not_found_response: Response | None = None
        try:
            response = await super().get_response(path, scope)
            if response.status_code != 404:
                return response
            not_found_response = response
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise

        if not self._is_client_route(path, str(scope.get("path", ""))):
            if not_found_response is not None:
                return not_found_response
            raise StarletteHTTPException(status_code=404)
        return await super().get_response("index.html", scope)


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""


class FeedbackIn(BaseModel):
    label: str
    comment: str = ""


class TextDocumentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)
    replace_document_id: str | None = None
    document_role: DocumentRole | None = None
    story_scope: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        pattern=r"^[A-Za-z0-9_\-\u4e00-\u9fff]+$",
    )
    narrative_context: NarrativeContextInput | None = None


class CharacterTraitDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirm", "reject", "withdraw"]
    expected_revision: int = Field(ge=0)
    comment: str = Field(default="", max_length=2_000)
    approved_axis_id: str | None = Field(default=None, min_length=1, max_length=36)
    expected_axis_version: int | None = Field(default=None, ge=1)
    axis_alignment: Literal["same", "opposite", "uncertain"] | None = None
    expected_axis_positive_proposition_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    expected_axis_applicability_scope_sha256: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{64}$"
    )
    scope_applicability_confirmed: bool = Field(default=False, strict=True)


class CharacterTraitAxisCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trait_type: Literal[
        "core_personality", "value", "behavior_boundary"
    ] = "core_personality"
    display_name: str = Field(min_length=1, max_length=80)
    definition: str = Field(min_length=1, max_length=200)
    positive_proposition: str | None = Field(default=None, min_length=1, max_length=200)
    comparison_key: str | None = Field(default=None, min_length=1, max_length=200)
    applicability_scope: str | None = Field(default=None, min_length=1, max_length=200)


class CharacterTraitAxisPropositionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    positive_proposition: str = Field(min_length=1, max_length=200)
    expected_axis_version: int = Field(ge=1)


class CharacterTraitAxisAlignmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    expected_axis_version: int = Field(ge=1)
    expected_axis_positive_proposition_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$"
    )
    axis_alignment: Literal["same", "opposite", "uncertain"]
    comment: str = Field(default="", max_length=2_000)


class CharacterTraitSupersessionLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supersedes_candidate_id: str = Field(min_length=1, max_length=36)
    expected_revision: int = Field(ge=0)


class AnalysisRunIntentIn(BaseModel):
    """Optional review-batch selector; an omitted body keeps legacy behavior."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["draft_review", "baseline_build", "full_review"] = (
        "full_review"
    )
    target_document_ids: list[str] | None = Field(
        default=None, max_length=256
    )
    no_formal_context_expected: bool = Field(default=False, strict=True)
    character_review_enabled: bool = Field(default=False, strict=True)
    character_baseline_run_id: str | None = Field(default=None, min_length=1, max_length=36)
    review_execution: Literal["deterministic_rules_v1"] | None = None
    rules_only_offer_scope: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    sensitivity: Literal[
        "conservative", "balanced", "exploratory"
    ] = "balanced"


class AnalysisRunIn(AnalysisRunIntentIn):
    expected_review_plan_signature: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    rules_only_confirmation: str | None = Field(default=None, pattern=r"^[0-9]{1,12}\.[a-f0-9]{64}$")


class RecheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    character_review_enabled: bool = Field(default=False, strict=True)
    expected_input_signature: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class PublishChapterIn(BaseModel):
    """Author-initiated chapter release with optimistic source identities."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1, strict=True)
    expected_document_version: int = Field(ge=1, strict=True)


class NarrativeContextInferenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)


ClarificationCategory = Literal[
    "scope_unknown",
    "missing_causal_bridge",
    "missing_state_transition",
    "ambiguous_reference",
    "insufficient_evidence",
]
ComparisonOutcome = Literal[
    "no_longer_detected", "persisting", "new", "unverifiable"
]


class SemanticReviewItemOut(BaseModel):
    id: str
    kind: Literal["clarification", "open_question"]
    category: ClarificationCategory | None = None
    modality: SemanticModality
    source_scope: SourceScope
    certainty: CertaintyLevel
    text: str
    evidence: EvidenceSpan


def _project_in_workspace(db, project_id: str, workspace_id: str) -> ProjectRow | None:
    return db.scalar(
        select(ProjectRow).where(
            ProjectRow.id == project_id,
            ProjectRow.workspace_id == workspace_id,
        )
    )


def _begin_project_write_transaction(db) -> None:
    """Serialize local SQLite source writes with run input selection.

    PostgreSQL endpoints below lock ProjectRow with SELECT FOR UPDATE. SQLite
    ignores that clause, so its write lock must be acquired before the first
    read of the project or its documents. Do not apply this to read-only GETs.
    """
    if db.get_bind().dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")


def _has_draft_or_review_history(db, document_ids: list[str]) -> bool:
    """A draft cannot become published through a later metadata correction.

    Resolution and effective authority may change between revisions.  The
    publication history is the durable signal, including an unresolved draft
    that an author has not confirmed yet.
    """
    if not document_ids:
        return False
    return db.scalar(
        select(DocumentNarrativeContextRevisionRow.id)
        .where(
            DocumentNarrativeContextRevisionRow.document_id.in_(document_ids),
            DocumentNarrativeContextRevisionRow.publication_status.in_(
                ("draft", "in_review")
            ),
        )
        .limit(1)
    ) is not None


def _reject_replacement_publish_bypass(
    *,
    resolved_role: str,
    narrative_context: NarrativeContextInput | None,
    version: int,
) -> None:
    if (
        version > 1
        and resolved_role == "chapter"
        and narrative_context is not None
        and narrative_context.resolution_state == "confirmed"
        and narrative_context.publication_status == "published"
    ):
        raise HTTPException(
            409,
            detail={
                "code": "chapter_publish_endpoint_required",
                "message": "请先将待审章节保存为新草稿版本，再由作者手动发布",
            },
        )


def _run_in_workspace(db, run_id: str, workspace_id: str) -> AnalysisRunRow | None:
    return db.scalar(
        select(AnalysisRunRow)
        .join(ProjectRow, ProjectRow.id == AnalysisRunRow.project_id)
        .where(
            AnalysisRunRow.id == run_id,
            ProjectRow.workspace_id == workspace_id,
        )
    )


def _review_batch_intent(payload: AnalysisRunIntentIn) -> dict:
    requested = payload.target_document_ids
    if requested is not None:
        normalized = [value.strip() for value in requested]
        if any(not value or len(value) > 36 for value in normalized):
            raise HTTPException(422, "target_document_ids 包含无效文档 ID")
        if len(set(normalized)) != len(normalized):
            raise HTTPException(422, "target_document_ids 不能重复")
        requested = sorted(normalized)
    if payload.mode != "draft_review" and requested:
        raise HTTPException(
            422, "target_document_ids 仅适用于 draft_review 模式"
        )
    if payload.mode == "draft_review" and requested == []:
        raise HTTPException(
            422, "draft_review 的显式 target_document_ids 不能为空"
        )
    if payload.no_formal_context_expected and (
        payload.mode != "draft_review" or requested is None
    ):
        raise HTTPException(
            422,
            "no_formal_context_expected 仅适用于显式指定目标的 draft_review",
        )
    character_choice = {}
    if settings.character_review_requires_opt_in:
        character_choice["character_review_enabled"] = payload.character_review_enabled
    elif "character_review_enabled" in payload.model_fields_set:
        raise HTTPException(422, "此实例不支持逐次选择角色审查")
    if payload.character_review_enabled and (
        not settings.enable_character_consistency
        or payload.mode == "full_review"
        or payload.no_formal_context_expected
        or (payload.mode == "draft_review" and not requested)
    ):
        raise HTTPException(422, "角色审查仅适用于建立基线或选择新稿对照基线")
    if payload.character_review_enabled and payload.mode == "draft_review":
        if not payload.character_baseline_run_id:
            raise HTTPException(422, "请选择已就绪的角色基线")
        character_choice["character_baseline_run_id"] = payload.character_baseline_run_id
    elif payload.character_baseline_run_id is not None:
        raise HTTPException(422, "仅在新稿启用角色审查时指定基线")
    if "review_execution" in payload.model_fields_set and payload.review_execution is None:
        raise HTTPException(422, "审查执行方式不能为空")
    return {
        **character_choice,
        **({"review_execution": payload.review_execution} if payload.review_execution is not None else {}),
        "mode": payload.mode,
        "sensitivity": payload.sensitivity,
        "requested_target_document_ids": requested,
        "no_formal_context_expected": payload.no_formal_context_expected,
    }


def _review_batch_selection(
    db,
    *,
    project_id: str,
    payload: AnalysisRunIntentIn,
    selected_contexts_out: dict[str, dict] | None = None,
) -> tuple[list[DocumentRow], dict[str, str], dict]:
    """Select a closed target/background set from server-owned metadata."""

    intent = _review_batch_intent(payload)
    documents = list(
        db.scalars(
            select(DocumentRow)
            .where(
                DocumentRow.project_id == project_id,
                DocumentRow.active.is_(True),
            )
            .order_by(DocumentRow.created_at, DocumentRow.id)
        ).all()
    )
    if not documents:
        raise HTTPException(400, "项目没有可分析文档")

    if payload.mode == "full_review":
        roles = {row.id: "target" for row in documents}
        coverage = {
            **intent,
            "selected_document_ids": [row.id for row in documents],
            "target_document_ids": [row.id for row in documents],
            "background_document_ids": [],
            "excluded_documents": [],
        }
        return documents, roles, coverage

    contexts = {
        row.document_id: row
        for row in db.scalars(
            select(DocumentContextRow).where(
                DocumentContextRow.document_id.in_([row.id for row in documents])
            )
        ).all()
    }
    revisions = latest_context_revisions(db, [row.id for row in documents])
    document_by_id = {row.id: row for row in documents}
    metadata: dict[str, tuple[str, dict]] = {}
    for document in documents:
        legacy = contexts.get(document.id)
        role = legacy.document_role if legacy else DEFAULT_DOCUMENT_ROLE
        story_scope = legacy.story_scope if legacy else DEFAULT_STORY_SCOPE
        metadata[document.id] = (
            role,
            context_snapshot_payload(
                revisions.get(document.id),
                document_role=role,
                story_scope=story_scope,
            ),
        )

    excluded: list[dict[str, str]] = []
    excluded_ids: set[str] = set()
    target_selection_exclusions: list[dict[str, str]] = []

    def exclude(document: DocumentRow, reason: str) -> None:
        if document.id in excluded_ids:
            return
        excluded_ids.add(document.id)
        excluded.append(
            {
                "document_id": document.id,
                "document_name": document.name,
                "reason": reason,
            }
        )

    targets: list[DocumentRow] = []
    if payload.mode == "draft_review":
        requested = intent["requested_target_document_ids"]
        if requested is not None:
            # The same generic 404 covers foreign-workspace, foreign-project,
            # inactive, and unknown identifiers without disclosing existence.
            if any(document_id not in document_by_id for document_id in requested):
                raise HTTPException(404, "目标文档不存在")
            candidates = [document_by_id[document_id] for document_id in requested]
            blocking: list[dict[str, str]] = []
            for document in candidates:
                role, narrative = metadata[document.id]
                if role != "chapter":
                    blocking.append(
                        {
                            "document_id": document.id,
                            "document_name": document.name,
                            "reason": "target_must_be_chapter",
                        }
                    )
                elif narrative.get("resolution_state") != "confirmed":
                    blocking.append(
                        {
                            "document_id": document.id,
                            "document_name": document.name,
                            "reason": "narrative_context_unconfirmed",
                        }
                    )
                elif narrative.get("publication_status") not in {
                    "draft",
                    "in_review",
                }:
                    blocking.append(
                        {
                            "document_id": document.id,
                            "document_name": document.name,
                            "reason": "not_draft_or_in_review",
                        }
                    )
                else:
                    targets.append(document)
            if blocking:
                raise HTTPException(
                    409,
                    detail={
                        "code": "invalid_draft_review_targets",
                        "message": "显式目标必须是已确认的草稿或审阅中文档",
                        "blocking_documents": blocking,
                    },
                )
        else:
            for document in documents:
                role, narrative = metadata[document.id]
                publication = narrative.get("publication_status")
                if publication not in {"draft", "in_review"}:
                    continue
                if role != "chapter":
                    target_selection_exclusions.append(
                        {
                            "document_id": document.id,
                            "document_name": document.name,
                            "reason": "target_must_be_chapter",
                        }
                    )
                    continue
                if narrative.get("resolution_state") != "confirmed":
                    exclude(document, "narrative_context_unconfirmed")
                    continue
                targets.append(document)
        if not targets:
            raise HTTPException(
                409,
                detail={
                    "code": "no_eligible_draft_targets",
                    "message": "没有已确认的草稿或审阅中文档可作为审查目标",
                    "excluded_documents": [
                        *excluded,
                        *target_selection_exclusions,
                    ],
                },
            )
        if payload.no_formal_context_expected:
            # This is an opt-in promise from a "chapter only" launch, not a
            # reason to silently drop formal inputs. Check all active project
            # documents, including unconfirmed metadata and incompatible
            # branches, before freezing the run's target/background snapshot.
            blocking_context: list[dict[str, str]] = []
            for document in documents:
                role, narrative = metadata[document.id]
                publication = narrative.get("publication_status")
                resolution = narrative.get("resolution_state")
                if role in {"canon", "character_profile"}:
                    # An unconfirmed "retired" label is not enough to prove
                    # that a formal source has stopped being authoritative.
                    if publication == "retired" and resolution == "confirmed":
                        continue
                    reason = "formal_source_present"
                elif role == "chapter" and publication == "published":
                    reason = "published_history_present"
                else:
                    continue
                blocking_context.append(
                    {
                        "document_id": document.id,
                        "document_name": document.name,
                        "reason": reason,
                    }
                )
            if blocking_context:
                raise HTTPException(
                    409,
                    detail={
                        "code": "formal_context_present",
                        "message": "项目已有正式设定或已发布剧情，请刷新并选择带背景的审查方式",
                        "blocking_documents": blocking_context,
                    },
                )

    target_ids = {row.id for row in targets}
    backgrounds: list[DocumentRow] = []
    for document in documents:
        if document.id in target_ids:
            continue
        role, narrative = metadata[document.id]
        if narrative.get("resolution_state") != "confirmed":
            exclude(document, "narrative_context_unconfirmed")
            continue
        publication = narrative.get("publication_status")
        if publication == "retired":
            exclude(document, "retired_document")
            continue
        if publication in {"draft", "in_review"}:
            exclude(
                document,
                "draft_excluded_from_baseline"
                if payload.mode == "baseline_build"
                else "draft_excluded_from_background",
            )
            continue
        # A publication label alone cannot promote reference material into
        # history. Confirmed canon/profile with unknown publication status
        # remain eligible for legacy compatibility.
        is_authority = (
            role in {"canon", "character_profile"}
            and publication in {"published", "unknown"}
        )
        is_published_history = role == "chapter" and publication == "published"
        if not (is_authority or is_published_history):
            exclude(document, "not_authority_or_published_history")
            continue
        if targets and not any(
            scope_relation(
                narrative.get("scope", {}),
                metadata[target.id][1].get("scope", {}),
                first_resolution=str(narrative.get("resolution_state", "")),
                second_resolution=str(
                    metadata[target.id][1].get("resolution_state", "")
                ),
            )
            == "compatible"
            for target in targets
        ):
            exclude(document, "narrative_scope_incompatible")
            continue
        backgrounds.append(document)

    selected = [
        row for row in documents if row.id in target_ids or row in backgrounds
    ]
    if payload.character_review_enabled:
        _require_character_review_sources(
            db, project_id, payload, documents, metadata, backgrounds
        )
    if payload.mode == "baseline_build" and not selected:
        raise HTTPException(
            409,
            detail={
                "code": "no_eligible_baseline_inputs",
                "message": "没有已确认的设定、角色资料或已发布历史可建立基线",
                "excluded_documents": excluded,
            },
        )
    roles = {
        row.id: ("target" if row.id in target_ids else "background")
        for row in selected
    }
    coverage = {
        **intent,
        "selected_document_ids": [row.id for row in selected],
        "target_document_ids": [row.id for row in selected if roles[row.id] == "target"],
        "background_document_ids": [
            row.id for row in selected if roles[row.id] == "background"
        ],
        "excluded_documents": excluded,
        "target_selection_exclusions": target_selection_exclusions,
    }
    if settings.habit_scene_policy_available and payload.mode == "draft_review" and payload.character_review_enabled:
        coverage["habit_scene_policy"] = HABIT_SCENE_POLICY_V1
        coverage["habit_scope_policy"] = HABIT_SCOPE_POLICY_V2
        coverage["habit_object_chain_policy"] = HABIT_OBJECT_CHAIN_POLICY_V1
        coverage["claim_resolution_policy"] = CLAIM_RESOLUTION_POLICY_V1
        coverage["habit_action_selection_policy"] = HABIT_ACTION_SELECTION_POLICY_V1
        coverage["selected_claim_resolution_policy"] = SELECTED_CLAIM_RESOLUTION_POLICY_V3
        coverage["target_focus_policy"] = CHARACTER_TARGET_FOCUS_POLICY_V1
        coverage["habit_prior_scene_policy"] = HABIT_PRIOR_SCENE_POLICY_V1
        if settings.character_explanation_review_v1:
            coverage["explanation_assertions_policy"] = CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
            coverage["growth_direction_policy"] = CHARACTER_GROWTH_DIRECTION_POLICY_V1
    if (payload.mode == "draft_review" and payload.character_review_enabled
            and settings.character_review_requires_opt_in and settings.character_target_bound_draft_review_v3
            and not payload.no_formal_context_expected):
        coverage["preference_continuation_policy"] = PREFERENCE_CONTINUATION_POLICY_V1
    if selected_contexts_out is not None:
        selected_contexts_out.update({document.id: metadata[document.id][1] for document in selected})
    return selected, roles, coverage


def _require_character_review_sources(
    db,
    project_id: str,
    payload: AnalysisRunIntentIn,
    documents: list[DocumentRow],
    metadata: dict[str, tuple[str, dict]],
    backgrounds: list[DocumentRow],
) -> None:
    """Re-check the guided launcher's formal sources inside its write transaction."""
    formal = {}
    for document in documents:
        role, narrative = metadata[document.id]
        publication = narrative["publication_status"]
        resolution = narrative["resolution_state"]
        if role in {"canon", "character_profile"}:
            if publication == "retired" and resolution == "confirmed":
                continue
        elif role != "chapter" or publication != "published":
            continue
        if classify_character_source_kind(role, resolution, publication) is None:
            raise HTTPException(409, detail={"code": "character_formal_context_unconfirmed"})
        if payload.mode == "draft_review":
            formal[document.id] = (
                document.version, role, payload_sha256(narrative), document_content_sha256(document.content)
            )
    if payload.mode == "baseline_build":
        return
    baseline = db.get(AnalysisRunRow, payload.character_baseline_run_id)
    if (
        not backgrounds
        or baseline is None
        or baseline.project_id != project_id
        or baseline.batch_mode != "baseline_build"
        or baseline.status != "completed"
        or _character_coverage_for_run(db, baseline)["model_coverage"] != "full"
    ):
        raise HTTPException(409, detail={"code": "character_baseline_not_ready"})
    # Compare frozen identities without loading the baseline's full story text.
    frozen = {
        doc_id: (version, role, narrative_hash, content_hash)
        for doc_id, version, role, narrative_hash, content_hash in db.execute(
            select(
                AnalysisRunInputRow.document_id, AnalysisRunInputRow.document_version,
                AnalysisRunInputContextRow.document_role, AnalysisRunInputNarrativeContextRow.payload_sha256,
                AnalysisRunInputRow.content_sha256,
            )
            .select_from(AnalysisRunInputRow)
            .join(AnalysisRunInputContextRow, AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id)
            .join(AnalysisRunInputNarrativeContextRow, AnalysisRunInputNarrativeContextRow.input_id == AnalysisRunInputRow.id)
            .where(AnalysisRunInputRow.run_id == baseline.id, AnalysisRunInputContextRow.batch_role == "background")
        )
    }
    confirmed = db.scalar(
        select(CharacterTraitCandidateRow.id).where(
            CharacterTraitCandidateRow.project_id == project_id,
            CharacterTraitCandidateRow.review_state == "confirmed",
        ).limit(1)
    )
    if formal != frozen or confirmed is None:
        raise HTTPException(409, detail={"code": "character_baseline_not_ready"})


def _frozen_character_choice(coverage: dict) -> dict:
    return {
        key: coverage[key]
        for key in ("character_review_enabled", "character_baseline_run_id") if key in coverage
    }


def _issue_in_workspace(db, issue_id: str, workspace_id: str) -> IssueRow | None:
    return db.scalar(
        select(IssueRow)
        .join(AnalysisRunRow, AnalysisRunRow.id == IssueRow.run_id)
        .join(ProjectRow, ProjectRow.id == AnalysisRunRow.project_id)
        .where(
            IssueRow.id == issue_id,
            ProjectRow.workspace_id == workspace_id,
        )
    )


def _diagnostic_provider_execution_status(value: object) -> str | None:
    """Classify only explicit, content-free provider execution evidence.

    Do not recursively inspect arbitrary diagnostic JSON. The two paths below
    are persisted by server-side allowlists and contain counters/status enums,
    never prompts, responses, endpoints, or credentials.
    """

    if not isinstance(value, dict):
        return None
    succeeded = False
    failed = False

    model = value.get("model")
    if isinstance(model, dict):
        calls = model.get("provider_calls")
        if isinstance(calls, list):
            for call in calls[:1_000]:
                if not isinstance(call, dict):
                    continue
                if call.get("status") == "success":
                    succeeded = True
                elif call.get("status") == "failure":
                    failed = True
        attempted_chunks = model.get("attempted_chunks")
        succeeded_chunks = model.get("succeeded_chunks")
        failed_chunks = model.get("failed_chunks")
        if all(
            type(counter) is int and 0 <= counter <= 1_000_000
            for counter in (attempted_chunks, succeeded_chunks, failed_chunks)
        ) and attempted_chunks > 0:
            if succeeded_chunks > 0:
                succeeded = True
            elif failed_chunks > 0:
                failed = True

    usage = value.get("usage_accounting")
    if isinstance(usage, dict):
        calls = usage.get("provider_calls")
        if isinstance(calls, list):
            for call in calls[:1_000]:
                if not isinstance(call, dict):
                    continue
                if call.get("status") == "success":
                    succeeded = True
                elif call.get("status") == "failure":
                    failed = True

    if succeeded:
        return "used"
    if failed:
        return "provider_failed"
    return None


def _safe_run_provider_execution(
    row: AnalysisRunRow,
    diagnostic_payload: object = None,
) -> dict:
    source = "deterministic_only"
    revision = None
    model = None
    endpoint_hash = None
    configured = False
    identity = row.provider_identity if isinstance(row.provider_identity, dict) else {}
    if identity.get("source") in {
        "account_byok",
        "service_default",
        "service_default_legacy",
        "deterministic_only",
    }:
        source = identity["source"]
    if type(identity.get("config_revision")) is int and identity["config_revision"] > 0:
        revision = identity["config_revision"]
    if isinstance(identity.get("model_alias"), str):
        model = identity["model_alias"][:255]
    candidate_hash = identity.get("endpoint_configuration_sha256")
    if isinstance(candidate_hash, str) and re.fullmatch(r"[a-f0-9]{64}", candidate_hash):
        endpoint_hash = candidate_hash
    configured = identity.get("configured") is True
    if row.status in {"queued", "running"}:
        actual_status = "planned"
    elif (row.prompt_tokens or 0) + (row.completion_tokens or 0) > 0:
        actual_status = "used"
    else:
        # A terminal run can fail before any provider request is attempted
        # (dispatch, snapshot verification, rule execution, persistence, ...).
        # With no reported usage or durable provider-call diagnostic, claiming
        # `provider_failed` would turn an unrelated task failure into a false
        # model incident.  Stay conservative until such evidence is persisted.
        actual_status = (
            _diagnostic_provider_execution_status(diagnostic_payload)
            or "not_used"
        )
    return {
        "planned_source": source,
        "profile_revision": revision,
        "model": model,
        "endpoint_configuration_sha256": endpoint_hash,
        "configured": configured,
        "status": actual_status,
    }


def _project_catalog_diagnostic_projection(run_ids: list[str], dialect_name: str):
    """Select only provider-status evidence needed for project cards."""

    payload = AnalysisDiagnosticRow.payload
    sqlite_counter_types = (
        (
            func.json_type(payload, "$.model.attempted_chunks"),
            func.json_type(payload, "$.model.succeeded_chunks"),
            func.json_type(payload, "$.model.failed_chunks"),
        )
        if dialect_name == "sqlite" else ()
    )
    return select(
        AnalysisDiagnosticRow.run_id,
        payload[("model", "provider_calls")].as_json(),
        payload[("model", "attempted_chunks")].as_json(),
        payload[("model", "succeeded_chunks")].as_json(),
        payload[("model", "failed_chunks")].as_json(),
        payload[("usage_accounting", "provider_calls")].as_json(),
        *sqlite_counter_types,
    ).where(AnalysisDiagnosticRow.run_id.in_(run_ids))


def serialize_run(row: AnalysisRunRow, db=None) -> dict:
    payload = {key: getattr(row, key) for key in ("id", "project_id", "status", "created_at", "started_at", "completed_at", "input_chars", "prompt_tokens", "completion_tokens", "error")}
    payload["error"] = safe_persisted_analysis_error(row.error)
    prices_configured = settings.model_input_price_per_million is not None and settings.model_output_price_per_million is not None
    payload["estimated_cost_usd"] = row.estimated_cost_usd if prices_configured else None
    diagnostic = db.get(AnalysisDiagnosticRow, row.id) if db is not None else None
    diagnostic_payload = (
        diagnostic.payload
        if diagnostic is not None and isinstance(diagnostic.payload, dict)
        else None
    )
    payload["model_execution"] = _safe_run_provider_execution(
        row, diagnostic_payload
    )
    coverage = row.batch_coverage if isinstance(row.batch_coverage, dict) else {}
    payload["review_batch"] = {
        **_frozen_character_choice(coverage),
        "mode": row.batch_mode or "full_review",
        "sensitivity": row.sensitivity or "balanced",
        "no_formal_context_expected": bool(
            coverage.get("no_formal_context_expected", False)
        ),
        "target_document_ids": list(coverage.get("target_document_ids", [])),
        "background_document_ids": list(
            coverage.get("background_document_ids", [])
        ),
        "excluded_documents": list(coverage.get("excluded_documents", [])),
        "target_selection_exclusions": list(
            coverage.get("target_selection_exclusions", [])
        ),
    }
    if db is not None:
        payload["input_documents"] = run_input_metadata(db, row.id)
        if row.status in {"completed", "failed"}:
            unparsed_items = structured_input_exclusion_items(
                payload["input_documents"], diagnostic_payload,
            )
            for item in payload["input_documents"]:
                if item["document_id"] in unparsed_items:
                    item["unparsed_json_directive_item"] = unparsed_items[item["document_id"]]
        if not coverage and payload["input_documents"]:
            payload["review_batch"]["target_document_ids"] = [
                item["document_id"]
                for item in payload["input_documents"]
                if item.get("batch_role", "target") == "target"
            ]
            payload["review_batch"]["background_document_ids"] = [
                item["document_id"]
                for item in payload["input_documents"]
                if item.get("batch_role") == "background"
            ]
        usage_accounting = (
            diagnostic.payload.get("usage_accounting")
            if diagnostic and isinstance(diagnostic.payload, dict)
            else None
        )
        # Additive API qualifier: callers must not interpret interrupted
        # Agent-only token counters as a complete analysis-run total.
        payload["usage_accounting"] = usage_accounting
        execution = db.get(AnalysisRunExecutionRow, row.id)
        payload["attempt_no"] = execution.attempt_no if execution else None
        payload["retried_from"] = execution.retried_from_run_id if execution else None
        comparison = db.scalar(
            select(AnalysisRunComparisonRow).where(
                AnalysisRunComparisonRow.target_run_id == row.id
            )
        )
        payload["comparison_id"] = comparison.id if comparison else None
        payload["comparison_baseline_run_id"] = (
            comparison.baseline_run_id if comparison else None
        )
        payload["input_snapshot_available"] = bool(payload["input_documents"])
        payload["narrative_context_snapshot_sha256"] = (
            run_narrative_context_fingerprint(db, row.id)
            if payload["input_documents"]
            else None
        )
        payload.update(run_trait_snapshot_metadata(db, row.id))
        if row.status == "completed":
            counts = dict(
                db.execute(
                    select(AnalysisRecordRow.kind, func.count())
                    .where(
                        AnalysisRecordRow.run_id == row.id,
                        AnalysisRecordRow.kind.in_(("clarification", "open_question")),
                    )
                    .group_by(AnalysisRecordRow.kind)
                ).all()
            )
            payload["clarification_count"] = counts.get("clarification", 0)
            payload["open_question_count"] = counts.get("open_question", 0)
        else:
            payload["clarification_count"] = None
            payload["open_question_count"] = None
    return payload


def serialize_document(row: DocumentRow, include_content: bool = True, db=None) -> dict:
    context = db.get(DocumentContextRow, row.id) if db is not None else None
    narrative = (
        latest_context_revisions(db, [row.id]).get(row.id)
        if db is not None
        else None
    )
    document_role = context.document_role if context else DEFAULT_DOCUMENT_ROLE
    story_scope = context.story_scope if context else DEFAULT_STORY_SCOPE
    payload = {
        "id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "version": row.version,
        "active": row.active,
        "created_at": row.created_at,
        "document_role": document_role,
        "story_scope": story_scope,
        "context_explicit": context is not None,
        "narrative_context": context_snapshot_payload(
            narrative,
            document_role=document_role,
            story_scope=story_scope,
        ),
    }
    if include_content:
        payload["content"] = row.content
    return payload


def serialize_narrative_context_revision(
    row: DocumentNarrativeContextRevisionRow,
) -> dict:
    payload = {
        "id": row.id,
        "project_id": row.project_id,
        "document_id": row.document_id,
        "revision": row.revision,
        "resolution_state": row.resolution_state,
        "origin": row.origin,
        "authority_tier": row.authority_tier,
        "publication_status": row.publication_status,
        "scope": row.scope_payload,
        "scope_sha256": row.scope_sha256,
        "inference_confidence": row.inference_confidence,
        "created_at": row.created_at,
    }
    if row.origin == "model_inferred":
        inference_provider = (
            row.inference_provider_identity
            if isinstance(row.inference_provider_identity, dict)
            else {}
        )
        payload["inference"] = {
            "confidence": row.inference_confidence,
            "reasoning": row.inference_reasoning or "",
            "evidence": (
                row.inference_evidence
                if isinstance(row.inference_evidence, list)
                else []
            ),
            "usage": (
                row.inference_usage
                if isinstance(row.inference_usage, dict)
                else {
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                }
            ),
            "provider": {
                "source": (
                    inference_provider.get("source")
                    if inference_provider.get("source")
                    in {
                        "account_byok",
                        "service_default",
                        "service_default_legacy",
                        "deterministic_only",
                    }
                    else None
                ),
                "profile_revision": (
                    inference_provider.get("config_revision")
                    if type(inference_provider.get("config_revision")) is int
                    else None
                ),
                "model": (
                    inference_provider.get("model_alias")[:255]
                    if isinstance(inference_provider.get("model_alias"), str)
                    else None
                ),
                "endpoint_configuration_sha256": (
                    inference_provider.get("endpoint_configuration_sha256")
                    if isinstance(
                        inference_provider.get("endpoint_configuration_sha256"),
                        str,
                    )
                    and re.fullmatch(
                        r"[a-f0-9]{64}",
                        inference_provider["endpoint_configuration_sha256"],
                    )
                    else None
                ),
            },
        }
    else:
        payload["inference"] = None
    return payload


def serialize_character_trait_axis(row: CharacterTraitAxisRow) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "trait_type": row.trait_type,
        "version": row.version,
        "display_name": row.display_name,
        "definition": row.definition,
        "definition_sha256": row.definition_sha256,
        "comparison_key": row.comparison_key,
        "applicability_scope": row.applicability_scope,
        "applicability_scope_sha256": row.applicability_scope_sha256,
        "positive_proposition": row.positive_proposition,
        "positive_proposition_sha256": row.positive_proposition_sha256,
        "positive_proposition_authored_by_user_id": (
            row.positive_proposition_authored_by_user_id
        ),
        "positive_proposition_authored_at": row.positive_proposition_authored_at,
        "created_at": row.created_at,
    }


def serialize_character_trait_candidate(row: CharacterTraitCandidateRow) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "source_run_id": row.source_run_id,
        "character_key": row.character_key,
        "character_display_name": row.character_display_name,
        "trait_type": row.trait_type,
        "trait_key": row.trait_key,
        "approved_axis_id": row.approved_axis_id,
        "approved_axis_version": row.approved_axis_version,
        "axis_alignment": row.axis_alignment,
        "axis_polarity": row.axis_polarity,
        "axis_positive_proposition_sha256": row.axis_positive_proposition_sha256,
        "comparison_key": row.comparison_key,
        "key_object": row.key_object,
        "value": row.value,
        "polarity": row.polarity,
        "stability": row.stability,
        "contexts": row.contexts,
        "origin": row.origin,
        "authority_tier": row.authority_tier,
        "confidence": row.confidence,
        "scope": row.scope_payload,
        "scope_sha256": row.scope_sha256,
        "valid_from_release_ordinal": row.valid_from_release_ordinal,
        "valid_until_release_ordinal": row.valid_until_release_ordinal,
        "evidence": row.evidence,
        "candidate_fingerprint": row.candidate_fingerprint,
        "generator_version": row.generator_version,
        "review_state": row.review_state,
        "revision": row.lock_version,
        "supersedes_candidate_id": row.supersedes_candidate_id,
        "reviewed_at": row.reviewed_at,
        "created_at": row.created_at,
    }


def _verified_candidate_frozen_inputs(
    db,
    row: CharacterTraitCandidateRow,
    *,
    run_inputs: dict[str, AnalysisRunInputRow] | None = None,
) -> tuple[dict[str, AnalysisRunInputRow] | None, str | None]:
    """Bind every saved evidence line to the exact immutable run input."""

    evidence = row.evidence if isinstance(row.evidence, list) else []
    if not evidence:
        return None, "候选缺少可核对的原文证据"
    if payload_sha256(evidence) != row.evidence_sha256:
        return None, "候选证据与保存时的校验值不一致"
    input_ids = {
        item.get("input_id")
        for item in evidence
        if isinstance(item, dict) and isinstance(item.get("input_id"), str)
    }
    if len(input_ids) == 0:
        return None, "候选缺少可核对的来源文档"
    frozen_by_id = (
        run_inputs
        if run_inputs is not None
        else {
            item.id: item
            for item in db.scalars(
                select(AnalysisRunInputRow).where(
                    AnalysisRunInputRow.run_id == row.source_run_id,
                    AnalysisRunInputRow.id.in_(input_ids),
                )
            ).all()
        }
    )
    verified: dict[str, AnalysisRunInputRow] = {}
    seen_spans: set[tuple[str, int, int]] = set()
    for item in evidence:
        if not isinstance(item, dict):
            return None, "候选原文证据格式无法核对"
        input_id = item.get("input_id")
        document_id = item.get("document_id")
        document_name = item.get("document_name")
        document_version = item.get("document_version")
        content_sha256 = item.get("content_sha256")
        line_start = item.get("line_start")
        line_end = item.get("line_end")
        evidence_text = item.get("text")
        frozen = frozen_by_id.get(input_id) if isinstance(input_id, str) else None
        if (
            frozen is None
            or frozen.run_id != row.source_run_id
            or not isinstance(document_id, str)
            or not isinstance(document_name, str)
            or type(document_version) is not int
            or not isinstance(content_sha256, str)
            or type(line_start) is not int
            or type(line_end) is not int
            or not isinstance(evidence_text, str)
            or line_start < 1
            or line_end < line_start
            or (input_id, line_start, line_end) in seen_spans
        ):
            return None, "候选原文证据格式无法核对"
        seen_spans.add((input_id, line_start, line_end))
        if (
            document_id != frozen.document_id
            or document_name != frozen.document_name
            or document_version != frozen.document_version
            or content_sha256 != frozen.content_sha256
            or document_content_sha256(frozen.content) != frozen.content_sha256
        ):
            return None, "候选来源与冻结输入不一致"
        lines = frozen.content.splitlines()
        raw_line = "\n".join(lines[line_start - 1 : line_end])
        if line_end > len(lines) or evidence_text not in (raw_line, raw_line.strip()):
            return None, "候选原文行与冻结输入不一致"
        verified[input_id] = frozen
    return verified, None


def _candidate_source_is_current(
    db,
    row: CharacterTraitCandidateRow,
    *,
    frozen_validation: tuple[dict[str, AnalysisRunInputRow] | None, str | None]
    | None = None,
) -> tuple[bool, str | None, dict[str, AnalysisRunInputRow] | None]:
    source_run = db.get(AnalysisRunRow, row.source_run_id)
    if (
        source_run is None
        or source_run.project_id != row.project_id
        or source_run.status != "completed"
    ):
        return False, "来源分析尚未完整完成", None
    frozen_by_id, evidence_reason = (
        frozen_validation
        if frozen_validation is not None
        else _verified_candidate_frozen_inputs(db, row)
    )
    if frozen_by_id is None:
        return False, evidence_reason, None
    frozen_inputs = list(frozen_by_id.values())
    bindings = set(frozen_by_id)

    document_ids = {item.document_id for item in frozen_inputs}
    active_documents = list(
        db.scalars(
            select(DocumentRow).where(
                DocumentRow.project_id == row.project_id,
                DocumentRow.id.in_(document_ids),
                DocumentRow.active.is_(True),
            )
        ).all()
    )
    active_by_id = {item.id: item for item in active_documents}
    if len(active_by_id) != len(document_ids):
        return False, "来源文档已被新版本替代，请重新分析后确认", frozen_by_id

    for frozen in frozen_inputs:
        current = active_by_id[frozen.document_id]
        if (
            current.version != frozen.document_version
            or document_content_sha256(current.content) != frozen.content_sha256
        ):
            return False, "来源文档已变更，请重新分析后确认", frozen_by_id

    legacy_rows = list(
        db.scalars(
            select(DocumentContextRow).where(
                DocumentContextRow.document_id.in_(document_ids)
            )
        ).all()
    )
    legacy_by_document = {item.document_id: item for item in legacy_rows}
    if len(legacy_by_document) != len(document_ids):
        return False, "来源文档的叙事上下文已缺失", frozen_by_id

    current_revisions = latest_context_revisions(db, list(document_ids))
    if set(current_revisions) != document_ids:
        return False, "来源文档的叙事上下文已缺失", frozen_by_id

    frozen_context_rows = list(
        db.scalars(
            select(AnalysisRunInputNarrativeContextRow).where(
                AnalysisRunInputNarrativeContextRow.input_id.in_(bindings)
            )
        ).all()
    )
    frozen_context_by_input = {
        item.input_id: item for item in frozen_context_rows
    }
    if len(frozen_context_by_input) != len(bindings):
        return False, "来源分析的冻结叙事上下文已缺失", frozen_by_id

    expected_source_kind = {
        "explicit_setting": "formal_character_profile",
        "history_inference": "published_history",
    }.get(row.origin)
    source_ineligible_reason = "候选来源不符合正式角色特征的收录条件，请重新分析后确认"

    def source_matches_candidate(context_payload: dict) -> bool:
        role = context_payload.get("legacy_document_role")
        resolution = context_payload.get("resolution_state")
        publication = context_payload.get("publication_status")
        return (
            expected_source_kind is not None
            and classify_character_source_kind(role, resolution, publication)
            == expected_source_kind
            and derive_authority_tier(role, resolution, publication)
            == row.authority_tier
            and context_payload.get("authority_tier") == row.authority_tier
        )

    for frozen in frozen_inputs:
        frozen_context = frozen_context_by_input[frozen.id]
        if (
            frozen_context.schema_version != 1
            or not isinstance(frozen_context.payload, dict)
            or payload_sha256(frozen_context.payload)
            != frozen_context.payload_sha256
        ):
            return False, "来源分析的冻结叙事上下文无法校验", frozen_by_id
        frozen_payload = frozen_context.payload
        if not source_matches_candidate(frozen_payload):
            return False, source_ineligible_reason, frozen_by_id
        legacy = legacy_by_document[frozen.document_id]
        try:
            current_payload = context_snapshot_payload(
                current_revisions[frozen.document_id],
                document_role=legacy.document_role,
                story_scope=legacy.story_scope,
            )
        except (TypeError, ValueError):
            return False, "来源文档的叙事上下文无法校验", frozen_by_id
        if not source_matches_candidate(current_payload):
            return False, source_ineligible_reason, frozen_by_id
        if (
            current_payload != frozen_payload
            or payload_sha256(current_payload) != frozen_context.payload_sha256
        ):
            return False, "来源文档的叙事上下文已变更，请重新分析后确认", frozen_by_id
    return True, None, frozen_by_id


def _candidate_evidence_for_review(
    db,
    row: CharacterTraitCandidateRow,
    frozen_by_id: dict[str, AnalysisRunInputRow] | None,
) -> list[dict]:
    evidence = row.evidence if isinstance(row.evidence, list) else []
    safe_evidence = [
        {
            key: item[key]
            for key in (
                "input_id",
                "document_id",
                "document_name",
                "document_version",
                "content_sha256",
                "line_start",
                "line_end",
                "text",
            )
            if key in item
        }
        for item in evidence
        if isinstance(item, dict)
        and isinstance(item.get("document_name"), str)
        and isinstance(item.get("text"), str)
        and type(item.get("line_start")) is int
        and type(item.get("line_end")) is int
        and item["line_start"] >= 1
        and item["line_end"] >= item["line_start"]
    ]
    if frozen_by_id is None:
        return [
            {**item, "source_verified": False, "source_text_exact": False,
             "context_verified": False}
            for item in safe_evidence
        ]
    frozen_contexts = {
        item.input_id: item
        for item in db.scalars(
            select(AnalysisRunInputNarrativeContextRow).where(
                AnalysisRunInputNarrativeContextRow.input_id.in_(frozen_by_id)
            )
        ).all()
    }
    result: list[dict] = []
    for item in safe_evidence:
        frozen = frozen_by_id.get(item.get("input_id"))
        if frozen is None:
            result.append({**item, "source_verified": False, "source_text_exact": False,
                           "context_verified": False})
            continue
        raw_line = "\n".join(
            frozen.content.splitlines()[item["line_start"] - 1 : item["line_end"]]
        )
        enriched = {
            **item,
            "text": raw_line,
            "source_verified": True,
            "source_text_exact": item["text"] == raw_line,
            "context_verified": False,
        }
        context = frozen_contexts.get(item.get("input_id"))
        if context is not None and context.schema_version == 1:
            payload = context.payload
            if (
                isinstance(payload, dict)
                and payload.get("schema_version") == 1
                and payload_sha256(payload) == context.payload_sha256
            ):
                role = payload.get("legacy_document_role")
                publication = payload.get("publication_status")
                authority = payload.get("authority_tier")
                scope = payload.get("scope")
                resolution = payload.get("resolution_state")
                if (
                    isinstance(role, str)
                    and role in {member.value for member in DocumentRole}
                    and isinstance(publication, str)
                    and publication in {"draft", "in_review", "published", "retired", "unknown"}
                    and isinstance(resolution, str)
                    and resolution in {"unresolved", "inferred", "confirmed"}
                    and authority == derive_authority_tier(role, resolution, publication)
                    and payload.get("context_revision_id") == context.context_revision_id
                    and isinstance(scope, dict)
                    and payload_sha256(scope) == payload.get("scope_sha256")
                ):
                    try:
                        if canonical_scope_payload(scope) != scope:
                            raise ValueError("non-canonical narrative scope")
                    except (TypeError, ValueError):
                        pass
                    else:
                        enriched.update(
                            {
                                "context_verified": True,
                                "document_role": role,
                                "publication_status": publication,
                                "authority_level": authority,
                                "story_scope": scope,
                            }
                        )
        result.append(enriched)
    return result


def serialize_character_trait_candidate_for_review(
    db, row: CharacterTraitCandidateRow, *, include_evidence_context: bool = False
) -> dict:
    payload = serialize_character_trait_candidate(row)
    current, reason, frozen_by_id = _candidate_source_is_current(db, row)
    payload["source_verified"] = frozen_by_id is not None
    support_status, support_payload = _verified_candidate_support_payload(
        row, frozen_by_id, db=db
    )
    payload["support_bindings_status"] = support_status
    payload["support_bindings_v1"] = support_payload
    if include_evidence_context:
        payload["evidence"] = _candidate_evidence_for_review(db, row, frozen_by_id)
    if row.review_state == "pending" and support_status == "invalid":
        payload.update(
            {
                "status": "stale",
                "reviewable": False,
                "unreviewable_reason": "候选精确证据定位无法与冻结原文核对，请重新分析",
            }
        )
    elif row.review_state == "pending" and not current:
        payload.update(
            {
                "status": "stale",
                "reviewable": False,
                "unreviewable_reason": reason,
            }
        )
    else:
        payload.update(
            {
                "status": row.review_state,
                "reviewable": row.review_state == "pending",
                "unreviewable_reason": None,
            }
        )
    return payload


def _verified_candidate_support_payload(
    row: CharacterTraitCandidateRow,
    frozen_by_id: dict[str, AnalysisRunInputRow] | None,
    *,
    db=None,
) -> tuple[Literal["legacy", "verified", "invalid"], dict | None]:
    if (
        row.support_binding_mode == "legacy_v1"
        and row.support_bindings_v1 is None
        and row.support_bindings_sha256 is None
    ):
        return "legacy", None
    if row.support_binding_mode != "required_v1":
        return "invalid", None
    if frozen_by_id is None:
        return "invalid", None
    try:
        payload = verify_stored_support_bindings(
            row.support_bindings_v1,
            row.support_bindings_sha256,
            evidence=row.evidence,
            frozen_by_id=frozen_by_id,
        )
        if payload is None:
            return "invalid", None
        if not formal_target_fingerprint_matches(row, payload, db=db):
            return "invalid", None
    except (ValueError, TypeError, AttributeError):
        return "invalid", None
    return "verified", payload


def resolve_document_context(
    db,
    same_name: list[DocumentRow],
    replace_document_id: str | None,
    document_role: DocumentRole | None,
    story_scope: str | None,
) -> tuple[str, str]:
    """Inherit context from the replaced/latest version unless overridden."""
    base = None
    if replace_document_id:
        base = next((row for row in same_name if row.id == replace_document_id), None)
    if base is None and same_name:
        base = max(same_name, key=lambda row: row.version)
    inherited = db.get(DocumentContextRow, base.id) if base is not None else None
    role = (
        document_role.value
        if document_role is not None
        else inherited.document_role
        if inherited is not None
        else DEFAULT_DOCUMENT_ROLE
    )
    scope = (
        story_scope
        if story_scope is not None
        else inherited.story_scope
        if inherited is not None
        else DEFAULT_STORY_SCOPE
    )
    return role, scope


def dispatch_analysis(run_id: str) -> None:
    if settings.use_celery:
        from .tasks import analyze_project

        analyze_project.delay(run_id)
    else:
        Thread(target=execute_analysis, args=(run_id,), daemon=True).start()


def _normalize_idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise HTTPException(400, "Idempotency-Key 不能为空")
    if len(normalized) > 128 or re.fullmatch(r"[A-Za-z0-9._:-]+", normalized) is None:
        raise HTTPException(
            400,
            "Idempotency-Key 仅支持 1–128 位字母、数字及 . _ : -",
        )
    return normalized


def _idempotent_run(
    db, project_id: str, idempotency_key: str | None
) -> AnalysisRunRow | None:
    if idempotency_key is None:
        return None
    return db.scalar(
        select(AnalysisRunRow).where(
            AnalysisRunRow.project_id == project_id,
            AnalysisRunRow.idempotency_key == idempotency_key,
        )
    )


def _create_run_or_load_winner(
    db,
    run: AnalysisRunRow,
    idempotency_key: str | None,
    prepare: Callable[[AnalysisRunRow], object],
) -> tuple[AnalysisRunRow, bool]:
    """Create a run and snapshot, or load the concurrent winner for its key.

    The pre-insert lookup is only a fast path.  Correctness comes from the
    database unique index and this IntegrityError recovery path.
    """
    project_id = run.project_id
    try:
        db.add(run)
        db.flush()
        prepare(run)
        db.commit()
        return run, True
    except IntegrityError:
        db.rollback()
        winner = _idempotent_run(db, project_id, idempotency_key)
        if winner is None:
            raise
        return winner, False


def _accepted_run_payload(db, run: AnalysisRunRow, *, created: bool) -> dict:
    execution = db.get(AnalysisRunExecutionRow, run.id)
    coverage = run.batch_coverage if isinstance(run.batch_coverage, dict) else {}
    if coverage:
        target_ids = list(coverage.get("target_document_ids", []))
        background_ids = list(coverage.get("background_document_ids", []))
    else:
        frozen = run_input_metadata(db, run.id)
        target_ids = [
            item["document_id"]
            for item in frozen
            if item.get("batch_role", "target") == "target"
        ]
        background_ids = [
            item["document_id"]
            for item in frozen
            if item.get("batch_role") == "background"
        ]
    return {
        "id": run.id,
        "project_id": run.project_id,
        "status": run.status,
        "retried_from": execution.retried_from_run_id if execution else None,
        "deduplicated": not created,
        "model_execution": _safe_run_provider_execution(run),
        "review_batch": {
            **_frozen_character_choice(coverage),
            "mode": run.batch_mode or "full_review",
            "sensitivity": run.sensitivity or "balanced",
            "no_formal_context_expected": bool(
                coverage.get("no_formal_context_expected", False)
            ),
            "target_document_ids": target_ids,
            "background_document_ids": background_ids,
            "excluded_documents": list(
                coverage.get("excluded_documents", [])
            ),
            "target_selection_exclusions": list(
                coverage.get("target_selection_exclusions", [])
            ),
        },
    }


def _require_idempotency_operation(
    db,
    run: AnalysisRunRow,
    *,
    retried_from_run_id: str | None,
    recheck_baseline_run_id: str | None = None,
    review_batch_intent: dict | None = None,
    expected_review_plan_signature: str | None = None,
    rules_only_actor_id: str | None = None,
    recheck_character_review: bool | None = None,
    recheck_expected_input_signature: str | None = None,
) -> None:
    """Reject reuse of a project-scoped key for a different user intent."""
    execution = db.get(AnalysisRunExecutionRow, run.id)
    actual_source = execution.retried_from_run_id if execution else None
    comparison = db.scalar(
        select(AnalysisRunComparisonRow).where(
            AnalysisRunComparisonRow.target_run_id == run.id
        )
    )
    actual_baseline = comparison.baseline_run_id if comparison else None
    coverage = run.batch_coverage if isinstance(run.batch_coverage, dict) else {}
    actual_intent = {
        **_frozen_character_choice(coverage),
        "mode": run.batch_mode or "full_review",
        "sensitivity": run.sensitivity or "balanced",
        "requested_target_document_ids": coverage.get(
            "requested_target_document_ids"
        ),
        "no_formal_context_expected": bool(
            coverage.get("no_formal_context_expected", False)
        ),
    }
    if "review_execution" in coverage:
        actual_intent["review_execution"] = coverage["review_execution"]
    if settings.character_review_requires_opt_in:
        actual_intent.setdefault("character_review_enabled", False)
    if (
        actual_source == retried_from_run_id
        and has_rules_only_profile(run) == (rules_only_actor_id is not None)
        and (rules_only_actor_id is None or (
            run.requested_by_user_id == rules_only_actor_id and run.provider_config_id is None
            and exact_rules_only_identity(run.provider_identity)
        ))
        and actual_baseline == recheck_baseline_run_id
        and (
            recheck_character_review is None
            or coverage.get("character_review_enabled", False) is recheck_character_review
        )
        and (
            recheck_baseline_run_id is None
            or coverage.get("recheck_expected_input_signature") == recheck_expected_input_signature
        )
        and (
            review_batch_intent is None
            or (actual_intent == review_batch_intent
                and coverage.get("expected_review_plan_signature") == expected_review_plan_signature)
        )
    ):
        if rules_only_actor_id is not None:
            try:
                if load_run_review_format(db, run) is None:
                    raise RulesOnlyReviewUnavailable()
            except ReviewInputFormatUnavailable as exc:
                raise _review_format_request_error(exc) from None
        return
    raise HTTPException(
        409,
        detail={
            "code": "idempotency_key_conflict",
            "message": "这个 Idempotency-Key 已用于另一项分析操作，请为新操作生成新键",
        },
    )


def _mark_dispatch_failure(run_id: str) -> bool:
    """Persist a safe terminal state if scheduling fails before worker claim."""
    with SessionLocal() as db:
        changed = db.execute(
            update(AnalysisRunRow)
            .where(
                AnalysisRunRow.id == run_id,
                AnalysisRunRow.status == "queued",
            )
            .values(
                status="failed",
                error=DISPATCH_FAILED_ERROR,
                completed_at=utc_now_naive(),
            )
        ).rowcount
        if changed != 1:
            db.rollback()
            return False
        db.add(
            RunEventRow(
                run_id=run_id,
                stage="failed",
                progress=100,
                message="任务调度失败，输入快照已保留，可稍后重试",
            )
        )
        db.commit()
        return True


def _dispatch_created_run(run_id: str) -> None:
    try:
        dispatch_analysis(run_id)
    except Exception:
        marked_failed = _mark_dispatch_failure(run_id)
        if marked_failed:
            raise HTTPException(
                503,
                detail={
                    "code": "analysis_dispatch_failed",
                    "message": "任务暂未进入执行队列，请稍后重试",
                    "run_id": run_id,
                    "retryable": True,
                },
                headers={"Retry-After": "1"},
            ) from None
        # A worker may have claimed the run in the narrow interval after a
        # transport-ambiguous dispatch.  Do not overwrite that durable state.


def _require_character_review_provider(coverage: dict, runtime: ProviderRuntime) -> None:
    if coverage.get("character_review_enabled") is True and (
        not settings.character_review_requires_opt_in
        or not settings.enable_character_consistency
        or not runtime.available
        or not runtime.config_id
    ):
        raise HTTPException(409, detail={"code": "character_review_model_unavailable"})


def enforce_daily_model_budget(
    db,
    workspace_id: str | None = None,
    *,
    model_available: bool | None = None,
) -> None:
    """Reject model-backed work after the local daily usage threshold.

    This is intentionally a single-database check, not a distributed quota
    reservation.  The per-run gate remains the hard fallback for concurrent
    local jobs.
    """
    capability_requested = (
        settings.enable_model_extraction
        or settings.enable_evidence_investigator
        or settings.enable_issue_evidence_review
        or settings.enable_character_consistency
    )
    credential_available = (
        bool(settings.openai_api_key.strip())
        if model_available is None
        else model_available
    )
    model_requested = capability_requested and credential_available
    if not model_requested:
        return
    now = utc_now_naive()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    statement = (
        select(
            AnalysisRunRow.prompt_tokens,
            AnalysisRunRow.completion_tokens,
            AnalysisDiagnosticRow.payload,
        )
        .join(ProjectRow, ProjectRow.id == AnalysisRunRow.project_id)
        .outerjoin(
            AnalysisDiagnosticRow,
            AnalysisDiagnosticRow.run_id == AnalysisRunRow.id,
        )
        .where(
            AnalysisRunRow.created_at >= day_start,
            # Cancelled runs can contain an explicitly qualified lower-bound
            # Agent usage record. Those consumed tokens still count against
            # the local daily safety budget.
            AnalysisRunRow.status.in_(
                ("queued", "running", "completed", "failed", "cancelled")
            ),
        )
    )
    if workspace_id is not None:
        statement = statement.where(ProjectRow.workspace_id == workspace_id)
    usage_rows = db.execute(statement).all()
    daily_usage = sum(_conservative_run_token_debit(*row) for row in usage_rows)
    if settings.daily_token_budget <= 0 or daily_usage >= settings.daily_token_budget:
        seconds_to_reset = max(
            1, int(86400 - (now - day_start).total_seconds())
        )
        raise HTTPException(
            429,
            f"当日模型 Token 预算已用尽（{daily_usage}/{settings.daily_token_budget}）",
            headers={"Retry-After": str(seconds_to_reset)},
        )


def _conservative_run_token_debit(
    prompt_tokens: object,
    completion_tokens: object,
    diagnostic_payload: object,
) -> int:
    """Use reported usage plus any proven conservative review debit delta."""
    reported = sum(
        value if type(value) is int and value >= 0 else 0
        for value in (prompt_tokens, completion_tokens)
    )
    if not isinstance(diagnostic_payload, dict):
        return reported
    accounting = diagnostic_payload.get("usage_accounting")
    if not isinstance(accounting, dict):
        review = diagnostic_payload.get("ai_evidence_review")
        if isinstance(review, dict):
            nested = review.get("usage_accounting")
            accounting = nested if isinstance(nested, dict) else review
    if not isinstance(accounting, dict):
        return reported
    charged = accounting.get("charged_tokens")
    review_reported = sum(
        value if type(value) is int and value >= 0 else 0
        for value in (
            accounting.get("prompt_tokens"),
            accounting.get("completion_tokens"),
        )
    )
    if type(charged) is not int or charged < review_reported:
        return reported
    return reported + charged - review_reported


def prepare_document_version(
    db,
    project_id: str,
    name: str,
    replace_document_id: str | None,
    document_role: DocumentRole | None = None,
    story_scope: str | None = None,
) -> tuple[int, list[str], str, str, str, int | None]:
    # Serialize version allocation per project on PostgreSQL. The unique
    # logical-name/version and partial-active indexes remain authoritative and
    # also protect SQLite/tests where SELECT FOR UPDATE is advisory/no-op.
    locked_project = db.scalar(
        select(ProjectRow).where(ProjectRow.id == project_id).with_for_update()
    )
    if locked_project is None:
        raise HTTPException(404, "项目不存在")
    old = None
    if replace_document_id:
        old = db.scalar(
            select(DocumentRow).where(
                DocumentRow.id == replace_document_id,
                DocumentRow.project_id == project_id,
            )
        )
        if not old:
            raise HTTPException(404, "待替换文档不存在")
        if not old.active:
            raise HTTPException(409, detail={
                "code": "replacement_target_stale",
                "message": "所选原文稿已不是当前活动版本，请刷新资料并重新核对替换目标。",
            })
        # The incoming filename selects the parser; only the selected document
        # determines this logical version chain. Never match a second chain by
        # the incoming filename when the author has explicitly chosen a target.
        name = old.name
    same_name = db.scalars(
        select(DocumentRow).where(
            DocumentRow.project_id == project_id,
            func.lower(DocumentRow.name) == name.lower(),
        )
    ).all()
    resolved_role, resolved_scope = resolve_document_context(
        db,
        list(same_name),
        replace_document_id,
        document_role,
        story_scope,
    )
    version = max((row.version for row in same_name), default=0) + 1
    if old is not None and old.version + 1 != version:
        raise HTTPException(409, detail={
            "code": "replacement_target_stale",
            "message": "所选原文稿的版本链已变化，请刷新资料并重新核对替换目标。",
        })
    superseded = []
    for row in same_name:
        if row.active:
            row.active = False
            superseded.append(row.id)
    return version, superseded, resolved_role, resolved_scope, name, old.version if old else None


def add_initial_narrative_context(
    db,
    *,
    project_id: str,
    document_id: str,
    document_role: str,
    narrative_context: NarrativeContextInput | None,
    user_id: str | None,
) -> DocumentNarrativeContextRevisionRow:
    supplied = narrative_context or NarrativeContextInput()
    return add_context_revision(
        db,
        project_id=project_id,
        document_id=document_id,
        document_role=document_role,
        resolution_state=supplied.resolution_state,
        publication_status=supplied.publication_status,
        scope=supplied.scope,
        origin="explicit",
        created_by_user_id=user_id,
        expected_revision=0,
    )


def parse_multipart_narrative_context(
    value: str | None,
) -> NarrativeContextInput | None:
    if value is None or not value.strip():
        return None
    try:
        return NarrativeContextInput.model_validate_json(value)
    except Exception:
        raise HTTPException(
            422,
            detail={
                "code": "invalid_narrative_context",
                "message": "叙事上下文必须是符合 schema v1 的 JSON",
            },
        ) from None


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "time": utc_now_naive().isoformat(),
        "model": {
            "configured": (
                settings.enable_model_extraction
                or settings.enable_evidence_investigator
                or settings.enable_issue_evidence_review
                or settings.enable_character_consistency
            )
            and bool(settings.openai_api_key.strip()),
            "thinking": safe_thinking_configuration(settings),
        },
        "runtime_provenance": safe_runtime_provenance(settings),
    }


@app.get("/api/v1/evaluation/isolation-identity")
def evaluation_isolation_identity(response: Response) -> dict:
    """Expose only opaque identities from an explicitly provisioned live DB."""

    response.headers["Cache-Control"] = "no-store"
    if not settings.eval_isolation_instance_id:
        raise HTTPException(404, detail={"code": "evaluation_isolation_unavailable"})
    try:
        return read_live_identity(
            engine, settings.eval_isolation_instance_id,
            require_product_schema=True,
        )
    except EvaluationIsolationUnavailable:
        raise HTTPException(
            503, detail={"code": "evaluation_isolation_unavailable"}
        ) from None


def _provider_check_suggestions(category: str) -> list[str]:
    if category == "not_configured":
        return [
            "启用模型抽取、证据调查器或 AI 证据复核，并配置有效的 API 凭据后重试。"
        ]
    if category == "unauthorized":
        return [
            "检查 API 凭据是否有效、未过期，并确认凭据属于当前租户或项目。",
            "确认凭据已获得模型调用授权。",
        ]
    if category == "forbidden":
        return [
            "确认账户额度与计费状态可用。",
            "确认当前租户或项目有权访问所选模型。",
            "检查服务方的 IP 白名单、区域或网关访问策略。",
            "确认 API 凭据具有模型调用权限。",
        ]
    if category in {"rate_limit", "upstream_5xx"}:
        return ["服务已响应，请稍后重试；若持续失败，请检查额度和服务状态。"]
    if category in {"connect_timeout", "read_timeout", "transport"}:
        return ["检查到模型服务的网络连通性后重试。"]
    if category == "invalid_response":
        return ["模型服务已连通，但返回内容不符合最小 JSON 协议；请检查模型的 JSON 输出兼容性。"]
    if category == "success":
        return []
    return ["检查模型兼容性与访问权限后重试。"]


def _provider_check_metric(value: object) -> int | None:
    """Allowlist a bounded non-negative integer for the public preflight."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > 2_147_483_647:
        return None
    return value


def _provider_check_metrics(
    telemetry: object | None,
    *,
    fallback_elapsed_ms: object | None = None,
) -> dict[str, object]:
    elapsed_ms = _provider_check_metric(
        getattr(telemetry, "elapsed_ms", fallback_elapsed_ms)
    )
    prompt_tokens = _provider_check_metric(
        getattr(telemetry, "prompt_tokens", None)
    )
    completion_tokens = _provider_check_metric(
        getattr(telemetry, "completion_tokens", None)
    )
    return {
        "latency_ms": elapsed_ms,
        "token_usage": {
            "prompt": prompt_tokens,
            "completion": completion_tokens,
            "total": (
                prompt_tokens + completion_tokens
                if prompt_tokens is not None and completion_tokens is not None
                else None
            ),
        },
    }


@app.post("/api/v1/model/provider-check")
def check_model_provider(
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Run an explicit, minimal provider preflight and return safe diagnostics."""
    with SessionLocal() as db:
        runtime = account_provider_runtime(
            db, user_id=context.user_id, base_settings=settings
        )
    provider = OpenAICompatibleProvider(runtime.settings)
    thinking = safe_thinking_configuration(runtime.settings)
    if not provider.configured:
        category = "not_configured"
        return {
            "status": category,
            "configured": False,
            "json_contract_ok": None,
            "reachable": False,
            "authorized": False,
            "category": category,
            "http_status": None,
            "request_id": None,
            "thinking": thinking,
            "suggestions": _provider_check_suggestions(category),
            **_provider_check_metrics(None),
        }

    try:
        result = provider.complete(
            "Return only valid JSON.",
            'Return {"status":"ok"}.',
        )
    except ProviderError as exc:
        category = exc.category
        http_status = exc.http_status
        reachable = http_status is not None
        authorized = False if category in {"unauthorized", "forbidden"} else None
        telemetry = getattr(exc, "telemetry", None)
        return {
            "status": category,
            "configured": True,
            "json_contract_ok": None,
            "reachable": reachable,
            "authorized": authorized,
            "category": category,
            "http_status": http_status,
            "request_id": sanitize_request_id(exc.request_id),
            "thinking": thinking,
            "suggestions": _provider_check_suggestions(category),
            **_provider_check_metrics(
                telemetry,
                fallback_elapsed_ms=getattr(exc, "elapsed_ms", None),
            ),
        }

    category = "success"
    try:
        contract_ok = json.loads(result.text) == {"status": "ok"}
    except (json.JSONDecodeError, TypeError):
        contract_ok = False
    if not contract_ok:
        category = "invalid_response"
    telemetry = getattr(result, "telemetry", None)
    return {
        "status": category,
        "configured": True,
        "json_contract_ok": contract_ok,
        "reachable": True,
        "authorized": True,
        "category": category,
        "http_status": getattr(telemetry, "http_status", 200),
        "request_id": sanitize_request_id(
            getattr(telemetry, "request_id", None)
        ),
        "thinking": thinking,
        "suggestions": _provider_check_suggestions(category),
        **_provider_check_metrics(telemetry),
    }


@app.post("/api/v1/projects", status_code=201)
def create_project(
    payload: ProjectIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    with SessionLocal() as db:
        row = ProjectRow(
            workspace_id=context.workspace_id,
            name=payload.name,
            name_sort_key=project_name_sort_key(payload.name),
            description=payload.description,
        )
        db.add(row); db.commit()
        return {"id": row.id, "name": row.name, "description": row.description, "created_at": row.created_at}


@app.get("/api/v1/projects")
def list_projects(
    context: AuthContext = Depends(get_auth_context),
) -> list[dict]:
    with SessionLocal() as db:
        projects = db.scalars(
            select(ProjectRow)
            .where(ProjectRow.workspace_id == context.workspace_id)
            .order_by(ProjectRow.created_at.desc())
        ).all()
        result = []
        for project in projects:
            active_document_count = db.scalar(
                select(func.count()).select_from(DocumentRow).where(
                    DocumentRow.project_id == project.id, DocumentRow.active.is_(True)
                )
            ) or 0
            latest_run = db.scalar(
                select(AnalysisRunRow)
                .where(AnalysisRunRow.project_id == project.id)
                .order_by(AnalysisRunRow.created_at.desc())
                .limit(1)
            )
            result.append({
                "id": project.id,
                "name": project.name,
                "description": project.description,
                "created_at": project.created_at,
                "active_document_count": active_document_count,
                "latest_run": serialize_run(latest_run, db) if latest_run else None,
            })
        return result


@app.get("/api/v1/project-catalog")
def list_project_catalog(
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 40,
    query: Annotated[str | None, Query(max_length=160)] = None,
    sort: Literal["recent", "name"] = "recent",
    project_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    """Return a bounded page of project cards without loading run details."""

    filters = [ProjectRow.workspace_id == context.workspace_id]
    if project_id is not None:
        filters.append(ProjectRow.id == project_id)
    if query and (search := query.strip()):
        # Treat search text literally; % and _ are not user-controlled wildcards.
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        filters.append(or_(
            ProjectRow.name.ilike(pattern, escape="\\"),
            ProjectRow.description.ilike(pattern, escape="\\"),
        ))

    order_by = (
        (ProjectRow.name_sort_key.asc(), ProjectRow.id.asc())
        if sort == "name"
        else (ProjectRow.created_at.desc(), ProjectRow.id.desc())
    )
    with SessionLocal() as db:
        total = db.scalar(
            select(func.count()).select_from(ProjectRow).where(*filters)
        ) or 0
        projects = db.scalars(
            select(ProjectRow)
            .where(*filters)
            .order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        if not projects:
            return {"page": page, "page_size": page_size, "total": total, "items": []}

        project_ids = [project.id for project in projects]
        document_counts = dict(db.execute(
            select(DocumentRow.project_id, func.count())
            .where(DocumentRow.project_id.in_(project_ids), DocumentRow.active.is_(True))
            .group_by(DocumentRow.project_id)
        ).all())

        # The scalar subquery can seek the newest row through the existing
        # (project_id, created_at, id) index for each project on this page.
        # ID breaks timestamp ties reproducibly on both SQLite and PostgreSQL.
        latest_run_id = (
            select(AnalysisRunRow.id)
            .where(AnalysisRunRow.project_id == ProjectRow.id)
            .order_by(AnalysisRunRow.created_at.desc(), AnalysisRunRow.id.desc())
            .limit(1)
            .correlate(ProjectRow)
            .scalar_subquery()
        )
        page_latest_run_ids = (
            select(latest_run_id)
            .select_from(ProjectRow)
            .where(ProjectRow.id.in_(project_ids))
        )
        latest_runs = {
            run.project_id: run
            for run in db.scalars(
                select(AnalysisRunRow)
                .options(load_only(
                    AnalysisRunRow.id,
                    AnalysisRunRow.project_id,
                    AnalysisRunRow.status,
                    AnalysisRunRow.created_at,
                    AnalysisRunRow.provider_identity,
                    AnalysisRunRow.prompt_tokens,
                    AnalysisRunRow.completion_tokens,
                ))
                .where(AnalysisRunRow.id.in_(page_latest_run_ids))
            )
        }
        # Only terminal runs with no reported token use need diagnostic
        # evidence to distinguish provider failure from deterministic work.
        diagnostic_run_ids = [
            run.id for run in latest_runs.values()
            if run.status not in {"queued", "running"}
            and (run.prompt_tokens or 0) + (run.completion_tokens or 0) == 0
        ]
        diagnostic_payloads = {}
        if diagnostic_run_ids:
            # Extract only the fields read by _safe_run_provider_execution.
            # In particular, story-sized diagnostics outside these paths never
            # cross from the database into this catalog request.
            for row in db.execute(
                _project_catalog_diagnostic_projection(
                    diagnostic_run_ids, db.bind.dialect.name
                )
            ):
                (run_id, model_calls, attempted, succeeded, failed,
                 usage_calls, *counter_types) = row
                if counter_types:
                    # SQLite JSON_EXTRACT represents JSON booleans as 1/0.
                    # Restore their types so the safe classifier's strict
                    # integer check cannot mistake true for a run counter.
                    attempted, succeeded, failed = [
                        True if kind == "true" else False if kind == "false" else value
                        for value, kind in zip(
                            (attempted, succeeded, failed), counter_types
                        )
                    ]
                diagnostic_payloads[run_id] = {
                    "model": {
                        "provider_calls": model_calls,
                        "attempted_chunks": attempted,
                        "succeeded_chunks": succeeded,
                        "failed_chunks": failed,
                    },
                    "usage_accounting": {"provider_calls": usage_calls},
                }

        items = []
        for project in projects:
            latest_run = latest_runs.get(project.id)
            items.append({
                "id": project.id,
                "name": project.name,
                "description": project.description,
                "created_at": project.created_at,
                "active_document_count": document_counts.get(project.id, 0),
                "latest_run": ({
                    "id": latest_run.id,
                    "status": latest_run.status,
                    "created_at": latest_run.created_at,
                    "model_execution": _safe_run_provider_execution(
                        latest_run, diagnostic_payloads.get(latest_run.id)
                    ),
                } if latest_run else None),
            })
        return {"page": page, "page_size": page_size, "total": total, "items": items}


@app.get("/api/v1/projects/{project_id}")
def get_project(
    project_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        project = _project_in_workspace(db, project_id, context.workspace_id)
        if not project:
            raise HTTPException(404, "项目不存在")
        documents = db.scalars(
            select(DocumentRow)
            .where(DocumentRow.project_id == project_id, DocumentRow.active.is_(True))
            .order_by(DocumentRow.created_at)
        ).all()
        return {
            "id": project.id,
            "name": project.name,
            "description": project.description,
            "documents": [serialize_document(d, db=db) for d in documents],
        }


@app.get("/api/v1/projects/{project_id}/metadata")
def read_project_metadata(
    project_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        return get_project_metadata(db, project_id, context.workspace_id)


@app.patch("/api/v1/projects/{project_id}/metadata")
def patch_project_metadata(
    project_id: str,
    payload: ProjectMetadataInput,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    with SessionLocal() as db:
        return update_project_metadata(db, project_id, context.workspace_id, payload)


@app.get("/api/v1/projects/{project_id}/documents")
def list_documents(
    project_id: str,
    include_history: bool = False,
    context: AuthContext = Depends(get_auth_context),
) -> list[dict]:
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        statement = select(DocumentRow).where(DocumentRow.project_id == project_id)
        if not include_history:
            statement = statement.where(DocumentRow.active.is_(True))
        rows = db.scalars(statement.order_by(DocumentRow.name, DocumentRow.version.desc())).all()
        # Version pickers and project history only need metadata. Returning every
        # historical body makes the browser download all revisions of a large
        # story before it can render the workspace.
        return [serialize_document(row, include_content=False, db=db) for row in rows]


@app.post("/api/v1/projects/{project_id}/source-search")
def search_project_sources(
    project_id: str,
    payload: StorySourceSearchIn,
    response: Response,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Search an explicitly authorized project's active source text without writes."""
    headers = {"Cache-Control": "private, no-store"}
    response.headers.update(headers)
    with SessionLocal() as db:
        if _project_in_workspace(db, project_id, context.workspace_id) is None:
            raise HTTPException(404, "项目不存在", headers=headers)
        try:
            return search_story_sources(db, project_id, payload)
        except StorySourceSearchActivityUnavailable:
            raise HTTPException(422, detail={"code": "source_search_activity_unavailable",
                "message": "这部作品没有已确认的当前资料属于所选活动，请重新选择。"}, headers=headers) from None
        except StorySourceSearchChanged:
            raise HTTPException(409, detail={"code": "source_search_changed",
                "message": "作品资料或搜索条件已变化，请从第一页重新搜索。"}, headers=headers) from None


@app.get("/api/v1/projects/{project_id}/documents/diff")
def compare_document_versions(
    project_id: str,
    from_document_id: str,
    to_document_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    """Compare two stored versions of one same-named document.

    This endpoint is deliberately local and deterministic: it never invokes the
    extraction provider and therefore cannot consume model tokens.
    """
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        old = db.scalar(
            select(DocumentRow)
            .join(ProjectRow, ProjectRow.id == DocumentRow.project_id)
            .where(
                DocumentRow.id == from_document_id,
                DocumentRow.project_id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
        )
        new = db.scalar(
            select(DocumentRow)
            .join(ProjectRow, ProjectRow.id == DocumentRow.project_id)
            .where(
                DocumentRow.id == to_document_id,
                DocumentRow.project_id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
        )
        if not old:
            raise HTTPException(404, "起始文档版本不存在于当前项目")
        if not new:
            raise HTTPException(404, "目标文档版本不存在于当前项目")
        if old.id == new.id:
            raise HTTPException(409, "请选择两个不同版本进行比较")
        if old.name.casefold() != new.name.casefold():
            raise HTTPException(409, "只能比较当前项目内同名文档的不同版本")

        diff = build_document_diff(
            old.content,
            new.content,
            max_lines=settings.diff_max_lines_per_version,
            max_chars=settings.diff_max_chars_per_version,
            max_output_lines=settings.diff_max_output_lines,
        )
        return {
            "from_document": {
                **serialize_document(old, include_content=False, db=db),
                "char_count": len(old.content),
                "line_count": len(old.content.splitlines()),
            },
            "to_document": {
                **serialize_document(new, include_content=False, db=db),
                "char_count": len(new.content),
                "line_count": len(new.content.splitlines()),
            },
            **diff,
        }


@app.get("/api/v1/projects/{project_id}/documents/{document_id}/preview")
def preview_document(
    project_id: str,
    document_id: str,
    response: Response,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=120, ge=1, le=200),
    query: str = Query(default="", max_length=160),
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    """Read stored active or historical content without changing its state."""
    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        document = db.scalar(
            select(DocumentRow)
            .join(ProjectRow, ProjectRow.id == DocumentRow.project_id)
            .where(
                DocumentRow.id == document_id,
                DocumentRow.project_id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
        )
        if document is None:
            raise HTTPException(
                404, "文档不存在", headers={"Cache-Control": "no-store"}
            )
        preview = build_document_preview(
            document.content, offset=offset, limit=limit, query=query
        )
        return {
            **preview,
            "document": {
                **serialize_document(document, include_content=False, db=db),
                **preview["document"],
            },
        }


@app.get(
    "/api/v1/projects/{project_id}/documents/{document_id}/narrative-context"
)
def get_document_narrative_context(
    project_id: str,
    document_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        document = db.scalar(
            select(DocumentRow)
            .join(ProjectRow, ProjectRow.id == DocumentRow.project_id)
            .where(
                DocumentRow.id == document_id,
                DocumentRow.project_id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
        )
        if document is None:
            raise HTTPException(404, "文档不存在")
        rows = list(
            db.scalars(
                select(DocumentNarrativeContextRevisionRow)
                .where(
                    DocumentNarrativeContextRevisionRow.project_id == project_id,
                    DocumentNarrativeContextRevisionRow.document_id == document_id,
                )
                .order_by(DocumentNarrativeContextRevisionRow.revision.desc())
            ).all()
        )
        legacy = db.get(DocumentContextRow, document_id)
        role = legacy.document_role if legacy else DEFAULT_DOCUMENT_ROLE
        story_scope = legacy.story_scope if legacy else DEFAULT_STORY_SCOPE
        if not rows:
            return {
                "document_id": document_id,
                "current": context_snapshot_payload(
                    None,
                    document_role=role,
                    story_scope=story_scope,
                ),
                "revision_count": 0,
                "revisions": [],
            }
        return {
            "document_id": document_id,
            "current": serialize_narrative_context_revision(rows[0]),
            "revision_count": len(rows),
            "revisions": [serialize_narrative_context_revision(row) for row in rows],
        }


def _narrative_context_inference_provider(
    provider_settings=None,
) -> OpenAICompatibleProvider:
    source_settings = provider_settings or settings
    completion_caps = [
        source_settings.narrative_context_inference_max_completion_tokens
    ]
    if source_settings.provider_max_completion_tokens is not None:
        completion_caps.append(source_settings.provider_max_completion_tokens)
    response_caps = [source_settings.narrative_context_inference_max_response_bytes]
    if source_settings.provider_max_response_bytes is not None:
        response_caps.append(source_settings.provider_max_response_bytes)
    deadline_caps = [
        source_settings.narrative_context_inference_total_deadline_seconds
    ]
    if source_settings.provider_total_deadline_seconds is not None:
        deadline_caps.append(source_settings.provider_total_deadline_seconds)
    total_deadline = min(deadline_caps)
    bounded = source_settings.model_copy(
        update={
            # A local capability switch is required by the generic gateway;
            # it does not enable the extraction pipeline or mutate globals.
            "enable_model_extraction": True,
            "provider_timeout_seconds": min(
                source_settings.provider_timeout_seconds,
                source_settings.narrative_context_inference_timeout_seconds,
                total_deadline,
            ),
            "provider_total_deadline_seconds": total_deadline,
            "provider_max_attempts": 1,
            "provider_max_completion_tokens": min(completion_caps),
            "provider_max_response_bytes": min(response_caps),
        }
    )
    return OpenAICompatibleProvider(
        bounded,
        retry_policy=RetryPolicy(
            max_attempts=1,
            base_delay_seconds=0,
            jitter_ratio=0,
        ),
    )


def _narrative_context_inference_provider_error(exc: ProviderError) -> HTTPException:
    category = exc.category
    if category == "not_configured":
        return HTTPException(
            503,
            detail={
                "code": "context_inference_not_configured",
                "message": "模型尚未配置，请先保存可用的账户模型配置",
            },
        )
    if category == "rate_limit":
        return HTTPException(
            429,
            detail={
                "code": "context_inference_rate_limited",
                "message": "模型服务当前限流，请稍后重试",
            },
        )
    if category in {"connect_timeout", "read_timeout", "transport"}:
        return HTTPException(
            504,
            detail={
                "code": "context_inference_timeout",
                "message": "模型服务暂时不可用或响应超时，请稍后重试",
            },
        )
    if category in {"unauthorized", "forbidden"}:
        return HTTPException(
            503,
            detail={
                "code": "context_inference_credentials_rejected",
                "message": "模型凭据不可用，请检查账户模型配置",
            },
        )
    return HTTPException(
        502,
        detail={
            "code": "context_inference_provider_error",
            "message": "模型未能生成上下文建议，请稍后重试",
        },
    )


@app.post(
    "/api/v1/projects/{project_id}/documents/{document_id}"
    "/narrative-context/inference",
    status_code=201,
)
def infer_document_narrative_context(
    project_id: str,
    document_id: str,
    payload: NarrativeContextInferenceIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Suggest context from one immutable active body; never confirm authority."""

    # Phase 1 is read-only and closes before any network activity.
    with SessionLocal() as db:
        project = _project_in_workspace(db, project_id, context.workspace_id)
        if project is None:
            raise HTTPException(404, "项目不存在")
        document = db.scalar(
            select(DocumentRow).where(
                DocumentRow.id == document_id,
                DocumentRow.project_id == project_id,
                DocumentRow.active.is_(True),
            )
        )
        if document is None:
            raise HTTPException(404, "文档不存在")
        latest = latest_context_revisions(db, [document_id]).get(document_id)
        actual_revision = latest.revision if latest is not None else 0
        if payload.expected_revision != actual_revision:
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "叙事上下文已被更新，请刷新后重试",
                    "actual_revision": actual_revision,
                },
            )
        if latest is not None and latest.resolution_state == "confirmed":
            raise HTTPException(
                409,
                detail={
                    "code": "context_inference_already_confirmed",
                    "message": "资料上下文已由用户确认；如需修改，请使用人工修订而非 AI 建议覆盖",
                    "actual_revision": actual_revision,
                },
            )
        try:
            provider_runtime = account_provider_runtime(
                db, user_id=context.user_id, base_settings=settings
            )
        except (ProviderCredentialError, ProviderEndpointRejected):
            raise HTTPException(
                503,
                detail={
                    "code": "context_inference_provider_unavailable",
                    "message": "账户模型配置暂不可用，请重新保存后重试",
                },
            ) from None
        frozen = {
            "version": document.version,
            "name": document.name,
            "content": document.content,
            "content_sha256": document_content_sha256(document.content),
        }

    if len(frozen["content"]) > MAX_INFERENCE_INPUT_CHARS:
        raise HTTPException(
            413,
            detail={
                "code": "context_inference_input_too_large",
                "message": "文档过长，暂不适合自动识别，请先手动设置资料上下文",
                "max_chars": MAX_INFERENCE_INPUT_CHARS,
            },
        )
    provider = _narrative_context_inference_provider(provider_runtime.settings)
    try:
        suggestion = infer_narrative_context(
            document_id=document_id,
            document_name=str(frozen["name"]),
            content=str(frozen["content"]),
            provider=provider,
        )
    except NarrativeContextInferenceInputError:
        raise HTTPException(
            422,
            detail={
                "code": "context_inference_input_invalid",
                "message": "文档内容为空或无法在安全上限内分析",
            },
        ) from None
    except NarrativeContextInferenceOutputError:
        raise HTTPException(
            502,
            detail={
                "code": "context_inference_invalid_output",
                "message": "模型返回的建议缺少有效结构或原文证据，请重试或手动设置",
            },
        ) from None
    except ProviderError as exc:
        raise _narrative_context_inference_provider_error(exc) from None

    evidence_payload = [
        {
            **span.model_dump(mode="json"),
            "supported_fields": support["supported_fields"],
        }
        for span, support in zip(
            suggestion.evidence, suggestion.evidence_support, strict=True
        )
    ]

    # Phase 3 obtains locks only after the provider call and revalidates every
    # frozen identity before one atomic role/context write.
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        current = db.scalar(
            select(DocumentRow)
            .where(
                DocumentRow.id == document_id,
                DocumentRow.project_id == project_id,
                DocumentRow.active.is_(True),
            )
            .with_for_update()
        )
        if (
            current is None
            or current.version != frozen["version"]
            or current.name != frozen["name"]
            or document_content_sha256(current.content) != frozen["content_sha256"]
        ):
            raise HTTPException(
                409,
                detail={
                    "code": "context_inference_document_changed",
                    "message": "模型分析期间文档已更新，本次建议未保存，请重新识别",
                },
            )
        latest = latest_context_revisions(db, [document_id]).get(document_id)
        actual_revision = latest.revision if latest is not None else 0
        if payload.expected_revision != actual_revision:
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "模型分析期间叙事上下文已更新，本次建议未保存",
                    "actual_revision": actual_revision,
                },
            )
        if provider_runtime.config_id is not None:
            provider_config = db.get(
                AccountProviderConfigRow, provider_runtime.config_id
            )
            if (
                provider_config is None
                or provider_config.user_id != context.user_id
                or provider_config.state not in {"usable", "superseded"}
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "context_inference_provider_changed",
                        "message": "模型分析期间账户密钥已删除，本次建议未保存",
                    },
                )
        legacy = db.get(DocumentContextRow, document_id)
        if legacy is None:
            legacy = DocumentContextRow(
                document_id=document_id,
                document_role=suggestion.document_role,
                story_scope=DEFAULT_STORY_SCOPE,
            )
            db.add(legacy)
        else:
            legacy.document_role = suggestion.document_role
        try:
            row = add_context_revision(
                db,
                project_id=project_id,
                document_id=document_id,
                document_role=suggestion.document_role,
                resolution_state="inferred",
                publication_status=suggestion.publication_status,
                scope=suggestion.scope,
                origin="model_inferred",
                created_by_user_id=context.user_id,
                expected_revision=payload.expected_revision,
                inference_confidence=suggestion.confidence,
                inference_reasoning=suggestion.reasoning,
                inference_evidence=evidence_payload,
                inference_usage=suggestion.usage,
                inference_provider_config_id=provider_runtime.config_id,
                inference_provider_identity=provider_runtime.identity,
            )
            db.commit()
        except NarrativeContextRevisionConflict as exc:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "模型分析期间叙事上下文已更新，本次建议未保存",
                    "actual_revision": exc.actual_revision,
                },
            ) from None
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "模型分析期间叙事上下文已更新，本次建议未保存",
                },
            ) from None
        return {
            "document_id": document_id,
            "document_role": suggestion.document_role,
            "suggestion": serialize_narrative_context_revision(row),
            "usage": suggestion.usage,
        }


@app.post(
    "/api/v1/projects/{project_id}/documents/{document_id}/narrative-context/revisions",
    status_code=201,
)
def create_document_narrative_context_revision(
    project_id: str,
    document_id: str,
    payload: NarrativeContextRevisionInput,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        document = db.scalar(
            select(DocumentRow).where(
                DocumentRow.id == document_id,
                DocumentRow.project_id == project_id,
            )
        )
        if document is None:
            raise HTTPException(404, "文档不存在")
        if payload.require_active and not document.active:
            raise HTTPException(
                409,
                detail={
                    "code": "document_revision_inactive",
                    "message": "此版本已不是活动文稿，仍可查阅，但不能从本次导入核对修改资料身份。",
                },
            )
        legacy = db.get(DocumentContextRow, document_id)
        current_role = legacy.document_role if legacy else DEFAULT_DOCUMENT_ROLE
        role = (
            payload.document_role
            or current_role
        )
        if document.active and role == "chapter" and payload.publication_status == "published":
            latest = latest_context_revisions(db, [document_id]).get(document_id)
            already_published = (
                current_role == "chapter"
                and latest is not None
                and latest.resolution_state == "confirmed"
                and latest.publication_status == "published"
            )
            if not already_published and (
                document.version > 1
                or _has_draft_or_review_history(db, [document_id])
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "chapter_publish_endpoint_required",
                        "message": "待审章节转为已发布历史须由作者使用发布操作确认",
                    },
                )
        try:
            if legacy is None:
                legacy = DocumentContextRow(
                    document_id=document_id,
                    document_role=role,
                    story_scope=DEFAULT_STORY_SCOPE,
                )
                db.add(legacy)
            else:
                legacy.document_role = role
            row = add_context_revision(
                db,
                project_id=project_id,
                document_id=document_id,
                document_role=role,
                resolution_state=payload.resolution_state,
                publication_status=payload.publication_status,
                scope=payload.scope,
                origin="explicit",
                created_by_user_id=context.user_id,
                expected_revision=payload.expected_revision,
            )
            db.commit()
        except NarrativeContextRevisionConflict as exc:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "叙事上下文已被更新，请刷新后重试",
                    "actual_revision": exc.actual_revision,
                },
            ) from None
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "叙事上下文已被更新，请刷新后重试",
                },
            ) from None
        return {
            **serialize_narrative_context_revision(row),
            "document_role": role,
        }


@app.get("/api/v1/projects/{project_id}/documents/{document_id}/publication-review-status")
def get_publication_review_status(
    project_id: str,
    document_id: str,
    response: Response,
    document_version: Annotated[int, Query(ge=1)],
    context_revision: Annotated[int, Query(ge=1)],
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    from .publish_review_status import (
        PublicationReviewContextChanged, PublicationReviewDocumentMissing, publication_review_status,
    )

    headers = {"Cache-Control": "private, no-store"}
    response.headers.update(headers)
    with SessionLocal() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN")
        project = db.scalar(select(ProjectRow.id).where(
            ProjectRow.id == project_id, ProjectRow.workspace_id == context.workspace_id,
        ).with_for_update(read=True))
        if project is None:
            raise HTTPException(404, "项目不存在", headers=headers)
        try:
            return publication_review_status(db, project_id=project_id, document_id=document_id,
                document_version=document_version, context_revision=context_revision)
        except PublicationReviewDocumentMissing:
            raise HTTPException(404, "文档不存在", headers=headers) from None
        except PublicationReviewContextChanged:
            raise HTTPException(409, detail={"code": "publication_review_status_changed",
                "message": "当前章节版本或资料身份已变化，请重新核对。"}, headers=headers) from None


@app.post(
    "/api/v1/projects/{project_id}/documents/{document_id}/publish",
    status_code=201,
)
def publish_chapter(
    project_id: str,
    document_id: str,
    payload: PublishChapterIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Publish one confirmed active draft only on an explicit author request."""
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        document = db.scalar(
            select(DocumentRow)
            .where(
                DocumentRow.id == document_id,
                DocumentRow.project_id == project_id,
            )
            .with_for_update()
        )
        if document is None:
            raise HTTPException(404, "文档不存在")
        if not document.active:
            raise HTTPException(
                409,
                detail={
                    "code": "document_not_active",
                    "message": "文档已有更新版本，请刷新后选择当前活动版本",
                },
            )
        if document.version != payload.expected_document_version:
            raise HTTPException(
                409,
                detail={
                    "code": "document_version_conflict",
                    "message": "文档版本已变化，请刷新后重新确认发布",
                    "actual_version": document.version,
                },
            )
        legacy = db.get(DocumentContextRow, document_id)
        role = legacy.document_role if legacy else DEFAULT_DOCUMENT_ROLE
        if role != "chapter":
            raise HTTPException(
                409,
                detail={
                    "code": "document_not_publishable",
                    "message": "只有剧情章节可通过此入口发布",
                },
            )
        latest = latest_context_revisions(db, [document_id]).get(document_id)
        if latest is not None and (
            latest.resolution_state == "confirmed"
            and latest.publication_status == "published"
        ):
            raise HTTPException(
                409,
                detail={
                    "code": "chapter_already_published",
                    "message": "章节已发布，请刷新查看最新状态",
                },
            )
        actual_revision = latest.revision if latest is not None else 0
        if actual_revision != payload.expected_revision:
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "章节上下文已变化，请刷新后重新确认发布",
                    "actual_revision": actual_revision,
                },
            )
        if latest is None or latest.resolution_state != "confirmed":
            raise HTTPException(
                409,
                detail={
                    "code": "chapter_context_unconfirmed",
                    "message": "请先确认章节资料身份，再决定是否发布",
                },
            )
        if latest.publication_status not in {"draft", "in_review"}:
            raise HTTPException(
                409,
                detail={
                    "code": "chapter_not_draft_or_in_review",
                    "message": "只有草稿或审阅中章节可手动发布",
                },
            )
        try:
            row = add_context_revision(
                db,
                project_id=project_id,
                document_id=document_id,
                document_role="chapter",
                resolution_state="confirmed",
                publication_status="published",
                scope=latest.scope_payload,
                origin="explicit",
                created_by_user_id=context.user_id,
                expected_revision=payload.expected_revision,
            )
            db.commit()
        except NarrativeContextRevisionConflict as exc:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "章节上下文已变化，请刷新后重新确认发布",
                    "actual_revision": exc.actual_revision,
                },
            ) from None
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "narrative_context_revision_conflict",
                    "message": "章节上下文已变化，请刷新后重新确认发布",
                },
            ) from None
        return {
            **serialize_narrative_context_revision(row),
            "document_role": "chapter",
            "document_version": document.version,
        }


@app.post("/api/v1/projects/{project_id}/documents/text", status_code=201)
def create_text_document(
    project_id: str,
    payload: TextDocumentIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    if not payload.name.lower().endswith((".md", ".txt", ".json")):
        raise HTTPException(415, "名称必须以 .md、.txt 或 .json 结尾")
    if len(payload.content.encode("utf-8")) > settings.max_upload_bytes:
        raise HTTPException(413, "文本超过上传限制")
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        # Share the project lock with analysis-run selection so an upload
        # cannot introduce formal context between its guard and snapshot.
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        version, superseded, document_role, story_scope, logical_name, target_version = prepare_document_version(
            db,
            project_id,
            payload.name,
            payload.replace_document_id,
            payload.document_role,
            payload.story_scope,
        )
        _reject_replacement_publish_bypass(
            resolved_role=document_role,
            narrative_context=payload.narrative_context,
            version=version,
        )
        metadata = import_metadata(filename=payload.name, logical_name=logical_name,
                                   replaces_document_id=payload.replace_document_id,
                                   replaces_document_version=target_version)
        row = DocumentRow(project_id=project_id, name=logical_name, content=payload.content, version=version)
        try:
            db.add(row)
            db.flush()
            add_document_review_format(db, row, uploaded_format=metadata["uploaded_format"])
            db.add(
                DocumentContextRow(
                    document_id=row.id,
                    document_role=document_role,
                    story_scope=story_scope,
                )
            )
            add_initial_narrative_context(
                db,
                project_id=project_id,
                document_id=row.id,
                document_role=document_role,
                narrative_context=payload.narrative_context,
                user_id=context.user_id,
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "document_version_conflict",
                    "message": "同名文档版本正在被更新，请刷新后重试",
                },
            ) from None
        return {**serialize_document(row, db=db), "superseded_document_ids": superseded,
                **upload_response_fields(metadata, source="current_request")}


_STORY_SAMPLE_PUBLIC_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_STORY_SAMPLE_PRIVATE_HEADERS = {"Cache-Control": "private, no-store"}


def _story_sample_unavailable() -> HTTPException:
    return HTTPException(503, detail={
        "code": "story_sample_unavailable", "message": "这份公开样例文稿暂不可用，请稍后再试。",
    }, headers=_STORY_SAMPLE_PUBLIC_HEADERS)


@app.get(FOGGY_FERRY_PATH)
def get_foggy_ferry_sample(response: Response) -> dict:
    response.headers.update(_STORY_SAMPLE_PUBLIC_HEADERS)
    return foggy_ferry_info()


@app.get(FOGGY_FERRY_PATH + "/files/{file_key}")
def download_foggy_ferry_sample(file_key: str) -> Response:
    asset = foggy_ferry_file(file_key)
    if asset is None:
        raise HTTPException(404, "没有这份公开样例文稿", headers=_STORY_SAMPLE_PUBLIC_HEADERS)
    try:
        data = asset.read()
    except StorySampleUnavailable:
        raise _story_sample_unavailable() from None
    return Response(
        data, media_type="text/markdown",
        headers={**_STORY_SAMPLE_PUBLIC_HEADERS, "Content-Disposition": asset.attachment_header()},
    )


class StorySampleCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


@app.post(FOGGY_FERRY_PATH + "/projects", status_code=201)
def create_foggy_ferry_project(
    response: Response,
    payload: StorySampleCreateIn | None = None,
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    del payload
    response.headers.update(_STORY_SAMPLE_PRIVATE_HEADERS)
    if context.anonymous:
        raise HTTPException(401, "请先登录后创建自己的样例", headers=_STORY_SAMPLE_PRIVATE_HEADERS)
    try:
        operation_key = _normalize_idempotency_key(idempotency_key_header)
    except HTTPException as exc:
        raise HTTPException(422, exc.detail, headers=_STORY_SAMPLE_PRIVATE_HEADERS) from None
    if operation_key is None:
        raise HTTPException(422, "创建样例须提供 Idempotency-Key", headers=_STORY_SAMPLE_PRIVATE_HEADERS)
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        try:
            return create_foggy_ferry_copy(
                db, workspace_id=context.workspace_id, user_id=context.user_id, operation_key=operation_key,
            )
        except StorySampleUnavailable:
            raise _story_sample_unavailable() from None
        except (StorySampleOperationConflict, IntegrityError):
            raise HTTPException(409, detail={
                "code": "story_sample_operation_conflict",
                "message": "暂不能核对这次样例创建，请先回作品列表查看，避免重复创建。",
            }, headers=_STORY_SAMPLE_PRIVATE_HEADERS) from None


@app.post("/api/v1/demo", status_code=201)
def create_demo(
    context: AuthContext = Depends(require_csrf),
) -> dict:
    data_dir = Path(__file__).resolve().parents[1] / "data" / "demo-natural"
    files = [
        (data_dir / "world.md", DocumentRole.canon),
        (data_dir / "chapter-01.md", DocumentRole.chapter),
    ]
    if not all(path.exists() for path, _ in files):
        raise HTTPException(500, "演示数据缺失")
    with SessionLocal() as db:
        project = ProjectRow(
            workspace_id=context.workspace_id,
            name="潮汐之门 · 自然文本体验",
            name_sort_key=project_name_sort_key("潮汐之门 · 自然文本体验"),
            description="无需 API Key 的中文自然文本基线",
        )
        db.add(project); db.flush()
        for path, role in files:
            document = DocumentRow(project_id=project.id, name=path.name, content=path.read_text(encoding="utf-8"))
            db.add(document)
            db.flush()
            db.add(
                DocumentContextRow(
                    document_id=document.id,
                    document_role=role.value,
                    story_scope=DEFAULT_STORY_SCOPE,
                )
            )
            add_initial_narrative_context(
                db,
                project_id=project.id,
                document_id=document.id,
                document_role=role.value,
                narrative_context=None,
                user_id=context.user_id,
            )
        db.commit()
        return {"id": project.id, "name": project.name, "document_count": len(files)}


@app.post("/api/v1/demo/advanced", status_code=201)
def create_advanced_demo(
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Create the original multi-document acceptance scenario."""
    data_dir = Path(__file__).resolve().parents[1] / "data" / "advanced"
    files = [
        (data_dir / "world.md", DocumentRole.canon),
        (data_dir / "chapter-01.md", DocumentRole.chapter),
        (data_dir / "chapter-02.md", DocumentRole.chapter),
    ]
    if not all(path.exists() for path, _ in files):
        raise HTTPException(500, "复杂演示数据缺失")
    with SessionLocal() as db:
        project = ProjectRow(
            workspace_id=context.workspace_id,
            name="静默海域 · 复杂多章节验收",
            name_sort_key=project_name_sort_key("静默海域 · 复杂多章节验收"),
            description="原创三文档场景，覆盖时间、地点、知识、物品与世界规则",
        )
        db.add(project); db.flush()
        for path, role in files:
            document = DocumentRow(project_id=project.id, name=path.name, content=path.read_text(encoding="utf-8"))
            db.add(document)
            db.flush()
            db.add(
                DocumentContextRow(
                    document_id=document.id,
                    document_role=role.value,
                    story_scope=DEFAULT_STORY_SCOPE,
                )
            )
            add_initial_narrative_context(
                db,
                project_id=project.id,
                document_id=document.id,
                document_role=role.value,
                narrative_context=None,
                user_id=context.user_id,
            )
        db.commit()
        return {"id": project.id, "name": project.name, "document_count": len(files)}


@app.post("/api/v1/projects/{project_id}/documents", status_code=201)
async def upload_document(
    project_id: str,
    file: UploadFile = File(...),
    replace_document_id: str | None = Form(None),
    document_role: DocumentRole | None = Form(None),
    story_scope: str | None = Form(
        None,
        min_length=1,
        max_length=80,
        pattern=r"^[A-Za-z0-9_\-\u4e00-\u9fff]+$",
    ),
    narrative_context: str | None = Form(None, max_length=8_000),
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    upload_key = _normalize_idempotency_key(idempotency_key)
    parsed_narrative_context = parse_multipart_narrative_context(
        narrative_context
    )
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "文件超过上传限制")
    if not file.filename or not file.filename.lower().endswith((".md", ".txt", ".json", ".docx")):
        raise HTTPException(415, "仅支持 Markdown、TXT、JSON 与标准 DOCX")
    request_hash = upload_request_sha256(
        filename=file.filename, data=data, replace_document_id=replace_document_id,
        document_role=document_role.value if document_role is not None else None,
        story_scope=story_scope, narrative_context=narrative_context,
    ) if upload_key is not None else None
    if file.filename.lower().endswith(".docx"):
        try:
            content = extract_docx_text(data, max_text_bytes=settings.max_upload_bytes)
        except DocxImportError as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
    else:
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(400, "Markdown、TXT 与 JSON 文件必须为 UTF-8 编码") from None
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        receipt = find_upload_receipt(db, project_id, upload_key)
        if receipt is not None:
            original, original_superseded = replay_upload_receipt(db, receipt, request_hash)
            return {
                **serialize_document(original, db=db),
                "superseded_document_ids": original_superseded, "deduplicated": True,
                **replay_upload_fields(db, receipt, original, filename=file.filename,
                                       replace_document_id=replace_document_id),
            }
        version, superseded, resolved_role, resolved_scope, logical_name, target_version = prepare_document_version(
            db,
            project_id,
            file.filename,
            replace_document_id,
            document_role,
            story_scope,
        )
        _reject_replacement_publish_bypass(
            resolved_role=resolved_role,
            narrative_context=parsed_narrative_context,
            version=version,
        )
        metadata = import_metadata(filename=file.filename, logical_name=logical_name,
                                   replaces_document_id=replace_document_id,
                                   replaces_document_version=target_version)
        row = DocumentRow(project_id=project_id, name=logical_name, content=content, version=version)
        try:
            db.add(row)
            db.flush()
            add_document_review_format(db, row, uploaded_format=metadata["uploaded_format"])
            db.add(
                DocumentContextRow(
                    document_id=row.id,
                    document_role=resolved_role,
                    story_scope=resolved_scope,
                )
            )
            add_initial_narrative_context(
                db,
                project_id=project_id,
                document_id=row.id,
                document_role=resolved_role,
                narrative_context=parsed_narrative_context,
                user_id=context.user_id,
            )
            if upload_key is not None:
                db.add(DocumentUploadReceiptRow(
                    project_id=project_id, idempotency_key=upload_key,
                    request_sha256=request_hash, document_id=row.id,
                    superseded_document_ids=list(superseded),
                    import_metadata=metadata,
                ))
            db.commit()
        except IntegrityError:
            db.rollback()
            # The unique receipt key is authoritative if a concurrent sender
            # won. Failed transaction changes (including active versions and
            # context rows) have all rolled back before reading the winner.
            winner = find_upload_receipt(db, project_id, upload_key)
            if winner is not None:
                original, original_superseded = replay_upload_receipt(db, winner, request_hash)
                return {
                    **serialize_document(original, db=db),
                    "superseded_document_ids": original_superseded, "deduplicated": True,
                    **replay_upload_fields(db, winner, original, filename=file.filename,
                                           replace_document_id=replace_document_id),
                }
            raise HTTPException(
                409,
                detail={
                    "code": "document_version_conflict",
                    "message": "同名文档版本正在被更新，请刷新后重试",
                },
            ) from None
        result = {**serialize_document(row, db=db), "superseded_document_ids": superseded,
                  **upload_response_fields(metadata, source="stored_receipt" if upload_key else "current_request")}
        if upload_key is not None:
            result["deduplicated"] = False
        return result


@app.get("/api/v1/projects/{project_id}/character-trait-axes")
def list_character_trait_axes(
    project_id: str,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    trait_type: Literal[
        "core_personality", "value", "behavior_boundary", "all"
    ] = "core_personality",
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        conditions = [CharacterTraitAxisRow.project_id == project_id]
        if trait_type != "all":
            conditions.append(CharacterTraitAxisRow.trait_type == trait_type)
        total = db.scalar(
            select(func.count()).select_from(CharacterTraitAxisRow).where(*conditions)
        ) or 0
        rows = list(
            db.scalars(
                select(CharacterTraitAxisRow)
                .where(*conditions)
                .order_by(CharacterTraitAxisRow.created_at, CharacterTraitAxisRow.id)
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return {
            "items": [serialize_character_trait_axis(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }


@app.get("/api/v1/projects/{project_id}/character-trait-axes/{axis_id}")
def get_character_trait_axis(
    project_id: str,
    axis_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        axis = db.scalar(
            select(CharacterTraitAxisRow)
            .join(ProjectRow, ProjectRow.id == CharacterTraitAxisRow.project_id)
            .where(
                CharacterTraitAxisRow.id == axis_id,
                CharacterTraitAxisRow.project_id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
        )
        if axis is None:
            raise HTTPException(404, "比较轴不存在")
        return serialize_character_trait_axis(axis)


def _normalized_axis_proposition(value: str) -> tuple[str, str]:
    text = " ".join(value.split())
    if not 1 <= len(text) <= 200 or not _safe_axis_author_text(text):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_text_unsafe",
                "message": "比较轴正向命题为空、过长、含敏感格式或不适合模型上下文",
            },
        )
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def _new_axis_object_scope(
    payload: CharacterTraitAxisCreateIn,
) -> tuple[str | None, str | None, str | None]:
    """Require the author to name both the object and situation on new axes."""

    if payload.trait_type == "core_personality":
        if payload.comparison_key is not None or payload.applicability_scope is not None:
            raise HTTPException(
                422,
                detail={
                    "code": "character_trait_axis_object_scope_not_applicable",
                    "message": "核心性格比较轴不接受对象或情境字段",
                },
            )
        return None, None, None
    if (
        payload.positive_proposition is None
        or payload.comparison_key is None
        or payload.applicability_scope is None
    ):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_object_scope_required",
                "message": "价值观或行为边界比较轴须由作者填写正向命题、对象键和适用情境",
            },
        )
    try:
        key = _validated_comparison_key(
            payload.comparison_key, trait_type=payload.trait_type
        )
    except ValueError:
        key = None
    scope = " ".join(payload.applicability_scope.split())
    if (
        key is None
        or not _safe_axis_author_text(key)
        or not scope
        or not _safe_axis_author_text(scope)
    ):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_object_scope_invalid",
                "message": "比较对象键或适用情境无效",
            },
        )
    return key, scope, hashlib.sha256(scope.encode("utf-8")).hexdigest()


@app.post(
    "/api/v1/projects/{project_id}/character-trait-axes/{axis_id}/positive-proposition"
)
def set_character_trait_axis_positive_proposition(
    project_id: str,
    axis_id: str,
    payload: CharacterTraitAxisPropositionIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    proposition, digest = _normalized_axis_proposition(payload.positive_proposition)
    with SessionLocal() as db:
        axis = db.scalar(
            select(CharacterTraitAxisRow)
            .join(ProjectRow, ProjectRow.id == CharacterTraitAxisRow.project_id)
            .where(
                CharacterTraitAxisRow.id == axis_id,
                CharacterTraitAxisRow.project_id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if axis is None:
            raise HTTPException(404, "比较轴不存在")
        if axis.trait_type != "core_personality":
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_proposition_immutable",
                    "message": "价值观或行为边界比较轴的正向命题在创建时已经确定",
                },
            )
        if axis.version != payload.expected_axis_version:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_version_conflict",
                    "message": "比较轴版本已变化，请刷新后重试",
                },
            )
        if axis.positive_proposition is not None or (
            axis.positive_proposition_sha256 is not None
        ):
            if (
                axis.positive_proposition == proposition
                and axis.positive_proposition_sha256 == digest
                and axis.positive_proposition_authored_at is not None
            ):
                return serialize_character_trait_axis(axis)
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_proposition_conflict",
                    "message": "比较轴正向命题已确定且不可修改，请刷新后核对",
                },
            )
        changed = db.execute(
            update(CharacterTraitAxisRow)
            .where(
                CharacterTraitAxisRow.id == axis_id,
                CharacterTraitAxisRow.project_id == project_id,
                CharacterTraitAxisRow.positive_proposition.is_(None),
                CharacterTraitAxisRow.positive_proposition_sha256.is_(None),
                CharacterTraitAxisRow.positive_proposition_authored_at.is_(None),
                CharacterTraitAxisRow.positive_proposition_authored_by_user_id.is_(None),
            )
            .values(
                positive_proposition=proposition,
                positive_proposition_sha256=digest,
                positive_proposition_authored_by_user_id=context.user_id,
                positive_proposition_authored_at=utc_now_naive(),
            )
        ).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_proposition_conflict",
                    "message": "比较轴正向命题已发生变化，请刷新后核对",
                },
            )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "比较轴正向命题已发生变化") from None
        db.refresh(axis)
        return serialize_character_trait_axis(axis)


@app.post("/api/v1/projects/{project_id}/character-trait-axes", status_code=201)
def create_character_trait_axis(
    project_id: str,
    payload: CharacterTraitAxisCreateIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    display_name = " ".join(payload.display_name.split())
    definition = " ".join(payload.definition.split())
    positive_proposition, positive_hash = (
        _normalized_axis_proposition(payload.positive_proposition)
        if payload.positive_proposition is not None else (None, None)
    )
    comparison_key, applicability_scope, applicability_scope_hash = (
        _new_axis_object_scope(payload)
    )
    if not _safe_axis_author_text(display_name) or not _safe_axis_author_text(
        definition
    ):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_text_unsafe",
                "message": "比较轴名称或定义为空、含敏感格式或不适合模型上下文",
            },
        )
    with SessionLocal() as db:
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        definition_sha256 = hashlib.sha256(definition.encode("utf-8")).hexdigest()
        identity_conditions = [
            CharacterTraitAxisRow.project_id == project_id,
            CharacterTraitAxisRow.trait_type == payload.trait_type,
            CharacterTraitAxisRow.definition_sha256 == definition_sha256,
        ]
        if payload.trait_type != "core_personality":
            identity_conditions.extend((
                CharacterTraitAxisRow.comparison_key == comparison_key,
                CharacterTraitAxisRow.applicability_scope_sha256
                == applicability_scope_hash,
            ))
        existing = db.scalar(
            select(CharacterTraitAxisRow).where(*identity_conditions)
        )
        if existing is not None:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_duplicate",
                    "message": (
                        "相同定义的比较轴已存在，请从轴列表选择"
                        if payload.trait_type == "core_personality"
                        else "相同定义、对象和适用情境的比较轴已存在，请从轴列表选择"
                    ),
                    "existing_axis_id": existing.id,
                },
            )
        axis = CharacterTraitAxisRow(
            project_id=project_id,
            trait_type=payload.trait_type,
            version=1,
            display_name=display_name,
            definition=definition,
            definition_sha256=definition_sha256,
            comparison_key=comparison_key,
            applicability_scope=applicability_scope,
            applicability_scope_sha256=applicability_scope_hash,
            positive_proposition=positive_proposition,
            positive_proposition_sha256=positive_hash,
            positive_proposition_authored_by_user_id=(
                context.user_id if positive_proposition is not None else None
            ),
            positive_proposition_authored_at=(
                utc_now_naive() if positive_proposition is not None else None
            ),
            created_by_user_id=context.user_id,
        )
        db.add(axis)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_duplicate",
                    "message": "相同定义的比较轴已存在，请刷新列表",
                },
            ) from None
        return serialize_character_trait_axis(axis)


def _candidate_in_workspace(
    db,
    *,
    project_id: str,
    candidate_id: str,
    character_key: str,
    workspace_id: str,
    for_update: bool = False,
) -> CharacterTraitCandidateRow | None:
    statement = (
        select(CharacterTraitCandidateRow)
        .join(ProjectRow, ProjectRow.id == CharacterTraitCandidateRow.project_id)
        .where(
            CharacterTraitCandidateRow.id == candidate_id,
            CharacterTraitCandidateRow.project_id == project_id,
            CharacterTraitCandidateRow.character_key == character_key,
            ProjectRow.workspace_id == workspace_id,
        )
    )
    if for_update:
        statement = statement.with_for_update()
    return db.scalar(statement)


def _release_ranges_overlap(
    first: CharacterTraitCandidateRow, second: CharacterTraitCandidateRow
) -> bool:
    first_start = first.valid_from_release_ordinal or 0
    second_start = second.valid_from_release_ordinal or 0
    first_end = (
        first.valid_until_release_ordinal
        if first.valid_until_release_ordinal is not None
        else 2_147_483_647
    )
    second_end = (
        second.valid_until_release_ordinal
        if second.valid_until_release_ordinal is not None
        else 2_147_483_647
    )
    return max(first_start, second_start) <= min(first_end, second_end)


def _confirmation_trait_identity_matches(
    first: CharacterTraitCandidateRow,
    second: CharacterTraitCandidateRow,
    *,
    intended_axis_id: str | None = None,
) -> bool:
    if first.trait_type in {"core_personality", "value", "behavior_boundary"}:
        first_axis_id = intended_axis_id or first.approved_axis_id
        second_axis_id = second.approved_axis_id
        if first_axis_id is not None or second_axis_id is not None:
            # An approved author axis is never inferred from a raw model label.
            # This also lets distinct situation-scoped axes share an object.
            return (
                first_axis_id is not None
                and second_axis_id is not None
                and first_axis_id == second_axis_id
            )
    if first.trait_type in _OBJECT_BEARING_TRAIT_DIMENSIONS:
        try:
            first_key = _validated_comparison_key(
                first.comparison_key, trait_type=first.trait_type
            )
            second_key = _validated_comparison_key(
                second.comparison_key, trait_type=second.trait_type
            )
        except ValueError:
            first_key = second_key = None
        if first_key is not None and second_key is not None:
            return first_key == second_key and (
                first.trait_type == "preference"
                or stable_trait_identity(first.trait_type, first.trait_key)
                == stable_trait_identity(second.trait_type, second.trait_key)
            )
    # Historical candidates have no stored object identity. Preserve their
    # conservative label matching rather than inferring one from value text.
    return trait_keys_compatible(
        dimension=first.trait_type,
        baseline_key=second.trait_key,
        observation_key=first.trait_key,
    )


def _exact_scoped_axis_legacy_collision(
    first: CharacterTraitCandidateRow,
    second: CharacterTraitCandidateRow,
    *,
    intended_axis_id: str | None,
) -> bool:
    """An author axis cannot silently coexist with an unbound identical trait."""

    if (
        first.project_id != second.project_id
        or first.character_key != second.character_key
        or first.trait_type != second.trait_type
        or first.trait_type not in {"value", "behavior_boundary"}
        or bool(intended_axis_id or first.approved_axis_id)
        == bool(second.approved_axis_id)
    ):
        return False
    try:
        first_key = _validated_comparison_key(
            first.comparison_key, trait_type=first.trait_type
        )
        second_key = _validated_comparison_key(
            second.comparison_key, trait_type=second.trait_type
        )
    except ValueError:
        first_key = second_key = None
    same_trait = (
        stable_trait_identity(first.trait_type, first.trait_key)
        == stable_trait_identity(second.trait_type, second.trait_key)
    )
    if first_key is not None and second_key is not None:
        # A canonical object can have several model-authored labels. Leaving
        # the old unbound row active would let it bypass the authored scope.
        return first_key == second_key
    # Old confirmed rows may predate persisted object keys. An identical raw
    # trait label is ambiguous until the author explicitly retires or replaces
    # that row; it cannot silently become a second active baseline.
    return same_trait


def _verify_confirmed_axis_peer(db, peer: CharacterTraitCandidateRow, axis: CharacterTraitAxisRow) -> None:
    """Do not let a damaged same-axis row bypass author conflict checks."""

    try:
        _verify_reused_review_chain(db, peer)
        if (
            peer.review_state != "confirmed"
            or peer.approved_axis_id != axis.id
            or peer.approved_axis_version != axis.version
            or (
                peer.axis_alignment in {"same", "opposite"}
                and peer.axis_positive_proposition_sha256
                != axis.positive_proposition_sha256
            )
        ):
            raise ValueError("same-axis peer identity is invalid")
    except ValueError:
        raise HTTPException(
            409,
            detail={
                "code": "character_trait_review_integrity_invalid",
                "message": "同轴既有角色特征审核记录无法核对，不能继续确认方向",
            },
        ) from None


def _requires_legacy_preference_supersession(
    candidate: CharacterTraitCandidateRow, confirmed: CharacterTraitCandidateRow
) -> bool:
    if candidate.trait_type != "preference" or confirmed.comparison_key is not None:
        return False
    try:
        return (
            _validated_comparison_key(candidate.comparison_key, trait_type="preference")
            is not None
        )
    except ValueError:
        return False


def _character_primary_chunk_coverage(stage: dict) -> str:
    """Validate additive primary-extraction counters before claiming full coverage."""

    if "counts" not in stage:
        return "legacy"
    counts = stage["counts"]
    if not isinstance(counts, dict):
        return "unknown"
    new_keys = (
        "model_called_chunks", "model_completed_chunks",
        "model_uncalled_chunks", "model_incomplete_chunks",
    )
    has_new_counts = any(key in counts for key in new_keys)
    old_keys = ("planned_chunks", "processed_chunks")
    if not has_new_counts and not any(key in counts for key in old_keys):
        return "legacy"
    required = (*old_keys, *new_keys) if has_new_counts else old_keys
    if any(type(counts.get(key)) is not int for key in required):
        return "unknown"
    if any(not 0 <= counts[key] <= 1_000_000 for key in required):
        return "unknown"
    planned = counts["planned_chunks"]
    processed = counts["processed_chunks"]
    if planned == 0:
        return "unknown"
    if processed > planned:
        return "unknown"
    if not has_new_counts:
        return "partial" if processed < planned else "legacy"
    called = counts["model_called_chunks"]
    completed = counts["model_completed_chunks"]
    if not (
        completed <= called <= processed
        and counts["model_uncalled_chunks"] == planned - called
        and counts["model_incomplete_chunks"] == planned - completed
    ):
        return "unknown"
    return "partial" if completed < planned else "complete"


def _character_coverage_for_run(
    db, run: AnalysisRunRow | None, *, empty_roster: bool = False,
    include_build_diagnostics: bool = False,
) -> dict:
    diagnostic = db.get(AnalysisDiagnosticRow, run.id) if run is not None else None
    payload = diagnostic.payload if diagnostic and isinstance(diagnostic.payload, dict) else {}
    stage = payload.get("character_consistency")
    if isinstance(stage, dict):
        coverage, detail = _character_stage_coverage(stage)
    else:
        coverage, detail = "unknown", "该次分析没有可核对的角色一致性执行记录" if run else None
    result = {"model_coverage": coverage, "coverage_detail": detail, "baseline_empty_reason": None}
    if (
        include_build_diagnostics and run is not None
        and run.status == "completed" and run.batch_mode == "baseline_build"
        and coverage != "full" and isinstance(stage, dict)
    ):
        build_diagnostics = _character_build_diagnostics(stage)
        if build_diagnostics is not None:
            result["build_diagnostics"] = build_diagnostics
    if not empty_roster or run is None:
        return result
    reason = (
        _baseline_empty_reason(stage)
        if isinstance(stage, dict) and run.batch_mode == "baseline_build" else "unknown"
    )
    result["baseline_empty_reason"] = reason
    if reason == "evidence_unconfirmed":
        counts = stage["reason_counts"]
        rejected = counts["scope_review_reviewer_rejected"]
        # Only expose validated categories, with no source text or attribution to any one proposal.
        checks = []
        for slot in (
            "actor", "actuality", "statement_relation", "label_relation",
            "object_relation", "polarity_relation", "level_supported",
        ):
            count = counts.get(f"scope_review_negative_{slot}")
            if type(count) is int and 0 < count <= rejected:
                checks.append(slot)
        if checks:
            result["baseline_evidence_checks"] = checks
    return result


def _character_build_diagnostics(stage: dict) -> dict | None:
    """Project only this run's assessed build diagnostics, not candidate causes."""
    if stage.get("snapshot_bound") is not True or stage.get("outcome") not in (
        "completed", "partial", "degraded", "skipped",
    ):
        return None
    primary = _character_primary_chunk_coverage(stage)
    if primary == "unknown":
        return None
    counts = stage.get("counts")
    reasons = stage.get("reason_counts")
    reason_code = stage.get("reason_code")
    items: list[dict] = []

    def validated_count(key: str) -> int | None:
        count = reasons.get(key) if isinstance(reasons, dict) else None
        return count if type(count) is int and 0 < count <= 1_000_000 else None

    for code, key in (
        ("object_evidence_unverified", "key_object_support"),
        ("evidence_review_unconfirmed", "scope_review_reviewer_rejected"),
        ("chunk_limit_reached", "chunk_limit"),
    ):
        if (count := validated_count(key)) is not None:
            items.append({"code": code, "count": count})

    for code, keys in (
        ("budget_limited", ("stage_token_budget", "baseline_coverage_token_budget", "token_budget")),
        ("provider_configuration", ("not_configured", "unauthorized", "forbidden")),
        ("provider_unavailable", ("upstream_5xx", "rate_limit", "connect_timeout", "read_timeout", "transport")),
    ):
        # The allowed signals can overlap. Do not report a sum as a count of
        # failed chunks, underlying causes, or provider requests.
        if (code == "budget_limited" and reason_code == "run_token_budget") or any(
            validated_count(key) is not None for key in keys
        ):
            items.append({"code": code})

    if stage.get("outcome") == "skipped" and reason_code == "no_eligible_frozen_documents":
        items.append({"code": "no_eligible_sources"})
    if stage.get("outcome") == "degraded" and reason_code in (
        "model_stage_unavailable", "internal_failure",
    ):
        items.append({"code": "execution_incomplete"})

    result: dict = {"reasons": items}
    if primary in ("complete", "partial") and isinstance(counts, dict) and "model_completed_chunks" in counts:
        result["chunks"] = {
            "planned": counts["planned_chunks"],
            "completed": counts["model_completed_chunks"],
        }
    return result if items or "chunks" in result else None


def _baseline_empty_reason(stage: dict) -> str:
    """Summarize an empty build without exposing provider text or manuscript data."""
    outcome = stage.get("outcome")
    counts = stage.get("counts")
    primary = _character_primary_chunk_coverage(stage)
    if (
        outcome == "completed" and primary == "complete"
        and stage.get("snapshot_bound") is True and stage.get("material_coverage") == "complete"
        and type(counts.get("pending_candidate_count")) is int and counts["pending_candidate_count"] == 0
    ):
        return "no_candidates"
    if outcome not in ("partial", "degraded", "skipped") and not (
        outcome == "completed" and (primary == "partial" or stage.get("material_coverage") == "partial")
    ):
        return "unknown"
    reasons = stage.get("reason_counts")
    if isinstance(reasons, dict):
        for code, causes in (
            ("provider_configuration", ("not_configured", "unauthorized", "forbidden")),
            ("provider_unavailable", ("upstream_5xx", "rate_limit", "connect_timeout", "read_timeout", "transport")),
            ("evidence_unconfirmed", ("scope_review_reviewer_rejected",)),
        ):
            if any(type(reasons.get(cause)) is int and reasons[cause] > 0 for cause in causes):
                return code
    return "incomplete"


def _character_stage_coverage(stage: dict) -> tuple[str, str]:
    outcome = stage.get("outcome")
    if outcome == "completed":
        if stage.get("explanation_coverage") in {"partial", "not_run"}:
            return "unknown", "角色解释复核未执行或覆盖不足，无法确认角色 OOC 范围"
        if stage.get("material_coverage") == "partial":
            return "partial", "仅完成部分材料审查；未覆盖内容不能视为没有问题"
        primary_coverage = _character_primary_chunk_coverage(stage)
        if primary_coverage == "partial":
            return "partial", "角色主抽取未覆盖全部分节；未覆盖内容不能视为没有问题"
        if primary_coverage == "unknown":
            return "unknown", "角色审查分节计数缺失或互相矛盾，无法确认覆盖"
        if (
            stage.get("snapshot_bound") is True
            and stage.get("material_coverage") == "complete"
        ):
            return "full", "角色一致性阶段已完整执行"
        return "unknown", "角色一致性材料覆盖或快照绑定无法确认"
    if outcome == "partial":
        return "partial", "仅完成部分材料审查；未覆盖内容不能视为没有问题"
    if outcome == "degraded":
        return "unknown", "模型阶段已降级；当前结果不能代表角色审查完成"
    if outcome == "skipped":
        return "unknown", "角色一致性阶段未执行；当前结果不能代表没有问题"
    return "unknown", "角色一致性执行状态无法确认"


def _latest_completed_character_baseline_run(db, project_id: str) -> AnalysisRunRow | None:
    latest = db.scalar(
        select(AnalysisRunRow)
        .where(
            AnalysisRunRow.project_id == project_id,
            AnalysisRunRow.status == "completed",
            AnalysisRunRow.batch_mode == "baseline_build",
        )
        .order_by(
            AnalysisRunRow.completed_at.desc().nullslast(),
            AnalysisRunRow.created_at.desc(),
            AnalysisRunRow.id.desc(),
        )
        .limit(1)
    )
    if latest is not None:
        return latest
    # Compatibility for pre-guided-review projects. A completed draft_review
    # is never a character baseline; as soon as a baseline_build completed,
    # older full_review runs can no longer replace it.
    return db.scalar(
        select(AnalysisRunRow)
        .where(
            AnalysisRunRow.project_id == project_id,
            AnalysisRunRow.status == "completed",
            or_(
                AnalysisRunRow.batch_mode == "full_review",
                AnalysisRunRow.batch_mode.is_(None),
            ),
        )
        .order_by(
            AnalysisRunRow.completed_at.desc().nullslast(),
            AnalysisRunRow.created_at.desc(),
            AnalysisRunRow.id.desc(),
        )
        .limit(1)
    )


@app.get("/api/v1/projects/{project_id}/character-baseline-status")
def get_character_baseline_status(
    project_id: str,
    baseline_run_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    """Bounded, project-wide readiness summary; never authorizes pending traits."""
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        active_document_count = db.scalar(
            select(func.count())
            .select_from(DocumentRow)
            .where(
                DocumentRow.project_id == project_id,
                DocumentRow.active.is_(True),
            )
        ) or 0
        if baseline_run_id is None:
            latest = _latest_completed_character_baseline_run(db, project_id)
        else:
            latest = db.scalar(
                select(AnalysisRunRow).where(
                    AnalysisRunRow.id == baseline_run_id,
                    AnalysisRunRow.project_id == project_id,
                    AnalysisRunRow.status == "completed",
                    or_(
                        AnalysisRunRow.batch_mode == "baseline_build",
                        AnalysisRunRow.batch_mode == "full_review",
                        AnalysisRunRow.batch_mode.is_(None),
                    ),
                )
            )
            if latest is None:
                raise HTTPException(404, "角色基线不存在")
            if latest.batch_mode != "baseline_build":
                # A full_review is a legacy baseline only until this project
                # gains any completed baseline_build. Never let an explicit
                # query revive a superseded legacy baseline.
                completed_baseline = db.scalar(
                    select(AnalysisRunRow.id)
                    .where(
                        AnalysisRunRow.project_id == project_id,
                        AnalysisRunRow.status == "completed",
                        AnalysisRunRow.batch_mode == "baseline_build",
                    )
                    .limit(1)
                )
                if completed_baseline is not None:
                    raise HTTPException(404, "角色基线不存在")
        reviewed_keys = select(CharacterTraitCandidateRow.character_key).where(
            CharacterTraitCandidateRow.project_id == project_id,
            CharacterTraitCandidateRow.review_state.in_(("confirmed", "withdrawn")),
        )
        if latest is None:
            # Reviewed history survives later source retirement and remains
            # discoverable, but no completed run is claimed in this response.
            all_character_keys = reviewed_keys.distinct().subquery()
        else:
            latest_keys = select(CharacterTraitCandidateRow.character_key).where(
                CharacterTraitCandidateRow.project_id == project_id,
                CharacterTraitCandidateRow.source_run_id == latest.id,
            )
            all_character_keys = union(latest_keys, reviewed_keys).subquery()
        total_characters = db.scalar(
            select(func.count()).select_from(all_character_keys)
        ) or 0
        confirmed_trait_count = db.scalar(
            select(func.count())
            .select_from(CharacterTraitCandidateRow)
            .where(
                CharacterTraitCandidateRow.project_id == project_id,
                CharacterTraitCandidateRow.review_state == "confirmed",
            )
        ) or 0
        pending_candidate_count = (
            db.scalar(
                select(func.count())
                .select_from(CharacterTraitCandidateRow)
                .where(
                    CharacterTraitCandidateRow.project_id == project_id,
                    CharacterTraitCandidateRow.source_run_id == latest.id,
                    CharacterTraitCandidateRow.review_state == "pending",
                )
            ) or 0
        ) if latest is not None else 0
        if not active_document_count:
            readiness = "no_documents"
        elif latest is None:
            readiness = "no_completed_run"
        elif not total_characters:
            readiness = "not_generated"
        else:
            readiness = "ready"
        return {
            "total_characters": total_characters,
            "confirmed_trait_count": confirmed_trait_count,
            "pending_candidate_count": pending_candidate_count,
            "baseline_run_id": latest.id if latest else None,
            "baseline_run_status": latest.status if latest else None,
            **_character_coverage_for_run(
                db, latest, empty_roster=readiness == "not_generated",
                include_build_diagnostics=True,
            ),
            "readiness": readiness,
        }


@app.get("/api/v1/projects/{project_id}/characters")
def list_characters(
    project_id: str,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 40,
    query: Annotated[str | None, Query(max_length=160)] = None,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        active_document_count = db.scalar(
            select(func.count())
            .select_from(DocumentRow)
            .where(
                DocumentRow.project_id == project_id,
                DocumentRow.active.is_(True),
            )
        ) or 0
        latest_completed_run = _latest_completed_character_baseline_run(
            db, project_id
        )
        latest_rows = (
            list(
                db.scalars(
                    select(CharacterTraitCandidateRow)
                    .where(
                        CharacterTraitCandidateRow.project_id == project_id,
                        CharacterTraitCandidateRow.source_run_id
                        == latest_completed_run.id,
                    )
                    .order_by(
                        CharacterTraitCandidateRow.character_key,
                        CharacterTraitCandidateRow.created_at,
                    )
                ).all()
            )
            if latest_completed_run is not None
            else []
        )
        # A later baseline run may emit no candidate for a character whose
        # author-confirmed trait remains active (or was later withdrawn).
        # Keep both the profile and its withdrawal audit discoverable without
        # pretending either was extracted by the latest model run.
        historical_reviewed = list(
            db.scalars(
                select(CharacterTraitCandidateRow).where(
                    CharacterTraitCandidateRow.project_id == project_id,
                    CharacterTraitCandidateRow.review_state.in_(
                        ("confirmed", "withdrawn")
                    ),
                )
            ).all()
        )
        rows_by_id = {row.id: row for row in latest_rows}
        rows_by_id.update({row.id: row for row in historical_reviewed})
        rows = sorted(
            rows_by_id.values(),
            key=lambda row: (row.character_key, row.created_at, row.id),
        )
        grouped: dict[str, dict] = {}
        for row in rows:
            item = grouped.setdefault(
                row.character_key,
                {
                    "character_key": row.character_key,
                    "character_display_name": row.character_display_name,
                    "confirmed_trait_count": 0,
                    "withdrawn_trait_count": 0,
                    "pending_candidate_count": 0,
                    "profile_revision": 0,
                    "updated_at": row.created_at,
                },
            )
            if row.review_state == "confirmed":
                item["confirmed_trait_count"] += 1
            elif row.review_state == "withdrawn":
                item["withdrawn_trait_count"] += 1
            elif row.review_state == "pending":
                item["pending_candidate_count"] += 1
            item["profile_revision"] = max(
                item["profile_revision"], row.lock_version
            )
            candidate_updated_at = row.reviewed_at or row.created_at
            if candidate_updated_at > item["updated_at"]:
                item["updated_at"] = candidate_updated_at
        items = list(grouped.values())
        normalized_query = (query or "").strip().casefold()
        if normalized_query:
            items = [
                item
                for item in items
                if normalized_query
                in item["character_display_name"].casefold()
            ]
        total = len(items)
        offset = (page - 1) * page_size
        items = items[offset : offset + page_size]
        if not active_document_count:
            readiness = "no_documents"
        elif latest_completed_run is None:
            readiness = "no_completed_run"
        elif not grouped:
            readiness = "not_generated"
        else:
            readiness = "ready"
        return {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
            "has_more": offset + len(items) < total,
            "readiness": readiness,
            **_character_coverage_for_run(db, latest_completed_run, empty_roster=readiness == "not_generated"),
            "source_run_id": (
                latest_completed_run.id if latest_completed_run else None
            ),
        }


@app.get("/api/v1/projects/{project_id}/characters/{character_key}")
def get_character_profile(
    project_id: str,
    character_key: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色不存在") from None
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        rows = list(
            db.scalars(
                select(CharacterTraitCandidateRow)
                .where(
                    CharacterTraitCandidateRow.project_id == project_id,
                    CharacterTraitCandidateRow.character_key == normalized,
                )
                .order_by(
                    CharacterTraitCandidateRow.trait_type,
                    CharacterTraitCandidateRow.trait_key,
                    CharacterTraitCandidateRow.created_at,
                )
            ).all()
        )
        if not rows:
            raise HTTPException(404, "角色不存在")
        return {
            "character_key": normalized,
            "character_display_name": rows[-1].character_display_name,
            "confirmed_traits": [
                serialize_character_trait_candidate(row)
                for row in rows
                if row.review_state == "confirmed"
            ],
            "withdrawn_traits": [
                serialize_character_trait_candidate(row)
                for row in rows
                if row.review_state == "withdrawn"
            ],
            "pending_candidate_count": sum(
                row.review_state == "pending" for row in rows
            ),
        }


@app.get(
    "/api/v1/projects/{project_id}/characters/{character_key}/profile-candidates"
)
def list_character_profile_candidates(
    project_id: str,
    character_key: str,
    state: Literal["pending", "confirmed", "rejected", "superseded", "withdrawn"] | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色不存在") from None
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        filters = [
            CharacterTraitCandidateRow.project_id == project_id,
            CharacterTraitCandidateRow.character_key == normalized,
        ]
        if state is not None:
            filters.append(CharacterTraitCandidateRow.review_state == state)
        total = db.scalar(
            select(func.count())
            .select_from(CharacterTraitCandidateRow)
            .where(*filters)
        ) or 0
        rows = list(
            db.scalars(
                select(CharacterTraitCandidateRow)
                .where(*filters)
                .order_by(
                    CharacterTraitCandidateRow.created_at,
                    CharacterTraitCandidateRow.id,
                )
                .offset(offset)
                .limit(limit)
            ).all()
        )
        if total == 0:
            # Do not reveal whether a differently-normalized/cross-project
            # candidate exists; a project with no such character is a 404.
            any_character = db.scalar(
                select(CharacterTraitCandidateRow.id)
                .where(
                    CharacterTraitCandidateRow.project_id == project_id,
                    CharacterTraitCandidateRow.character_key == normalized,
                )
                .limit(1)
            )
            if any_character is None:
                raise HTTPException(404, "角色不存在")
        return {
            "character_key": normalized,
            "state": state,
            "limit": limit,
            "offset": offset,
            "total": total,
            "has_more": offset + len(rows) < total,
            "items": [
                serialize_character_trait_candidate_for_review(db, row)
                for row in rows
            ],
            "model_coverage": "unknown",
            "coverage_detail": (
                "候选的模型覆盖度以其来源运行诊断为准；确认前请核对证据"
            ),
        }


@app.get(
    "/api/v1/projects/{project_id}/characters/{character_key}/profile-candidates/{candidate_id}"
)
def get_character_profile_candidate(
    project_id: str,
    character_key: str,
    candidate_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色候选不存在") from None
    with SessionLocal() as db:
        row = _candidate_in_workspace(
            db,
            project_id=project_id,
            candidate_id=candidate_id,
            character_key=normalized,
            workspace_id=context.workspace_id,
        )
        if row is None:
            raise HTTPException(404, "角色候选不存在")
        reviews = list(
            db.scalars(
                select(CharacterTraitReviewRow)
                .where(CharacterTraitReviewRow.candidate_id == row.id)
                .order_by(
                    CharacterTraitReviewRow.created_at,
                    CharacterTraitReviewRow.id,
                )
            ).all()
        )
        return {
            **serialize_character_trait_candidate_for_review(
                db, row, include_evidence_context=True
            ),
            "decisions": [
                {
                    "id": review.id,
                    "decision": review.decision,
                    "expected_revision": review.expected_lock_version,
                    "axis_alignment": review.axis_alignment,
                    "axis_polarity": review.axis_polarity,
                    "axis_positive_proposition_sha256": (
                        review.axis_positive_proposition_sha256
                    ),
                    "comment": review.comment,
                    "created_at": review.created_at,
                }
                for review in reviews
            ],
        }


@app.get(
    "/api/v1/projects/{project_id}/characters/{character_key}"
    "/profile-candidates/{candidate_id}/source-neighbors"
)
def list_character_profile_candidate_source_neighbors(
    project_id: str,
    character_key: str,
    candidate_id: str,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色候选不存在") from None
    with SessionLocal() as db:
        row = _candidate_in_workspace(
            db,
            project_id=project_id,
            candidate_id=candidate_id,
            character_key=normalized,
            workspace_id=context.workspace_id,
        )
        if row is None:
            raise HTTPException(404, "角色候选不存在")
        source_run = db.get(AnalysisRunRow, row.source_run_id)
        if (
            source_run is None
            or source_run.project_id != project_id
            or source_run.status != "completed"
        ):
            raise HTTPException(409, "来源分析尚未完整完成")
        run_inputs = {
            item.id: item
            for item in db.scalars(
                select(AnalysisRunInputRow).where(
                    AnalysisRunInputRow.run_id == row.source_run_id
                )
            ).all()
        }
        verified, reason = _verified_candidate_frozen_inputs(
            db, row, run_inputs=run_inputs
        )
        if verified is None:
            raise HTTPException(409, reason or "候选来源无法核对")
        source_anchors = {
            (item["input_id"], item["line_start"], item["line_end"])
            for item in row.evidence
        }
        evidence_meta = {
            (item["input_id"], item["line_start"], item["line_end"]): item
            for item in _candidate_evidence_for_review(db, row, verified)
        }
        group_totals = {anchor: 0 for anchor in source_anchors}
        possible = list(
            db.scalars(
                select(CharacterTraitCandidateRow)
                .where(
                    CharacterTraitCandidateRow.project_id == project_id,
                    CharacterTraitCandidateRow.character_key == normalized,
                    CharacterTraitCandidateRow.source_run_id == row.source_run_id,
                )
                .order_by(
                    CharacterTraitCandidateRow.created_at,
                    CharacterTraitCandidateRow.id,
                )
                .limit(MAX_CANDIDATES_PER_SOURCE_RUN + 1)
            ).all()
        )
        if len(possible) > MAX_CANDIDATES_PER_SOURCE_RUN:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_source_neighbor_limit",
                    "message": "同一来源运行的候选过多，无法完整核对同源归纳",
                },
            )
        related: list[dict] = []
        for other in possible:
            if other.id == row.id:
                continue
            other_inputs, _ = _verified_candidate_frozen_inputs(
                db, other, run_inputs=run_inputs
            )
            if other_inputs is None:
                continue
            shared = sorted(
                source_anchors.intersection(
                    (item["input_id"], item["line_start"], item["line_end"])
                    for item in other.evidence
                )
            )
            if not shared:
                continue
            for anchor in shared:
                group_totals[anchor] += 1
            related.append(
                {
                    "id": other.id,
                    "character_key": other.character_key,
                    "source_run_id": other.source_run_id,
                    "trait_type": other.trait_type,
                    "trait_key": other.trait_key,
                    "value": other.value,
                    "polarity": other.polarity,
                    "review_state": other.review_state,
                    "shared_evidence": [
                        {
                            "input_id": input_id,
                            "document_id": run_inputs[input_id].document_id,
                            "document_name": run_inputs[input_id].document_name,
                            "document_version": run_inputs[input_id].document_version,
                            "line_start": line_start,
                            "line_end": line_end,
                            "context_verified": bool(
                                evidence_meta[(input_id, line_start, line_end)].get(
                                    "context_verified"
                                )
                            ),
                            **(
                                {
                                    "story_scope": evidence_meta[
                                        (input_id, line_start, line_end)
                                    ]["story_scope"]
                                }
                                if evidence_meta[(input_id, line_start, line_end)].get(
                                    "context_verified"
                                )
                                else {}
                            ),
                        }
                        for input_id, line_start, line_end in shared
                    ],
                }
            )
        return {
            "candidate_id": row.id,
            "character_key": normalized,
            "source_run_id": row.source_run_id,
            "limit": limit,
            "offset": offset,
            "total": len(related),
            "has_more": offset + limit < len(related),
            "items": related[offset : offset + limit],
            "source_groups": [
                {
                    "input_id": item["input_id"],
                    "document_id": item["document_id"],
                    "document_name": item["document_name"],
                    "document_version": item["document_version"],
                    "line_start": item["line_start"],
                    "line_end": item["line_end"],
                    "total": group_totals[
                        (item["input_id"], item["line_start"], item["line_end"])
                    ],
                    "context_verified": bool(
                        evidence_meta[
                            (item["input_id"], item["line_start"], item["line_end"])
                        ].get("context_verified")
                    ),
                    **(
                        {
                            "story_scope": evidence_meta[
                                (item["input_id"], item["line_start"], item["line_end"])
                            ]["story_scope"]
                        }
                        if evidence_meta[
                            (item["input_id"], item["line_start"], item["line_end"])
                        ].get("context_verified")
                        else {}
                    ),
                }
                for item in row.evidence
            ],
        }


@app.post(
    "/api/v1/projects/{project_id}/characters/{character_key}/profile-candidates/{candidate_id}/supersession-links",
    status_code=201,
)
def link_legacy_preference_candidate(
    project_id: str,
    character_key: str,
    candidate_id: str,
    payload: CharacterTraitSupersessionLinkIn,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Let the author name the exact confirmed legacy row to replace."""

    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色候选不存在") from None
    with SessionLocal() as db:
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        row = _candidate_in_workspace(
            db,
            project_id=project_id,
            candidate_id=candidate_id,
            character_key=normalized,
            workspace_id=context.workspace_id,
            for_update=True,
        )
        if row is None:
            raise HTTPException(404, "角色候选不存在")
        if row.review_state != "pending" or row.lock_version != payload.expected_revision:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征候选已被审核，请刷新后重试",
                    "actual_revision": row.lock_version,
                    "review_state": row.review_state,
                },
            )
        try:
            keyed_preference = (
                row.trait_type == "preference"
                and _validated_comparison_key(
                    row.comparison_key, trait_type="preference"
                ) is not None
            )
        except ValueError:
            keyed_preference = False
        if not keyed_preference or row.supersedes_candidate_id is not None:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_supersession_conflict",
                    "message": "只能为待审核的有对象偏好候选选择旧特征",
                },
            )
        source_is_current, stale_reason, frozen_by_id = _candidate_source_is_current(db, row)
        if not source_is_current:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_candidate_stale",
                    "message": stale_reason,
                },
            )
        support_status, support_payload = _verified_candidate_support_payload(
            row, frozen_by_id, db=db
        )
        if support_status == "invalid":
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_support_binding_invalid",
                    "message": "候选精确证据定位无法与冻结原文核对，请重新分析",
                },
            )
        superseded = db.scalar(
            select(CharacterTraitCandidateRow)
            .where(
                CharacterTraitCandidateRow.id == payload.supersedes_candidate_id,
                CharacterTraitCandidateRow.project_id == project_id,
            )
            .with_for_update()
        )
        if superseded is None or superseded.comparison_key is not None:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_supersession_conflict",
                    "message": "待替代的旧角色特征不符合要求",
                },
            )
        try:
            linked, created = upsert_character_trait_candidate(
                db,
                project_id=project_id,
                source_run_id=row.source_run_id,
                candidate={
                    "character_key": row.character_key,
                    "character_display_name": row.character_display_name,
                    "trait_type": row.trait_type,
                    "trait_key": row.trait_key,
                    "comparison_key": row.comparison_key,
                    "value": row.value,
                    "polarity": row.polarity,
                    "stability": row.stability,
                    "contexts": row.contexts,
                    "origin": row.origin,
                    "authority_tier": row.authority_tier,
                    "confidence": row.confidence,
                    "scope": row.scope_payload,
                    "valid_from_release_ordinal": row.valid_from_release_ordinal,
                    "valid_until_release_ordinal": row.valid_until_release_ordinal,
                    "evidence": row.evidence,
                    **({
                        "support_refs": [
                            {
                                name: binding[name]
                                for name in (
                                    "evidence_index", "support_id",
                                    "actor_anchor_id", "label_anchor_id",
                                    "scope_relation",
                                )
                            }
                            for binding in support_payload["bindings"]
                        ]
                    } if support_payload is not None else {}),
                    "generator_version": row.generator_version,
                    "provenance": row.provenance,
                    "supersedes_candidate_id": payload.supersedes_candidate_id,
                },
            )
            db.commit()
        except ValueError:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_supersession_conflict",
                    "message": "待替代的旧角色特征不符合要求",
                },
            ) from None
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征候选已发生变化，请刷新后重试",
                },
            ) from None
        db.refresh(linked)
        return {"candidate": serialize_character_trait_candidate(linked), "created": created}


@app.post(
    "/api/v1/projects/{project_id}/characters/{character_key}/profile-candidates/"
    "{candidate_id}/alignment",
    status_code=201,
)
def align_confirmed_character_trait_axis(
    project_id: str,
    character_key: str,
    candidate_id: str,
    payload: CharacterTraitAxisAlignmentIn,
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Author-only correction of a confirmed axis; source retirement is irrelevant."""

    if payload.axis_alignment == "uncertain":
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_alignment_required",
                "message": "方向不确定时不建立可用于方向性审查的映射",
            },
        )
    idempotency_key = _normalize_idempotency_key(idempotency_key_header)
    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色候选不存在") from None
    with SessionLocal() as db:
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        row = _candidate_in_workspace(
            db, project_id=project_id, candidate_id=candidate_id,
            character_key=normalized, workspace_id=context.workspace_id,
            for_update=True,
        )
        if row is None:
            raise HTTPException(404, "角色候选不存在")
        try:
            _verify_reused_review_chain(db, row)
        except ValueError:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_review_integrity_invalid",
                    "message": "角色特征审核记录不完整，无法补认方向",
                },
            ) from None
        existing = (
            db.scalar(
                select(CharacterTraitReviewRow).where(
                    CharacterTraitReviewRow.candidate_id == candidate_id,
                    CharacterTraitReviewRow.idempotency_key == idempotency_key,
                )
            )
            if idempotency_key is not None else None
        )
        if existing is not None:
            if (
                existing.decision != "align"
                or existing.expected_lock_version != payload.expected_revision
                or existing.approved_axis_id != row.approved_axis_id
                or existing.approved_axis_version != payload.expected_axis_version
                or existing.axis_alignment != payload.axis_alignment
                or existing.axis_positive_proposition_sha256
                != payload.expected_axis_positive_proposition_sha256
                or existing.comment != payload.comment
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "idempotency_key_conflict",
                        "message": "同一幂等键不能用于不同的方向补认请求",
                    },
                )
            return {
                "candidate": serialize_character_trait_candidate(row),
                "profile_revision": row.lock_version,
                "decision_id": existing.id,
                "deduplicated": True,
            }
        if (
            row.review_state != "confirmed"
            or row.lock_version != payload.expected_revision
            or row.trait_type != "core_personality"
            or row.approved_axis_id is None
        ):
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "仅可补认当前已确认且已绑定轴的角色特征，请刷新后重试",
                    "actual_revision": row.lock_version,
                    "review_state": row.review_state,
                },
            )
        axis = db.get(CharacterTraitAxisRow, row.approved_axis_id)
        if (
            axis is None or axis.project_id != project_id
            or axis.trait_type != row.trait_type
            or axis.version != payload.expected_axis_version
            or row.approved_axis_version != payload.expected_axis_version
        ):
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_version_conflict",
                    "message": "绑定的比较轴身份或版本不匹配，请刷新后重试",
                },
            )
        if (
            axis.positive_proposition is None
            or axis.positive_proposition_sha256 is None
            or hashlib.sha256(axis.positive_proposition.encode("utf-8")).hexdigest()
            != axis.positive_proposition_sha256
        ):
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_proposition_required",
                    "message": "该比较轴尚无可核对的正向命题，请先由作者补充",
                },
            )
        if (
            axis.positive_proposition_sha256
            != payload.expected_axis_positive_proposition_sha256
        ):
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_axis_proposition_conflict",
                    "message": "比较轴正向命题与当前版本不一致，请刷新后重试",
                },
            )
        try:
            axis_polarity = axis_polarity_for_alignment(
                row.polarity, payload.axis_alignment
            )
        except ValueError:
            raise HTTPException(
                422,
                detail={
                    "code": "character_trait_axis_alignment_required",
                    "message": "候选原方向不明确，无法补认方向",
                },
            ) from None
        frozen_by_id, reason = _verified_candidate_frozen_inputs(db, row)
        if frozen_by_id is None:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_evidence_invalid",
                    "message": reason or "候选冻结证据无法核对",
                },
            )
        support_status, _ = _verified_candidate_support_payload(
            row, frozen_by_id, db=db
        )
        if support_status == "invalid":
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_support_binding_invalid",
                    "message": "候选精确证据定位无法核对，不能补认方向",
                },
            )
        peers = list(db.scalars(
            select(CharacterTraitCandidateRow).where(
                CharacterTraitCandidateRow.project_id == project_id,
                CharacterTraitCandidateRow.character_key == row.character_key,
                CharacterTraitCandidateRow.trait_type == row.trait_type,
                CharacterTraitCandidateRow.approved_axis_id == row.approved_axis_id,
                CharacterTraitCandidateRow.review_state == "confirmed",
                CharacterTraitCandidateRow.id != row.id,
            )
        ).all())
        for peer in peers:
            _verify_confirmed_axis_peer(db, peer, axis)
            if (
                peer.axis_alignment in {"same", "opposite"}
                and peer.axis_polarity != axis_polarity
                and _release_ranges_overlap(row, peer)
                and scope_relation(
                    row.scope_payload, peer.scope_payload,
                    first_resolution="confirmed", second_resolution="confirmed",
                ) != "incompatible"
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_confirmation_conflict",
                        "message": "同一作用域内已有方向相反的已确认同轴特征",
                    },
                )
        changed = db.execute(
            update(CharacterTraitCandidateRow)
            .where(
                CharacterTraitCandidateRow.id == row.id,
                CharacterTraitCandidateRow.project_id == project_id,
                CharacterTraitCandidateRow.review_state == "confirmed",
                CharacterTraitCandidateRow.lock_version == payload.expected_revision,
            )
            .values(
                axis_alignment=payload.axis_alignment,
                axis_polarity=axis_polarity,
                axis_positive_proposition_sha256=axis.positive_proposition_sha256,
                lock_version=payload.expected_revision + 1,
                reviewed_at=utc_now_naive(),
                reviewed_by_user_id=context.user_id,
            )
        ).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征已发生变化，请刷新后重试",
                },
            )
        review = CharacterTraitReviewRow(
            project_id=project_id, candidate_id=row.id,
            decision="align", approved_axis_id=row.approved_axis_id,
            approved_axis_version=row.approved_axis_version,
            axis_alignment=payload.axis_alignment, axis_polarity=axis_polarity,
            axis_positive_proposition_sha256=axis.positive_proposition_sha256,
            expected_lock_version=payload.expected_revision,
            idempotency_key=idempotency_key, comment=payload.comment,
            created_by_user_id=context.user_id,
        )
        db.add(review)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征方向补认发生冲突，请刷新后重试",
                },
            ) from None
        db.refresh(row)
        return {
            "candidate": serialize_character_trait_candidate(row),
            "profile_revision": row.lock_version,
            "decision_id": review.id,
            "deduplicated": False,
        }


@app.post(
    "/api/v1/projects/{project_id}/characters/{character_key}/profile-candidates/{candidate_id}/decisions",
    status_code=201,
)
def decide_character_profile_candidate(
    project_id: str,
    character_key: str,
    candidate_id: str,
    payload: CharacterTraitDecisionIn,
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    idempotency_key = _normalize_idempotency_key(idempotency_key_header)
    if (payload.approved_axis_id is None) != (payload.expected_axis_version is None):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_version_required",
                "message": "选择比较轴时须同时提交轴 ID 与版本",
            },
        )
    if payload.decision != "confirm" and payload.approved_axis_id is not None:
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_not_applicable",
                "message": "只有确认角色特征时才能绑定比较轴",
            },
        )
    if payload.approved_axis_id is None and (
        payload.axis_alignment is not None
        or payload.expected_axis_positive_proposition_sha256 is not None
        or payload.expected_axis_applicability_scope_sha256 is not None
        or payload.scope_applicability_confirmed
    ):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_not_applicable",
                "message": "未绑定作者轴时不能提交轴方向对应",
            },
        )
    if payload.approved_axis_id is not None and (
        payload.axis_alignment not in {"same", "opposite"}
        or payload.expected_axis_positive_proposition_sha256 is None
    ):
        raise HTTPException(
            422,
            detail={
                "code": "character_trait_axis_alignment_required",
                "message": "确认前须核对轴正向命题并明确选择同向或反向；不确定时请暂缓确认",
            },
        )
    try:
        normalized = normalize_character_key(character_key)
    except ValueError:
        raise HTTPException(404, "角色候选不存在") from None
    with SessionLocal() as db:
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        row = _candidate_in_workspace(
            db,
            project_id=project_id,
            candidate_id=candidate_id,
            character_key=normalized,
            workspace_id=context.workspace_id,
            for_update=True,
        )
        if row is None:
            raise HTTPException(404, "角色候选不存在")
        scoped_axis = None
        if payload.approved_axis_id is not None:
            if row.trait_type not in {
                "core_personality", "value", "behavior_boundary"
            }:
                raise HTTPException(
                    422,
                    detail={
                        "code": "character_trait_axis_dimension_mismatch",
                        "message": "比较轴不适用于该角色特征维度",
                    },
                )
            if row.trait_type == "core_personality" and (
                payload.expected_axis_applicability_scope_sha256 is not None
                or payload.scope_applicability_confirmed
            ):
                raise HTTPException(
                    422,
                    detail={
                        "code": "character_trait_axis_scope_not_applicable",
                        "message": "核心性格比较轴不接受对象情境确认",
                    },
                )
            if row.trait_type in {"value", "behavior_boundary"}:
                if (
                    not payload.scope_applicability_confirmed
                    or payload.expected_axis_applicability_scope_sha256 is None
                ):
                    raise HTTPException(
                        422,
                        detail={
                            "code": "character_trait_axis_scope_confirmation_required",
                            "message": "请核对候选原文与比较轴适用情境，并提交情境摘要确认",
                        },
                    )
                scoped_axis = db.scalar(
                    select(CharacterTraitAxisRow).where(
                        CharacterTraitAxisRow.id == payload.approved_axis_id,
                        CharacterTraitAxisRow.project_id == project_id,
                    )
                )
                if scoped_axis is None:
                    raise HTTPException(
                        404,
                        detail={
                            "code": "character_trait_axis_not_found",
                            "message": "比较轴不存在",
                        },
                    )
                if scoped_axis.trait_type != row.trait_type:
                    raise HTTPException(
                        422,
                        detail={
                            "code": "character_trait_axis_dimension_mismatch",
                            "message": "比较轴与候选维度不一致",
                        },
                    )
                axis_scope = scoped_axis.applicability_scope
                if (
                    not isinstance(axis_scope, str)
                    or not _safe_axis_author_text(axis_scope)
                    or axis_scope != " ".join(axis_scope.split())
                    or hashlib.sha256(axis_scope.encode("utf-8")).hexdigest()
                    != scoped_axis.applicability_scope_sha256
                    or payload.expected_axis_applicability_scope_sha256
                    != scoped_axis.applicability_scope_sha256
                ):
                    raise HTTPException(
                        409,
                        detail={
                            "code": "character_trait_axis_scope_conflict",
                            "message": "比较轴适用情境已变化或无法核对，请刷新后重试",
                        },
                    )
        if payload.decision == "withdraw":
            # A confirmed profile entry is an author decision, independent of
            # whether its original source is still a formal/current document.
            # Requiring the pending-candidate source gate here would make a
            # retired source impossible to withdraw explicitly.
            try:
                _verify_reused_review_chain(db, row)
            except ValueError:
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_review_integrity_invalid",
                        "message": "角色特征审核记录不完整，无法撤销",
                    },
                ) from None
            existing_withdrawal = (
                db.scalar(
                    select(CharacterTraitReviewRow).where(
                        CharacterTraitReviewRow.candidate_id == candidate_id,
                        CharacterTraitReviewRow.idempotency_key == idempotency_key,
                    )
                )
                if idempotency_key is not None
                else None
            )
            if existing_withdrawal is not None:
                if (
                    existing_withdrawal.decision != "withdraw"
                    or existing_withdrawal.expected_lock_version
                    != payload.expected_revision
                    or existing_withdrawal.comment != payload.comment
                    or existing_withdrawal.approved_axis_id != row.approved_axis_id
                    or existing_withdrawal.approved_axis_version
                    != row.approved_axis_version
                    or existing_withdrawal.axis_alignment != row.axis_alignment
                    or existing_withdrawal.axis_polarity != row.axis_polarity
                    or existing_withdrawal.axis_positive_proposition_sha256
                    != row.axis_positive_proposition_sha256
                ):
                    raise HTTPException(
                        409,
                        detail={
                            "code": "idempotency_key_conflict",
                            "message": "同一幂等键不能用于不同的候选审核请求",
                        },
                    )
                return {
                    "candidate": serialize_character_trait_candidate(row),
                    "decision_id": existing_withdrawal.id,
                    "deduplicated": True,
                }
            if (
                row.review_state != "confirmed"
                or row.lock_version != payload.expected_revision
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_revision_conflict",
                        "message": "仅可撤销当前已确认的角色特征，请刷新后重试",
                        "actual_revision": row.lock_version,
                        "review_state": row.review_state,
                    },
                )
            changed = db.execute(
                update(CharacterTraitCandidateRow)
                .where(
                    CharacterTraitCandidateRow.id == row.id,
                    CharacterTraitCandidateRow.project_id == project_id,
                    CharacterTraitCandidateRow.review_state == "confirmed",
                    CharacterTraitCandidateRow.lock_version == payload.expected_revision,
                )
                .values(
                    review_state="withdrawn",
                    lock_version=payload.expected_revision + 1,
                    reviewed_at=utc_now_naive(),
                    reviewed_by_user_id=context.user_id,
                )
            ).rowcount
            if changed != 1:
                db.rollback()
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_revision_conflict",
                        "message": "角色特征已发生变化，请刷新后重试",
                    },
                )
            withdrawal = CharacterTraitReviewRow(
                project_id=project_id,
                candidate_id=row.id,
                decision="withdraw",
                approved_axis_id=row.approved_axis_id,
                approved_axis_version=row.approved_axis_version,
                axis_alignment=row.axis_alignment,
                axis_polarity=row.axis_polarity,
                axis_positive_proposition_sha256=(
                    row.axis_positive_proposition_sha256
                ),
                expected_lock_version=payload.expected_revision,
                idempotency_key=idempotency_key,
                comment=payload.comment,
                created_by_user_id=context.user_id,
            )
            db.add(withdrawal)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_revision_conflict",
                        "message": "角色特征已发生变化，请刷新后重试",
                    },
                ) from None
            db.refresh(row)
            return {
                "candidate": serialize_character_trait_candidate(row),
                "decision_id": withdrawal.id,
                "deduplicated": False,
            }
        initial_support_status, _ = _verified_candidate_support_payload(row, None)
        if initial_support_status != "legacy":
            frozen_by_id, _ = _verified_candidate_frozen_inputs(db, row)
            support_status, _ = _verified_candidate_support_payload(
                row, frozen_by_id, db=db
            )
            if support_status != "verified":
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_support_binding_invalid",
                        "message": "候选精确证据定位无法与冻结原文核对，请重新分析",
                    },
                )
        existing_review = (
            db.scalar(
                select(CharacterTraitReviewRow).where(
                    CharacterTraitReviewRow.candidate_id == candidate_id,
                    CharacterTraitReviewRow.idempotency_key == idempotency_key,
                )
            )
            if idempotency_key is not None
            else None
        )
        if existing_review is not None:
            if (
                existing_review.decision != payload.decision
                or existing_review.expected_lock_version
                != payload.expected_revision
                or existing_review.comment != payload.comment
                or existing_review.approved_axis_id != payload.approved_axis_id
                or existing_review.approved_axis_version
                != payload.expected_axis_version
                or existing_review.axis_alignment != payload.axis_alignment
                or existing_review.axis_positive_proposition_sha256
                != payload.expected_axis_positive_proposition_sha256
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "idempotency_key_conflict",
                        "message": "同一幂等键不能用于不同的候选审核请求",
                    },
                )
            return {
                "candidate": serialize_character_trait_candidate(row),
                "decision_id": existing_review.id,
                "deduplicated": True,
            }
        source_is_current, stale_reason, frozen_by_id = _candidate_source_is_current(db, row)
        if not source_is_current:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_candidate_stale",
                    "message": stale_reason,
                },
            )
        support_status, _ = _verified_candidate_support_payload(
            row, frozen_by_id, db=db
        )
        if support_status == "invalid":
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_support_binding_invalid",
                    "message": "候选精确证据定位无法与冻结原文核对，请重新分析",
                },
            )
        if row.review_state != "pending" or row.lock_version != payload.expected_revision:
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征候选已被审核，请刷新后重试",
                    "actual_revision": row.lock_version,
                    "review_state": row.review_state,
                },
            )
        approved_axis = None
        approved_axis_polarity = None
        if payload.approved_axis_id is not None:
            approved_axis = scoped_axis or db.scalar(
                select(CharacterTraitAxisRow).where(
                    CharacterTraitAxisRow.id == payload.approved_axis_id,
                    CharacterTraitAxisRow.project_id == project_id,
                )
            )
            if approved_axis is None:
                raise HTTPException(
                    404,
                    detail={
                        "code": "character_trait_axis_not_found",
                        "message": "比较轴不存在",
                    },
                )
            if approved_axis.trait_type != row.trait_type:
                raise HTTPException(
                    422,
                    detail={
                        "code": "character_trait_axis_dimension_mismatch",
                        "message": "比较轴与候选维度不一致",
                    },
                )
            if approved_axis.version != payload.expected_axis_version:
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_axis_version_conflict",
                        "message": "比较轴版本已变化，请刷新后重试",
                    },
                )
            if (
                approved_axis.positive_proposition is None
                or approved_axis.positive_proposition_sha256 is None
                or hashlib.sha256(
                    approved_axis.positive_proposition.encode("utf-8")
                ).hexdigest() != approved_axis.positive_proposition_sha256
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_axis_proposition_required",
                        "message": "该比较轴尚无可核对的正向命题，请先由作者补充",
                    },
                )
            if (
                approved_axis.positive_proposition_sha256
                != payload.expected_axis_positive_proposition_sha256
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_axis_proposition_conflict",
                        "message": "比较轴正向命题与当前版本不一致，请刷新后重试",
                    },
                )
            if row.trait_type in {"value", "behavior_boundary"}:
                if (
                    approved_axis.positive_proposition_authored_at is None
                    or not isinstance(approved_axis.definition, str)
                    or not _safe_axis_author_text(approved_axis.definition)
                    or approved_axis.definition
                    != " ".join(approved_axis.definition.split())
                    or hashlib.sha256(
                        approved_axis.definition.encode("utf-8")
                    ).hexdigest() != approved_axis.definition_sha256
                ):
                    raise HTTPException(
                        409,
                        detail={
                            "code": "character_trait_axis_integrity_invalid",
                            "message": "作者比较轴定义无法核对，请刷新后重试",
                        },
                    )
                try:
                    candidate_object_key = _validated_comparison_key(
                        row.comparison_key, trait_type=row.trait_type
                    )
                    axis_object_key = _validated_comparison_key(
                        approved_axis.comparison_key,
                        trait_type=approved_axis.trait_type,
                    )
                except ValueError:
                    candidate_object_key = axis_object_key = None
                if candidate_object_key is None or candidate_object_key != axis_object_key:
                    raise HTTPException(
                        409,
                        detail={
                            "code": "character_trait_axis_object_mismatch",
                            "message": "候选对象与作者比较轴对象不一致",
                        },
                    )
                provenance = row.provenance
                if (
                    support_status != "verified"
                    or row.support_binding_mode != "required_v1"
                    or row.origin != "explicit_setting"
                    or row.stability not in {"stable", "core"}
                    or row.generator_version
                    != CHARACTER_CONSISTENCY_CHECKER_VERSION
                    or not isinstance(provenance, dict)
                    or provenance.get("schema_version") != 1
                    or provenance.get("stage") != "character_signal_extraction"
                    or provenance.get("source_kind") != "formal_character_profile"
                    or provenance.get("evidence_count") != 1
                    or not isinstance(row.evidence, list)
                    or len(row.evidence) != 1
                ):
                    raise HTTPException(
                        409,
                        detail={
                            "code": "character_trait_axis_source_unverified",
                            "message": "此候选缺少新式模型抽取与精确证据核对，不能绑定作者情境轴",
                        },
                    )
            try:
                approved_axis_polarity = axis_polarity_for_alignment(
                    row.polarity, payload.axis_alignment
                )
            except ValueError:
                raise HTTPException(
                    422,
                    detail={
                        "code": "character_trait_axis_alignment_required",
                        "message": "候选原方向不明确，不能建立同向或反向映射",
                    },
                ) from None
        if payload.decision == "confirm":
            confirmed = list(
                db.scalars(
                    select(CharacterTraitCandidateRow).where(
                        CharacterTraitCandidateRow.project_id == project_id,
                        CharacterTraitCandidateRow.character_key == row.character_key,
                        CharacterTraitCandidateRow.trait_type == row.trait_type,
                        CharacterTraitCandidateRow.review_state == "confirmed",
                        CharacterTraitCandidateRow.id != row.id,
                    )
                ).all()
            )
            try:
                candidate_snapshot_key_object(row)
                for other in confirmed:
                    candidate_snapshot_key_object(other)
            except ValueError:
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_object_identity_invalid",
                        "message": "关系态度或长期动机的对象身份无法核对",
                    },
                ) from None
            if approved_axis is not None:
                for other in confirmed:
                    if other.approved_axis_id == approved_axis.id:
                        _verify_confirmed_axis_peer(db, other, approved_axis)
            if any(
                other.id != row.supersedes_candidate_id
                and _exact_scoped_axis_legacy_collision(
                    row, other, intended_axis_id=payload.approved_axis_id
                )
                for other in confirmed
            ):
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_axis_legacy_overlap",
                        "message": "相同对象已有未绑定或已绑定的正式设定；请先撤销旧项",
                    },
                )
            unverified_axis_peers = [
                other for other in confirmed
                if approved_axis is not None
                and other.approved_axis_id == approved_axis.id
                and other.id != row.supersedes_candidate_id
                and other.axis_alignment not in {"same", "opposite"}
                and _release_ranges_overlap(row, other)
                and scope_relation(
                    row.scope_payload, other.scope_payload,
                    first_resolution="confirmed", second_resolution="confirmed",
                ) != "incompatible"
            ]
            if unverified_axis_peers:
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_axis_alignment_unverified",
                        "message": "同轴已有旧特征未核对方向，请先补认旧特征",
                    },
                )
            conflicts = [
                other
                for other in confirmed
                if _confirmation_trait_identity_matches(
                    row, other, intended_axis_id=payload.approved_axis_id
                )
                if other.id != row.supersedes_candidate_id
                and (
                    (other.axis_polarity != approved_axis_polarity)
                    if approved_axis is not None
                    else (
                        other.value != row.value
                        or other.polarity != row.polarity
                        or _requires_legacy_preference_supersession(row, other)
                    )
                )
                and _release_ranges_overlap(row, other)
                and scope_relation(
                    row.scope_payload,
                    other.scope_payload,
                    first_resolution="confirmed",
                    second_resolution="confirmed",
                )
                != "incompatible"
            ]
            if conflicts:
                raise HTTPException(
                    409,
                    detail={
                        "code": "character_trait_confirmation_conflict",
                        "message": "同一作用域内已有冲突的已确认角色特征",
                    },
                )
            if row.supersedes_candidate_id:
                replaced = db.scalar(
                    select(CharacterTraitCandidateRow)
                    .where(
                        CharacterTraitCandidateRow.id
                        == row.supersedes_candidate_id,
                        CharacterTraitCandidateRow.project_id == project_id,
                    )
                    .with_for_update()
                )
                try:
                    if replaced is None:
                        raise ValueError("superseded candidate is missing")
                    _verify_reused_review_chain(db, replaced)
                    if row.trait_type in {
                        "core_personality", "value", "behavior_boundary"
                    } and (
                        payload.approved_axis_id is not None
                        or replaced.approved_axis_id is not None
                    ):
                        if (
                            not _exact_scoped_axis_legacy_collision(
                                row, replaced,
                                intended_axis_id=payload.approved_axis_id,
                            )
                            and (
                                payload.approved_axis_id is None
                                or replaced.approved_axis_id
                                != payload.approved_axis_id
                                or replaced.approved_axis_version
                                != payload.expected_axis_version
                            )
                        ):
                            raise HTTPException(
                                409,
                                detail={
                                    "code": "character_trait_axis_supersession_mismatch",
                                    "message": "已批准轴与待替代特征不一致；不能自动替代",
                                },
                            )
                    validate_character_trait_supersession(
                        project_id=project_id,
                        character_key=row.character_key,
                        trait_type=row.trait_type,
                        trait_key=row.trait_key,
                        comparison_key=row.comparison_key,
                        origin=row.origin,
                        authority_tier=row.authority_tier,
                        scope=row.scope_payload,
                        valid_from_release_ordinal=(
                            row.valid_from_release_ordinal
                        ),
                        valid_until_release_ordinal=(
                            row.valid_until_release_ordinal
                        ),
                        superseded=replaced,
                    )
                except ValueError:
                    raise HTTPException(
                        409,
                        detail={
                            "code": "character_trait_supersession_conflict",
                            "message": "待替代的角色特征已发生变化",
                        },
                    ) from None
                db.add(
                    CharacterTraitReviewRow(
                        project_id=project_id,
                        candidate_id=replaced.id,
                        decision="supersede",
                        approved_axis_id=replaced.approved_axis_id,
                        approved_axis_version=replaced.approved_axis_version,
                        axis_alignment=replaced.axis_alignment,
                        axis_polarity=replaced.axis_polarity,
                        axis_positive_proposition_sha256=(
                            replaced.axis_positive_proposition_sha256
                        ),
                        expected_lock_version=replaced.lock_version,
                        idempotency_key=None,
                        comment=f"由候选 {row.id} 替代",
                        created_by_user_id=context.user_id,
                    )
                )
                replaced.review_state = "superseded"
                replaced.lock_version += 1
                replaced.reviewed_at = utc_now_naive()
                replaced.reviewed_by_user_id = context.user_id
        changed = db.execute(
            update(CharacterTraitCandidateRow)
            .where(
                CharacterTraitCandidateRow.id == row.id,
                CharacterTraitCandidateRow.project_id == project_id,
                CharacterTraitCandidateRow.review_state == "pending",
                CharacterTraitCandidateRow.lock_version == payload.expected_revision,
            )
            .values(
                review_state=(
                    "confirmed" if payload.decision == "confirm" else "rejected"
                ),
                lock_version=payload.expected_revision + 1,
                approved_axis_id=(approved_axis.id if approved_axis else None),
                approved_axis_version=(approved_axis.version if approved_axis else None),
                axis_alignment=payload.axis_alignment,
                axis_polarity=approved_axis_polarity,
                axis_positive_proposition_sha256=(
                    approved_axis.positive_proposition_sha256 if approved_axis else None
                ),
                reviewed_at=utc_now_naive(),
                reviewed_by_user_id=context.user_id,
            )
        ).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征候选已被审核，请刷新后重试",
                },
            )
        review = CharacterTraitReviewRow(
            project_id=project_id,
            candidate_id=row.id,
            decision=payload.decision,
            approved_axis_id=(approved_axis.id if approved_axis else None),
            approved_axis_version=(approved_axis.version if approved_axis else None),
            axis_alignment=payload.axis_alignment,
            axis_polarity=approved_axis_polarity,
            axis_positive_proposition_sha256=(
                approved_axis.positive_proposition_sha256 if approved_axis else None
            ),
            expected_lock_version=payload.expected_revision,
            idempotency_key=idempotency_key,
            comment=payload.comment,
            created_by_user_id=context.user_id,
        )
        db.add(review)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_trait_revision_conflict",
                    "message": "角色特征候选已被审核，请刷新后重试",
                },
            ) from None
        db.refresh(row)
        return {
            "candidate": serialize_character_trait_candidate(row),
            "decision_id": review.id,
            "deduplicated": False,
        }


@app.get("/api/v1/projects/{project_id}/drift-issues")
def list_character_drift_issues(
    project_id: str,
    character_key: Annotated[
        str | None, Query(min_length=1, max_length=160)
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    normalized_character_key: str | None = None
    if character_key is not None:
        try:
            normalized_character_key = normalize_character_key(character_key)
        except ValueError:
            raise HTTPException(422, "角色标识无效") from None
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        filters = [
            AnalysisRunRow.project_id == project_id,
            IssueRow.category == "character_drift",
            IssueRow.report_class == "formal",
        ]
        if normalized_character_key is not None:
            filters.append(
                IssueRow.extra["character_key"].as_string()
                == normalized_character_key
            )
        total = db.scalar(
            select(func.count())
            .select_from(IssueRow)
            .join(AnalysisRunRow, AnalysisRunRow.id == IssueRow.run_id)
            .where(*filters)
        ) or 0
        rows = list(
            db.execute(
                select(IssueRow, AnalysisRunRow.id)
                .join(AnalysisRunRow, AnalysisRunRow.id == IssueRow.run_id)
                .where(*filters)
                .order_by(AnalysisRunRow.created_at.desc(), IssueRow.id)
                .offset(offset)
                .limit(limit)
            ).all()
        )
        latest_feedback: dict[str, str] = {}
        issue_ids = {issue.id for issue, _ in rows}
        if issue_ids:
            feedback_rows = list(
                db.scalars(
                    select(FeedbackRow)
                    .where(FeedbackRow.issue_id.in_(issue_ids))
                    .order_by(
                        FeedbackRow.created_at.desc(),
                        FeedbackRow.id.desc(),
                    )
                ).all()
            )
            for feedback_row in feedback_rows:
                latest_feedback.setdefault(
                    feedback_row.issue_id, feedback_row.label
                )
        return {
            "project_id": project_id,
            "limit": limit,
            "offset": offset,
            "total": total,
            "has_more": offset + len(rows) < total,
            "items": [
                {
                    "run_id": run_id,
                    **_serialize_issue(issue),
                    "feedback_status": latest_feedback.get(
                        issue.id, "unreviewed"
                    ),
                }
                for issue, run_id in rows
            ],
        }


def _require_explicit_draft_plan(intent: dict) -> None:
    if intent["mode"] != "draft_review" or not intent["requested_target_document_ids"]:
        raise HTTPException(422, "只有显式选择审查目标的新稿审查可以预览或确认选材")


def _review_input_plan_changed() -> HTTPException:
    return HTTPException(409, detail={
        "code": "review_input_plan_changed",
        "message": "本次审查的资料已发生变化，请重新核对选材后再提交。",
    })


def rules_only_author_entry_enabled() -> bool:
    """Code-only capability; settings flags on ordinary instances do not grant it."""
    return local_pro_rules_only_choice(settings)


def _check_rules_only_request(payload: AnalysisRunIntentIn, context: AuthContext, *, submit=False) -> bool:
    has_interaction_fields = bool(
        {"rules_only_offer_scope", "rules_only_confirmation"} & payload.model_fields_set
    )
    if payload.review_execution is None:
        if has_interaction_fields:
            raise _review_format_request_error(RulesOnlyReviewUnavailable())
        return False
    if (context.role != "owner" or context.anonymous or not context.user_id
            or not rules_only_author_entry_enabled()
            or payload.mode != "draft_review" or not payload.target_document_ids
            or payload.character_review_enabled is not False
            or "character_review_enabled" not in payload.model_fields_set
            or payload.character_baseline_run_id is not None
            or (submit and getattr(payload, "expected_review_plan_signature", None) is None)):
        raise _review_format_request_error(RulesOnlyReviewUnavailable())
    # The previously-tested internal V3 plan contract is unchanged. Every
    # reachable real factory entry also requires this separate interaction.
    if local_pro_rules_only_choice(settings) and (
        not context.session_id or payload.rules_only_offer_scope is None
        or (submit and not verified_preview_confirmation(
            settings.auth_secret_key, context, payload.rules_only_offer_scope,
            payload.expected_review_plan_signature, payload.rules_only_confirmation,
        ))
    ):
        raise _review_format_request_error(RulesOnlyReviewUnavailable())
    return True


def _review_format_request_error(exc: ReviewInputFormatUnavailable) -> HTTPException:
    if isinstance(exc, RulesOnlyReviewUnavailable):
        return HTTPException(409, detail={"code": "review_rules_only_unavailable", "message": str(exc)})
    if str(exc) == REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED:
        return HTTPException(409, detail={
            "code": "review_format_member_limit_exceeded",
            "message": REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED,
        })
    if str(exc) == REVIEW_FORMAT_INCOMPATIBLE:
        return HTTPException(409, detail={
            "code": "review_format_policy_incompatible",
            "message": REVIEW_FORMAT_INCOMPATIBLE,
        })
    return HTTPException(409, detail={
        "code": "review_format_proof_unavailable",
        "message": "本次用稿的实际格式或冻结版本无法核验，请先重新核对选材。",
    })


def _verified_rules_only_offer(
    db, context: AuthContext | None, project_id, documents, roles, coverage, selected_contexts,
):
    if (not local_pro_rules_only_choice(settings) or context is None or context.anonymous
            or context.role != "owner" or not context.session_id or not context.user_id):
        return None
    rules_coverage = {**coverage, "review_execution": RULES_ONLY_EXECUTION}
    try:
        require_rules_only_settings(settings, batch_mode="draft_review", coverage=rules_coverage)
        if not rules_coverage.get("requested_target_document_ids"):
            return None
        authority = rules_only_authority(
            db, project_id=project_id, author_id=context.user_id, workspace_id=context.workspace_id,
        )
        plan, frozen = build_explicit_format_review_input_plan(
            db, project_id=project_id, documents=documents, batch_roles=roles,
            coverage=rules_coverage, narrative_contexts=selected_contexts, rules_only_authority=authority,
        )
        if frozen is None:
            return None
        sources = rules_only_source_lists(plan, selected_contexts)
        if sources is None:
            return None
    except (ReviewInputFormatUnavailable, CharacterTraitSnapshotLimitExceeded, ValueError):
        return None
    return {
        "schema": RULES_ONLY_OFFER_SCHEMA, "project_id": project_id, "execution": RULES_ONLY_EXECUTION,
        "scope_sha256": offer_scope_sha256(context, plan["plan_signature"]),
        "intent": {key: value for key, value in plan["intent"].items() if key != "review_execution"},
        **sources,
    }


def _resolve_review_input_plan(
    db, project_id: str, request: AnalysisRunIntentIn, *, expected_signature: str | None = None,
) -> tuple[list[DocumentRow], dict[str, str], dict, dict]:
    """Legacy internal signature helper for existing frozen/compatibility callers."""
    documents, roles, coverage, plan, _ = _resolve_review_input_plan_with_format(
        db, project_id, request, expected_signature=expected_signature, allow_format_plan=False,
    )
    return documents, roles, coverage, plan


def _resolve_review_input_plan_with_format(
    db, project_id: str, request: AnalysisRunIntentIn, *, expected_signature: str | None = None,
    allow_format_plan: bool = True, allow_format_repair_preview: bool = False,
    rules_authority: str | None = None, author_interaction: AuthContext | None = None,
) -> tuple[list[DocumentRow], dict[str, str], dict, dict, ReviewFormatPlan | None]:
    selected_contexts: dict[str, dict] = {}
    try:
        documents, roles, coverage = _review_batch_selection(
            db, project_id=project_id, payload=request, selected_contexts_out=selected_contexts,
        )
        format_plan = None
        if allow_format_plan:
            plan, format_plan = build_explicit_format_review_input_plan(
                db, project_id=project_id, documents=documents, batch_roles=roles,
                coverage=coverage, narrative_contexts=selected_contexts,
                rules_only_authority=rules_authority,
            )
            if rules_authority is not None:
                require_rules_only_settings(settings, batch_mode=request.mode, coverage=coverage)
                if author_interaction is not None:
                    scope = offer_scope_sha256(author_interaction, plan["plan_signature"])
                    sources = rules_only_source_lists(plan, selected_contexts)
                    if scope != request.rules_only_offer_scope or sources is None:
                        raise _review_input_plan_changed()
                    plan = {**plan, **sources, "rules_only_offer_scope": scope}
            elif format_plan is not None:
                try:
                    require_ordinary_review_format(settings, batch_mode=request.mode, coverage=coverage)
                except ReviewInputFormatUnavailable as exc:
                    if (allow_format_repair_preview and expected_signature is None
                            and str(exc) == REVIEW_FORMAT_INCOMPATIBLE
                            and allows_review_format_repair_preview(settings, batch_mode=request.mode, coverage=coverage)):
                        repair = verified_review_format_repair_only(
                            documents, roles, plan, format_plan, selected_contexts,
                        )
                        if repair is not None:
                            failure = _review_format_request_error(exc)
                            raise HTTPException(409, detail={**failure.detail, "repair_only": repair}) from None
                        offer = _verified_rules_only_offer(
                            db, author_interaction, project_id, documents, roles, coverage, selected_contexts,
                        )
                        if offer is not None:
                            failure = _review_format_request_error(exc)
                            raise HTTPException(409, detail={**failure.detail, "rules_only_offer": offer}) from None
                    raise
        else:
            plan = build_review_input_plan(
                db, project_id=project_id, documents=documents, batch_roles=roles,
                coverage=coverage, narrative_contexts=selected_contexts,
            )
    except HTTPException as exc:
        if expected_signature is not None and exc.status_code in (400, 404, 409):
            raise _review_input_plan_changed() from None
        raise
    except CharacterTraitSnapshotLimitExceeded:
        if expected_signature is not None:
            raise _review_input_plan_changed() from None
        raise HTTPException(409, detail={
            "code": "character_profile_snapshot_limit_exceeded",
            "message": "已确认角色档案数量超过单次分析上限",
        }) from None
    except ReviewInputFormatUnavailable as exc:
        raise _review_format_request_error(exc) from None
    except ValueError:
        if expected_signature is not None:
            raise _review_input_plan_changed() from None
        raise HTTPException(409, detail={
            "code": "review_input_plan_unavailable",
            "message": "部分选材身份或角色档案暂不能核对，无法准备审查。",
        }) from None
    if expected_signature is not None and plan["plan_signature"] != expected_signature:
        raise _review_input_plan_changed()
    return documents, roles, coverage, plan, format_plan


@app.post("/api/v1/projects/{project_id}/analysis-runs/input-plan")
def preview_review_input_plan(
    project_id: str,
    payload: AnalysisRunIntentIn,
    response: Response,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Preview the author-selected inputs without resolving a provider or creating a run."""
    headers = {"Cache-Control": "private, no-store"}
    response.headers.update(headers)
    try:
        rules_only = _check_rules_only_request(payload, context)
        _require_explicit_draft_plan(_review_batch_intent(payload))
        with SessionLocal() as db:
            if db.get_bind().dialect.name == "sqlite":
                # sqlite3 legacy transaction mode does not BEGIN on SELECT.
                # A deferred read keeps one snapshot without taking the write lock.
                db.connection().exec_driver_sql("BEGIN")
            project = db.scalar(select(ProjectRow).where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            ).with_for_update(read=True))
            if project is None:
                raise HTTPException(404, "项目不存在")
            documents, batch_roles, coverage, plan, format_plan = _resolve_review_input_plan_with_format(
                db, project_id, payload,
                allow_format_repair_preview=context.role == "owner" and not context.anonymous,
                author_interaction=context if local_pro_rules_only_choice(settings) else None,
                rules_authority=(rules_only_authority(
                    db, project_id=project_id, author_id=context.user_id, workspace_id=context.workspace_id,
                ) if rules_only else None),
            )
            if coverage.get("character_review_enabled") is not True:
                # These advisories are not part of the signed plan and are never
                # evaluated by the submission/recheck paths.
                targets, backgrounds = structured_input_preflights(
                    documents, batch_roles, plan, format_plan=format_plan,
                )
                plan["structured_input_preflight"] = targets
                plan["structured_background_preflight"] = backgrounds
            if rules_only and "rules_only_offer_scope" in plan:
                plan["rules_only_confirmation"] = preview_confirmation(
                    settings.auth_secret_key, context, plan["rules_only_offer_scope"], plan["plan_signature"],
                )
            return plan
    except HTTPException as exc:
        raise HTTPException(
            exc.status_code, detail=exc.detail, headers={**(exc.headers or {}), **headers},
        ) from None


@app.post("/api/v1/projects/{project_id}/analysis-runs", status_code=202)
def start_analysis(
    project_id: str,
    payload: AnalysisRunIn | None = None,
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    request = payload or AnalysisRunIn()
    rules_only = _check_rules_only_request(request, context, submit=True)
    intent = _review_batch_intent(request)
    expected_signature = request.expected_review_plan_signature
    if expected_signature is not None:
        _require_explicit_draft_plan(intent)
    idempotency_key = _normalize_idempotency_key(idempotency_key_header)
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if project is None:
            raise HTTPException(404, "项目不存在")
        existing = _idempotent_run(db, project_id, idempotency_key)
        if existing is not None:
            _require_idempotency_operation(
                db,
                existing,
                retried_from_run_id=None,
                review_batch_intent=intent,
                expected_review_plan_signature=expected_signature,
                rules_only_actor_id=context.user_id if rules_only else None,
            )
            return _accepted_run_payload(db, existing, created=False)
        review_format_plan = None
        if expected_signature is None:
            documents, batch_roles, coverage = _review_batch_selection(
                db, project_id=project_id, payload=request,
            )
        else:
            documents, batch_roles, coverage, _, review_format_plan = _resolve_review_input_plan_with_format(
                db, project_id, request, expected_signature=expected_signature,
                author_interaction=context if rules_only and local_pro_rules_only_choice(settings) else None,
                rules_authority=(rules_only_authority(
                    db, project_id=project_id, author_id=context.user_id, workspace_id=context.workspace_id,
                ) if rules_only else None),
            )
            coverage["expected_review_plan_signature"] = expected_signature
            freeze_explicit_rule_exception_policy(request.mode, coverage, settings)
        timing = execution_limits_payload(settings)
        coverage["narrative_time_knowledge_policy"] = NARRATIVE_TIME_KNOWLEDGE_POLICY_V1
        coverage["knowledge_acquisition_proof_policy"] = KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2
        coverage["semantic_state_policy"] = SEMANTIC_STATE_POLICY_V1
        coverage["narrative_time_scope_policy"] = NARRATIVE_TIME_SCOPE_POLICY_V1
        if bounded_chinese_custody_scope(request.mode, coverage):
            coverage[BOUNDED_CHINESE_CUSTODY_POLICY_KEY] = BOUNDED_CHINESE_CUSTODY_POLICY_V1
        if timing is not None:
            coverage[EXECUTION_LIMITS_KEY] = timing
        if not rules_only:
            provider_runtime = account_provider_runtime(
                db, user_id=context.user_id, base_settings=settings
            )
            _require_character_review_provider(coverage, provider_runtime)
            enforce_daily_model_budget(
                db,
                context.workspace_id,
                model_available=provider_runtime.available,
            )
        run = AnalysisRunRow(
            project_id=project_id,
            requested_by_user_id=context.user_id,
            idempotency_key=idempotency_key,
            batch_mode=request.mode,
            sensitivity=request.sensitivity,
            batch_coverage=coverage,
        )
        if rules_only:
            run.provider_identity = dict(RULES_ONLY_IDENTITY)
        else:
            bind_account_provider_to_run(
                db, run, user_id=context.user_id, base_settings=settings
            )
        try:
            run, created = _create_run_or_load_winner(
                db,
                run,
                idempotency_key,
                lambda created_run: capture_run_inputs(
                    db,
                    created_run,
                    list(documents),
                    batch_roles=batch_roles,
                    review_format_plan=review_format_plan,
                ),
            )
        except ReviewInputFormatUnavailable as exc:
            db.rollback()
            raise _review_format_request_error(exc) from None
        except CharacterTraitSnapshotLimitExceeded:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_profile_snapshot_limit_exceeded",
                    "message": "已确认角色档案数量超过单次分析上限",
                },
            ) from None
        _require_idempotency_operation(
            db,
            run,
            retried_from_run_id=None,
            review_batch_intent=intent,
            expected_review_plan_signature=expected_signature,
            rules_only_actor_id=context.user_id if rules_only else None,
        )
        payload = _accepted_run_payload(db, run, created=created)
        run_id = run.id
    if created:
        _dispatch_created_run(run_id)
    return payload


@app.get("/api/v1/analysis-runs/{run_id}")
def get_run(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        row = _run_in_workspace(db, run_id, context.workspace_id)
        if not row: raise HTTPException(404, "分析任务不存在")
        return serialize_run(row, db)


@app.get("/api/v1/analysis-runs/{run_id}/relations")
def get_analysis_run_relations(
    run_id: str,
    response: Response,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    from .run_relations import RunRelationsNotFound, build_run_relations

    headers = {"Cache-Control": "private, no-store"}
    response.headers.update(headers)
    with SessionLocal() as db:
        try:
            return build_run_relations(db, run_id=run_id, workspace_id=context.workspace_id)
        except RunRelationsNotFound:
            raise HTTPException(404, "分析任务不存在", headers=headers) from None


@app.get("/api/v1/projects/{project_id}/analysis-runs")
def list_analysis_runs(
    project_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> list[dict]:
    with SessionLocal() as db:
        if not _project_in_workspace(db, project_id, context.workspace_id):
            raise HTTPException(404, "项目不存在")
        rows = db.scalars(
            select(AnalysisRunRow)
            .where(AnalysisRunRow.project_id == project_id)
            .order_by(
                AnalysisRunRow.created_at.desc(),
                AnalysisRunRow.id.desc(),
            )
        ).all()
        return [serialize_run(row, db) for row in rows]


@app.get("/api/v1/projects/{project_id}/run-catalog")
def list_run_catalog(
    project_id: str,
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
    status: RunCatalogStatus = "all",
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        try:
            return build_run_catalog(
                db,
                project_id=project_id,
                workspace_id=context.workspace_id,
                page=page,
                page_size=page_size,
                status=status,
                prices_configured=(
                    settings.model_input_price_per_million is not None
                    and settings.model_output_price_per_million is not None
                ),
            )
        except RunCatalogNotFound:
            raise HTTPException(
                404, RUN_CATALOG_NOT_FOUND_MESSAGE,
                headers=RUN_CATALOG_NO_STORE_HEADERS,
            ) from None


@app.post("/api/v1/analysis-runs/{run_id}/cancel", status_code=202)
def cancel_run(
    run_id: str,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    with SessionLocal() as db:
        row = _run_in_workspace(db, run_id, context.workspace_id)
        if not row: raise HTTPException(404, "分析任务不存在")
        if row.status == "cancelled" and row.cancel_requested:
            return {"id": row.id, "cancel_requested": True, "already_requested": True}
        if row.status in {"completed", "failed", "cancelled"}:
            raise HTTPException(409, f"终态任务不能取消：{row.status}")
        cancelled_before_start = db.execute(
            update(AnalysisRunRow)
            .where(
                AnalysisRunRow.id == run_id,
                AnalysisRunRow.status == "queued",
                AnalysisRunRow.cancel_requested.is_(False),
            )
            .values(
                status="cancelled",
                cancel_requested=True,
                completed_at=utc_now_naive(),
            )
        ).rowcount
        if cancelled_before_start == 1:
            db.add(
                RunEventRow(
                    run_id=run_id,
                    stage="cancelled",
                    progress=100,
                    message="任务在工作进程开始前已取消",
                )
            )
            db.commit()
            return {"id": row.id, "cancel_requested": True, "already_requested": False}
        changed = db.execute(
            update(AnalysisRunRow)
            .where(
                AnalysisRunRow.id == run_id,
                AnalysisRunRow.status.in_(("queued", "running")),
                AnalysisRunRow.cancel_requested.is_(False),
            )
            .values(cancel_requested=True)
        ).rowcount
        if changed != 1:
            db.rollback()
            db.refresh(row)
            if row.status == "cancelled" and row.cancel_requested:
                return {"id": row.id, "cancel_requested": True, "already_requested": True}
            if row.status in {"completed", "failed", "cancelled"}:
                raise HTTPException(409, f"终态任务不能取消：{row.status}")
            return {"id": row.id, "cancel_requested": True, "already_requested": True}
        db.commit()
        return {"id": row.id, "cancel_requested": True, "already_requested": False}


@app.post("/api/v1/analysis-runs/{run_id}/retry", status_code=202)
def retry_run(
    run_id: str,
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    idempotency_key = _normalize_idempotency_key(idempotency_key_header)
    with SessionLocal() as db:
        old = _run_in_workspace(db, run_id, context.workspace_id)
        if not old: raise HTTPException(404, "分析任务不存在")
        if has_rules_only_profile(old):
            raise _review_format_request_error(RulesOnlyReviewUnavailable())
        existing = _idempotent_run(db, old.project_id, idempotency_key)
        if existing is not None:
            _require_idempotency_operation(
                db, existing, retried_from_run_id=run_id
            )
            return _accepted_run_payload(db, existing, created=False)
        if old.status not in {"failed", "cancelled"}:
            raise HTTPException(409, "仅失败或已取消任务可以重试")
        try:
            frozen_review_format = load_run_review_format(db, old)
            if frozen_review_format is not None:
                require_ordinary_review_format(
                    settings,
                    batch_mode=old.batch_mode or "full_review",
                    coverage=old.batch_coverage,
                )
        except ReviewInputFormatUnavailable as exc:
            raise _review_format_request_error(exc) from None
        snapshot_count = db.scalar(
            select(func.count())
            .select_from(AnalysisRunInputRow)
            .where(AnalysisRunInputRow.run_id == run_id)
        )
        if not snapshot_count:
            raise HTTPException(409, MISSING_SNAPSHOT_ERROR)
        provider_runtime = account_provider_runtime(
            db, user_id=context.user_id, base_settings=settings
        )
        _require_character_review_provider(old.batch_coverage or {}, provider_runtime)
        enforce_daily_model_budget(
            db,
            context.workspace_id,
            model_available=provider_runtime.available,
        )
        row = AnalysisRunRow(
            project_id=old.project_id,
            requested_by_user_id=context.user_id,
            idempotency_key=idempotency_key,
            batch_mode=old.batch_mode or "full_review",
            sensitivity=old.sensitivity or "balanced",
            batch_coverage=json.loads(
                json.dumps(old.batch_coverage or {}, ensure_ascii=False)
            ),
        )
        bind_account_provider_to_run(
            db, row, user_id=context.user_id, base_settings=settings
        )
        try:
            row, created = _create_run_or_load_winner(
                db,
                row,
                idempotency_key,
                lambda created_run: copy_run_inputs(db, old.id, created_run),
            )
        except ReviewInputFormatUnavailable as exc:
            raise _review_format_request_error(exc) from None
        _require_idempotency_operation(
            db, row, retried_from_run_id=run_id
        )
        payload = _accepted_run_payload(db, row, created=created)
        new_id = row.id
    if created:
        _dispatch_created_run(new_id)
    return payload


def _recheck_input_signature(baseline, documents, source_signature: str) -> str:
    """Bind a preview to the exact authorized selection, not just equal names."""
    return payload_sha256({
        "schema_version": "recheck-input-v1",
        "project_id": baseline.project_id,
        "baseline_run_id": baseline.id,
        "selected_document_ids": [document.id for document in documents],
        "source_signature": source_signature,
    })


def _recheck_material_selection(db, baseline, character_choice: dict):
    """Use the same logical targets and current authority for preview and POST."""
    baseline_run_id = baseline.id
    try:
        _load_verified_snapshot(db, baseline_run_id)
    except RuntimeError:
        raise HTTPException(409, detail={"code": "snapshot_unavailable", "message": "冻结输入缺失或不完整，无法准备复检"}) from None
    baseline_inputs = list(
        db.scalars(
            select(AnalysisRunInputRow)
            .where(AnalysisRunInputRow.run_id == baseline_run_id)
            .order_by(AnalysisRunInputRow.ordinal)
        ).all()
    )
    if not baseline_inputs:
        raise HTTPException(409, MISSING_SNAPSHOT_ERROR)
    expected = (baseline.batch_coverage or {}).get("selected_document_ids")
    if ([row.ordinal for row in baseline_inputs] != list(range(len(baseline_inputs)))
            or isinstance(expected, list) and set(expected) != {row.document_id for row in baseline_inputs}):
        raise HTTPException(409, detail={"code": "snapshot_unavailable", "message": "冻结输入不完整，无法准备复检"})
    batch_mode = baseline.batch_mode or "full_review"
    sensitivity = baseline.sensitivity or "balanced"
    target_document_ids: list[str] | None = None
    if batch_mode == "draft_review":
        baseline_metadata = run_input_metadata(db, baseline_run_id)
        logical_target_names = {
            str(item["document_name"]).casefold()
            for item in baseline_metadata
            if item.get("batch_role") == "target"
        }
        if not logical_target_names:
            raise HTTPException(
                409,
                detail={
                    "code": "missing_draft_review_targets",
                    "message": "基准运行缺少可复检的冻结目标",
                },
            )
        current_targets = list(
            db.scalars(
                select(DocumentRow)
                .where(
                    DocumentRow.project_id == baseline.project_id,
                    DocumentRow.active.is_(True),
                    func.lower(DocumentRow.name).in_(logical_target_names),
                )
                .order_by(DocumentRow.created_at, DocumentRow.id)
            ).all()
        )
        if {row.name.casefold() for row in current_targets} != logical_target_names:
            raise HTTPException(
                409,
                detail={
                    "code": "logical_target_missing",
                    "message": "草稿目标的当前活动版本缺失，无法复检",
                },
            )
        target_document_ids = [row.id for row in current_targets]
    recheck_request = AnalysisRunIn(
        **character_choice,
        mode=batch_mode,
        sensitivity=sensitivity,
        target_document_ids=target_document_ids,
        no_formal_context_expected=bool(
            (baseline.batch_coverage or {}).get(
                "no_formal_context_expected", False
            )
        ),
    )
    documents, batch_roles, coverage = _review_batch_selection(
        db,
        project_id=baseline.project_id,
        payload=recheck_request,
    )
    return baseline_inputs, documents, batch_roles, coverage


@app.get("/api/v1/analysis-runs/{run_id}/material-impact")
def get_material_impact(
    run_id: str,
    response: Response,
    offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
    issue_offset: int = Query(0, ge=0), issue_limit: int = Query(30, ge=1, le=100),
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    from .material_change_impact import material_impact
    from .service import frozen_run_source_state, current_project_source_state

    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在")
        if has_unexecutable_review_format(db, run):
            # The legacy impact/recheck selector cannot compare an input with
            # a new frozen interpretation (or an orphaned proof). Do not
            # advertise a source signature, changed-input verdict, or usable
            # comparison while that policy is unsupported here.
            return material_impact(
                db,
                run,
                selected=None,
                batch_roles={},
                recheck={
                    "inputs_changed": None,
                    "can_prepare": False,
                    "reason": "recheck_review_format_incompatible",
                    "input_signature": None,
                },
                comparison_status="unavailable",
                traits_changed=None,
                offset=offset,
                limit=limit,
                issue_offset=issue_offset,
                issue_limit=issue_limit,
            )
        selected, roles, changed, traits_changed = None, {}, None, None
        input_signature = None
        reason, comparison = None, "complete"
        try:
            _, selected, roles, _ = _recheck_material_selection(db, run, {})
            before = frozen_run_source_state(db, run.id)
            after = current_project_source_state(db, run.project_id, selected, batch_roles=roles)
            current_signature = payload_sha256(after)
            input_signature = _recheck_input_signature(run, selected, current_signature)
            changed = payload_sha256(before) != current_signature
            traits_changed = before["character_profile_snapshot_sha256"] != after["character_profile_snapshot_sha256"]
            if not changed:
                reason = "no_document_changes"
        except HTTPException as exc:
            reason = exc.detail.get("code", "current_sources_unavailable") if isinstance(exc.detail, dict) else "no_documents"
            if reason == "snapshot_unavailable": comparison = "unavailable"
        except CharacterTraitSnapshotLimitExceeded:
            reason = "character_profile_snapshot_limit_exceeded"
        except ValueError:
            reason = "current_sources_unavailable"
            comparison = "unavailable"
        if run.status != "completed":
            reason = "run_not_completed"
        return material_impact(db, run, selected=selected, batch_roles=roles,
            recheck=dict(inputs_changed=changed, can_prepare=reason is None, reason=reason,
                         input_signature=input_signature),
            comparison_status=comparison, traits_changed=traits_changed,
            offset=offset, limit=limit, issue_offset=issue_offset, issue_limit=issue_limit)


@app.post("/api/v1/analysis-runs/{baseline_run_id}/rechecks", status_code=202)
def start_recheck(
    baseline_run_id: str,
    payload: RecheckIn | None = None,
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=128)
    ] = None,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    """Analyze the project's current revision against one frozen baseline."""
    idempotency_key = _normalize_idempotency_key(idempotency_key_header)
    expected_input_signature = payload.expected_input_signature if payload else None
    with SessionLocal() as db:
        _begin_project_write_transaction(db)
        baseline = _run_in_workspace(db, baseline_run_id, context.workspace_id)
        if baseline is None:
            raise HTTPException(404, "基准分析任务不存在")
        character_choice = {}
        if settings.character_review_requires_opt_in:
            enabled = payload.character_review_enabled if payload else False
            character_choice["character_review_enabled"] = enabled
            if enabled:
                source = baseline.batch_coverage or {}
                if (
                    baseline.batch_mode != "draft_review"
                    or source.get("character_review_enabled") is not True
                    or not source.get("character_baseline_run_id")
                ):
                    raise HTTPException(409, detail={"code": "character_baseline_not_ready"})
                character_choice["character_baseline_run_id"] = source["character_baseline_run_id"]
        elif payload and "character_review_enabled" in payload.model_fields_set:
            raise HTTPException(422, "此实例不支持逐次选择角色审查")
        existing = _idempotent_run(db, baseline.project_id, idempotency_key)
        if existing is not None:
            _require_idempotency_operation(
                db,
                existing,
                retried_from_run_id=None,
                recheck_baseline_run_id=baseline_run_id,
                recheck_character_review=character_choice.get("character_review_enabled"),
                recheck_expected_input_signature=expected_input_signature,
            )
            comparison = db.scalar(
                select(AnalysisRunComparisonRow).where(
                    AnalysisRunComparisonRow.target_run_id == existing.id
                )
            )
            payload = _accepted_run_payload(db, existing, created=False)
            return {
                **payload,
                "baseline_run_id": baseline_run_id,
                "comparison_id": comparison.id,
                "comparison_status": comparison.status,
            }
        if baseline.status != "completed":
            raise HTTPException(409, "只有已完成的分析任务可以作为复检基准")
        if has_unexecutable_review_format(db, baseline):
            raise HTTPException(409, detail={
                "code": "recheck_review_format_incompatible",
                "message": "该基准任务的冻结用稿解释方式暂不能安全复检。",
            })
        locked_project = db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.id == baseline.project_id,
                ProjectRow.workspace_id == context.workspace_id,
            )
            .with_for_update()
        )
        if locked_project is None:
            raise HTTPException(404, "项目不存在")
        baseline_inputs, documents, batch_roles, coverage = _recheck_material_selection(db, baseline, character_choice)
        batch_mode = baseline.batch_mode or "full_review"
        sensitivity = baseline.sensitivity or "balanced"
        coverage["recheck_baseline_run_id"] = baseline_run_id
        if expected_input_signature is not None:
            coverage["recheck_expected_input_signature"] = expected_input_signature
        coverage["narrative_time_knowledge_policy"] = NARRATIVE_TIME_KNOWLEDGE_POLICY_V1
        coverage["knowledge_acquisition_proof_policy"] = KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2
        coverage["semantic_state_policy"] = SEMANTIC_STATE_POLICY_V1
        coverage["narrative_time_scope_policy"] = NARRATIVE_TIME_SCOPE_POLICY_V1
        if bounded_chinese_custody_scope(batch_mode, coverage):
            coverage[BOUNDED_CHINESE_CUSTODY_POLICY_KEY] = BOUNDED_CHINESE_CUSTODY_POLICY_V1
        timing = execution_limits_payload(settings)
        if timing is not None:
            coverage[EXECUTION_LIMITS_KEY] = timing
        try:
            baseline_signature = frozen_run_source_signature(
                db, baseline_run_id
            )
            current_signature = current_project_source_signature(
                db,
                baseline.project_id,
                documents,
                batch_roles=batch_roles,
            )
        except CharacterTraitSnapshotLimitExceeded:
            raise HTTPException(
                409,
                detail={
                    "code": "character_profile_snapshot_limit_exceeded",
                    "message": "已确认角色档案数量超过单次分析上限",
                },
            ) from None
        if (expected_input_signature is not None
                and expected_input_signature != _recheck_input_signature(baseline, documents, current_signature)):
            # Still inside the same project write transaction as selection and
            # capture_run_inputs. Refuse before provider setup, charging or run
            # creation; never silently switch the author's reviewed revision.
            raise HTTPException(409, detail={
                "code": "recheck_inputs_changed",
                "message": "准备复检的资料已发生变化，请重新核对文稿版本和资料身份后再提交。",
            })
        if baseline_signature == current_signature:
            raise HTTPException(
                409,
                detail={
                    "code": "no_document_changes",
                    "message": "当前活动文档与基准运行的冻结输入相同，请先保存新版本",
                },
            )
        # A recheck compares changes in the manuscript, not a change in the
        # detector. Only a baseline that resolves to the same frozen policy may
        # opt this recheck into V1. Never silently downgrade that baseline.
        if frozen_explicit_rule_exception_policy(
            baseline.batch_mode, baseline.batch_coverage,
        ) == EXPLICIT_RULE_EXCEPTION_POLICY_V1:
            if expected_input_signature is not None:
                freeze_explicit_rule_exception_policy(batch_mode, coverage, settings)
            if frozen_explicit_rule_exception_policy(
                batch_mode, coverage,
            ) != EXPLICIT_RULE_EXCEPTION_POLICY_V1:
                raise HTTPException(409, detail={
                    "code": "recheck_rule_exception_policy_incompatible",
                    "message": (
                        "请先重新核对本次用稿，再启动复检。未核对的复检不能沿用基准报告的许可判定规则。"
                        if expected_input_signature is None else
                        "当前审查设置无法沿用基准报告的许可判定规则，不能与该基准复检。"
                        "你可以按当前设置发起新的独立审查。"
                    ),
                })
        provider_runtime = account_provider_runtime(
            db, user_id=context.user_id, base_settings=settings
        )
        _require_character_review_provider(coverage, provider_runtime)
        enforce_daily_model_budget(
            db,
            context.workspace_id,
            model_available=provider_runtime.available,
        )
        row = AnalysisRunRow(
            project_id=baseline.project_id,
            requested_by_user_id=context.user_id,
            idempotency_key=idempotency_key,
            batch_mode=batch_mode,
            sensitivity=sensitivity,
            batch_coverage=coverage,
        )
        bind_account_provider_to_run(
            db, row, user_id=context.user_id, base_settings=settings
        )

        # A signing token binds the author's selected documents, not the
        # comparison policy. The latter is a server decision frozen with the
        # run and its pending comparison, never assigned on idempotent replay.
        character_review_requested = character_choice.get(
            "character_review_enabled", settings.enable_character_consistency
        )
        freeze_comparison_strategy = (
            expected_input_signature is not None
            and batch_mode == "draft_review"
            and character_review_requested is False
        )

        def prepare_recheck(created_run: AnalysisRunRow) -> None:
            capture_run_inputs(
                db,
                created_run,
                documents,
                batch_roles=batch_roles,
            )
            db.flush()
            target_inputs = list(
                db.scalars(
                    select(AnalysisRunInputRow)
                    .where(AnalysisRunInputRow.run_id == created_run.id)
                    .order_by(AnalysisRunInputRow.ordinal)
                ).all()
            )
            comparison_provenance = {
                "matcher_version": LEGACY_V2_MATCHER_VERSION,
                "input_diff": build_input_diff(baseline_inputs, target_inputs),
                "semantic_equivalence_guaranteed": False,
            }
            if freeze_comparison_strategy:
                comparison_provenance[COMPARISON_STRATEGY_KEY] = SIGNED_ORDINARY_COMPARISON_STRATEGY
            db.add(
                AnalysisRunComparisonRow(
                    project_id=baseline.project_id,
                    baseline_run_id=baseline_run_id,
                    target_run_id=created_run.id,
                    matcher_version=LEGACY_V2_MATCHER_VERSION,
                    status="pending",
                    summary={},
                    provenance=comparison_provenance,
                )
            )

        try:
            row, created = _create_run_or_load_winner(
                db, row, idempotency_key, prepare_recheck
            )
        except CharacterTraitSnapshotLimitExceeded:
            db.rollback()
            raise HTTPException(
                409,
                detail={
                    "code": "character_profile_snapshot_limit_exceeded",
                    "message": "已确认角色档案数量超过单次分析上限",
                },
            ) from None
        _require_idempotency_operation(
            db,
            row,
            retried_from_run_id=None,
            recheck_baseline_run_id=baseline_run_id,
            recheck_character_review=character_choice.get("character_review_enabled"),
            recheck_expected_input_signature=expected_input_signature,
        )
        comparison = db.scalar(
            select(AnalysisRunComparisonRow).where(
                AnalysisRunComparisonRow.target_run_id == row.id
            )
        )
        payload = {
            **_accepted_run_payload(db, row, created=created),
            "baseline_run_id": baseline_run_id,
            "comparison_id": comparison.id,
            "comparison_status": comparison.status,
        }
        target_run_id = row.id
    if created:
        _dispatch_created_run(target_run_id)
    return payload


def _serialize_issue(row: IssueRow | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row.id,
        "report_class": row.report_class,
        "category": row.category,
        "severity": row.severity,
        "confidence": row.confidence,
        "title": row.title,
        "explanation": row.explanation,
        "evidence": row.evidence,
        "suggestion": row.suggestion,
        "metadata": (
            _without_private_character_metadata({key: value for key, value in row.extra.items() if key != MATERIAL_REVIEW_KEY})
            if isinstance(row.extra, dict) else row.extra
        ),
    }


def _safe_review_clue_payload(
    row: IssueRow,
    *,
    legacy_frozen_documents=None,
    legacy_source_index=None,
    confirmed_trait_evidence_by_candidate=None,
) -> dict | None:
    """Reject malformed old rows individually before returning contentful clues."""

    if row.report_class != "review_clue" or row.category != "character_drift":
        return None
    try:
        if str(UUID(row.id)) != row.id.lower():
            return None
    except (TypeError, ValueError, AttributeError):
        return None
    metadata = row.extra
    if not isinstance(metadata, dict) or (
        metadata.get("final_outcome")
        not in {"needs_confirmation", "unverifiable"}
    ):
        return None
    reason = metadata.get("review_reason")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 128:
        return None
    if (
        not isinstance(row.title, str) or not 1 <= len(row.title.strip()) <= 300
        or not isinstance(row.explanation, str)
        or not 1 <= len(row.explanation.strip()) <= 4_000
        or not isinstance(row.evidence, list)
        or not 2 <= len(row.evidence) <= 12
    ):
        return None
    refs: list[tuple[str, str, int, int, str]] = []
    for span in row.evidence:
        if not isinstance(span, dict):
            return None
        document_id = span.get("document_id")
        document_name = span.get("document_name")
        text = span.get("text")
        line_start = span.get("line_start")
        line_end = span.get("line_end")
        if (
            not isinstance(document_id, str)
            or not 1 <= len(document_id.strip()) <= 200
            or not isinstance(document_name, str)
            or not 1 <= len(document_name.strip()) <= 255
            or not isinstance(text, str)
            or not 1 <= len(text.strip()) <= 20_000
            or type(line_start) is not int or type(line_end) is not int
            or not 1 <= line_start <= line_end <= 10_000_000
        ):
            return None
        refs.append((document_id, document_name, line_start, line_end, text))
    if refs[0] == refs[1]:
        return None
    payload = _serialize_issue(row)
    if legacy_frozen_documents is None:
        return None
    try:
        parsed = ConsistencyIssue.model_validate(payload)
        verified, rejected = _verified_character_review_clues(
            (parsed,), legacy_frozen_documents,
            source_index=legacy_source_index,
            confirmed_trait_evidence_by_candidate=(
                confirmed_trait_evidence_by_candidate
            ),
        )
    except (TypeError, ValueError):
        return None
    if rejected or len(verified) != 1:
        return None
    return payload


def _comparison_feedback_snapshot(provenance: object) -> dict | None:
    if not isinstance(provenance, dict):
        return None
    snapshot = provenance.get("baseline_feedback_snapshot")
    if not isinstance(snapshot, dict):
        return None
    identifier = snapshot.get("id")
    label = snapshot.get("label")
    comment = snapshot.get("comment")
    created_at = snapshot.get("created_at")
    if (
        not isinstance(identifier, str)
        or not isinstance(label, str)
        or label not in {"accepted", "false_positive", "resolved"}
        or not isinstance(comment, str)
        or not isinstance(created_at, str)
    ):
        return None
    return {
        "id": identifier,
        "label": label,
        "comment": comment,
        "created_at": created_at,
    }


def _comparison_in_workspace(
    db, target_run_id: str, workspace_id: str,
) -> tuple[AnalysisRunRow, AnalysisRunComparisonRow]:
    target = _run_in_workspace(db, target_run_id, workspace_id)
    if target is None:
        raise HTTPException(404, "分析任务不存在")
    comparison = db.scalar(
        select(AnalysisRunComparisonRow).where(
            AnalysisRunComparisonRow.target_run_id == target_run_id
        )
    )
    if comparison is None:
        raise HTTPException(404, "该分析任务不是复检任务")
    baseline = _run_in_workspace(db, comparison.baseline_run_id, workspace_id)
    if (
        baseline is None
        or baseline.project_id != target.project_id
        or comparison.project_id != target.project_id
        or baseline.id == target.id
    ):
        # Never follow corrupt lineage into another project or workspace.
        raise HTTPException(404, "复检谱系不存在")
    if comparison.status == "ready" and (baseline.status != "completed" or target.status != "completed"):
        _comparison_unavailable()
    return target, comparison


_COMPARISON_ITEM_SIDES = {
    "no_longer_detected": {(True, False)},
    "persisting": {(True, True)},
    "new": {(False, True)},
    "unverifiable": {(True, False), (False, True)},
}


def _comparison_unavailable() -> None:
    raise HTTPException(
        409,
        detail={
            "code": "comparison_unavailable",
            "message": "这次复检的比较策略或冻结结果暂无法核实；不会重算旧报告或替换原反馈。",
        },
    )


def _readable_comparison_summary(
    comparison: AnalysisRunComparisonRow, target: AnalysisRunRow,
) -> dict:
    """Validate a stored compare result without comparing it to the current matcher."""
    version = comparison.matcher_version
    provenance = comparison.provenance
    summary = comparison.summary
    if (
        version not in ("issue-match-v1", LEGACY_V2_MATCHER_VERSION)
        or not isinstance(provenance, dict)
        or provenance.get("matcher_version", version) != version
        or (
            COMPARISON_STRATEGY_KEY in provenance
            and (
                version != LEGACY_V2_MATCHER_VERSION
                or provenance[COMPARISON_STRATEGY_KEY] != SIGNED_ORDINARY_COMPARISON_STRATEGY
                or not signed_ordinary_comparison_scope(comparison, target)
            )
        )
        or not isinstance(summary, dict)
    ):
        _comparison_unavailable()
    for key in (*_COMPARISON_ITEM_SIDES, "total_baseline", "total_target"):
        if type(summary.get(key)) is not int or summary[key] < 0:
            _comparison_unavailable()
    old_matched = summary["persisting"] + summary["no_longer_detected"]
    new_matched = summary["persisting"] + summary["new"]
    old_left = summary["total_baseline"] - old_matched
    new_left = summary["total_target"] - new_matched
    if min(old_left, new_left) < 0 or old_left + new_left != summary["unverifiable"]:
        _comparison_unavailable()
    return summary


@app.get("/api/v1/analysis-runs/{target_run_id}/comparison")
def get_run_comparison(
    target_run_id: str,
    outcome: ComparisonOutcome | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        target, comparison = _comparison_in_workspace(db, target_run_id, context.workspace_id)
        if target.status == "completed" and comparison.status == "pending":
            # SQLite does not implement SELECT FOR UPDATE. Start a fresh write
            # transaction, then recheck scope and readiness after taking its
            # writer lock. PostgreSQL locks the comparison row in the writer.
            # Ready GETs never reach this branch, even on version drift.
            db.rollback()
            _begin_project_write_transaction(db)
            target, comparison = _comparison_in_workspace(db, target_run_id, context.workspace_id)
            if target.status == "completed" and comparison.status == "pending":
                try:
                    with db.begin_nested():
                        comparison = materialize_run_comparison(db, target_run_id)
                except Exception:
                    with db.begin_nested():
                        comparison = mark_comparison_unverifiable(db, target_run_id)
                db.commit()

        if comparison is None or comparison.status not in ("ready", "pending"):
            _comparison_unavailable()
        ready_summary = (
            _readable_comparison_summary(comparison, target) if comparison.status == "ready" else None
        )

        effective_status = (
            "ready"
            if comparison.status == "ready"
            else target.status
            if target.status in {"failed", "cancelled"}
            else "pending"
        )
        payload = {
            "id": comparison.id,
            "project_id": comparison.project_id,
            "baseline_run_id": comparison.baseline_run_id,
            "target_run_id": comparison.target_run_id,
            "status": effective_status,
            "target_run_status": target.status,
            "matcher": {
                "version": comparison.matcher_version,
                "kind": "deterministic_heuristic",
                "semantic_equivalence_guaranteed": False,
            },
            "summary": ready_summary,
            "provenance": comparison.provenance,
            "created_at": comparison.created_at,
            "completed_at": comparison.completed_at,
            "page": {
                "outcome": outcome,
                "limit": limit,
                "offset": offset,
                "returned": 0,
                "total": 0,
                "has_more": False,
            },
            "items": [],
        }
        if ready_summary is None:
            return payload
        item_filter = [IssueComparisonItemRow.comparison_id == comparison.id]
        stored_counts = dict(db.execute(
            select(IssueComparisonItemRow.outcome, func.count())
            .where(*item_filter)
            .group_by(IssueComparisonItemRow.outcome)
        ).all())
        if set(stored_counts) - _COMPARISON_ITEM_SIDES.keys() or any(
            ready_summary[key] != stored_counts.get(key, 0) for key in _COMPARISON_ITEM_SIDES
        ):
            _comparison_unavailable()
        if outcome is not None:
            item_filter.append(IssueComparisonItemRow.outcome == outcome)
        total_items = ready_summary[outcome] if outcome is not None else sum(stored_counts.values())
        rows = list(
            db.scalars(
                select(IssueComparisonItemRow)
                .where(*item_filter)
                .order_by(IssueComparisonItemRow.outcome, IssueComparisonItemRow.id)
                .offset(offset)
                .limit(limit)
            ).all()
        )
        issue_ids = {
            issue_id
            for row in rows
            for issue_id in (row.baseline_issue_id, row.target_issue_id)
            if issue_id is not None
        }
        issues = (
            {
                row.id: row
                for row in db.scalars(
                    select(IssueRow).where(
                        IssueRow.id.in_(issue_ids),
                        IssueRow.report_class == "formal",
                        IssueRow.run_id.in_(
                            (comparison.baseline_run_id, comparison.target_run_id)
                        ),
                    )
                ).all()
            }
            if issue_ids
            else {}
        )
        baseline_issues = {
            issue_id: issue
            for issue_id, issue in issues.items()
            if issue.run_id == comparison.baseline_run_id
        }
        target_issues = {
            issue_id: issue
            for issue_id, issue in issues.items()
            if issue.run_id == comparison.target_run_id
        }
        for row in rows:
            sides = (row.baseline_issue_id is not None, row.target_issue_id is not None)
            if (
                sides not in _COMPARISON_ITEM_SIDES.get(row.outcome, ())
                or (sides[0] and row.baseline_issue_id not in baseline_issues)
                or (sides[1] and row.target_issue_id not in target_issues)
                or not isinstance(row.provenance, dict)
                or (
                    row.provenance.get("baseline_feedback_snapshot") is not None
                    and _comparison_feedback_snapshot(row.provenance) is None
                )
            ):
                _comparison_unavailable()
        payload["items"] = [
            {
                "id": row.id,
                "outcome": row.outcome,
                "baseline_issue": _serialize_issue(
                    baseline_issues.get(row.baseline_issue_id)
                ),
                "target_issue": _serialize_issue(
                    target_issues.get(row.target_issue_id)
                ),
                "match_method": row.match_method,
                "match_score": row.match_score,
                "provenance": row.provenance,
                "baseline_latest_feedback": _comparison_feedback_snapshot(
                    row.provenance
                ),
            }
            for row in rows
        ]
        payload["page"]["returned"] = len(rows)
        payload["page"]["total"] = total_items
        payload["page"]["has_more"] = offset + len(rows) < total_items
        return payload


@app.get("/api/v1/analysis-runs/{run_id}/evidence-preview")
def get_report_evidence_preview(
    run_id: str,
    response: Response,
    kind: EvidencePreviewKind,
    item_id: Annotated[str, Query(min_length=1, max_length=200)],
    evidence_index: Annotated[int, Query(ge=0, le=11)] = 0,
    offset: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 120,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    response.headers.update(EVIDENCE_PREVIEW_NO_STORE_HEADERS)
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(
                404, EVIDENCE_PREVIEW_NOT_FOUND_MESSAGE,
                headers=EVIDENCE_PREVIEW_NO_STORE_HEADERS,
            )
        try:
            return build_report_evidence_preview(
                db, run, workspace_id=context.workspace_id,
                kind=kind, item_id=item_id, evidence_index=evidence_index,
                offset=offset, limit=limit,
                safe_review_clue_payload=_safe_review_clue_payload,
            )
        except EvidencePreviewUnavailable as exc:
            raise HTTPException(
                exc.status_code, exc.detail, headers=EVIDENCE_PREVIEW_NO_STORE_HEADERS,
            ) from None


@app.get("/api/v1/analysis-runs/{run_id}/character-observations")
def get_character_observations(
    run_id: str,
    response: Response,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在", headers={"Cache-Control": "no-store"})
        try:
            return project_character_observations(db, run, offset=offset, limit=limit)
        except CharacterObservationIntegrityError:
            raise HTTPException(409, "角色观察快照完整性校验失败", headers={"Cache-Control": "no-store"}) from None


@app.get("/api/v1/analysis-runs/{run_id}/issues")
def get_issues(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> list[dict]:
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在")
        rows = db.scalars(select(IssueRow).where(
            IssueRow.run_id == run_id,
            IssueRow.report_class == "formal",
        )).all()
        chapter_scope = load_report_chapter_scope(db, run) if rows else None
        items = []
        for row in rows:
            item = _serialize_issue(row)
            if chapter_scope is not None:
                item[CHAPTER_TARGET_DOCUMENT_IDS] = chapter_scope.finding_ids(db, run, context.workspace_id, row)
            items.append(item)
        return items


@app.get("/api/v1/analysis-runs/{run_id}/review-clues")
def get_review_clues(
    run_id: str,
    response: Response,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在")
        clue_filter = (
            IssueRow.run_id == run_id,
            IssueRow.report_class == "review_clue",
        )
        total = db.scalar(
            select(func.count()).select_from(IssueRow).where(*clue_filter)
        ) or 0
        rows = db.scalars(
            select(IssueRow)
            .where(*clue_filter)
            .order_by(IssueRow.id)
            .limit(1025)
        ).all()
        scan_limited = total > len(rows)
        legacy_documents = None
        legacy_source_index = None
        confirmed_trait_evidence_by_candidate = None
        if rows:
            try:
                legacy_documents, _ = _load_verified_snapshot(db, run_id)
                legacy_source_index = _character_review_source_index(
                    legacy_documents
                )
                confirmed_trait_evidence_by_candidate = (
                    _character_review_snapshot_evidence_index(db, run_id)
                )
            except Exception:
                # A run without verifiable frozen inputs cannot prove the
                # displayed source lines. Keep its row, but omit content.
                legacy_documents = None
        chapter_scope = load_report_chapter_scope(db, run, verified_document_bodies={
            document.id: document.content for document in legacy_documents
        }) if legacy_documents is not None else None
        items: list[dict] = []
        valid_count = 0
        unavailable_count = 0
        for row in rows:
            payload = _safe_review_clue_payload(
                row,
                legacy_frozen_documents=legacy_documents,
                legacy_source_index=legacy_source_index,
                confirmed_trait_evidence_by_candidate=(
                    confirmed_trait_evidence_by_candidate
                ),
            )
            if payload is None:
                unavailable_count += 1
                continue
            valid_count += 1
            if len(items) < 64:
                material_review = project_material_review(db, run, row)
                if material_review is not None:
                    payload["material_review"] = material_review
                if chapter_scope is not None:
                    payload[CHAPTER_TARGET_DOCUMENT_IDS] = chapter_scope.finding_ids(
                        db, run, context.workspace_id, row, verified_evidence=confirmed_trait_evidence_by_candidate,
                    )
                items.append(payload)
        response.headers["Cache-Control"] = "private, no-store"
        scope_notes = project_habit_scope_notes(db, run, context.workspace_id)
        return {
            **({"habit_scope_notes": scope_notes} if scope_notes else {}),
            "items": items,
            "truncated": valid_count > 64,
            "unavailable_count": unavailable_count,
            "scan_limited": scan_limited,
        }


@app.get("/api/v1/analysis-runs/{run_id}/source-materials.zip")
def export_source_materials(
    run_id: str,
    document_id: Annotated[list[str], Query(min_length=1, max_length=100)],
    context: AuthContext = Depends(get_auth_context),
) -> Response:
    from .source_materials_export import build_source_materials_zip
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, detail={"code": "run_not_found", "message": "分析任务不存在"},
                                headers=SOURCE_MATERIAL_HEADERS)
        project = db.get(ProjectRow, run.project_id)
        try:
            archive = build_source_materials_zip(db, run, project_name=project.name,
                                                document_ids=document_id)
        except SourceMaterialsUnavailable as exc:
            raise HTTPException(exc.status_code, detail=exc.detail, headers=SOURCE_MATERIAL_HEADERS) from None
    return Response(content=archive, media_type="application/zip", headers={
        **SOURCE_MATERIAL_HEADERS, "Content-Disposition": 'attachment; filename="LoreGuard-source-materials.zip"',
    })


@app.post("/api/v1/analysis-runs/{run_id}/revision-packet.zip", response_class=Response)
def export_revision_packet(
    run_id: str,
    selection: RevisionPacketIn,
    context: AuthContext = Depends(require_csrf),
) -> Response:
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, detail={"code": "run_not_found", "message": "分析任务不存在"})
        project = db.get(ProjectRow, run.project_id)
        try:
            archive = build_revision_packet_zip(
                db, run, workspace_id=context.workspace_id, project_name=project.name,
                selection=selection, safe_review_clue_payload=_safe_review_clue_payload,
            )
        except SourceMaterialsUnavailable as exc:
            raise HTTPException(exc.status_code, detail=exc.detail) from None
    return Response(content=archive, media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="LoreGuard-revision-packet.zip"',
    })


@app.get("/api/v1/analysis-runs/{run_id}/export.md")
def export_markdown_report(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> Response:
    from .parser import STRUCTURED_INPUT_EXCLUSIONS_KEY
    from .report_evidence_preview import export_issue_evidence_sources
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在")
        if run.status != "completed":
            raise HTTPException(409, f"仅已完成任务可导出报告：{run.status}")
        project = db.get(ProjectRow, run.project_id)
        issues = [
            _serialize_issue(row)
            for row in db.scalars(
                select(IssueRow).where(
                    IssueRow.run_id == run_id,
                    IssueRow.report_class == "formal",
                ).order_by(IssueRow.id)
            ).all()
        ]
        issue_ids = [issue["id"] for issue in issues]
        evidence_sources = export_issue_evidence_sources(
            db, run, workspace_id=context.workspace_id, issues=issues,
            safe_review_clue_payload=_safe_review_clue_payload,
        )
        latest_feedback: dict[str, dict] = {}
        if issue_ids:
            feedback_rows = db.scalars(
                select(FeedbackRow)
                .where(FeedbackRow.issue_id.in_(issue_ids))
                .order_by(FeedbackRow.created_at.desc(), FeedbackRow.id.desc())
            ).all()
            for row in feedback_rows:
                latest_feedback.setdefault(
                    row.issue_id, {"label": row.label, "comment": row.comment}
                )
        clarification_rows = db.scalars(
            select(AnalysisRecordRow)
            .where(
                AnalysisRecordRow.run_id == run_id,
                AnalysisRecordRow.kind.in_(("clarification", "open_question")),
            )
            .order_by(AnalysisRecordRow.id)
        ).all()
        clarifications = [
            {
                "kind": row.kind,
                "text": (row.attrs or {}).get(
                    "question" if row.kind == "open_question" else "summary", ""
                ),
                "evidence": row.evidence,
            }
            for row in clarification_rows
        ]
        diagnostic = db.get(AnalysisDiagnosticRow, run_id)
        raw_diagnostics = diagnostic.payload if diagnostic else None
        frozen_inputs = run_input_metadata(db, run_id)
        excluded_items = structured_input_exclusion_items(
            frozen_inputs, raw_diagnostics if isinstance(raw_diagnostics, dict) else None,
        )
        report_inputs = []
        for frozen in frozen_inputs:
            document = {key: frozen[key] for key in (
                "document_name", "document_version", "document_role", "batch_role",
            )}
            if (item := excluded_items.get(frozen["document_id"])) is not None:
                document["unparsed_json_directive_item"] = item
            report_inputs.append(document)
        report_diagnostics = _public_diagnostics_payload(raw_diagnostics) if diagnostic else None
        if report_diagnostics is not None:
            report_diagnostics.pop(STRUCTURED_INPUT_EXCLUSIONS_KEY, None)
        markdown = render_markdown_report(
            project_name=project.name if project else "未知项目",
            run_id=run.id,
            completed_at=run.completed_at,
            input_documents=report_inputs,
            issues=issues,
            evidence_sources=evidence_sources,
            latest_feedback=latest_feedback,
            clarifications=clarifications,
            diagnostics=report_diagnostics,
        )
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="LoreGuard-report-{run_id}.md"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/api/v1/analysis-runs/{run_id}/item-journeys")
def get_item_journeys(
    run_id: str, response: Response,
    q: Annotated[str, Query(max_length=160)] = "",
    issue_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    view: Literal["verified", "pending", "all"] | None = None,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    from .item_journey import ItemJourneyNotFound, list_item_journeys
    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在", headers={"Cache-Control": "no-store"})
        try:
            return list_item_journeys(db, run, q=q, issue_id=issue_id, offset=offset, limit=limit, view=view)
        except ItemJourneyNotFound:
            raise HTTPException(404, "物品历程不存在", headers={"Cache-Control": "no-store"}) from None


@app.get("/api/v1/analysis-runs/{run_id}/item-journeys/{item_key}")
def get_item_journey_detail(
    run_id: str, item_key: str, response: Response,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    from .item_journey import ItemJourneyNotFound, get_item_journey
    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在", headers={"Cache-Control": "no-store"})
        try:
            return get_item_journey(db, run, item_key, offset=offset, limit=limit)
        except ItemJourneyNotFound:
            raise HTTPException(404, "物品历程不存在", headers={"Cache-Control": "no-store"}) from None


@app.get("/api/v1/analysis-runs/{run_id}/records")
def get_records(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    from .story_time_knowledge import story_time_links

    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if not run:
            raise HTTPException(404, "分析任务不存在")
        rows = list(db.scalars(
            select(AnalysisRecordRow)
            .where(AnalysisRecordRow.run_id == run_id)
        ).all())
        rows.sort(key=record_sort_key)
        warnings = [
            row.message
            for row in db.scalars(
                select(RunEventRow).where(
                    RunEventRow.run_id == run_id, RunEventRow.stage == "warning"
                )
            ).all()
        ]
        wordings = project_tentative_source_wording(db, run, rows)
        records = []
        for row in rows:
            record = {"id": row.id, "kind": row.kind, "attrs": row.attrs, "evidence": row.evidence}
            if row.id in wordings:
                record["source_wording"] = wordings[row.id]
            records.append(record)
        payload = {"records": records, "warnings": warnings, "record_count": len(records)}
        links = story_time_links(db, run, rows)
        if links:
            payload["story_time_links"] = links
        return payload


@app.get(
    "/api/v1/analysis-runs/{run_id}/clarifications",
    response_model=list[SemanticReviewItemOut],
)
def get_clarifications(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> list[SemanticReviewItemOut]:
    """Return only reviewable questions/gaps, never arbitrary record attrs."""
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if not run:
            raise HTTPException(404, "分析任务不存在")
        if run.status != "completed":
            raise HTTPException(409, f"仅已完成任务可读取待澄清结果：{run.status}")
        rows = db.scalars(
            select(AnalysisRecordRow)
            .where(
                AnalysisRecordRow.run_id == run_id,
                AnalysisRecordRow.kind.in_(("clarification", "open_question")),
            )
            .order_by(AnalysisRecordRow.id)
        ).all()
        result: list[SemanticReviewItemOut] = []
        for row in rows:
            attrs = row.attrs or {}
            is_question = row.kind == "open_question"
            result.append(
                SemanticReviewItemOut(
                    id=row.id,
                    kind=row.kind,
                    category=None if is_question else attrs.get("category"),
                    modality=attrs.get(
                        "modality",
                        SemanticModality.interrogative.value
                        if is_question
                        else SemanticModality.uncertain.value,
                    ),
                    source_scope=attrs.get("source_scope", SourceScope.unknown.value),
                    certainty=attrs.get("certainty", CertaintyLevel.unknown.value),
                    text=attrs.get("question" if is_question else "summary", ""),
                    evidence=EvidenceSpan.model_validate(row.evidence),
                )
            )
        return result


def _completed_visualization_rows(db, run_id: str, workspace_id: str):
    run = _run_in_workspace(db, run_id, workspace_id)
    if not run:
        raise HTTPException(404, "分析任务不存在")
    if run.status != "completed":
        raise HTTPException(409, f"仅已完成任务可生成可视化：{run.status}")
    records = list(db.scalars(
        select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)
    ).all())
    issues = list(db.scalars(
        select(IssueRow).where(
            IssueRow.run_id == run_id,
            IssueRow.report_class == "formal",
        )
    ).all())
    return records, issues


@app.get("/api/v1/analysis-runs/{run_id}/graph", response_model=GraphResponse)
def get_graph(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> GraphResponse:
    with SessionLocal() as db:
        records, issues = _completed_visualization_rows(
            db, run_id, context.workspace_id
        )
        return project_graph(run_id, records, issues)


@app.get("/api/v1/analysis-runs/{run_id}/timeline", response_model=TimelineResponse)
def get_timeline(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> TimelineResponse:
    with SessionLocal() as db:
        records, issues = _completed_visualization_rows(
            db, run_id, context.workspace_id
        )
        return project_timeline(run_id, records, issues)


@app.get("/api/v1/analysis-runs/{run_id}/diagnostics")
def get_diagnostics(
    run_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        if not _run_in_workspace(db, run_id, context.workspace_id):
            raise HTTPException(404, "分析任务不存在")
        row = db.get(AnalysisDiagnosticRow, run_id)
        return _public_diagnostics_payload(row.payload) if row else {
            "chunking": {"total_chunks": 0, "documents": []},
            "aliases": {"declaration_count": 0, "trace_count": 0, "traces": []},
            "retrieval": {"candidate_count": 0, "consumed_count": 0, "traces": []},
        }


def _without_private_character_metadata(payload):
    """Private review references may occur inside nested per-case traces."""
    if isinstance(payload, dict):
        return {
            key: _without_private_character_metadata(value)
            for key, value in payload.items()
            if key not in {"target_focus_review_v1", "failure_diagnostic_v1", "explanation_assertion_refs_v1", "growth_direction_refs_v1", "habit_prior_scene_refs_v1", "assertion_binding_v1", "semantic_state_refs_v1", "semantic_state", "narrative_time_scope_refs_v1", "narrative_time_scope", TENTATIVE_SOURCE_WORDING_REFS_KEY}
        }
    if isinstance(payload, list):
        return [_without_private_character_metadata(value) for value in payload]
    return payload


def _public_diagnostics_payload(payload: object) -> dict:
    if not isinstance(payload, dict):
        return {}
    public = {
        key: value for key, value in payload.items()
        if key not in {PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY, CLAIM_RESOLUTION_KEY}
    }
    stage = public.get("character_consistency")
    if isinstance(stage, dict):
        public["character_consistency"] = {
            k: v for k, v in stage.items()
            if k not in {HABIT_SCOPE_REFS_KEY, CLAIM_RESOLUTION_KEY}
        }
    return _without_private_character_metadata(public)


@app.get("/api/v1/analysis-runs/{run_id}/provisional-clues")
def get_provisional_clues(
    run_id: str,
    response: Response,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        run = _run_in_workspace(db, run_id, context.workspace_id)
        if run is None:
            raise HTTPException(404, "分析任务不存在")
        if run.status != "completed":
            raise HTTPException(409, "analysis_run_not_completed")
        diagnostic = db.get(AnalysisDiagnosticRow, run_id)
        if diagnostic is None:
            return {"items": [], "truncated": False}
        if not isinstance(diagnostic.payload, dict):
            raise HTTPException(409, "待复核线索数据无法核验")
        if PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY not in diagnostic.payload:
            return {"items": [], "truncated": False}
        payload = diagnostic.payload[PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY]
        frozen_inputs = list(db.scalars(
            select(AnalysisRunInputRow)
            .where(AnalysisRunInputRow.run_id == run_id)
            .order_by(AnalysisRunInputRow.ordinal, AnalysisRunInputRow.id)
        ).all())
        try:
            projection = project_provisional_draft_clues(payload, frozen_inputs)
        except ProvisionalCluesUnavailable:
            raise HTTPException(409, "待复核线索数据无法核验") from None
        chapter_scope = load_report_chapter_scope(db, run) if projection["items"] else None
        if chapter_scope is not None:
            for item, private_item in zip(projection["items"], payload["items"], strict=True):
                item[CHAPTER_TARGET_DOCUMENT_IDS] = chapter_scope.provisional_ids(item, private_item)
        return projection


@app.get("/api/v1/analysis-runs/{run_id}/events")
async def stream_events(
    run_id: str,
    last_event_id: int = 0,
    last_event_id_header: Annotated[int | None, Header(alias="Last-Event-ID")] = None,
    context: AuthContext = Depends(get_auth_context),
):
    # Authorize before returning StreamingResponse so an unrelated run id is a
    # normal 404 and never establishes an SSE connection.
    with SessionLocal() as db:
        if not _run_in_workspace(db, run_id, context.workspace_id):
            raise HTTPException(404, "分析任务不存在")

    async def generate():
        cursor = max(last_event_id, last_event_id_header or 0)
        while True:
            with SessionLocal() as db:
                run = db.get(AnalysisRunRow, run_id)
                if not run:
                    yield "event: error\ndata: {\"message\":\"run not found\"}\n\n"; return
                rows = db.scalars(select(RunEventRow).where(RunEventRow.run_id == run_id, RunEventRow.id > cursor).order_by(RunEventRow.id)).all()
                for row in rows:
                    cursor = row.id
                    yield f"id: {row.id}\nevent: progress\ndata: {json.dumps({'stage': row.stage, 'progress': row.progress, 'message': row.message}, ensure_ascii=False)}\n\n"
                terminal = run.status in {"completed", "failed", "cancelled"}
                terminal_payload = {
                    "status": run.status,
                    "error": safe_persisted_analysis_error(run.error),
                }
            if terminal:
                yield f"event: terminal\ndata: {json.dumps(terminal_payload, ensure_ascii=False)}\n\n"
                return
            yield ": heartbeat\n\n"
            await asyncio.sleep(0.35)
    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/v1/issues/{issue_id}/feedback", status_code=201)
def feedback(
    issue_id: str,
    payload: FeedbackIn,
    response: Response,
    context: AuthContext = Depends(require_csrf),
) -> dict:
    if payload.label not in {"accepted", "false_positive", "resolved"}:
        raise HTTPException(422, "label 必须是 accepted、false_positive 或 resolved")
    with SessionLocal() as db:
        issue = _issue_in_workspace(db, issue_id, context.workspace_id)
        if issue is None:
            raise HTTPException(404, "问题不存在")
        if issue.report_class != "formal":
            raise HTTPException(409, "待复核线索不支持问题反馈")
        latest = db.scalar(
            select(FeedbackRow)
            .where(FeedbackRow.issue_id == issue_id)
            .order_by(FeedbackRow.created_at.desc())
            .limit(1)
        )
        if latest and latest.label == payload.label and latest.comment == payload.comment:
            response.status_code = 200
            count = db.scalar(
                select(func.count()).select_from(FeedbackRow).where(FeedbackRow.issue_id == issue_id)
            ) or 0
            return {
                "id": latest.id, "issue_id": issue_id, "label": latest.label,
                "comment": latest.comment, "created_at": latest.created_at,
                "history_count": count, "duplicate_ignored": True,
            }
        row = FeedbackRow(
            issue_id=issue_id,
            created_by_user_id=context.user_id,
            label=payload.label,
            comment=payload.comment,
        )
        db.add(row); db.commit()
        count = db.scalar(
            select(func.count()).select_from(FeedbackRow).where(FeedbackRow.issue_id == issue_id)
        ) or 0
        return {
            "id": row.id, "issue_id": issue_id, "label": row.label,
            "comment": row.comment, "created_at": row.created_at,
            "history_count": count, "duplicate_ignored": False,
        }


@app.get("/api/v1/issues/{issue_id}/feedback")
def feedback_history(
    issue_id: str,
    context: AuthContext = Depends(get_auth_context),
) -> dict:
    with SessionLocal() as db:
        if not _issue_in_workspace(db, issue_id, context.workspace_id):
            raise HTTPException(404, "问题不存在")
        rows = db.scalars(
            select(FeedbackRow)
            .where(FeedbackRow.issue_id == issue_id)
            .order_by(FeedbackRow.created_at.desc())
        ).all()
        history = [
            {"id": row.id, "label": row.label, "comment": row.comment, "created_at": row.created_at}
            for row in rows
        ]
        return {"issue_id": issue_id, "latest": history[0] if history else None, "history": history}


@app.get("/api/v1/evaluations/{evaluation_id}")
def evaluation(
    evaluation_id: str,
    _context: AuthContext = Depends(get_auth_context),
) -> dict:
    if evaluation_id not in {"baseline", "latest"}: raise HTTPException(404, "仅内置 baseline/latest 评测")
    return {
        "benchmark_kind": "rule-engine synthetic directive regression",
        "natural_language_evaluation": False,
        "warning": "显式 @directive 回归只验证规则接线，不代表自然文本准确率。",
        "metrics": run_evaluation().model_dump(),
    }


@app.get("/metrics")
def metrics():
    try:
        database_metrics = render_analysis_metrics(SessionLocal)
    except AnalysisMetricsUnavailable:
        body = (
            "# HELP loreguard_analysis_metrics_database_available "
            "Whether this analysis metrics scrape was derived from the database.\n"
            "# TYPE loreguard_analysis_metrics_database_available gauge\n"
            "loreguard_analysis_metrics_database_available 0\n"
        )
        return Response(
            content=body,
            status_code=503,
            media_type=CONTENT_TYPE_LATEST,
        )
    return Response(
        content=generate_latest() + database_metrics,
        media_type=CONTENT_TYPE_LATEST,
    )


# Production build can be experienced with one Python process. API routes are
# registered first, then the single-page app handles every remaining path.
frontend_dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", SpaStaticFiles(directory=frontend_dist, html=True), name="web")
