import type { DocumentRole } from "../../documentContext.ts";

export const publicationStatuses = [
  ["unknown", "待确认"],
  ["draft", "草稿"],
  ["in_review", "审阅中"],
  ["published", "已发布"],
  ["retired", "已归档"],
] as const;

export type PublicationStatus = (typeof publicationStatuses)[number][0];
export type ReviewSensitivity = "conservative" | "balanced" | "exploratory";
export type ReviewMode = "baseline_build" | "draft_review";

export type NarrativeScope = {
  schema_version: 1;
  timeline_key: string;
  release?: { key: string; ordinal: number } | null;
  branch?: { path: string[]; exclusive_group?: string | null } | null;
  activity_key?: string | null;
};

export type NarrativeContextInferenceEvidence = {
  document_id: string;
  document_name: string;
  line_start: number;
  line_end: number;
  text: string;
  supported_fields: string[];
};

export type NarrativeContextInference = {
  confidence: number;
  reasoning: string;
  evidence: NarrativeContextInferenceEvidence[];
  usage: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  };
};

export type NarrativeContext = {
  revision?: number;
  context_revision?: number;
  resolution_state: "unresolved" | "inferred" | "confirmed";
  origin?: "explicit" | "deterministic_import" | "model_inferred" | "legacy" | string;
  authority_tier?: string;
  publication_status: PublicationStatus;
  scope: NarrativeScope;
  scope_sha256?: string;
  inference_confidence?: number | null;
  inference?: NarrativeContextInference | null;
  legacy_document_role?: string;
};

export type NarrativeContextInferenceResponse = {
  document_id: string;
  document_role: DocumentRole;
  suggestion: NarrativeContext;
  usage: NarrativeContextInference["usage"];
};

export type GuidedDocument = {
  id: string;
  name: string;
  version: number;
  active: boolean;
  document_role: DocumentRole;
  story_scope: string;
  narrative_context?: NarrativeContext;
};

export type DraftIdentityReviewTask = {
  id: string;
  name: string;
  version: number;
  publicationStatus: "unknown" | "draft" | "in_review";
};

export type ScopedGuidedDocument = GuidedDocument & { project_id: string };

export type DraftIdentityHandoffTarget = {
  document: ScopedGuidedDocument;
  writable: boolean;
  latchReadOnly: boolean;
};

export type NarrativeContextDraft = {
  documentRole: DocumentRole;
  publicationStatus: PublicationStatus;
  timelineKey: string;
  releaseKey: string;
  releaseOrdinal: string;
  branchPath: string;
  exclusiveGroup: string;
  activityKey: string;
  confirmed: boolean;
};

/** A revision handoff must never fall through to another active document. */
export function selectedContextDocument(
  documents: GuidedDocument[], selectedId: string, accepted: GuidedDocument | null,
  fixed?: { id: string; version: number },
): GuidedDocument | null {
  if (fixed) return documents.find(document => document.id === fixed.id && document.version === fixed.version) ||
    (accepted?.id === fixed.id && accepted.version === fixed.version ? accepted : null);
  return documents.find(document => document.active && document.id === selectedId) ||
    (accepted?.id === selectedId ? accepted : null) || documents.find(document => document.active) || null;
}

export type AnalysisRunRequest = {
  mode: ReviewMode;
  sensitivity: ReviewSensitivity;
  character_review_enabled?: boolean;
  character_baseline_run_id?: string;
  target_document_ids?: string[];
  no_formal_context_expected?: boolean;
  expected_review_plan_signature?: string;
  review_execution?: typeof RULES_ONLY_EXECUTION;
  rules_only_offer_scope?: string;
  rules_only_confirmation?: string;
};

export const RULES_ONLY_EXECUTION = "deterministic_rules_v1" as const;

const keyPattern = /^[A-Za-z0-9_.:\-\u4e00-\u9fff]{1,80}$/u;
const roleValues = new Set<DocumentRole>([
  "chapter",
  "canon",
  "character_profile",
  "reference",
]);
const publicationStatusValues = new Set<PublicationStatus>(
  publicationStatuses.map(([value]) => value),
);

function clean(value: string): string {
  return value.trim();
}

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function nonNegativeInteger(value: unknown): number | null {
  return Number.isSafeInteger(value) && Number(value) >= 0 ? Number(value) : null;
}

