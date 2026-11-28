import assert from "node:assert/strict";
import test from "node:test";
import {
  isReviewInputPlanMismatch, normalizeReviewInputPlan, reviewInputPlanErrorCode, reviewInputPlanPath,
} from "../src/features/workflow/reviewInputPlan.ts";

const publication = "draft";
function row(id, name, version = 2) {
  return {
    document_id: id, document_name: name, document_version: version, document_role: "chapter",
    resolution_state: "confirmed", publication_status: publication,
    narrative_scope: { timeline_key: "主线", branch: { path: ["雨夜"] }, activity_key: "回声", unexpected: "hidden" },
  };
}

const chapterA = row("a", "甲.md");
const chapterB = row("b", "乙.docx");
const background = { ...row("history", "历史.md", 3), publication_status: "published" };
const selected = [chapterA, chapterB].map(doc => ({ id: doc.document_id, name: doc.document_name, version: doc.document_version }));
const request = { mode: "draft_review", sensitivity: "balanced", target_document_ids: ["b", "a"] };
const sign = "a".repeat(64);

function response(overrides = {}) {
  return { project_id: "project", plan_signature: sign,
    intent: { mode: "draft_review", sensitivity: "balanced", requested_target_document_ids: ["a", "b"], no_formal_context_expected: false, character_review_enabled: false },
    targets: [chapterB, chapterA], backgrounds: [background],
    excluded_documents: [{ document_name: "别线.md", reason: "narrative_scope_incompatible" }], excluded_documents_total: 1,
    ...overrides,
  };
}

test("preserves the server's exact versioned targets, background and reason without inventing matching scope", () => {
  const plan = normalizeReviewInputPlan(response(), "project", request, selected);
  assert.equal(plan.signature, sign);
  assert.deepEqual(plan.targets.map(data => [data.id, data.name, data.version]), [["b", "乙.docx", 2], ["a", "甲.md", 2]]);
  assert.deepEqual(plan.backgrounds.map(data => [data.id, data.name, data.version]), [["history", "历史.md", 3]]);
  assert.deepEqual(plan.excluded, [{ name: "别线.md", reason: "与本次选稿的叙事范围不匹配" }]);
  assert.deepEqual(plan.targets[0].scopeLabels, ["时间线：主线", "分支：雨夜", "活动：回声"]);
  assert.doesNotMatch(JSON.stringify(plan), /hidden|unexpected/);
  assert.equal(reviewInputPlanPath("project 1/other"), "/api/v1/projects/project%201%2Fother/analysis-runs/input-plan");
  assert.equal(reviewInputPlanErrorCode({ detail: { code: "review_input_plan_changed" } }), "review_input_plan_changed");
});

test("a mismatched or partially swapped response cannot unlock start", () => {
  const input = response();
  for (const variant of [
    { project_id: "other" }, { plan_signature: "wrong" },
    { intent: { ...input.intent, sensitivity: "exploratory" } },
    { intent: { ...input.intent, requested_target_document_ids: ["a", "a"] } },
    { intent: { ...input.intent, character_review_enabled: true, character_baseline_run_id: "base" } },
    { targets: [chapterA] }, { targets: [chapterA, { ...chapterB, document_id: "c" }] },
    { backgrounds: [chapterA] }, { excluded_documents_total: 2 },
    { targets: [chapterA, { ...chapterB, resolution_state: "inferred" }] },
  ]) assert.throws(() => normalizeReviewInputPlan(response(variant), "project", request, selected));
  assert.throws(() => normalizeReviewInputPlan(response({ targets: [chapterA, { ...chapterB, document_version: 7 }] }), "project", request, selected), isReviewInputPlanMismatch);
});

test("no eligible background is valid for a formal mode, but a self-check cannot silently add one", () => {
  assert.deepEqual(normalizeReviewInputPlan(response({ backgrounds: [] }), "project", request, selected).backgrounds, []);
  const selfCheck = { ...request, no_formal_context_expected: true, target_document_ids: ["a"] };
  const single = { intent: { ...response().intent, no_formal_context_expected: true, requested_target_document_ids: ["a"] }, targets: [chapterA] };
  assert.deepEqual(normalizeReviewInputPlan(response({ ...single, backgrounds: [] }), "project", selfCheck, [selected[0]]).backgrounds, []);
  assert.throws(() => normalizeReviewInputPlan(response(single), "project", selfCheck, [selected[0]]));
});
