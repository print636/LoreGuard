import type { RecordView } from "../../reviewPresentation";
import type { RunInputSnapshot } from "../../runSnapshot";

type Order = -1 | 0 | 1;
export type StoryTimeLink = { left_id: string; right_id: string; order: Order; relation_ids: string[] };
export type StoryKnowledgeEntry = {
  row: RecordView; character: string; fact: string; time: string; version: number;
  identity: string; scopeKey: string; scopeLabel: string;
  kind: "acquired" | "claimed" | "unknownBefore" | "unknownThrough" | "knownBy" | "channel" | "unclear";
  label: string;
};

const labels: Record<StoryKnowledgeEntry["kind"], string> = {
  acquired: "实际获知", claimed: "角色声称知情", unknownBefore: "在该时点之前尚不知（不含该刻）",
  unknownThrough: "截至该时点仍不知（含该刻）", knownBy: "最迟在该时点已知",
  channel: "只涉及某一渠道", unclear: "记录性质未核清",
};
const isHash = (value: unknown): boolean => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const sourceKey = (value: unknown): value is string =>
  typeof value === "string" && /^[A-Za-z0-9_.:\-\u4e00-\u9fff]{1,80}$/.test(value);

function stringField(value: unknown): string {
  return typeof value === "string" && value === value.trim() ? value : "";
}

/** The exact frozen range is intentionally narrower than shared background selection. */
function scopeFor(input: RunInputSnapshot) {
  const context = input.narrative_context;
  const scope = context?.scope;
  if (input.context_explicit !== true || context?.resolution_state !== "confirmed" ||
      !isHash(context.scope_sha256) || !isHash(input.narrative_context_payload_sha256) ||
      !scope || scope.schema_version !== 1 || !sourceKey(scope.timeline_key) ||
      (scope.activity_key != null && !sourceKey(scope.activity_key)) || !input.story_scope) return null;
  const branch = scope.branch;
  if (branch != null && (!Array.isArray(branch.path) || !branch.path.length || branch.path.length > 16 ||
      !branch.path.every(sourceKey) || new Set(branch.path).size !== branch.path.length ||
      (branch.exclusive_group != null && !sourceKey(branch.exclusive_group)))) return null;
  return {
    key: JSON.stringify([input.story_scope, scope.timeline_key, scope.activity_key ?? null,
      branch?.path ?? null, branch?.exclusive_group ?? null]),
    label: [scope.timeline_key === "main" ? "主线" : `时间线：${scope.timeline_key}`,
      scope.activity_key ? `活动：${scope.activity_key}` : "",
      branch ? `分支：${branch.path.join(" / ")}` : "",
      input.story_scope !== "global" ? `资料范围：${input.story_scope}` : "",
    ].filter(Boolean).join(" · "),
  };
}

function identityFor(input: RunInputSnapshot): string {
  const c = input.narrative_context;
  const state = c?.publication_status;
  if (input.batch_role === "target" && input.document_role === "chapter" &&
      c?.authority_tier === "draft" && (state === "draft" || state === "in_review")) return "当次待审新稿";
  if (input.batch_role === "background" && state === "published" &&
      input.document_role === "chapter" && c?.authority_tier === "formal_record") return "当次已发布背景";
  if (input.batch_role === "background" && (state === "published" || state === "unknown") &&
      ((input.document_role === "canon" && c?.authority_tier === "core_canon") ||
       (input.document_role === "character_profile" && c?.authority_tier === "formal_record"))) return "当次正式依据";
  return "";
}

function knowledgeKind(row: RecordView): StoryKnowledgeEntry["kind"] {
  const a = row.attrs;
  if (row.kind === "claims_knows") return "claimed";
  const asserted = a.modality === "asserted" && a.certainty === "certain" &&
    (a.source_scope === "narrator" || a.source_scope === "world_rule");
  if (row.kind === "knows") return asserted ? "acquired" : "unclear";
  if (a.knowledge_scope === "channel_only") return "channel";
  if (!asserted || a.knowledge_scope !== "whole_content" ||
      (a.basis !== "explicit" && a.basis !== "supported_inference")) return "unclear";
  return a.relation === "unknown_before" ? "unknownBefore" : a.relation === "unknown_through" ? "unknownThrough"
    : a.relation === "known_by" ? "knownBy" : "unclear";
}

function uniqueBy<T>(values: readonly T[], keyOf: (item: T) => string): Map<string, T | null> {
  const keyed = new Map<string, T | null>();
  for (const item of values) {
    const key = keyOf(item);
    keyed.set(key, keyed.has(key) ? null : item);
  }
  return keyed;
}

