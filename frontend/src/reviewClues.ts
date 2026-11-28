import { apiJson } from "./api/client.ts";
import { readReportChapterIds, type ReportChapterMembership } from "./batchReportChapters.ts";
import { isSituationalPattern } from "./productLanguage.ts";
import type { Evidence } from "./types/visualization";

export type ReviewClue = ReportChapterMembership & {
  isSituationalPattern?: boolean;
  id: string;
  report_class: "review_clue";
  title: string;
  explanation: string;
  evidence: [Evidence, Evidence, ...Evidence[]];
  material_review?: MaterialReview;
  metadata: {
    final_outcome: "needs_confirmation" | "unverifiable";
    review_reason: string;
  };
};

export type MaterialReview = {
  comparisons: Array<{
    evidence_indices: number[];
    opinion: "contradicts" | "explained" | "needs_confirmation" | "insufficient_evidence";
    explanation_evidence_index?: number;
  }>;
  gaps: Array<{
    index: number;
    count: number;
    reason: "actor_unverified" | "statement_unverified" | "object_unverified" | "source_unverified" | "record_unverified" | "response_unavailable" | "processing_incomplete";
    location: "located" | "unknown";
    relation: "overlap" | "elsewhere" | "unknown";
    evidence?: Evidence;
  }>;
  omitted_count: number;
  total_count: number;
};

export type ReviewClueResult = {
  items: ReviewClue[];
  truncated: boolean;
  unavailable_count: number;
  scan_limited: boolean;
  habit_scope_notes?: HabitScopeNote[];
};

type HabitScopeNote = {
  id: string;
  character: string;
  conditions: string[];
  action: string;
  purpose: string;
  evidence: [Evidence, Evidence];
};

const maximumClues = 64;
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function reviewClueOutcomeLabel({ final_outcome, review_reason }: ReviewClue["metadata"]): string {
  if (final_outcome === "needs_confirmation") return "待作者确认";
  if (final_outcome === "unverifiable") {
    if (review_reason === "single_event_review_unavailable") return "独立判断未取得可用结果";
    if (review_reason === "model_insufficient_evidence") return "主审认为剧情依据不足";
  }
  return "本次尚无结论";
}

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function requiredText(value: unknown, field: string, maxLength: number): string {
  if (typeof value !== "string" || !value.trim() || value.length > maxLength) {
    throw new TypeError(`角色审查线索的 ${field} 字段无效`);
  }
  return value.trim();
}

function sourceText(value: unknown): string {
  if (typeof value !== "string" || !value.trim() || value.length > 20_000) {
    throw new TypeError("角色审查线索的原文文本无效");
  }
  return value;
}

function evidenceSpan(value: unknown): Evidence {
  const source = record(value);
  if (!source) throw new TypeError("角色审查线索的原文证据无效");
  const line_start = source.line_start;
  const line_end = source.line_end;
  if (
    !Number.isSafeInteger(line_start) || !Number.isSafeInteger(line_end) ||
    (line_start as number) < 1 || (line_end as number) < (line_start as number) ||
    (line_end as number) > 10_000_000
  ) {
    throw new TypeError("角色审查线索的原文行号无效");
  }
  return {
    document_id: requiredText(source.document_id, "document_id", 200),
    document_name: requiredText(source.document_name, "document_name", 255),
    line_start: line_start as number,
    line_end: line_end as number,
    text: sourceText(source.text),
  };
}