function inferenceUsage(value: unknown): NarrativeContextInference["usage"] | null {
  const source = record(value);
  if (!source) return null;
  const promptTokens = nonNegativeInteger(source.prompt_tokens);
  const completionTokens = nonNegativeInteger(source.completion_tokens);
  const totalTokens = nonNegativeInteger(source.total_tokens);
  if (promptTokens === null || completionTokens === null || totalTokens === null) {
    return null;
  }
  return {
    prompt_tokens: promptTokens,
    completion_tokens: completionTokens,
    total_tokens: totalTokens,
  };
}

/**
 * Treat model-backed API data as untrusted. A malformed suggestion must surface
 * as an error instead of silently becoming an empty or apparently confirmed form.
 */
export function normalizeNarrativeContextInference(
  value: unknown,
): NarrativeContextInferenceResponse {
  const payload = record(value);
  const suggestion = record(payload?.suggestion);
  const scope = record(suggestion?.scope);
  const inference = record(suggestion?.inference);
  const documentId = typeof payload?.document_id === "string"
    ? payload.document_id.trim()
    : "";
  const documentRole = payload?.document_role;
  const publicationStatus = suggestion?.publication_status;
  const revision = nonNegativeInteger(suggestion?.revision);
  const confidence = finiteNumber(inference?.confidence);
  const reasoning = typeof inference?.reasoning === "string"
    ? inference.reasoning.trim()
    : "";
  const usage = inferenceUsage(payload?.usage);
  const nestedUsage = inferenceUsage(inference?.usage);
  const timelineKey = typeof scope?.timeline_key === "string"
    ? scope.timeline_key.trim()
    : "";

  if (
    !documentId ||
    typeof documentRole !== "string" ||
    !roleValues.has(documentRole as DocumentRole) ||
    suggestion?.resolution_state !== "inferred" ||
    suggestion?.origin !== "model_inferred" ||
    typeof publicationStatus !== "string" ||
    !publicationStatusValues.has(publicationStatus as PublicationStatus) ||
    revision === null ||
    scope?.schema_version !== 1 ||
    !timelineKey ||
    confidence === null ||
    confidence < 0 ||
    confidence > 1 ||
    !reasoning ||
    !usage ||
    !nestedUsage ||
    !Array.isArray(inference?.evidence)
  ) {
    throw new TypeError("AI 返回的资料识别建议不完整，请重试或手动设置。");
  }

  const evidence = inference.evidence.slice(0, 6).map((item) => {
    const source = record(item);
    const evidenceDocumentId = typeof source?.document_id === "string"
      ? source.document_id.trim()
      : "";
    const documentName = typeof source?.document_name === "string"
      ? source.document_name.trim()
      : "";
    const lineStart = nonNegativeInteger(source?.line_start);
    const lineEnd = nonNegativeInteger(source?.line_end);
    const text = typeof source?.text === "string" ? source.text.trim() : "";
    const supportedFields = Array.isArray(source?.supported_fields)
      ? source.supported_fields.filter(
          (field): field is string => typeof field === "string" && Boolean(field.trim()),
        )
      : [];
    if (
      !evidenceDocumentId ||
      !documentName ||
      lineStart === null ||
      lineStart < 1 ||
      lineEnd === null ||
      lineEnd < lineStart ||
      !text ||
      !supportedFields.length
    ) {
      throw new TypeError("AI 返回的原文证据不完整，请重试或手动设置。");
    }
    return {
      document_id: evidenceDocumentId,
      document_name: documentName,
      line_start: lineStart,
      line_end: lineEnd,
      text,
      supported_fields: supportedFields,
    };
  });
  if (!evidence.length) {
    throw new TypeError("AI 没有返回可核对的原文证据，请重试或手动设置。");
  }

  return {
    document_id: documentId,
    document_role: documentRole as DocumentRole,
    suggestion: {
      ...(suggestion as NarrativeContext),
      revision,
      resolution_state: "inferred",
      origin: "model_inferred",
      publication_status: publicationStatus as PublicationStatus,
      scope: {
        ...(scope as NarrativeScope),
        schema_version: 1,
        timeline_key: timelineKey,
      },
      inference_confidence: confidence,
      inference: {
        confidence,
        reasoning,
        evidence,
        usage: nestedUsage,
      },
    },
    usage,
  };
}

