import type { RunInputSnapshot } from "./runSnapshot";

type ValueMap = Record<string, unknown>;

const row = (value: unknown): ValueMap | undefined =>
  value !== null && typeof value === "object" && !Array.isArray(value) ? value as ValueMap : undefined;
const count = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
const unknownScope = "抽取组织方式暂无法核实。请以本次记录和冻结出处为准。";
const splitScope = "本次分稿或分块抽取，已采纳的记录归入同一次规则核对。这不表示模型同时读到所有稿件。";
const sharedScope = "本次有合批抽取记录。合批不表示每章的事实都已抽取或核实。";

function byId(values: unknown, size: number): Map<unknown, ValueMap> | undefined {
  if (!Array.isArray(values) || values.length !== size) return;
  const found = new Map<unknown, ValueMap>();
  for (const value of values) {
    const item = row(value);
    if (!item || typeof item.document_id !== "string" || !item.document_id || found.has(item.document_id)) return;
    found.set(item.document_id, item);
  }
  return found;
}

/** Call only with the verified current completed report, never a project draft or run preview. */
export function describeReportExtractionScope(
  frozen: readonly RunInputSnapshot[],
  targetIds: readonly string[] | undefined,
  diagnostics: unknown,
): string | null {
  if (!Array.isArray(targetIds) || targetIds.length < 2) return null;
  const targets = new Set(targetIds);
  if (targetIds.some(id => typeof id !== "string" || !id) ||
      targets.size !== targetIds.length || frozen.length < targets.size) return unknownScope;
  const data = row(diagnostics);
  const model = row(data?.model);
  const snapshot = row(data?.input_snapshot);
  const modelRows = byId(model?.documents, frozen.length);
  const sourceRows = byId(snapshot?.documents, frozen.length);
  const chunks = byId(row(data?.chunking)?.documents, frozen.length);
  if (!model || model.enabled !== true || model.configured !== true || model.used !== true ||
      snapshot?.immutable !== true || !sourceRows || !modelRows || !chunks ||
      typeof model.batch_used !== "boolean" || !Array.isArray(model.provider_calls)) return unknownScope;

  const seen = new Set<string>();
  let successfulChunks = 0;
  for (const input of frozen) {
    const { document_id: id, document_version: version, batch_role: role, content_sha256: hash } = input;
    const source = sourceRows.get(id);
    const run = modelRows.get(id);
    const planned = chunks.get(id)?.chunk_count;
    const selected = targets.has(id);
    if (seen.has(id) || !count(version) || version === 0 || !/^[a-f0-9]{64}$/.test(hash) ||
        (selected ? role !== "target" : role !== "background") ||
        source?.document_version !== version || source.batch_role !== role || source.content_sha256 !== hash ||
        !run || run.batch_used !== model.batch_used ||
        run.batch_document_count !== model.batch_document_count ||
        !count(planned) || planned === 0 || run.total_chunks !== planned) return unknownScope;
    const { attempted_chunks: attempted, succeeded_chunks: succeeded, failed_chunks: failed,
      skipped_chunks: skipped, empty_response_chunks: empty } = run;
    if (!count(attempted) || !count(succeeded) || !count(failed) || !count(skipped) || !count(empty) ||
        attempted !== succeeded + failed || planned !== attempted + skipped || empty > succeeded ||
        (selected && succeeded <= empty) || (model.batch_used && (planned !== 1 || succeeded !== 1))) return unknownScope;
    seen.add(id);
    successfulChunks += succeeded;
  }
  if ([...targets].some(id => !seen.has(id)) || successfulChunks !== model.succeeded_chunks) return unknownScope;
  const successfulExtractions = model.provider_calls.filter(value => {
    const call = row(value);
    return call?.purpose === "extract" && call.status === "success" && call.http_status === 200;
  }).length;
  // A grouped call counts each processed document in the chunk counters, but only
  // one provider call. An attempted-but-failed batch is not evidence of splitting.
  if (model.batch_used && model.batch_document_count === frozen.length && successfulExtractions === 1) return sharedScope;
  if (!model.batch_used && model.batch_document_count === 0 && successfulExtractions >= successfulChunks) return splitScope;
  return unknownScope;
}
