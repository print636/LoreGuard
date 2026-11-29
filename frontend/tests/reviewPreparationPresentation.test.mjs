
import test from "node:test";
import assert from "node:assert/strict";
import { describeReviewPreparationRun } from "../src/features/workflow/reviewPreparationPresentation.ts";

const selected = { projectId: "current", runId: "older-run", projectLoading: false, routeBlocked: false };
const snapshot = [
  { document_name: "北岸新稿.docx", document_version: 1, batch_role: "target" },
  { document_name: "南塔新稿.md", document_version: 2, batch_role: "target" },
  { document_name: "旧章.md", document_version: 3, batch_role: "background" },
  { document_name: "世界规则.md", document_version: 1, batch_role: "background" },
  { document_name: "角色档案.md", document_version: 4, batch_role: "background" },
];
const olderRun = {
  id: "older-run", project_id: "current", status: "completed", created_at: "2026-11-29T01:20:00Z",
  mode: "draft_review", input_snapshot_available: true, input_documents: snapshot,
};
const describe = (run, overrides = {}) => describeReviewPreparationRun({ ...selected, ...overrides, run });

test("preparation without a task shows no result, while unknown scope stays unverified", () => {
  const nothing = describe(null, { runId: "" });
  assert.equal(nothing.kind, "idle");
  assert.equal(nothing.runId, null);
  assert.equal(nothing.input.verifiable, false);
  assert.deepEqual(nothing.input.rows, []);
  for (const view of [
    describe(null),
    describe(olderRun, { runId: "newer-run" }),
    describe(olderRun, { projectId: "another-work" }),
    describe(olderRun, { projectLoading: true }),
    describe(olderRun, { routeBlocked: true }),
  ]) {
    assert.equal(view.kind, "checking");
    assert.equal(view.runId, null);
    assert.equal(view.input.verifiable, false);
    assert.deepEqual(view.input.rows, []);
  }
});

test("historical task labels source from the exact frozen rows, independent of new preparation", () => {
  const view = describe(olderRun);
  assert.equal(view.kind, "history");
  assert.equal(view.status, "completed");
  assert.equal(view.runId, olderRun.id);
  assert.equal(view.input.verifiable, true);
  assert.deepEqual([view.input.targets, view.input.backgrounds], [2, 3]);
  assert.deepEqual(view.input.rows.map(row => [row.name, row.version, row.role]), [
    ["北岸新稿.docx", 1, "target"], ["南塔新稿.md", 2, "target"], ["旧章.md", 3, "background"],
    ["世界规则.md", 1, "background"], ["角色档案.md", 4, "background"],
  ]);
  assert.doesNotMatch(view.title, /^本次/);
});

test("actually queued and running records stay active; failures and cancellation retain exact identity", () => {
  for (const status of ["queued", "running", "failed", "cancelled"]) {
    const view = describe({ ...olderRun, status });
    assert.equal(view.kind, ["queued", "running"].includes(status) ? "active" : "history");
    assert.equal(view.status, status);
    assert.equal(view.runId, olderRun.id);
  }
});

test("absent, legacy and damaged frozen inputs never derive identities from current documents", () => {
  for (const changes of [
    { input_snapshot_available: false },
    { input_snapshot_available: true, input_documents: [] },
    { input_snapshot_available: true, input_documents: [{ document_name: "缺失.md" }] },
    { input_snapshot_available: true, input_documents: [snapshot[0], { document_name: "坏版本.md", document_version: 0 }] },
  ]) {
    const input = describe({ ...olderRun, ...changes }).input;
    assert.equal(input.verifiable, false);
    assert.deepEqual(input.rows, []);
  }
  const legacy = describe({ ...olderRun, mode: null, input_documents: [{ document_name: "旧式快照.md", document_version: 7 }] });
  assert.equal(legacy.taskKind, "分析任务");
  assert.equal(legacy.input.verifiable, true);
  assert.deepEqual(legacy.input.rows, [{ name: "旧式快照.md", version: 7, role: "other" }]);
});

test("a completed baseline remains character archival work rather than document-audit results", () => {
  const view = describe({ ...olderRun, review_batch: { mode: "baseline_build" },
    input_documents: [{ document_name: "角色设定.md", document_version: 1, batch_role: "background" }] });
  assert.equal(view.kind, "history");
  assert.equal(view.taskKind, "角色建档");
  assert.deepEqual([view.input.targets, view.input.backgrounds], [0, 1]);
});
