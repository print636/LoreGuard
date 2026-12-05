import assert from "node:assert/strict";
import test from "node:test";
import {
  isReviewInputPlanMismatch, normalizeReviewFormatRepairOnly, normalizeReviewInputPlan, reviewFormatPlanErrorMessage, reviewInputPlanErrorCode, reviewInputPlanPath,
  normalizeRulesOnlyOffer, normalizeRulesOnlyReviewPlan, rulesOnlyPreviewRequest, rulesOnlySubmitRequest,
} from "../src/features/workflow/reviewInputPlan.ts";
import { exactFormatDraft, exactFormatHistory, exactFormatReplacement } from "../src/features/workflow/formatRevisionHandoff.ts";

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

const verifiedJson = { format_origin: "verified_json_revision" };
function preflight(document, extras = {}) {
  return { status: "checked", unchecked_count: 0, items: [{
    document_id: document.document_id, document_name: document.document_name,
    document_version: document.document_version, invalid_item_index: 2, ...extras,
  }] };
}

test("a typed JSON warning follows the exact logical Markdown or text version and its actual group", () => {
  const history = { ...background, document_name: "同名修订.txt" };
  const plan = normalizeReviewInputPlan(response({
    backgrounds: [history],
    structured_input_preflight: preflight(chapterA, verifiedJson),
    structured_background_preflight: preflight(history, verifiedJson),
  }), "project", request, selected);
  assert.deepEqual(plan.structuredInputPreflight.items, [{
    id: "a", name: "甲.md", version: 2, invalidItemIndex: 2, group: "target", formatOrigin: "verified_json_revision",
  }]);
  assert.deepEqual(plan.structuredBackgroundPreflight.items, [{
    id: "history", name: "同名修订.txt", version: 3, invalidItemIndex: 2, group: "background", formatOrigin: "verified_json_revision",
  }]);
  for (const invalid of [
    preflight(chapterA), preflight(chapterA, { format_origin: null }),
    preflight(chapterB),
    preflight(chapterA, { ...verifiedJson, document_version: 3 }),
    preflight(chapterA, { ...verifiedJson, document_id: "near-name", document_name: "近名甲.md" }),
    preflight(history, verifiedJson),
  ]) {
    const checked = normalizeReviewInputPlan(response({ structured_input_preflight: invalid }), "project", request, selected);
    assert.deepEqual(checked.structuredInputPreflight, { status: "unavailable", items: [], uncheckedCount: 2 });
    assert.equal(checked.signature, sign); // A corrupt advisory must not modify the selection or signature.
  }
  const legacy = { ...background, document_name: "原历史.JSON" };
  const ready = normalizeReviewInputPlan(response({
    backgrounds: [legacy], structured_background_preflight: preflight(legacy),
  }), "project", request, selected);
  assert.deepEqual(ready.structuredBackgroundPreflight.items, [{
    id: "history", name: "原历史.JSON", version: 3, invalidItemIndex: 2, group: "background",
  }]);
  assert.equal(normalizeReviewInputPlan(response({
    backgrounds: [legacy], structured_background_preflight: preflight(legacy, { format_origin: "future" }),
  }), "project", request, selected).structuredBackgroundPreflight.status, "unavailable");
});

test("typed revisions keep original source and receipt checks including new identity and manual history publication", () => {
  const target = { id: "a", name: "甲.md", version: 2, group: "target", formatOrigin: "verified_json_revision" };
  const makeDocument = (id, version, active, status) => ({
    id, name: "甲.md", version, active, project_id: "project", document_role: "chapter",
    narrative_context: { resolution_state: "confirmed", publication_status: status },
  });
  const draft = makeDocument("a", 2, true, "draft");
  assert.equal(exactFormatDraft([draft], "project", target), draft);
  assert.equal(exactFormatDraft([draft], "project", { ...target, formatOrigin: undefined }), null);
  assert.equal(exactFormatDraft([draft], "project", { ...target, group: "background" }), null);
  assert.equal(exactFormatDraft([draft], "project", { ...target, id: "near-name" }), null);
  const original = { ...draft, active: false };
  const newer = makeDocument("new", 3, true, "draft");
  const receipt = {
    id: "new", name: "甲.md", version: 3, project_id: "project",
    uploaded_filename: "修订.json", uploaded_format: "json", replaces_document_id: "a", replaces_document_version: 2,
  };
  const next = exactFormatReplacement([original, newer], "project", target, receipt);
  assert.equal(exactFormatDraft([original, newer], "project", next), newer);
  for (const bad of [{ uploaded_format: "markdown" }, { replaces_document_id: "near-name" },
    { replaces_document_version: 1 }, { id: "a" }, { version: 4 }, { name: "近名甲.md" },
    { project_id: "other" }]) {
    assert.equal(exactFormatReplacement([original, newer], "project", target, { ...receipt, ...bad }), null);
  }
  const history = { ...target, group: "background" };
  assert.equal(exactFormatHistory([makeDocument("a", 2, true, "published")], "project", history)?.id, "a");
  const previousHistory = makeDocument("a", 2, false, "published");
  const historyNext = exactFormatReplacement([previousHistory, newer], "project", history, receipt);
  assert.equal(exactFormatHistory([previousHistory, newer], "project", historyNext), null);
  const published = makeDocument("new", 3, true, "published");
  assert.equal(exactFormatHistory([previousHistory, published], "project", historyNext), published);
});