/** Compare all nine fields against the last explicitly accepted server draft. */
export function contextDraftsEqual(left: NarrativeContextDraft | null, right: NarrativeContextDraft | null): boolean {
  if (!left || !right) return left === right;
  return left.documentRole === right.documentRole && left.publicationStatus === right.publicationStatus &&
    left.timelineKey === right.timelineKey && left.releaseKey === right.releaseKey &&
    left.releaseOrdinal === right.releaseOrdinal && left.branchPath === right.branchPath &&
    left.exclusiveGroup === right.exclusiveGroup && left.activityKey === right.activityKey &&
    left.confirmed === right.confirmed;
}

export function canPreserveProjectRefresh(input: {
  projectId: string;
  activeProjectId: string;
  loadedProjectId: string;
  requestedRunId: string | null;
  selectedRunId: string | null;
  routeBlocked: boolean;
}): boolean {
  return !!input.projectId && input.projectId === input.activeProjectId &&
    input.projectId === input.loadedProjectId && !input.routeBlocked &&
    (input.requestedRunId || null) === (input.selectedRunId || null);
}

/** A successful read must contain a real context, never an import-list fallback. */
export function readableNarrativeContext(value: unknown): value is NarrativeContext {
  const context = record(value);
  const scope = record(context?.scope);
  const revision = context?.context_revision ?? context?.revision;
  if (!context || !scope || !Number.isSafeInteger(revision) || (revision as number) < 0 ||
    !["unresolved", "inferred", "confirmed"].includes(String(context.resolution_state)) ||
    !publicationStatusValues.has(context.publication_status as PublicationStatus) ||
    scope.schema_version !== 1 || typeof scope.timeline_key !== "string" || !scope.timeline_key.trim()) return false;
  if (context.context_revision != null && context.revision != null && context.context_revision !== context.revision) return false;
  if (scope.release != null) {
    const release = record(scope.release);
    if (!release || typeof release.key !== "string" || !release.key.trim() ||
      !Number.isSafeInteger(release.ordinal) || (release.ordinal as number) < 0) return false;
  }
  if (scope.branch != null) {
    const branch = record(scope.branch);
    if (!branch || !Array.isArray(branch.path) || !branch.path.length ||
      !branch.path.every((part) => typeof part === "string" && !!part.trim()) ||
      (branch.exclusive_group != null && typeof branch.exclusive_group !== "string")) return false;
  }
  return scope.activity_key == null || typeof scope.activity_key === "string";
}

export function contextRevision(context?: NarrativeContext): number {
  const value = context?.revision ?? context?.context_revision ?? 0;
  return Number.isSafeInteger(value) && value >= 0 ? value : 0;
}

export function isLoadedContextForDocument(
  loadedDocumentId: string | null,
  selectedDocumentId: string | null | undefined,
): boolean {
  return responseBelongsToSelectedDocument(loadedDocumentId, selectedDocumentId);
}

export function responseBelongsToSelectedDocument(
  requestDocumentId: string | null | undefined,
  selectedDocumentId: string | null | undefined,
): boolean {
  return Boolean(
    requestDocumentId &&
    selectedDocumentId &&
    requestDocumentId === selectedDocumentId,
  );
}

export function contextNavigationLocked(saving: boolean, inferring: boolean): boolean {
  return saving || inferring;
}

export function contextDraft(
  document: GuidedDocument,
  context = document.narrative_context,
): NarrativeContextDraft {
  const scope = context?.scope;
  return {
    documentRole: document.document_role || "reference",
    publicationStatus: context?.publication_status || "unknown",
    timelineKey: scope?.timeline_key || "main",
    releaseKey: scope?.release?.key || "",
    releaseOrdinal:
      scope?.release?.ordinal === undefined ? "" : String(scope.release.ordinal),
    branchPath: scope?.branch?.path?.join(" / ") || "",
    exclusiveGroup: scope?.branch?.exclusive_group || "",
    activityKey: scope?.activity_key || "",
    confirmed: context?.resolution_state === "confirmed",
  };
}

