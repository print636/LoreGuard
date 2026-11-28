import test from "node:test";
import assert from "node:assert/strict";
import { frozenReportChapters, matchesReportChapter, reportChapterFilter } from "../src/batchReportChapters.ts";

const chapter = (id, version, name = "同名正文.md") => ({ document_id: id, document_name: name,
  document_version: version, document_role: "chapter", batch_role: "target", context_explicit: true });
const baseline = { ...chapter("history", 7), batch_role: "background" };
const report = {
  id: "r", status: "completed", input_snapshot_available: true,
  input_documents: [chapter("b", 2), baseline, chapter("a", 1, "第一章.md")],
  review_batch: { mode: "draft_review", target_document_ids: ["a", "b"], background_document_ids: ["history"] },
};

test("only an exact, explicit completed draft batch yields chapter choices in frozen reading order", () => {
  assert.deepEqual(frozenReportChapters(report), [
    { id: "b", name: "同名正文.md", version: 2 }, { id: "a", name: "第一章.md", version: 1 },
  ]);
  for (const unsafe of [
    { ...report, status: "running" }, { ...report, input_snapshot_available: false },
    { ...report, review_batch: null },
    { ...report, review_batch: { ...report.review_batch, mode: "baseline_build" } },
    { ...report, review_batch: { ...report.review_batch, target_document_ids: ["a", "history"] } },
    { ...report, review_batch: { ...report.review_batch, target_document_ids: ["a", "b", "outside"] } },
    { ...report, input_documents: [{ ...report.input_documents[0], context_explicit: undefined }, ...report.input_documents.slice(1)] },
    { ...report, input_documents: [{ ...report.input_documents[0], document_version: 0 }, ...report.input_documents.slice(1)] },
  ]) assert.deepEqual(frozenReportChapters(unsafe), []);
  const manyTargets = Array.from({ length: 256 }, (_, index) => chapter(`target-${index}`, 1));
  const manyBackground = Array.from({ length: 257 }, (_, index) => ({ ...baseline, document_id: `background-${index}` }));
  assert.equal(frozenReportChapters({ ...report, input_documents: [...manyTargets, ...manyBackground], review_batch: {
    ...report.review_batch, target_document_ids: manyTargets.map(doc => doc.document_id),
    background_document_ids: manyBackground.map(doc => doc.document_id),
  } }).length, 256);
});

test("a cross-chapter item stays one item, and evidence IDs never assign unlocated results", () => {
  const targets = new Set(frozenReportChapters(report).map(item => item.id));
  const crossChapter = { id: "cross", chapter_target_document_ids: ["a", "b"] };
  const unlocated = { id: "unlocated", evidence: [{ document_id: "a", document_name: "第一章.md" }] };
  const oldSource = { id: "old", chapter_target_document_ids: ["outside-version"] };
  const rows = [crossChapter, unlocated, oldSource, { id: "empty", chapter_target_document_ids: [] }];
  const visible = selection => rows.filter(row => matchesReportChapter(row, reportChapterFilter(selection, targets), targets)).map(row => row.id);
  assert.deepEqual(visible("all"), ["cross", "unlocated", "old", "empty"]);
  assert.deepEqual(visible("chapter:a"), ["cross"]);
  assert.deepEqual(visible("chapter:b"), ["cross"]);
  assert.deepEqual(visible("unlocated"), ["unlocated", "old", "empty"]);
  assert.equal(reportChapterFilter("chapter:history", targets), "all");
  assert.equal(reportChapterFilter("unlocated", new Set()), "all");
});