export function storyKnowledgeEntries(rows: readonly RecordView[], inputs: readonly RunInputSnapshot[]): StoryKnowledgeEntry[] {
  const documents = uniqueBy(inputs, item => item.document_id);
  const records = uniqueBy(rows, row => row.id);
  const result: StoryKnowledgeEntry[] = [];
  for (const row of rows) {
    if (!row.id || records.get(row.id) !== row ||
        (row.kind !== "knows" && row.kind !== "claims_knows" && row.kind !== "knowledge_constraint")) continue;
    const evidence = row.evidence;
    const input = documents.get(evidence?.document_id);
    if (!input || !evidence || !row.attrs || evidence.document_name !== input.document_name ||
        !isHash(input.content_sha256) || !Number.isSafeInteger(input.document_version) || input.document_version < 1 ||
        !Number.isSafeInteger(evidence.line_start) || !Number.isSafeInteger(evidence.line_end) ||
        evidence.line_start < 1 || evidence.line_end < evidence.line_start ||
        typeof evidence.text !== "string" || !evidence.text.trim() ||
        row.attrs.document_role !== input.document_role || row.attrs.story_scope !== input.story_scope) continue;
    const identity = identityFor(input);
    const scope = scopeFor(input);
    const character = stringField(row.attrs.character), fact = stringField(row.attrs.fact);
    if (!identity || !scope || !character || !fact) continue;
    const kind = knowledgeKind(row);
    result.push({ row, character, fact, time: stringField(row.attrs.time), version: input.document_version,
      identity, scopeKey: scope.key, scopeLabel: scope.label, kind, label: labels[kind] });
  }
  return result;
}

/** Story calendar, not a browser-local date or timezone conversion. No implicit rollover. */
function dateTimeKey(value: string): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?$/.exec(value.trim());
  if (!match) return null;
  const [, year, month, day, hour, minute, second = "00"] = match;
  const y = Number(year), m = Number(month), d = Number(day);
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (!y || m < 1 || m > 12 || d < 1 || d > days[m - 1] ||
      Number(hour) > 23 || Number(minute) > 59 || Number(second) > 59) return null;
  return `${year}-${month}-${day} ${hour}:${minute}:${second}`;
}

export function validStoryDateTime(text: string): boolean { return dateTimeKey(text) !== null; }