export function contextStatus(context?: NarrativeContext): {
  tone: "confirmed" | "attention" | "inferred";
  label: string;
  detail: string;
} {
  if (context?.resolution_state === "confirmed") {
    return {
      tone: "confirmed",
      label: "已人工确认",
      detail: "这份资料的身份与故事位置会进入冻结分析输入。",
    };
  }
  if (context?.origin === "model_inferred" || context?.resolution_state === "inferred") {
    return {
      tone: "inferred",
      label: "AI 推断待确认",
      detail: "模型推断不会自动成为正式上下文，请核对后保存。",
    };
  }
  return {
    tone: "attention",
    label: "待人工确认",
    detail: "当前没有可采用的 AI 上下文推断，请由创作者确认资料类型与故事位置。",
  };
}

export function contextConfirmationConsequence(
  draft: Pick<NarrativeContextDraft, "documentRole" | "publicationStatus" | "confirmed">,
): string {
  if (!draft.confirmed) {
    return "未勾选时只保存待确认身份；在准备审查中不作正式背景或待审稿。";
  }
  if (draft.publicationStatus === "retired") {
    return "保存后会记录归档状态；归档资料保留记录，在准备审查中不作正式背景或待审稿。";
  }
  if (draft.documentRole === "reference") {
    return "保存并确认后会记录“参考材料”的用途；在准备审查中不作正式背景或待审稿。";
  }
  if (
    draft.documentRole === "chapter" &&
    (draft.publicationStatus === "draft" || draft.publicationStatus === "in_review")
  ) {
    return "保存并确认后，可在准备审查时手动选作待审稿；不作为正式背景，也不会自动选稿或开始审查。";
  }
  if (
    (draft.documentRole === "chapter" && draft.publicationStatus === "published") ||
    ((draft.documentRole === "canon" || draft.documentRole === "character_profile") &&
      (draft.publicationStatus === "published" || draft.publicationStatus === "unknown"))
  ) {
    return "保存并确认后，可作为适用故事范围内的正式依据；是否进入某次审查，以本次用稿为准。";
  }
  return "保存并确认后会记录当前资料身份；这组类型与发布状态在准备审查中不作正式背景或待审稿。";
}

export function contextAuthorityChangeNotice(
  currentRole: DocumentRole,
  currentContext: NarrativeContext | null | undefined,
  draft: Pick<NarrativeContextDraft, "documentRole" | "publicationStatus">,
): string | null {
  const responseRole = (currentContext as (NarrativeContext & { document_role?: unknown }) | null | undefined)?.document_role;
  if (responseRole !== undefined && responseRole !== currentRole) return null;
  const currentFormal = currentContext?.resolution_state === "confirmed" && (
    (currentRole === "chapter" && currentContext.publication_status === "published") ||
    ((currentRole === "canon" || currentRole === "character_profile") &&
      (currentContext.publication_status === "published" || currentContext.publication_status === "unknown"))
  );
  if (!currentFormal || (draft.documentRole !== "reference" && draft.publicationStatus !== "retired")) {
    return null;
  }
  const destination = draft.documentRole === "reference" && draft.publicationStatus === "retired"
    ? "参考材料并标为已归档"
    : draft.documentRole === "reference"
      ? "参考材料"
      : "已归档";
  return `拟改为${destination}，尚未保存。保存后，这份原文不再作为后续审查的直接正式背景。若曾据此确认角色特征，改动不会自动撤销；须在角色档案中另行撤销或替换。旧报告仍读取分析时冻结的原文。`;
}

function splitBranchPath(value: string): string[] {
  return value
    .split(/[/,，>＞]+/u)
    .map(clean)
    .filter(Boolean);
}

function assertKey(value: string, label: string, required = false) {
  if (!value && !required) return;
  if (!keyPattern.test(value)) {
    throw new Error(`${label}只能包含中英文、数字、点、冒号、下划线或连字符，最长 80 位。`);
  }
}

