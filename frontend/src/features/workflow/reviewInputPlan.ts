import type { AnalysisRunRequest, GuidedDocument } from "./guidedReview.ts";

export type ReviewInputSource = {
  id: string;
  name: string;
  version: number;
  role: string;
  publication: string;
  scopeLabels: string[];
};

type FormatRevisionGroup = "target" | "background";
type FormatRevisionOrigin = "verified_json_revision";

export type FormatRevisionTarget = Pick<ReviewInputSource, "id" | "name" | "version"> & {
  group?: FormatRevisionGroup;
  formatOrigin?: FormatRevisionOrigin;
};

export function hasFormatRevisionSource(name: string, origin: unknown): boolean {
  const logicalName = name.toLowerCase();
  if (origin === undefined) return logicalName.endsWith(".json");
  return origin === "verified_json_revision" && [".json", ".md", ".txt", ".docx"].some(suffix => logicalName.endsWith(suffix));
}

export function exactPublishedHistorySource(rows: ReviewInputSource[], expected: FormatRevisionTarget): ReviewInputSource | null {
  const [row, duplicate] = rows.filter(source => source.id === expected.id);
  return expected.group !== "target" && row && !duplicate && row.name === expected.name && row.version === expected.version &&
    row.role === "chapter" && row.publication === "published" ? row : null;
}

export type StructuredInputPreflight = {
  status: "checked" | "partial" | "unavailable";
  items: (FormatRevisionTarget & { group: FormatRevisionGroup; invalidItemIndex: number })[];
  uncheckedCount: number;
};

export type ReviewInputPlan = {
  signature: string;
  targets: ReviewInputSource[];
  backgrounds: ReviewInputSource[];
  excluded: { name: string; reason: string }[];
  excludedTotal: number;
  structuredInputPreflight?: StructuredInputPreflight;
  structuredBackgroundPreflight?: StructuredInputPreflight;
};

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function label(value: unknown, max = 255): value is string {
  return typeof value === "string" && value.length <= max * 2 && Boolean(value.trim());
}

function integer(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value);
}

function normalizeStructuredInputPreflight(
  value: unknown, sources: ReviewInputSource[], group: FormatRevisionGroup,
): StructuredInputPreflight {
  // This is advisory only. Missing or inconsistent evidence must not invalidate
  // the existing plan or attach a format warning to an unverified document.
  const unavailable: StructuredInputPreflight = { status: "unavailable", items: [], uncheckedCount: sources.length };
  const data = record(value);
  if (!data || !Array.isArray(data.items) || !integer(data.unchecked_count) ||
      data.unchecked_count < 0 || data.unchecked_count > sources.length ||
      data.items.length > sources.length - data.unchecked_count) return unavailable;
  const status = data.unchecked_count === 0 ? "checked" :
    data.unchecked_count === sources.length ? "unavailable" : "partial";
  if (data.status !== status) return unavailable;
  const remaining = new Map(sources.map(source => [source.id, source]));
  const items: StructuredInputPreflight["items"] = [];
  for (const raw of data.items) {
    const row = record(raw);
    if (!row || typeof row.document_id !== "string" ||
        !integer(row.invalid_item_index) || row.invalid_item_index < 1) return unavailable;
    const source = remaining.get(row.document_id);
    if (!source || row.document_name !== source.name || row.document_version !== source.version ||
        !hasFormatRevisionSource(source.name, row.format_origin)) return unavailable;
    remaining.delete(source.id);
    items.push({ id: source.id, name: source.name, version: source.version, invalidItemIndex: row.invalid_item_index,
      group, ...(row.format_origin === "verified_json_revision" ? { formatOrigin: row.format_origin } : {}) });
  }
  return { status, items, uncheckedCount: data.unchecked_count };
}

function scopeLabels(scope: Record<string, unknown> | null): string[] {
  if (!scope) return [];
  const labels: string[] = [];
  if (label(scope.timeline_key, 80)) labels.push(`时间线：${scope.timeline_key}`);
  const release = record(scope.release), branch = record(scope.branch);
  if (release && label(release.key, 80)) labels.push(`发布范围：${release.key}`);
  if (branch && Array.isArray(branch.path) && branch.path.length > 0 && branch.path.length <= 16 && branch.path.every(part => label(part, 80))) {
    labels.push(`分支：${branch.path.join(" / ")}`);
  }
  if (label(scope.activity_key, 80)) labels.push(`活动：${scope.activity_key}`);
  return labels;
}