function clockTime(value: string): boolean {
  return /^(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/.test(value);
}

function sourceQuotesTime(entry: StoryKnowledgeEntry): boolean {
  const raw = entry.time;
  if (!raw) return false;
  // Compare exact points only. For example 09:40 must not match inside 19:40
  // or a more precise 09:40:31; don't turn a bound into an invented time.
  const escaped = raw.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const token = new RegExp(`(?:^|[^0-9:])${escaped}(?![0-9:])`);
  const quote = entry.row.evidence.text;
  if (!dateTimeKey(raw)) return token.test(quote);
  // The public record has no per-event offsets for absolute time. If a span
  // mentions two clocks/dates, a matching string alone cannot locate the
  // observation. Keep the entire citation readable without picking a point.
  const clocks = quote.match(/(?<![0-9:：])\d{1,2}\s*[:：]\s*\d{2}(?:\s*[:：]\s*\d{2})?(?![0-9:：])/g);
  const dates = quote.match(/(?<!\d)\d{4}\s*[-年/.]\s*\d{1,2}\s*[-月/.]\s*\d{1,2}(?!\d)/g);
  if (clocks?.length !== 1 || dates?.length !== 1) return false;
  const namesSubject = (part: string) => part.includes(entry.character) && part.includes(entry.fact);
  const hasExplicitSameMoment = /^\s*(?:(?:直到|截至|到|就在)(?:此刻|此时|这一刻|这个时刻)|(?:同一时刻|在同一时刻))(?=[，、,：:\s])/;
  // A reception may point to a delivery sentence that names the recipient
  // and message. Also recognize an explicit reference to the same moment in
  // the immediately following sentence of the same source line; adjacency
  // alone, a paragraph break, or any second time point cannot supply it.
  return quote.split(/\r?\n/).some(line => {
    const parts = line.split(/[。！？；!?;]/);
    return parts.some((part, index) => token.test(part) &&
      (namesSubject(part) || (hasExplicitSameMoment.test(parts[index + 1] ?? "") &&
        namesSubject(parts[index + 1] ?? ""))));
  });
}

export function storyKnowledgeCutoff(entry: StoryKnowledgeEntry): boolean {
  return (validStoryDateTime(entry.time) || clockTime(entry.time)) && sourceQuotesTime(entry);
}

export type StoryKnowledgeQueryResult = {
  included: StoryKnowledgeEntry[];
  unplaced: { entry: StoryKnowledgeEntry; reason: string }[];
  later: number;
  conflicts: { positiveId: string; constraintId: string }[];
  timeEvidenceIds: string[];
};

const order = (left: string, right: string): Order => left < right ? -1 : left > right ? 1 : 0;
const invert = (value: Order): Order => value === 0 ? 0 : value === 1 ? -1 : 1;

export function queryStoryKnowledge(
  entries: readonly StoryKnowledgeEntry[], selected: ReadonlySet<string>, anchorId: string,
  cutoff: { recordId: string } | { dateTime: string }, links: readonly StoryTimeLink[] = [],
): StoryKnowledgeQueryResult {
  const result: StoryKnowledgeQueryResult = { included: [], unplaced: [], later: 0, conflicts: [], timeEvidenceIds: [] };
  const authored = entries.filter(e => selected.has(e.row.id));
  const anchor = authored.find(e => e.row.id === anchorId);
  if (!anchor) return result;
  const sameSubject = (entry: StoryKnowledgeEntry) => entry.character === anchor.character && entry.fact === anchor.fact;
  const aligned = (entry: StoryKnowledgeEntry) => sameSubject(entry) && entry.scopeKey === anchor.scopeKey;
  const cutoffEntry = "recordId" in cutoff ? authored.find(e => e.row.id === cutoff.recordId) : undefined;
  const absoluteCutoff = "dateTime" in cutoff ? dateTimeKey(cutoff.dateTime) : null;
  if (("recordId" in cutoff && (!cutoffEntry || !aligned(cutoffEntry) || !storyKnowledgeCutoff(cutoffEntry))) ||
      ("dateTime" in cutoff && !absoluteCutoff)) return result;

  const evidence = new Set<string>();
  const linkIndex = new Map<string, { order: Order; refs: string[] } | null>();
  const pair = (a: string, b: string) => JSON.stringify([a, b]);
  const add = (key: string, value: Order, refs: string[]) => {
    if (!linkIndex.has(key)) { linkIndex.set(key, { order: value, refs }); return; }
    const old = linkIndex.get(key);
    if (!old || old.order !== value) linkIndex.set(key, null);
    else linkIndex.set(key, { order: value, refs: [...new Set([...old.refs, ...refs])] });
  };
  for (const link of links) {
    if (!link || typeof link.left_id !== "string" || typeof link.right_id !== "string" || link.left_id === link.right_id ||
        (link.order !== -1 && link.order !== 0 && link.order !== 1) || !Array.isArray(link.relation_ids) ||
        !link.relation_ids.length || !link.relation_ids.every(id => typeof id === "string" && id.length > 0)) continue;
    add(pair(link.left_id, link.right_id), link.order, link.relation_ids);
    add(pair(link.right_id, link.left_id), invert(link.order), link.relation_ids);
  }
  const compare = (left: StoryKnowledgeEntry, right: StoryKnowledgeEntry): Order | null => {
    if (!aligned(left) || !aligned(right) || !storyKnowledgeCutoff(left) || !storyKnowledgeCutoff(right)) return null;
    if (left.row.id === right.row.id) return 0;
    const a = dateTimeKey(left.time), b = dateTimeKey(right.time);
    if (a && b) return order(a, b);
    const link = linkIndex.get(pair(left.row.id, right.row.id));
    if (!link) return null;
    for (const id of link.refs) evidence.add(id);
    return link.order;
  };
  for (const entry of authored) {
    if (!sameSubject(entry)) continue;
    if (!aligned(entry)) {
      result.unplaced.push({ entry, reason: "和所选时点不在同一已确认的剧情范围，未合并。" });
      continue;
    }
    const entryAbsolute = storyKnowledgeCutoff(entry) ? dateTimeKey(entry.time) : null;
    const position = cutoffEntry ? compare(entry, cutoffEntry)
      : absoluteCutoff && entryAbsolute ? order(entryAbsolute, absoluteCutoff) : null;
    if (position === null) result.unplaced.push({ entry, reason: "原文时点无法可靠对应这条记录，或缺少与截止点同一故事时钟的依据。" });
    else if (position > 0) result.later++;
    else result.included.push(entry);
  }
  // Preserve source grouping for mixed clocks instead of claiming a total order
  // through separately bound comparisons; absolute points alone can be sorted.
  if (result.included.every(e => dateTimeKey(e.time))) {
    result.included.sort((a, b) => order(dateTimeKey(a.time)!, dateTimeKey(b.time)!));
  }
  const positives = result.included.filter(e => e.kind === "acquired" || e.kind === "knownBy");
  const constraints = result.included.filter(e => e.kind === "unknownBefore" || e.kind === "unknownThrough");
  for (const bound of constraints) {
    for (const positive of positives) {
      const a = positive.row.evidence, b = bound.row.evidence;
      if (a.document_id === b.document_id && a.line_start === b.line_start && a.line_end === b.line_end) continue;
      const position = compare(positive, bound);
      if (position === -1 || (position === 0 && bound.kind === "unknownThrough")) {
        result.conflicts.push({ positiveId: positive.row.id, constraintId: bound.row.id });
      }
    }
  }
  result.timeEvidenceIds = [...evidence];
  return result;
}