export function narrativeContextPayload(
  draft: NarrativeContextDraft,
  expectedRevision: number,
) {
  const timelineKey = clean(draft.timelineKey) || "main";
  const releaseKey = clean(draft.releaseKey);
  const releaseOrdinalText = clean(draft.releaseOrdinal);
  const branchPath = splitBranchPath(draft.branchPath);
  const exclusiveGroup = clean(draft.exclusiveGroup);
  const activityKey = clean(draft.activityKey);
  assertKey(timelineKey, "时间线标识", true);
  if (releaseKey || releaseOrdinalText) {
    assertKey(releaseKey, "版本标签", true);
    if (!/^\d+$/.test(releaseOrdinalText)) {
      throw new Error("版本顺序必须是 0 或更大的整数，并与版本标签一起填写。");
    }
  }
  for (const [index, part] of branchPath.entries()) {
    assertKey(part, `分支路径第 ${index + 1} 段`, true);
  }
  assertKey(exclusiveGroup, "互斥分支组");
  assertKey(activityKey, "活动标识");

  const scope: NarrativeScope = { schema_version: 1, timeline_key: timelineKey };
  if (releaseKey) {
    scope.release = { key: releaseKey, ordinal: Number(releaseOrdinalText) };
  }
  if (branchPath.length) {
    scope.branch = {
      path: branchPath,
      ...(exclusiveGroup ? { exclusive_group: exclusiveGroup } : {}),
    };
  } else if (exclusiveGroup) {
    throw new Error("填写互斥分支组前，请先填写至少一段分支路径。");
  }
  if (activityKey) scope.activity_key = activityKey;
  return {
    document_role: draft.documentRole,
    resolution_state: draft.confirmed ? "confirmed" : "unresolved",
    publication_status: draft.publicationStatus,
    scope,
    expected_revision: expectedRevision,
  };
}

export function isConfirmed(document: GuidedDocument): boolean {
  return document.narrative_context?.resolution_state === "confirmed";
}

/**
 * Surface only a document whose current server projection already proves it is
 * an active chapter with an explicit but unresolved author context. Missing or
 * inferred context stays out of this handoff: the preparation view must not
 * guess a document's role from its name or content.
 */
export function draftIdentityReviewTasks(documents: GuidedDocument[]): DraftIdentityReviewTask[] {
  const tasks: DraftIdentityReviewTask[] = [];
  for (const document of documents) {
    const context = document.narrative_context;
    if (
      !document.active ||
      document.document_role !== "chapter" ||
      typeof document.id !== "string" || !document.id || document.id.length > 200 ||
      typeof document.name !== "string" || !document.name.trim() ||
      !Number.isSafeInteger(document.version) || document.version < 1 ||
      !context || !readableNarrativeContext(context) ||
      context.origin !== "explicit" ||
      context.resolution_state !== "unresolved" ||
      !["unknown", "draft", "in_review"].includes(context.publication_status)
    ) continue;
    tasks.push({
      id: document.id,
      name: document.name,
      version: document.version,
      publicationStatus: context.publication_status as DraftIdentityReviewTask["publicationStatus"],
    });
  }
  return tasks;
}

export function exactDraftIdentityReviewTask(
  documents: GuidedDocument[],
  documentId: string,
  documentVersion: number,
): DraftIdentityReviewTask | null {
  return draftIdentityReviewTasks(documents).find(task =>
    task.id === documentId && task.version === documentVersion,
  ) || null;
}

/**
 * Keep the exact document originally proven by the preparation view mounted
 * when a later directory refresh retires or omits it. The retained copy is
 * forced inactive, so it can preserve unsaved form state without authorizing
 * a write or falling through to another version.
 */
export function resolveDraftIdentityHandoffTarget(
  verified: ScopedGuidedDocument | null,
  documents: ScopedGuidedDocument[],
  expected: { projectId: string; documentId: string; documentVersion: number },
  state: { saved: boolean; invalidated: boolean },
): DraftIdentityHandoffTarget | null {
  if (
    !verified || !verified.active ||
    verified.project_id !== expected.projectId ||
    verified.id !== expected.documentId ||
    verified.version !== expected.documentVersion
  ) return null;
  const current = documents.find(document =>
    document.project_id === expected.projectId &&
    document.id === expected.documentId &&
    document.version === expected.documentVersion,
  );
  if (!current) return { document: { ...verified, active: false }, writable: false, latchReadOnly: true };
  const eligible = exactDraftIdentityReviewTask([current], expected.documentId, expected.documentVersion);
  const currentWritable = current.active && Boolean(eligible || state.saved);
  return {
    document: current,
    writable: !state.invalidated && currentWritable,
    latchReadOnly: !state.invalidated && !currentWritable,
  };
}