function habitScopeNotes(value: unknown): HabitScopeNote[] {
  if (!Array.isArray(value) || value.length > 2) return [];
  const notes: HabitScopeNote[] = [];
  for (const raw of value) {
    const item = record(raw);
    if (!item || typeof item.id !== "string" || !/^hs_[a-f0-9]{64}$/.test(item.id) ||
        !Array.isArray(item.conditions) || !item.conditions.length || item.conditions.length > 12 ||
        !Array.isArray(item.evidence) || item.evidence.length !== 2 ||
        notes.some(note => note.id === item.id)) continue;
    try {
      const baseline = evidenceSpan(item.evidence[0]);
      const draft = evidenceSpan(item.evidence[1]);
      const action = sourceText(item.action);
      const purpose = sourceText(item.purpose);
      if (draft.line_start !== draft.line_end || !draft.text.includes(action) || !action.includes(purpose)) continue;
      notes.push({
        id: item.id, character: requiredText(item.character, "character", 320),
        conditions: item.conditions.map(c => requiredText(c, "conditions", 400)),
        action, purpose, evidence: [baseline, draft],
      });
    } catch {
      // An unverifiable scene note cannot invalidate the independent review clues.
      continue;
    }
  }
  return notes;
}

function materialReview(value: unknown, evidence: Evidence[]): MaterialReview | undefined {
  const raw = record(value);
  if (!raw || !Array.isArray(raw.comparisons) || !raw.comparisons.length || raw.comparisons.length > 8 ||
      !Array.isArray(raw.gaps) || raw.gaps.length > 12 ||
      !Number.isSafeInteger(raw.omitted_count) || Number(raw.omitted_count) < 0 ||
      !Number.isSafeInteger(raw.total_count) || Number(raw.total_count) < 1) return;
  const singleComparison = raw.comparisons.length === 1;
  try {
    const comparisons = raw.comparisons.map(value => {
      const comparison = record(value);
      if (!comparison || !Array.isArray(comparison.evidence_indices) || !comparison.evidence_indices.length ||
          comparison.evidence_indices.length > 8 ||
          new Set(comparison.evidence_indices).size !== comparison.evidence_indices.length ||
          comparison.evidence_indices.some(i => !Number.isSafeInteger(i) || Number(i) < 0 || Number(i) >= evidence.length) ||
          !["contradicts", "explained", "needs_confirmation", "insufficient_evidence"].includes(String(comparison.opinion))) {
        throw new TypeError("比较范围无法核对");
      }
      const evidenceIndices = comparison.evidence_indices as number[];
      const explanationIndex = comparison.explanation_evidence_index;
      // The optional source attributes one explanation to a single reviewed event only.
      // An invalid addition must not hide the existing comparison or its gaps.
      const explanation = singleComparison && comparison.opinion === "explained" &&
        typeof explanationIndex === "number" && Number.isSafeInteger(explanationIndex) &&
        explanationIndex > 0 && explanationIndex < evidence.length && !evidenceIndices.includes(explanationIndex)
        ? { explanation_evidence_index: explanationIndex } : {};
      return { evidence_indices: evidenceIndices, opinion: comparison.opinion as MaterialReview["comparisons"][number]["opinion"], ...explanation };
    });
    const seen = new Set<number>();
    const gaps = raw.gaps.map(value => {
      const gap = record(value);
      if (!gap || !Number.isSafeInteger(gap.index) || Number(gap.index) < 0 || Number(gap.index) > 11 || seen.has(Number(gap.index)) ||
          !Number.isSafeInteger(gap.count) || Number(gap.count) < 1 ||
          !["actor_unverified", "statement_unverified", "object_unverified", "source_unverified", "record_unverified", "response_unavailable", "processing_incomplete"].includes(String(gap.reason)) ||
          !["located", "unknown"].includes(String(gap.location)) || !["overlap", "elsewhere", "unknown"].includes(String(gap.relation)) ||
          (gap.location === "unknown" && (gap.relation !== "unknown" || gap.evidence !== undefined)) ||
          (gap.location === "located" && gap.relation === "unknown")) {
        throw new TypeError("待核清材料范围无法核对");
      }
      seen.add(Number(gap.index));
      return {
        index: gap.index as number, count: gap.count as number, reason: gap.reason as MaterialReview["gaps"][number]["reason"],
        location: gap.location as "located" | "unknown", relation: gap.relation as MaterialReview["gaps"][number]["relation"],
        ...(gap.location === "located" ? { evidence: evidenceSpan(gap.evidence) } : {}),
      };
    });
    if (gaps.reduce((sum, gap) => sum + gap.count, 0) + Number(raw.omitted_count) !== raw.total_count) return;
    return { comparisons, gaps, omitted_count: raw.omitted_count as number, total_count: raw.total_count as number };
  } catch {
    return;
  }
}

