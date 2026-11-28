import { runSnapshotDocuments, type SnapshotRun } from "./runSnapshot.ts";

export type ReportChapter = { id: string; name: string; version: number };
export type ReportChapterFilter = "all" | "unlocated" | `chapter:${string}`;
export type ReportChapterMembership = { chapter_target_document_ids?: string[] };
type ChapterReport = SnapshotRun & {
  status?: string;
  review_batch?: { mode?: string; target_document_ids?: unknown; background_document_ids?: unknown } | null;
};

function validId(value: unknown): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= 200 && value.trim() === value;
}

export function readReportChapterIds(value: unknown, maxLength = 256): string[] | undefined {
  return Array.isArray(value) && value.length <= maxLength && value.every(validId) && new Set(value).size === value.length
    ? [...value] : undefined;
}

export function frozenReportChapters(run: ChapterReport): ReportChapter[] {
  if (run.status !== "completed" || run.review_batch?.mode !== "draft_review") return [];
  const targets = readReportChapterIds(run.review_batch.target_document_ids);
  const background = readReportChapterIds(run.review_batch.background_document_ids, Infinity);
  if (!targets || targets.length < 2 || !background) return [];
  const targetIds = new Set(targets), backgroundIds = new Set(background);
  if (targets.some(id => backgroundIds.has(id))) return [];
  const inputs = runSnapshotDocuments(run);
  if (inputs.length !== targetIds.size + backgroundIds.size) return [];
  const seen = new Set<string>();
  const chapters: ReportChapter[] = [];
  for (const input of inputs) {
    if (!input || !validId(input.document_id) || seen.has(input.document_id)) return [];
    seen.add(input.document_id);
    if (input.batch_role === "background" && backgroundIds.has(input.document_id)) continue;
    if (input.batch_role !== "target" || !targetIds.has(input.document_id) || input.context_explicit !== true ||
        input.document_role !== "chapter" || typeof input.document_name !== "string" || !input.document_name.trim() ||
        input.document_name.length > 255 || !Number.isSafeInteger(input.document_version) || input.document_version < 1) return [];
    chapters.push({ id: input.document_id, name: input.document_name, version: input.document_version });
  }
  return chapters.length === targets.length ? chapters : [];
}

export function reportChapterFilter(value: string, targetIds: ReadonlySet<string>): ReportChapterFilter {
  if (targetIds.size < 2) return "all";
  if (value === "unlocated") return value;
  return value.startsWith("chapter:") && targetIds.has(value.slice(8)) ? value as ReportChapterFilter : "all";
}

/** Match only server-confirmed membership; raw evidence is not a chapter assignment. */
export function matchesReportChapter(item: ReportChapterMembership, filter: ReportChapterFilter, targetIds: ReadonlySet<string>): boolean {
  if (filter === "all") return true;
  const verified = readReportChapterIds(item.chapter_target_document_ids)?.filter(id => targetIds.has(id)) || [];
  return filter === "unlocated" ? verified.length === 0 : verified.includes(filter.slice(8));
}