test("verified JSON under a retained DOCX name opens only the originally matched chapter and exact JSON repair", () => {
  const plan = normalizeReviewInputPlan(response({
    structured_input_preflight: preflight(chapterB, verifiedJson),
  }), "project", request, selected);
  const [target] = plan.structuredInputPreflight.items;
  assert.deepEqual(target, {
    id: "b", name: "乙.docx", version: 2, invalidItemIndex: 2, group: "target", formatOrigin: "verified_json_revision",
  });
  assert.equal(plan.signature, sign);
  const active = {
    id: "b", name: "乙.docx", version: 2, project_id: "project", active: true, document_role: "chapter",
    narrative_context: { resolution_state: "confirmed", publication_status: "draft" },
  };
  assert.equal(exactFormatDraft([active], "project", target), active);
  for (const bad of [{ id: "near-name" }, { version: 3 }, { name: "近名乙.docx" },
    { document_role: "reference" }, { project_id: "neighbor" }, { active: false }]) {
    assert.equal(exactFormatDraft([{ ...active, ...bad }], "project", target), null);
  }
  assert.equal(exactFormatDraft([active], "project", { ...target, formatOrigin: undefined }), null);
  assert.equal(exactFormatDraft([active], "project", { ...target, formatOrigin: "unknown" }), null);

  const original = { ...active, active: false };
  const repaired = { ...active, id: "b-v3", version: 3 };
  const receipt = {
    id: "b-v3", project_id: "project", name: "乙.docx", version: 3,
    uploaded_filename: "乙修订.json", uploaded_format: "json", replaces_document_id: "b", replaces_document_version: 2,
  };
  const handoff = exactFormatReplacement([original, repaired], "project", target, receipt);
  assert.equal(exactFormatDraft([original, repaired], "project", handoff), repaired);
  for (const bad of [{ uploaded_format: "docx" }, { replaces_document_id: "near-name" },
    { replaces_document_version: 1 }, { id: "b" }, { version: 4 }]) {
    assert.equal(exactFormatReplacement([original, repaired], "project", target, { ...receipt, ...bad }), null);
  }
});

test("format-policy rejects without offering a nonexistent mode, while proof failure asks to recheck", () => {
  assert.equal(reviewFormatPlanErrorMessage("review_format_policy_incompatible"), "这套设置下暂不能审查这份跨格式稿（未创建任务）。");
  assert.match(reviewFormatPlanErrorMessage("review_format_proof_unavailable"), /无法核实.*没有启动.*准确版本.*重新核对用稿/);
  assert.equal(reviewFormatPlanErrorMessage("review_format_member_limit_exceeded"), "本次用稿超过跨格式审查可核对的 256 份上限，未创建任务。");
  assert.equal(reviewFormatPlanErrorMessage("not_a_format_failure"), null);
});

