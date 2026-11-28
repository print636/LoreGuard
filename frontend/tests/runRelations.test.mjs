import assert from "node:assert/strict";
import test from "node:test";
import { normalizeRunRelations, runRelationsPath } from "../src/features/run-history/runRelationsModel.ts";
import { runMatchesReference } from "../src/features/run-history/runHistoryModel.ts";
import { reviewTimeLabel } from "../src/productLanguage.ts";

const project = "original-story";
const selectedRun = "selected-run";

function edge(kind, id, run = {}) {
  return { kind, run: { id, project_id: project, status: "completed", created_at: "2026-11-27T10:00:00Z",
    frozen_targets: [{ document_name: "同名旧稿.md", document_version: 1, content: "must not be shown" }],
    frozen_targets_has_more: false, frozen_targets_unavailable: false, ...run },
  };
}

function payload(overrides = {}) {
  return { project_id: project, run_id: selectedRun,
    parents: [edge("retry", "parent")],
    children: [edge("recheck", "new", { frozen_targets: [{ document_name: "同名旧稿.md", document_version: 4 }] })],
    children_has_more: false, some_unavailable: false, ...overrides };
}

test("retries and rechecks expose only the verified peer identities, statuses, and their own frozen revisions", () => {
  const result = normalizeRunRelations(payload(), project, selectedRun);
  assert.equal(result.parents[0].kind, "retry");
  assert.equal(result.children[0].kind, "recheck");
  assert.deepEqual(result.parents[0].run.frozen_targets, [{ document_name: "同名旧稿.md", document_version: 1 }]);
  assert.deepEqual(result.children[0].run.frozen_targets, [{ document_name: "同名旧稿.md", document_version: 4 }]);
  assert.doesNotMatch(JSON.stringify(result), /must not be shown/);
  assert.equal(runRelationsPath("run/id?unexpected"), "/api/v1/analysis-runs/run%2Fid%3Funexpected/relations");
});

test("related response rejects crossed scopes, self and contradictory duplicate edges, and invalid revision or status", () => {
  for (const overrides of [
    { project_id: "elsewhere" }, { run_id: "other-run" },
    { parents: [edge("retry", "parent", { project_id: "private-other-project" })] },
    { children: [edge("recheck", selectedRun)] },
    { children: [edge("recheck", "parent")] },
    { children: [edge("retry", "child"), edge("recheck", "child")] },
    { parents: [edge("unknown-type", "parent")] },
    { parents: [edge("retry", "parent", { status: "property-not-from-server" })] },
    { parents: [edge("retry", "parent", { frozen_targets: [{ document_name: "wrong.md", document_version: 0 }] })] },
  ]) assert.throws(() => normalizeRunRelations(payload(overrides), project, selectedRun), TypeError);
});

test("never invents a peer or version from truncation, unknown source, or an empty confirmed result", () => {
  const empty = normalizeRunRelations(payload({ parents: [], children: [] }), project, selectedRun);
  assert.equal(empty.some_unavailable, false);
  assert.deepEqual(empty.parents, []);
  const partial = normalizeRunRelations(payload({ parents: [edge("retry", "parent", {
    status: "unknown", created_at: null, frozen_targets: [], frozen_targets_unavailable: true,
  })], some_unavailable: true, children_has_more: true }), project, selectedRun);
  assert.equal(partial.children_has_more, true);
  assert.equal(partial.some_unavailable, true);
  assert.equal(partial.parents[0].run.status, "unknown");
  assert.equal(reviewTimeLabel(partial.parents[0].run.created_at), "时间未记录");
  assert.equal(partial.parents[0].run.frozen_targets_unavailable, true);
  assert.deepEqual(partial.parents[0].run.frozen_targets, []);
  const tooMany = Array.from({ length: 7 }, (_, index) => edge("retry", `child-${index}`));
  assert.throws(() => normalizeRunRelations(payload({ children: tooMany }), project, selectedRun), TypeError);
  const allowedChildren = [...tooMany.slice(0, 6), ...tooMany.slice(0, 6).map((_, index) => edge("recheck", `rc-${index}`))];
  assert.equal(normalizeRunRelations(payload({ children: allowedChildren }), project, selectedRun).children.length, 12);
  const tooManyDrafts = Array.from({ length: 6 }, (_, index) => ({ document_name: "稿.md", document_version: index + 1 }));
  assert.throws(() => normalizeRunRelations(payload({ children: [edge("retry", "child", { frozen_targets: tooManyDrafts })] }), project, selectedRun), TypeError);
});

test("opening a peer matches both the requested run and its project even if a fresh route has the same project", () => {
  const target = { id: "expected-neighbor", project_id: project };
  assert.equal(runMatchesReference({ ...target, status: "completed" }, target), true);
  assert.equal(runMatchesReference({ ...target, id: "another-run", status: "completed" }, target), false);
  assert.equal(runMatchesReference({ ...target, project_id: "another-project" }, target), false);
  assert.equal(runMatchesReference(null, target), false);
});
