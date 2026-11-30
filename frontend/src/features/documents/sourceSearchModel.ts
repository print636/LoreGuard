export const SOURCE_SEARCH_PAGE_SIZE = 20;
export const SOURCE_SEARCH_QUERY_LIMIT = 160;
export type SourceSearchScope = "official" | "drafts" | "all";
export const sourceSearchScopeLabels: Record<SourceSearchScope, string> = {
  official: "正式资料与已发布历史", drafts: "草稿", all: "全部当前资料",
};

export type SourceSearchHit = {
  document_id: string; document_name: string; document_version: number;
  document_role: string; publication_status: string; resolution_state: string; scopeLabels: string[];
  line_number: number; excerpt: string; excerpt_has_before: boolean; excerpt_has_after: boolean;
  content_sha256: string;
};
export type SourceSearchRequest = { q: string; scope: SourceSearchScope; offset: number; limit: number; snapshot_token?: string; activity_key?: string };
export type SourceSearchPage = {
  project_id: string; q: string; scope: SourceSearchScope; activityKey: string | null; snapshot_token: string; items: SourceSearchHit[];
  page: { offset: number; limit: number; total: number; has_more: boolean };
  scan: { eligible_documents: number; scanned_documents: number; partial: boolean; max_documents: number; max_characters: number };
};
export type SourceSearchState = {
  owner: string; open: boolean; query: string; scope: SourceSearchScope; activityKey: string | null;
  page: SourceSearchPage | null; hit: { item: SourceSearchHit; offset: number } | null;
  focusHit: string | null; changed: boolean;
};

export function initialSourceSearch(owner: string): SourceSearchState {
  return { owner, open: false, query: "", scope: "official", activityKey: null, page: null, hit: null, focusHit: null, changed: false };
}

export function sourceHitKey(hit: SourceSearchHit): string {
  return JSON.stringify([hit.document_id, hit.document_version, hit.line_number]);
}

export function sourceSearchReturn(state: SourceSearchState): SourceSearchState {
  return { ...state, open: true, hit: null, focusHit: state.hit ? sourceHitKey(state.hit.item) : null };
}

export function sourceSearchPath(projectId: string): string {
  return `/api/v1/projects/${encodeURIComponent(projectId)}/source-search`;
}

export function sourceSearchRequest(q: string, scope: SourceSearchScope, page?: SourceSearchPage, offset = 0, activityKey: string | null = null): SourceSearchRequest {
  if (!page) return { q: q.trim(), scope, offset: 0, limit: SOURCE_SEARCH_PAGE_SIZE,
    ...(activityKey ? { activity_key: activityKey } : {}) };
  return { q: page.q, scope: page.scope, offset, limit: page.page.limit, snapshot_token: page.snapshot_token,
    ...(page.activityKey ? { activity_key: page.activityKey } : {}) };
}

function row(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function integer(value: unknown, min = 0): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min;
}

function lineOrText(value: unknown, maximum: number): value is string {
  return typeof value === "string" && value.trim().length > 0 && [...value].length <= maximum;
}

function describeSourceScope(scope: Record<string, unknown>, storyScope: string): string[] {
  const labels = [];
  if (lineOrText(scope.timeline_key, 80)) labels.push(`时间线：${scope.timeline_key}`);
  const release = row(scope.release), branch = row(scope.branch);
  if (release && lineOrText(release.key, 80)) labels.push(`发布版本：${release.key}${integer(release.ordinal) ? `（序号 ${release.ordinal}）` : ""}`);
  if (Array.isArray(branch?.path) && branch.path.length > 0 && branch.path.length <= 16 && branch.path.every(value => lineOrText(value, 80))) {
    labels.push(`分支：${branch.path.join(" / ")}`);
  }
  if (lineOrText(scope.activity_key, 80)) labels.push(`活动：${scope.activity_key}`);
  if (!labels.length && storyScope.trim() && storyScope !== "global") labels.push(`故事范围：${storyScope}`);
  return labels;
}

const badResult = () => new TypeError("返回的查找结果范围或版本无法核对，请重新查找。");

/** Keep only the verified response shape; the browser never derives matches from its cached directory. */
export function normalizeSourceSearch(value: unknown, projectId: string, request: SourceSearchRequest): SourceSearchPage {
  const result = row(value), page = row(result?.page), scan = row(result?.scan);
  const requestedActivity = request.activity_key ?? null;
  const responseHasActivity = result ? Object.prototype.hasOwnProperty.call(result, "activity_key") : false;
  if (!result || !page || !scan || result.project_id !== projectId || result.q !== request.q || result.scope !== request.scope ||
    (requestedActivity === null ? responseHasActivity : result.activity_key !== requestedActivity) ||
    typeof result.snapshot_token !== "string" || !/^[a-f0-9]{64}$/.test(result.snapshot_token) ||
    (request.snapshot_token !== undefined && result.snapshot_token !== request.snapshot_token) ||
    page.offset !== request.offset || page.limit !== request.limit || !integer(page.total) || typeof page.has_more !== "boolean" ||
    !Array.isArray(result.items) || result.items.length !== Math.min(request.limit, Math.max(0, page.total - request.offset)) ||
    page.has_more !== (request.offset + result.items.length < page.total) ||
    !integer(scan.eligible_documents) || !integer(scan.scanned_documents) || scan.scanned_documents > scan.eligible_documents ||
    typeof scan.partial !== "boolean" || !integer(scan.max_documents, 1) || !integer(scan.max_characters, 1) ||
    scan.scanned_documents > scan.max_documents || (!scan.partial && scan.scanned_documents !== scan.eligible_documents)) throw badResult();
  const seen = new Set<string>();
  const items = result.items.map((value): SourceSearchHit => {
    const item = row(value), narrative = row(item?.narrative_scope);
    if (!item || !lineOrText(item.document_id, 200) || !lineOrText(item.document_name, 255) || !integer(item.document_version, 1) ||
      !lineOrText(item.document_role, 64) || !lineOrText(item.publication_status, 64) || !lineOrText(item.resolution_state, 64) ||
      typeof item.story_scope !== "string" || item.story_scope.length > 400 || !narrative ||
      (requestedActivity !== null && (item.resolution_state !== "confirmed" || narrative.activity_key !== requestedActivity)) ||
      !integer(item.line_number, 1) || !lineOrText(item.excerpt, 260) ||
      typeof item.excerpt_has_before !== "boolean" || typeof item.excerpt_has_after !== "boolean" ||
      typeof item.content_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(item.content_sha256)) throw badResult();
    const hit: SourceSearchHit = {
      document_id: item.document_id, document_name: item.document_name, document_version: item.document_version,
      document_role: item.document_role, publication_status: item.publication_status, resolution_state: item.resolution_state,
      scopeLabels: describeSourceScope(narrative, item.story_scope),
      line_number: item.line_number, excerpt: item.excerpt, excerpt_has_before: item.excerpt_has_before,
      excerpt_has_after: item.excerpt_has_after, content_sha256: item.content_sha256,
    };
    const key = sourceHitKey(hit);
    if (seen.has(key)) throw badResult();
    seen.add(key);
    return hit;
  });
  return {
    project_id: projectId, q: request.q, scope: request.scope, activityKey: requestedActivity, snapshot_token: result.snapshot_token, items,
    page: { offset: request.offset, limit: request.limit, total: page.total, has_more: page.has_more },
    scan: { eligible_documents: scan.eligible_documents, scanned_documents: scan.scanned_documents, partial: scan.partial,
      max_documents: scan.max_documents, max_characters: scan.max_characters },
  };
}