test("an exact policy 409 can expose only current non-signable repair identities", () => {
  const scopeHash = "9".repeat(64), historyHash = "8".repeat(64);
  const sources = [...selected.map(document => ({
    ...document, active: true, project_id: "project", document_role: "chapter",
    narrative_context: { resolution_state: "confirmed", publication_status: "draft", context_revision: 1, scope_sha256: scopeHash },
  })), {
    id: "history", name: "历史修订.docx", version: 3, active: true, project_id: "project", document_role: "chapter",
    narrative_context: { resolution_state: "confirmed", publication_status: "published", revision: 3, scope_sha256: historyHash },
  }];
  const item = (entry, group) => ({
    document_id: entry.id, document_name: entry.name, document_version: entry.version,
    format_origin: "verified_json_revision", invalid_item_index: 2, group,
    context_revision: entry.narrative_context.context_revision ?? entry.narrative_context.revision,
    scope_sha256: entry.narrative_context.scope_sha256,
  });
  const targets = sources.slice(0, 2).map(row => ({ document_id: row.id, document_version: row.version,
    context_revision: row.narrative_context.context_revision, scope_sha256: row.narrative_context.scope_sha256 }));
  const items = [item(sources[0], "target"), item(sources[2], "background")];
  const advice = {
    kind: "verified_json_item_repairs_v1", project_id: "project",
    sensitivity: "balanced", no_formal_context_expected: false, selected_versions: targets, items,
  };
  const error = (repair = advice, code = "review_format_policy_incompatible") =>
    ({ detail: { code, message: "incompatible", repair_only: repair } });
  const project = "project";
  const decode = (value, docs = sources, binding = request) =>
    normalizeReviewFormatRepairOnly(value, project, binding, sources.slice(0, 2), docs);
  assert.deepEqual(decode(error()), { items: [
    { id: "a", name: "甲.md", version: 2, formatOrigin: "verified_json_revision", invalidItemIndex: 2, group: "target" },
    { id: "history", name: "历史修订.docx", version: 3, formatOrigin: "verified_json_revision", invalidItemIndex: 2, group: "background" },
  ] });
  assert.throws(() => normalizeReviewInputPlan(error(), "project", request, selected));
  assert.equal(decode(error(advice, "review_format_proof_unavailable")), null);
  for (const patch of [
    { project_id: "wrong" }, { sensitivity: "exploratory" }, { no_formal_context_expected: true },
    { selected_versions: [targets[0], targets[0]] }, { selected_versions: [targets[0], { ...targets[1], document_version: 3 }] },
    { items: [items[0], items[0]] }, { items: [] }, { items: [{ ...items[0], document_version: 1 }] },
    { items: [{ ...items[0], document_id: "b" }] }, { items: [{ ...items[0], document_name: "近名甲.md" }] },
    { items: [{ ...items[0], group: "background" }] }, { items: [{ ...items[1], group: "target" }] },
    { items: [{ ...items[0], context_revision: 2 }] }, { items: [{ ...items[1], scope_sha256: scopeHash }] },
    { items: [{ ...items[0], invalid_item_index: 0 }] }, { items: [{ ...items[0], plan_signature: sign }] },
    { items: [{ ...items[0], format_origin: undefined }] }, { plan_signature: sign },
  ]) assert.equal(decode(error({ ...advice, ...patch })), null);
  for (const doc of [
    { ...sources[2], project_id: "foreign" }, { ...sources[2], active: false },
    { ...sources[2], version: 4 }, { ...sources[2], narrative_context: { ...sources[2].narrative_context, publication_status: "draft" } },
    { ...sources[2], narrative_context: { ...sources[2].narrative_context, revision: 4 } },
    { ...sources[2], narrative_context: { ...sources[2].narrative_context, scope_sha256: scopeHash } },
    { ...sources[2], narrative_context: undefined },
  ]) assert.equal(decode(error(), [...sources.slice(0, 2), doc]), null);
  assert.equal(decode(error(), [...sources, sources[0]]), null);
  assert.equal(decode(error(), sources, { ...request, character_review_enabled: true }), null);
});

function rulesFixture() {
  const project = "project";
  const scope = { schema_version: 1, timeline_key: "主线", branch: { path: ["河岸"] } };
  const scopeSha = "c".repeat(64), offerScope = "e".repeat(64), confirmation = "2096240000." + "f".repeat(64);
  const targets = [chapterB, chapterA].map(source => ({
    ...source, narrative_scope: scope, context_revision: 2, scope_sha256: scopeSha,
  }));
  const backgrounds = [{ ...background, narrative_scope: scope, context_revision: 1, scope_sha256: scopeSha }];
  const docs = [...targets, ...backgrounds].map(source => ({
    id: source.document_id, version: source.document_version, name: source.document_name, active: true,
    project_id: project, document_role: source.document_role,
    narrative_context: { publication_status: source.publication_status, resolution_state: "confirmed",
      context_revision: source.context_revision, scope, scope_sha256: scopeSha },
  }));
  const offer = { schema: "rules-only-offer-v1", project_id: project, execution: "deterministic_rules_v1",
    scope_sha256: offerScope, intent: response().intent, targets, backgrounds };
  const wrap = (value = offer, patch = {}) =>
    ({ detail: { code: "review_format_policy_incompatible", message: "incompatible", rules_only_offer: value, ...patch } });
  const decode = (value, receivedDocs = docs, requested = request) =>
    normalizeRulesOnlyOffer(value, project, requested, receivedDocs);
  const recognized = decode(wrap());
  const explicit = rulesOnlyPreviewRequest(request, recognized);
  const checks = { items: [], status: "checked", unchecked_count: 0 };
  const reply = response({ intent: { ...offer.intent, review_execution: offer.execution }, targets, backgrounds,
    rules_only_offer_scope: offerScope, rules_only_confirmation: confirmation,
    structured_input_preflight: checks, structured_background_preflight: checks });
  return { offer, wrap, decode, recognized, explicit, reply, offerScope, confirmation, project, docs };
}