/**
 * Changing a live chapter from draft/review to published is an author release
 * decision, even if its current context is only inferred or unresolved.
 * Imported historical material can still be classified independently.
 */
export function requiresDedicatedChapterPublish(
  documentRole: DocumentRole,
  currentContext: NarrativeContext | null | undefined,
  requestedRole: DocumentRole,
  requestedStatus: PublicationStatus,
): boolean {
  return documentRole === "chapter" &&
    (currentContext?.publication_status === "draft" || currentContext?.publication_status === "in_review") &&
    requestedRole === "chapter" &&
    requestedStatus === "published";
}

export function isDraftDocument(document: GuidedDocument): boolean {
  const status = document.narrative_context?.publication_status;
  return (
    document.active &&
    document.document_role === "chapter" &&
    (status === "draft" || status === "in_review")
  );
}

export function isBaselineDocument(document: GuidedDocument): boolean {
  if (!document.active) return false;
  const status = document.narrative_context?.publication_status;
  if (document.document_role === "chapter") {
    return status === "published";
  }
  if (document.document_role === "canon" || document.document_role === "character_profile") {
    return status === "published" || status === "unknown";
  }
  return false;
}

/**
 * A draft-only review must not silently omit material that could be formal
 * context. This mirrors the server's atomic guard, including unconfirmed
 * canon/profiles and published chapters. Explicitly confirmed retired
 * canon/profiles and reference documents are deliberately excluded.
 */
export function blocksDraftOnlyReview(document: GuidedDocument): boolean {
  if (!document.active) return false;
  const status = document.narrative_context?.publication_status;
  if (document.document_role === "canon" || document.document_role === "character_profile") {
    return !(isConfirmed(document) && status === "retired");
  }
  return document.document_role === "chapter" && status === "published";
}

export function selectedDraftsStillCurrent(
  documents: GuidedDocument[],
  freshDocuments: GuidedDocument[],
  selectedIds: string[],
): boolean {
  if (!selectedIds.length) return false;
  const oldById = new Map(documents.map((document) => [document.id, document]));
  const freshById = new Map(freshDocuments.map((document) => [document.id, document]));
  return selectedIds.every((id) => {
    const original = oldById.get(id);
    const fresh = freshById.get(id);
    return Boolean(
      original && fresh &&
      isDraftDocument(original) && isConfirmed(original) &&
      isDraftDocument(fresh) && isConfirmed(fresh) &&
      original.version === fresh.version &&
      contextRevision(original.narrative_context) === contextRevision(fresh.narrative_context) &&
      original.narrative_context?.scope_sha256 === fresh.narrative_context?.scope_sha256,
    );
  });
}

/**
 * A degraded review may use confirmed formal material without a complete
 * character baseline. Recheck the whole potential-authority set so a new,
 * unconfirmed, or changed source does not slip into the visible plan.
 */
export function formalBackgroundStillCurrent(
  documents: GuidedDocument[],
  freshDocuments: GuidedDocument[],
): boolean {
  const candidates = documents.filter(blocksDraftOnlyReview);
  const freshCandidates = freshDocuments.filter(blocksDraftOnlyReview);
  if (!candidates.length || candidates.length !== freshCandidates.length) return false;
  if (candidates.some((document) => !isBaselineDocument(document) || !isConfirmed(document))) return false;
  if (freshCandidates.some((document) => !isBaselineDocument(document) || !isConfirmed(document))) return false;
  const freshById = new Map(freshCandidates.map((document) => [document.id, document]));
  return candidates.every((document) => {
    const fresh = freshById.get(document.id);
    return Boolean(
      fresh &&
      fresh.document_role === document.document_role &&
      fresh.version === document.version &&
      fresh.narrative_context?.publication_status === document.narrative_context?.publication_status &&
      contextRevision(fresh.narrative_context) === contextRevision(document.narrative_context) &&
      fresh.narrative_context?.scope_sha256 === document.narrative_context?.scope_sha256,
    );
  });
}

export function guidedDocumentState(documents: GuidedDocument[]) {
  const active = documents.filter((document) => document.active);
  const baseline = active.filter(isBaselineDocument);
  const drafts = active.filter(isDraftDocument);
  const unresolved = active.filter((document) => !isConfirmed(document));
  const unresolvedBaseline = baseline.filter((document) => !isConfirmed(document));
  const confirmedDrafts = drafts.filter(isConfirmed);
  return {
    active,
    baseline,
    drafts,
    unresolved,
    unresolvedBaseline,
    confirmedDrafts,
  };
}

