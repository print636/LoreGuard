import test from "node:test";
import assert from "node:assert/strict";
import {
  normalizePublicationReviewStatus,
  publicationReviewPresentation,
  publicationReviewStatusPath,
} from "../src/features/workflow/publishReviewStatusModel.ts";

const target = {
  projectId: "project/北港",
  documentId: "chapter?one",
  documentVersion: 3,
  contextRevision: 7,
};

const report = {
  run_id: "run-frozen-3",
  coverage: "model_report",
  character_review_enabled: null,
  no_formal_context_expected: false,
};

const response = (overrides = {}) => ({
  project_id: target.projectId,
  document_id: target.documentId,
  document_version: target.documentVersion,
  context_revision: target.contextRevision,
  status: "found",
  report,
  ...overrides,
});

test("publication review status is bound to the exact publish target and retains only validated fields", () => {
  assert.equal(publicationReviewStatusPath(target),
    "/api/v1/projects/project%2F%E5%8C%97%E6%B8%AF/documents/chapter%3Fone/publication-review-status?document_version=3&context_revision=7");
  assert.deepEqual(normalizePublicationReviewStatus({ ...response(), private: "drop" }, target), response());
  assert.deepEqual(normalizePublicationReviewStatus(response({ status: "not_found", report: null }), target),
    { ...response({ status: "not_found", report: null }) });
  assert.deepEqual(normalizePublicationReviewStatus(response({ status: "unknown", report: null }), target),
    { ...response({ status: "unknown", report: null }) });
});

test("wrong identity, contradictory status and malformed nullable report fields fail closed", () => {
  for (const malformed of [
    response({ project_id: "other" }), response({ document_id: "other" }),
    response({ document_version: 4 }), response({ context_revision: 8 }),
    response({ status: "complete" }), response({ status: ["found"] }), response({ report: null }),
    response({ status: "not_found" }), response({ status: "unknown" }),
    response({ report: { ...report, run_id: "" } }),
    response({ report: { ...report, coverage: "full" } }),
    response({ report: { ...report, character_review_enabled: undefined } }),
    response({ report: { ...report, no_formal_context_expected: "false" } }),
  ]) assert.throws(() => normalizePublicationReviewStatus(malformed, target), TypeError);
});

test("status copy never turns review lookup into a publish gate or a quality guarantee", () => {
  const loading = publicationReviewPresentation("loading");
  assert.match(loading.detail, /不会.*阻止.*确认发布/u);
  const unknown = publicationReviewPresentation("request_unknown");
  assert.equal(unknown.title, "暂无法核实本版审查状态");
  assert.match(unknown.detail, /不等于没有问题/u);

  const notFound = publicationReviewPresentation(normalizePublicationReviewStatus(
    response({ status: "not_found", report: null }), target,
  ));
  assert.match(`${notFound.title}${notFound.detail}`, /未找到.*本版|本版.*未找到/u);
  assert.match(notFound.detail, /没有可核对报告不阻止作者发布/u);
  assert.doesNotMatch(notFound.detail, /已经通过/u);

  const rules = publicationReviewPresentation(normalizePublicationReviewStatus(response({ report: {
    ...report, coverage: "rules_only", character_review_enabled: false, no_formal_context_expected: true,
  } }), target));
  assert.equal(rules.title, "已找到本版的规则预检报告");
  assert.match(rules.detail, /不代表模型审查/u);
  assert.match(rules.detail, /未启用角色深审/u);
  assert.match(rules.detail, /无正式背景.*不是审查失败/u);

  const partial = publicationReviewPresentation(normalizePublicationReviewStatus(response({ report: {
    ...report, coverage: "partial",
  } }), target));
  assert.equal(partial.title, "这次报告的审查覆盖不完整");
  assert.match(partial.detail, /当次冻结用稿/u);

  const model = publicationReviewPresentation(normalizePublicationReviewStatus(response(), target));
  assert.match(model.detail, /不能外推/u);
});