test("a bounded rules-only offer is non-signable and matches current selected versions and scope", () => {
  const { offer, wrap, decode, recognized, project, docs } = rulesFixture();
  assert.deepEqual(recognized.targets.map(row => row.id), ["b", "a"]);
  assert.deepEqual(recognized.backgrounds.map(row => row.id), ["history"]);
  assert.ok(!("signature" in recognized) && !("confirmation" in recognized));
  assert.throws(() => normalizeReviewInputPlan(wrap(), project, request, selected));
  assert.equal(decode({ detail: { code: "review_format_policy_incompatible", message: "generic" } }), null);
  assert.equal(decode(wrap(offer, { repair_only: {} })), null);
  assert.equal(decode(wrap(offer, { code: "review_input_plan_changed" })), null);
  assert.equal(decode(wrap(), docs, { ...request, character_review_enabled: true }), null);
  assert.equal(decode(wrap(), docs, { ...request, expected_review_plan_signature: sign }), null);
  for (const bad of [
    { project_id: "foreign" }, { scope_sha256: "wrong" }, { plan_signature: sign },
    { targets: [offer.targets[0], offer.targets[0]] },
    { targets: [{ ...offer.targets[0], context_revision: 3 }, offer.targets[1]] },
    { backgrounds: [{ ...offer.backgrounds[0], document_version: 1 }] },
    { backgrounds: [{ ...offer.backgrounds[0], document_name: "近名历史.md" }] },
    { backgrounds: [{ ...offer.backgrounds[0], narrative_scope: { ...offer.backgrounds[0].narrative_scope, timeline_key: "异线" } }] },
    { intent: { ...offer.intent, character_review_enabled: undefined } },
    { intent: { ...offer.intent, requested_target_document_ids: ["a", "missing"] } },
  ]) assert.equal(decode(wrap({ ...offer, ...bad })), null);
});

test("an explicit rules-only recheck must match the offer before a separate signed submission", () => {
  const { recognized, explicit, reply, offerScope, confirmation, project, docs } = rulesFixture();
  assert.deepEqual(explicit, { ...request, character_review_enabled: false, review_execution: "deterministic_rules_v1",
    rules_only_offer_scope: offerScope });
  assert.ok(!("expected_review_plan_signature" in explicit) && !("rules_only_confirmation" in explicit));
  const parse = (value, receivedDocs = docs) =>
    normalizeRulesOnlyReviewPlan(value, project, explicit, selected, receivedDocs, recognized);
  const ready = parse(reply);
  assert.deepEqual(rulesOnlySubmitRequest(explicit, ready), { ...explicit, expected_review_plan_signature: sign,
    rules_only_confirmation: confirmation });
  assert.throws(() => normalizeReviewInputPlan(reply, project, request, selected));
  for (const bad of [
    { rules_only_offer_scope: "b".repeat(64) }, { rules_only_confirmation: undefined },
    { rules_only_confirmation: sign }, { plan_signature: undefined },
    { intent: response().intent }, { intent: { ...reply.intent, character_review_enabled: undefined } },
    { targets: [{ ...reply.targets[0], scope_sha256: "0".repeat(64) }, reply.targets[1]] },
    { backgrounds: [] }, { structured_background_preflight: undefined },
    { structured_input_preflight: { status: "partial", items: [], unchecked_count: 1 } },
  ]) assert.throws(() => parse({ ...reply, ...bad }));
  assert.throws(() => parse(reply, docs.map(doc => doc.id !== "history" ? doc : {
    ...doc, narrative_context: { ...doc.narrative_context, context_revision: 2 },
  })));
});
