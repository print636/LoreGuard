import { RULES_ONLY_EXECUTION, type AnalysisRunRequest, type GuidedDocument, type ScopedGuidedDocument } from "./guidedReview.ts";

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

export type ReviewFormatRepairOnly = {
  items: StructuredInputPreflight["items"];
};

function onlyKeys(row: Record<string, unknown> | null, keys: string[]): row is Record<string, unknown> {
  return row !== null && Object.keys(row).length === keys.length && keys.every(key => Object.hasOwn(row, key));
}

export function normalizeReviewFormatRepairOnly(
  value: unknown, projectId: string, request: AnalysisRunRequest,
  selected: GuidedDocument[], documents: ScopedGuidedDocument[],
): ReviewFormatRepairOnly | null {
  const wrapper = record(value), detail = record(wrapper?.detail), repair = record(detail?.repair_only);
  const ids = request.target_document_ids || [];
  if (request.mode !== "draft_review" || request.character_review_enabled || request.character_baseline_run_id ||
      request.expected_review_plan_signature || !ids.length || ids.length > 256 || new Set(ids).size !== ids.length ||
      !onlyKeys(wrapper, ["detail"]) || !onlyKeys(detail, ["code", "message", "repair_only"]) ||
      detail.code !== "review_format_policy_incompatible" || typeof detail.message !== "string" ||
      !onlyKeys(repair, ["kind", "project_id", "sensitivity", "no_formal_context_expected", "selected_versions", "items"]) ||
      repair.kind !== "verified_json_item_repairs_v1" || repair.project_id !== projectId ||
      repair.sensitivity !== request.sensitivity || repair.no_formal_context_expected !== Boolean(request.no_formal_context_expected) ||
      !Array.isArray(repair.selected_versions) || repair.selected_versions.length !== ids.length ||
      !Array.isArray(repair.items) || !repair.items.length || repair.items.length > 32) return null;

  const byId = new Map<string, ScopedGuidedDocument | null>();
  for (const document of documents) byId.set(document.id, byId.has(document.id) ? null : document);
  const selectedById = new Map(selected.map(source => [source.id, source]));
  if (selected.length !== ids.length || selectedById.size !== ids.length) return null;
  const expectedIds = new Set(ids);
  function exactCurrent(id: string, group: FormatRevisionGroup) {
    const source = byId.get(id);
    const context = source?.narrative_context;
    if (!source || source.project_id !== projectId || source.active !== true || source.document_role !== "chapter" ||
        context?.resolution_state !== "confirmed") return null;
    const publication = context.publication_status;
    return (group === "target" ? expectedIds.has(id) && (publication === "draft" || publication === "in_review")
      : !expectedIds.has(id) && !request.no_formal_context_expected && publication === "published") ? source : null;
  }
  function exactScope(source: GuidedDocument, identity: Record<string, unknown>) {
    const context = source.narrative_context;
    const revision = context?.context_revision ?? context?.revision;
    return integer(identity.context_revision) && identity.context_revision > 0 &&
      revision === identity.context_revision &&
      (context?.context_revision === undefined || context.revision === undefined || context.context_revision === context.revision) &&
      typeof identity.scope_sha256 === "string" && /^[0-9a-f]{64}$/.test(identity.scope_sha256) &&
      context?.scope_sha256 === identity.scope_sha256;
  }
  const pendingIds = new Set(ids);
  for (const raw of repair.selected_versions) {
    const row = record(raw);
    if (!onlyKeys(row, ["document_id", "document_version", "context_revision", "scope_sha256"]) || !label(row.document_id, 36) ||
        !integer(row.document_version) || row.document_version < 1 || !pendingIds.delete(row.document_id)) return null;
    const expected = selectedById.get(row.document_id), current = exactCurrent(row.document_id, "target");
    if (!expected || !current || expected.version !== row.document_version ||
        current.version !== row.document_version || expected.name !== current.name ||
        !exactScope(current, row) || !exactScope(expected, row)) return null;
  }
  const seen = new Set<string>();
  const items: ReviewFormatRepairOnly["items"] = [];
  for (const raw of repair.items) {
    const item = record(raw);
    if (!onlyKeys(item, ["document_id", "document_name", "document_version", "invalid_item_index", "group",
      "format_origin", "context_revision", "scope_sha256"]) ||
        !label(item.document_id, 36) || !label(item.document_name) || !integer(item.document_version) || item.document_version < 1 ||
        !integer(item.invalid_item_index) || item.invalid_item_index < 1 ||
        (item.group !== "target" && item.group !== "background") ||
        item.format_origin !== "verified_json_revision" || item.document_name.toLowerCase().endsWith(".json") ||
        !hasFormatRevisionSource(item.document_name, item.format_origin) || seen.has(item.document_id)) return null;
    const current = exactCurrent(item.document_id, item.group);
    if (!current || current.name !== item.document_name || current.version !== item.document_version || !exactScope(current, item)) return null;
    seen.add(item.document_id);
    items.push({ id: current.id, name: current.name, version: current.version, group: item.group,
      invalidItemIndex: item.invalid_item_index, formatOrigin: item.format_origin });
  }
  return { items };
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

export type RulesOnlyOffer = {
  targets: ReviewInputSource[];
  backgrounds: ReviewInputSource[];
  fingerprint: string;
  offerScope: string;
};
export type RulesOnlyReviewPlan = ReviewInputPlan & { confirmation: string };

/** The author action adds a new mode, never the ordinary plan's signature. */
export function rulesOnlyPreviewRequest(ordinary: AnalysisRunRequest, offer: RulesOnlyOffer): AnalysisRunRequest {
  return {
    mode: "draft_review",
    sensitivity: ordinary.sensitivity,
    target_document_ids: ordinary.target_document_ids?.slice() ?? [],
    ...(ordinary.no_formal_context_expected ? { no_formal_context_expected: true } : {}),
    character_review_enabled: false,
    review_execution: RULES_ONLY_EXECUTION,
    rules_only_offer_scope: offer.offerScope,
  };
}

function sameStructuredValue(first: unknown, second: unknown, depth = 0): boolean {
  if (depth > 8) return false;
  if (Array.isArray(first) || Array.isArray(second)) {
    return Array.isArray(first) && Array.isArray(second) && first.length === second.length &&
      first.every((value, i) => sameStructuredValue(value, second[i], depth + 1));
  }
  const left = record(first), right = record(second);
  if (left || right) return Boolean(left && right && Object.keys(left).length === Object.keys(right).length &&
    Object.keys(right).every(key => Object.hasOwn(left, key) && sameStructuredValue(left[key], right[key], depth + 1)));
  return first === second;
}

function rulesOnlySources(data: Record<string, unknown>, projectId: string, request: AnalysisRunRequest,
  documents: ScopedGuidedDocument[], includeExecution: boolean): Omit<RulesOnlyOffer, "offerScope"> | null {
  const intent = record(data.intent);
  const ids = request.target_document_ids ?? [];
  const intentKeys = ["mode", "sensitivity", "requested_target_document_ids", "no_formal_context_expected", "character_review_enabled"];
  const requested = intent?.requested_target_document_ids;
  if (!onlyKeys(intent, includeExecution ? [...intentKeys, "review_execution"] : intentKeys) ||
      data.project_id !== projectId || request.mode !== "draft_review" ||
      Boolean(request.character_review_enabled) || request.character_baseline_run_id != null ||
      intent.mode !== request.mode || intent.sensitivity !== request.sensitivity ||
      intent.no_formal_context_expected !== Boolean(request.no_formal_context_expected) || intent.character_review_enabled !== false ||
      (includeExecution && (request.review_execution !== RULES_ONLY_EXECUTION || intent.review_execution !== RULES_ONLY_EXECUTION)) ||
      !ids.length || new Set(ids).size !== ids.length || !Array.isArray(requested) || requested.length !== ids.length ||
      new Set(requested).size !== ids.length || !ids.every(id => requested.includes(id)) ||
      !Array.isArray(data.targets) || !Array.isArray(data.backgrounds) || data.targets.length !== ids.length ||
      data.targets.length + data.backgrounds.length > 32 || (request.no_formal_context_expected && data.backgrounds.length)) return null;

  const current = new Map<string, ScopedGuidedDocument | null>();
  for (const doc of documents) current.set(doc.id, current.has(doc.id) ? null : doc);
  const seen = new Set<string>();
  const identityRows: (string | number)[][] = [];
  const resolve = (rows: unknown[], group: "target" | "background"): ReviewInputSource[] | null => {
    const result: ReviewInputSource[] = [];
    for (const raw of rows) {
      const row = record(raw);
      if (!onlyKeys(row, ["document_id", "document_name", "document_version", "document_role", "publication_status",
            "resolution_state", "narrative_scope", "context_revision", "scope_sha256"]) ||
          !label(row.document_id, 36) || seen.has(row.document_id) || row.resolution_state !== "confirmed" ||
          !label(row.document_name) || !integer(row.document_version) || row.document_version < 1 ||
          !label(row.document_role, 64) || !label(row.publication_status, 64) ||
          !integer(row.context_revision) || row.context_revision < 1 || typeof row.scope_sha256 !== "string" ||
          !/^[a-f0-9]{64}$/.test(row.scope_sha256) || !record(row.narrative_scope)) return null;
      const local = current.get(row.document_id);
      const context = local?.narrative_context;
      if (!local || !context || local.project_id !== projectId || local.active !== true ||
          local.name !== row.document_name || local.version !== row.document_version || local.document_role !== row.document_role ||
          context.resolution_state !== "confirmed" || context.publication_status !== row.publication_status ||
          (context.context_revision ?? context.revision) !== row.context_revision ||
          (context.context_revision !== undefined && context.revision !== undefined && context.context_revision !== context.revision) ||
          context.scope_sha256 !== row.scope_sha256 || !sameStructuredValue(row.narrative_scope, context.scope)) return null;
      if (group === "target" ? (!ids.includes(local.id) || local.document_role !== "chapter" ||
          !["draft", "in_review"].includes(context.publication_status)) :
          (ids.includes(local.id) || !(local.document_role === "chapter" && context.publication_status === "published" ||
            ["canon", "character_profile"].includes(local.document_role) &&
            ["published", "unknown"].includes(context.publication_status)))) return null;
      seen.add(local.id);
      identityRows.push([group, local.id, row.document_name, row.document_version, row.document_role,
        row.publication_status, row.context_revision, row.scope_sha256]);
      result.push({ id: local.id, name: row.document_name, version: row.document_version, role: row.document_role,
        publication: row.publication_status, scopeLabels: scopeLabels(record(row.narrative_scope)) });
    }
    return result;
  };
  const targets = resolve(data.targets, "target"), backgrounds = resolve(data.backgrounds, "background");
  return targets && backgrounds ? { targets, backgrounds, fingerprint: JSON.stringify(identityRows) } : null;
}

export function normalizeRulesOnlyOffer(value: unknown, projectId: string, request: AnalysisRunRequest,
  documents: ScopedGuidedDocument[]): RulesOnlyOffer | null {
  const wrapper = record(value), detail = record(wrapper?.detail), offer = record(detail?.rules_only_offer);
  if (request.review_execution !== undefined || request.expected_review_plan_signature !== undefined ||
      !onlyKeys(wrapper, ["detail"]) || !onlyKeys(detail, ["code", "message", "rules_only_offer"]) ||
      detail.code !== "review_format_policy_incompatible" || typeof detail.message !== "string" ||
      !onlyKeys(offer, ["schema", "project_id", "execution", "scope_sha256", "intent", "targets", "backgrounds"]) ||
      offer.schema !== "rules-only-offer-v1" || offer.execution !== RULES_ONLY_EXECUTION ||
      typeof offer.scope_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(offer.scope_sha256)) return null;
  const resolved = rulesOnlySources(offer, projectId, request, documents, false);
  return resolved ? { ...resolved, offerScope: offer.scope_sha256 } : null;
}

export function normalizeRulesOnlyReviewPlan(value: unknown, projectId: string, request: AnalysisRunRequest,
  selected: GuidedDocument[], documents: ScopedGuidedDocument[], offer: RulesOnlyOffer): RulesOnlyReviewPlan {
  const data = record(value);
  if (!data || request.rules_only_offer_scope !== offer.offerScope || data.rules_only_offer_scope !== offer.offerScope ||
      typeof data.rules_only_confirmation !== "string" || !/^[0-9]{1,12}\.[a-f0-9]{64}$/.test(data.rules_only_confirmation)) {
    throw new ReviewInputPlanMismatch();
  }
  const matched = data && rulesOnlySources(data, projectId, request, documents, true);
  if (!matched || matched.fingerprint !== offer.fingerprint) throw new ReviewInputPlanMismatch();
  const plan = normalizeReviewInputPlan(value, projectId, request, selected);
  if (plan.structuredInputPreflight?.status !== "checked" || plan.structuredInputPreflight.items.length ||
      (plan.backgrounds.length > 0 && (plan.structuredBackgroundPreflight?.status !== "checked" ||
        plan.structuredBackgroundPreflight.items.length))) throw new ReviewInputPlanMismatch();
  return { ...plan, confirmation: data.rules_only_confirmation };
}

export function rulesOnlySubmitRequest(request: AnalysisRunRequest, plan: RulesOnlyReviewPlan): AnalysisRunRequest {
  return { ...request, expected_review_plan_signature: plan.signature, rules_only_confirmation: plan.confirmation };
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
      intent.review_execution !== request.review_execution ||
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