export function reviewInputPlanPath(projectId: string): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/analysis-runs/input-plan`;
}

export function reviewInputPlanErrorCode(payload: unknown): string | null {
  const source = record(payload);
  const detail = record(source?.detail) ?? source;
  return typeof detail?.code === "string" ? detail.code : null;
}

export function reviewFormatPlanErrorMessage(code: string | null): string | null {
  if (code === "review_format_policy_incompatible") {
    return "这套设置下暂不能审查这份跨格式稿（未创建任务）。";
  }
  if (code === "review_format_member_limit_exceeded") {
    return "本次用稿超过跨格式审查可核对的 256 份上限，未创建任务。";
  }
  if (code === "review_format_proof_unavailable") {
    return "无法核实本次用稿的实际格式或原文，本次没有启动。请在「文稿与资料」核对准确版本，再重新核对用稿。";
  }
  return null;
}

const exclusionLabels = new Map([
  ["narrative_context_unconfirmed", "资料身份未确认"],
  ["retired_document", "资料已归档"],
  ["draft_excluded_from_background", "未选的新稿不是正式背景"],
  ["draft_excluded_from_baseline", "草稿不作正式依据"],
  ["not_authority_or_published_history", "不是正式设定或已发布剧情"],
  ["narrative_scope_incompatible", "与本次选稿的叙事范围不匹配"],
  ["target_must_be_chapter", "不是可审查的故事正文"],
  ["not_draft_or_in_review", "不再是草稿或审阅中"],
]);

class ReviewInputPlanMismatch extends TypeError {}

export function isReviewInputPlanMismatch(error: unknown): boolean {
  return error instanceof ReviewInputPlanMismatch;
}

export function normalizeReviewInputPlan(
  value: unknown, projectId: string, request: AnalysisRunRequest, selected: GuidedDocument[],
): ReviewInputPlan {
  const bad = () => new TypeError("本次用稿清单不完整，请重试核对。");
  const data = record(value), intent = record(data?.intent);
  const ids = request.target_document_ids || [];
  const expected = new Map(selected.map(document => [document.id, document]));
  const requested = intent?.requested_target_document_ids;
  if (!data || !intent || data.project_id !== projectId || request.mode !== "draft_review" || intent.mode !== request.mode ||
      intent.sensitivity !== request.sensitivity || intent.no_formal_context_expected !== Boolean(request.no_formal_context_expected) ||
      (intent.character_review_enabled ?? false) !== Boolean(request.character_review_enabled) ||
      (intent.character_baseline_run_id ?? null) !== (request.character_baseline_run_id ?? null) ||
      !ids.length || expected.size !== ids.length || !Array.isArray(requested) || requested.length !== ids.length ||
      new Set(requested).size !== ids.length || !ids.every(id => expected.has(id) && requested.includes(id)) ||
      typeof data.plan_signature !== "string" || !/^[0-9a-f]{64}$/.test(data.plan_signature) ||
      !Array.isArray(data.targets) || !Array.isArray(data.backgrounds) || !Array.isArray(data.excluded_documents) ||
      !integer(data.excluded_documents_total) || data.excluded_documents_total < 0 ||
      data.excluded_documents.length !== Math.min(100, data.excluded_documents_total)) throw bad();

  const seen = new Set<string>();
  function source(value: unknown, target: boolean): ReviewInputSource {
    const row = record(value);
    const scope = record(row?.narrative_scope);
    if (!row || !label(row.document_id, 200) || !label(row.document_name) || !integer(row.document_version) || row.document_version < 1 ||
        !label(row.document_role, 64) || !label(row.publication_status, 64) || row.resolution_state !== "confirmed" ||
        !(row.narrative_scope === null || scope) || seen.has(row.document_id)) throw bad();
    if (target) {
      const local = expected.get(row.document_id);
      if (!local || row.document_role !== "chapter" || !["draft", "in_review"].includes(row.publication_status)) throw bad();
      if (local.version !== row.document_version || local.name !== row.document_name) throw new ReviewInputPlanMismatch();
    } else if (expected.has(row.document_id)) throw bad();
    seen.add(row.document_id);
    return { id: row.document_id, name: row.document_name, version: row.document_version,
      role: row.document_role, publication: row.publication_status, scopeLabels: scopeLabels(scope) };
  }
  if (data.targets.length !== ids.length || (request.no_formal_context_expected && data.backgrounds.length)) throw bad();
  const targets = data.targets.map(row => source(row, true));
  const backgrounds = data.backgrounds.map(row => source(row, false));
  const excluded = data.excluded_documents.map(value => {
    const row = record(value);
    if (!row || !label(row.document_name) || !label(row.reason, 100)) throw bad();
    return { name: row.document_name, reason: exclusionLabels.get(row.reason) || "服务未说明可读原因" };
  });
  return { signature: data.plan_signature, targets, backgrounds, excluded, excludedTotal: data.excluded_documents_total,
    ...(!request.character_review_enabled && data.structured_input_preflight !== undefined
      ? { structuredInputPreflight: normalizeStructuredInputPreflight(data.structured_input_preflight, targets, "target") }
      : {}),
    ...(!request.character_review_enabled && backgrounds.length > 0 && data.structured_background_preflight !== undefined
      ? { structuredBackgroundPreflight: normalizeStructuredInputPreflight(data.structured_background_preflight, backgrounds, "background") }
      : {}) };
}