export function normalizeReviewClueResult(payload: unknown): ReviewClueResult {
  const source = record(payload);
  if (
    !source || !Array.isArray(source.items) ||
    source.items.length > maximumClues || typeof source.truncated !== "boolean" ||
    (source.truncated && source.items.length !== maximumClues)
  ) {
    throw new TypeError("角色审查线索列表格式无效");
  }
  const unavailableCount = source.unavailable_count ?? 0;
  if (!Number.isSafeInteger(unavailableCount) || (unavailableCount as number) < 0) {
    throw new TypeError("角色审查线索的历史不可展示数量无效");
  }
  const scanLimited = source.scan_limited ?? false;
  if (typeof scanLimited !== "boolean") {
    throw new TypeError("角色审查线索的扫描上限状态无效");
  }
  const seen = new Set<string>();
  const items = source.items.map((value): ReviewClue => {
    const clue = record(value);
    const metadata = record(clue?.metadata);
    if (!clue || clue.report_class !== "review_clue" || !metadata) {
      throw new TypeError("角色审查线索条目格式无效");
    }
    const id = requiredText(clue.id, "id", 36);
    if (!uuidPattern.test(id) || seen.has(id)) throw new TypeError("角色审查线索的 id 字段无效");
    seen.add(id);
    if (clue.category !== "character_drift") {
      throw new TypeError("角色审查线索的 category 字段无效");
    }
    if (metadata.final_outcome !== "needs_confirmation" && metadata.final_outcome !== "unverifiable") {
      throw new TypeError("角色审查线索的审查结论无效");
    }
    if (!Array.isArray(clue.evidence) || clue.evidence.length < 2 || clue.evidence.length > 12) {
      throw new TypeError("角色审查线索缺少双侧原文证据");
    }
    const evidence = clue.evidence.map(evidenceSpan) as [Evidence, Evidence, ...Evidence[]];
    if (
      evidence[0].document_id === evidence[1].document_id &&
      evidence[0].document_name === evidence[1].document_name &&
      evidence[0].line_start === evidence[1].line_start &&
      evidence[0].line_end === evidence[1].line_end &&
      evidence[0].text === evidence[1].text
    ) {
      throw new TypeError("角色审查线索的双侧证据不可指向同一位置");
    }
    const review = materialReview(clue.material_review, evidence);
    const chapters = readReportChapterIds(clue.chapter_target_document_ids);
    return {
      id,
      report_class: "review_clue",
      ...(isSituationalPattern(metadata) && { isSituationalPattern: true }),
      title: requiredText(clue.title, "title", 300),
      explanation: requiredText(clue.explanation, "explanation", 4_000),
      evidence,
      ...(chapters ? { chapter_target_document_ids: chapters } : {}),
      ...(review ? { material_review: review } : {}),
      metadata: {
        final_outcome: metadata.final_outcome,
        review_reason: requiredText(metadata.review_reason, "review_reason", 128),
      },
    };
  });
  const scopeNotes = habitScopeNotes(source.habit_scope_notes);
  return {
    ...(scopeNotes.length ? { habit_scope_notes: scopeNotes } : {}),
    items,
    truncated: source.truncated,
    unavailable_count: unavailableCount as number,
    scan_limited: scanLimited,
  };
}

export async function fetchReviewClues(
  runId: string,
  signal?: AbortSignal,
): Promise<ReviewClueResult> {
  const payload = await apiJson<unknown>(
    `/api/v1/analysis-runs/${encodeURIComponent(runId)}/review-clues`,
    { signal },
  );
  return normalizeReviewClueResult(payload);
}