export function analysisRunRequest(
  mode: ReviewMode,
  sensitivity: ReviewSensitivity,
  targetDocumentIds: string[] = [],
  noFormalContextExpected = false,
): AnalysisRunRequest {
  if (mode === "baseline_build") return { mode, sensitivity };
  const uniqueTargets = Array.from(
    new Set(targetDocumentIds.map(clean).filter(Boolean)),
  );
  if (!uniqueTargets.length) throw new Error("请至少选择一份待审新稿。");
  return {
    mode,
    sensitivity,
    target_document_ids: uniqueTargets,
    ...(noFormalContextExpected ? { no_formal_context_expected: true } : {}),
  };
}

export function hasCompletedBaselineRun(
  runs: Array<{
    status?: string;
    mode?: string | null;
    review_batch?: { mode?: string | null } | null;
  }>,
): boolean {
  return runs.some(
    (run) =>
      run.status === "completed" &&
      (run.review_batch?.mode ?? run.mode) === "baseline_build",
  );
}

export type BaselineRunSummary = {
  id: string;
  status?: string;
  mode?: string | null;
  created_at?: string | null;
  completed_at?: string | null;
  input_snapshot_available?: boolean;
  input_documents?: Array<{
    document_id: string;
    document_version: number;
    document_role: string;
    batch_role?: string;
    narrative_context?: {
      context_revision?: number;
      resolution_state?: string;
      publication_status?: string;
      scope_sha256?: string;
    };
  }>;
  review_batch?: {
    mode?: string | null;
    background_document_ids?: string[];
  } | null;
};

function baselineRunMatchesDocuments(
  run: BaselineRunSummary,
  baseline: GuidedDocument[],
): boolean {
  if (run.input_snapshot_available !== true || !Array.isArray(run.input_documents)) {
    return false;
  }
  const declaredBackground = new Set(
    Array.isArray(run.review_batch?.background_document_ids)
      ? run.review_batch.background_document_ids
      : [],
  );
  const frozen = run.input_documents.filter((item) =>
    item.batch_role === "background" || declaredBackground.has(item.document_id),
  );
  if (frozen.length !== baseline.length) return false;
  const byId = new Map(frozen.map((item) => [item.document_id, item]));
  if (byId.size !== baseline.length) return false;
  return baseline.every((document) => {
    if (!isConfirmed(document)) return false;
    const input = byId.get(document.id);
    const currentContext = document.narrative_context;
    const frozenContext = input?.narrative_context;
    return Boolean(
      input &&
      input.document_version === document.version &&
      input.document_role === document.document_role &&
      currentContext &&
      frozenContext &&
      contextRevision(currentContext) === frozenContext.context_revision &&
      frozenContext.resolution_state === "confirmed" &&
      frozenContext.publication_status === currentContext.publication_status &&
      typeof currentContext.scope_sha256 === "string" &&
      currentContext.scope_sha256.length > 0 &&
      frozenContext.scope_sha256 === currentContext.scope_sha256
    );
  });
}

export function findCurrentBaselineRun<T extends BaselineRunSummary>(
  documents: GuidedDocument[],
  runs: T[],
): T | null {
  const baseline = guidedDocumentState(documents).baseline;
  if (!baseline.length || baseline.some((document) => !isConfirmed(document))) {
    return null;
  }
  const descending = (left: string | null | undefined, right: string | null | undefined): number => {
    // Existing completed rows may predate completed_at. They stay below dated
    // rows, matching the server's completed_at DESC NULLS LAST ordering.
    if (!left) return right ? 1 : 0;
    if (!right) return -1;
    return left === right ? 0 : left > right ? -1 : 1;
  };
  return runs
    .filter(
      (run) =>
        run.status === "completed" &&
        (run.review_batch?.mode ?? run.mode) === "baseline_build" &&
        baselineRunMatchesDocuments(run, baseline),
    )
    .sort((left, right) =>
      descending(left.completed_at, right.completed_at) ||
      descending(left.created_at, right.created_at) ||
      descending(left.id, right.id),
    )[0] || null;
}
