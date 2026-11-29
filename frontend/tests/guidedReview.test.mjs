import test from "node:test";
import assert from "node:assert/strict";
import { createImportFilePlan } from "../src/app/importPlan.ts";
import {
  analysisRunRequest,
  blocksDraftOnlyReview,
  contextNavigationLocked,
  contextDraft,
  canPreserveProjectRefresh,
  contextDraftsEqual,
  contextAuthorityChangeNotice,
  contextConfirmationConsequence,
  contextStatus,
  draftIdentityReviewTasks,
  exactDraftIdentityReviewTask,
  findCurrentBaselineRun,
  formalBackgroundStillCurrent,
  guidedDocumentState,
  hasCompletedBaselineRun,
  isLoadedContextForDocument,
  narrativeContextPayload,
  normalizeNarrativeContextInference,
  readableNarrativeContext,
  responseBelongsToSelectedDocument,
  requiresDedicatedChapterPublish,
  resolveDraftIdentityHandoffTarget,
  selectedDraftsStillCurrent,
} from "../src/features/workflow/guidedReview.ts";

test("confirmation copy distinguishes formal background, selected draft, reference and retired material", () => {
  assert.match(contextConfirmationConsequence({ documentRole: "chapter", publicationStatus: "draft", confirmed: true }), /手动选作待审稿/);
  assert.match(contextConfirmationConsequence({ documentRole: "canon", publicationStatus: "unknown", confirmed: true }), /适用故事范围内的正式依据/);
  assert.match(contextConfirmationConsequence({ documentRole: "reference", publicationStatus: "published", confirmed: true }), /准备审查中不作正式背景或待审稿/);
  assert.match(contextConfirmationConsequence({ documentRole: "character_profile", publicationStatus: "retired", confirmed: true }), /归档资料保留记录/);
  assert.match(contextConfirmationConsequence({ documentRole: "chapter", publicationStatus: "unknown", confirmed: true }), /准备审查中不作正式背景或待审稿/);
  assert.match(contextConfirmationConsequence({ documentRole: "chapter", publicationStatus: "draft", confirmed: false }), /只保存待确认身份/);
});

test("only a confirmed formal source moving to reference or retired gets a consequence notice", () => {
  const formal = {
    context_revision: 2,
    resolution_state: "confirmed",
    origin: "explicit",
    publication_status: "published",
    scope: { schema_version: 1, timeline_key: "main" },
  };
  assert.match(
    contextAuthorityChangeNotice("canon", formal, { documentRole: "reference", publicationStatus: "published" }),
    /不再作为后续审查的直接正式背景.*不会自动撤销.*旧报告仍读取分析时冻结的原文/,
  );
  assert.match(
    contextAuthorityChangeNotice("chapter", formal, { documentRole: "chapter", publicationStatus: "retired" }),
    /拟改为已归档，尚未保存/,
  );
  assert.equal(
    contextAuthorityChangeNotice("chapter", formal, { documentRole: "chapter", publicationStatus: "draft" }),
    null,
  );
  assert.equal(
    contextAuthorityChangeNotice("reference", formal, { documentRole: "reference", publicationStatus: "retired" }),
    null,
  );
  assert.equal(
    contextAuthorityChangeNotice("canon", { ...formal, resolution_state: "unresolved" }, { documentRole: "reference", publicationStatus: "published" }),
    null,
  );
  assert.equal(
    contextAuthorityChangeNotice("canon", { ...formal, document_role: "chapter" }, { documentRole: "reference", publicationStatus: "published" }),
    null,
  );
});

test("draft identity handoff lists only exact active explicit unresolved chapters", () => {
  const context = {
    context_revision: 2,
    resolution_state: "unresolved",
    origin: "explicit",
    publication_status: "unknown",
    scope: { schema_version: 1, timeline_key: "main" },
  };
  const candidates = [
    document({ id: "unknown", name: "长篇正文-原案.md", version: 3, document_role: "chapter", narrative_context: context }),
    document({ id: "draft", name: "第二章.md", version: 1, document_role: "chapter", narrative_context: { ...context, publication_status: "draft" } }),
    document({ id: "review", name: "第三章.md", version: 4, document_role: "chapter", narrative_context: { ...context, publication_status: "in_review" } }),
  ];
  const excluded = [
    document({ id: "confirmed", document_role: "chapter", narrative_context: { ...context, resolution_state: "confirmed", publication_status: "draft" } }),
    document({ id: "inferred", document_role: "chapter", narrative_context: { ...context, resolution_state: "inferred", origin: "model_inferred", publication_status: "draft" } }),
    document({ id: "published", document_role: "chapter", narrative_context: { ...context, publication_status: "published" } }),
    document({ id: "retired", document_role: "chapter", narrative_context: { ...context, publication_status: "retired" } }),
    document({ id: "reference", document_role: "reference", narrative_context: context }),
    document({ id: "inactive", active: false, document_role: "chapter", narrative_context: context }),
    document({ id: "legacy", document_role: "chapter", narrative_context: { ...context, origin: "legacy" } }),
    document({ id: "missing", document_role: "chapter", narrative_context: undefined }),
    document({ id: "bad-version", version: 0, document_role: "chapter", narrative_context: context }),
  ];

  assert.deepEqual(draftIdentityReviewTasks([...candidates, ...excluded]), [
    { id: "unknown", name: "长篇正文-原案.md", version: 3, publicationStatus: "unknown" },
    { id: "draft", name: "第二章.md", version: 1, publicationStatus: "draft" },
    { id: "review", name: "第三章.md", version: 4, publicationStatus: "in_review" },
  ]);
});

test("draft identity handoff refuses a stale id or version instead of matching a similar name", () => {
  const current = document({
    id: "chapter-current",
    name: "南塔旁章-最终稿.md",
    version: 6,
    document_role: "chapter",
    narrative_context: {
      context_revision: 1,
      resolution_state: "unresolved",
      origin: "explicit",
      publication_status: "unknown",
      scope: { schema_version: 1, timeline_key: "main" },
    },
  });
  assert.equal(exactDraftIdentityReviewTask([current], current.id, current.version)?.id, current.id);
  assert.equal(exactDraftIdentityReviewTask([current], current.id, 5), null);
  assert.equal(exactDraftIdentityReviewTask([{ ...current, id: "similar-name" }], current.id, current.version), null);
});

test("draft identity handoff retains the proven old form read-only without selecting a replacement", () => {
  const verified = document({
    project_id: "project-1",
    id: "chapter-v1",
    name: "同名正文.md",
    version: 1,
    document_role: "chapter",
    narrative_context: {
      context_revision: 2,
      resolution_state: "unresolved",
      origin: "explicit",
      publication_status: "draft",
      scope: { schema_version: 1, timeline_key: "main" },
    },
  });
  const identity = { projectId: "project-1", documentId: verified.id, documentVersion: 1 };
  assert.equal(resolveDraftIdentityHandoffTarget(verified, [verified], identity, { saved: false, invalidated: false }).writable, true);

  const inactive = { ...verified, active: false };
  const retired = resolveDraftIdentityHandoffTarget(verified, [inactive], identity, { saved: false, invalidated: false });
  assert.equal(retired.document, inactive);
  assert.equal(retired.writable, false);
  assert.equal(retired.latchReadOnly, true);

  const replacement = { ...verified, id: "chapter-v2", version: 2 };
  const omitted = resolveDraftIdentityHandoffTarget(verified, [replacement], identity, { saved: false, invalidated: false });
  assert.deepEqual(
    { id: omitted.document.id, version: omitted.document.version, active: omitted.document.active, writable: omitted.writable },
    { id: "chapter-v1", version: 1, active: false, writable: false },
  );
  assert.equal(omitted.latchReadOnly, true);
  const latched = resolveDraftIdentityHandoffTarget(verified, [verified], identity, { saved: false, invalidated: true });
  assert.equal(latched.writable, false, "a stale old directory response cannot unlock a stopped handoff");
  assert.equal(latched.latchReadOnly, false);
  assert.equal(resolveDraftIdentityHandoffTarget(null, [verified], identity, { saved: false, invalidated: false }), null);
  assert.equal(resolveDraftIdentityHandoffTarget({ ...verified, project_id: "other" }, [verified], identity, { saved: false, invalidated: false }), null);
});

test("context editor dirty comparison covers each of the nine author fields without mutating its accepted baseline", () => {
  const baseline = contextDraft(document());
  assert.equal(contextDraftsEqual(baseline, { ...baseline }), true);
  const edits = {
    documentRole: "character", publicationStatus: "draft", timelineKey: "parallel",
    releaseKey: "2.0", releaseOrdinal: "20", branchPath: "北港 / 支线",
    exclusiveGroup: "choice", activityKey: "festival", confirmed: true,
  };
  for (const [field, value] of Object.entries(edits)) {
    assert.equal(contextDraftsEqual({ ...baseline, [field]: value }, baseline), false, field);
  }
  assert.equal(contextDraftsEqual(null, baseline), false);
  assert.equal(contextDraftsEqual(baseline, null), false);
  assert.equal(contextDraftsEqual(null, null), true);
  assert.equal(baseline.timelineKey, "main");
});

test("context reads reject missing or malformed current context while accepting explicit legacy revision zero", () => {
  const legacy = document().narrative_context;
  assert.equal(readableNarrativeContext(legacy), true);
  for (const invalid of [undefined, null, {}, { ...legacy, scope: undefined },
    { ...legacy, context_revision: -1 }, { ...legacy, context_revision: "0" },
    { ...legacy, resolution_state: "maybe" }, { ...legacy, publication_status: "future" },
    { ...legacy, scope: { schema_version: 1, timeline_key: "" } },
    { ...legacy, scope: { ...legacy.scope, release: { key: "2.0", ordinal: "20" } } },
    { ...legacy, scope: { ...legacy.scope, branch: { path: "北港" } } },
    { ...legacy, scope: { ...legacy.scope, activity_key: {} } }]) {
    assert.equal(readableNarrativeContext(invalid), false);
  }
  assert.equal(readableNarrativeContext({ ...legacy, revision: 0 }), true);
  assert.equal(readableNarrativeContext({ ...legacy, revision: 1 }), false);
});

test("project refresh retains only a successfully loaded accessible frame and normalizes absent runs", () => {
  const current = { projectId: "p1", activeProjectId: "p1", loadedProjectId: "p1", requestedRunId: "", selectedRunId: null, routeBlocked: false };
  assert.equal(canPreserveProjectRefresh(current), true, "uploads pass an empty run string for a valid unanalysed project");
  assert.equal(canPreserveProjectRefresh({ ...current, loadedProjectId: "" }), false, "first read is not a verified frame");
  assert.equal(canPreserveProjectRefresh({ ...current, projectId: "p2" }), false);
  assert.equal(canPreserveProjectRefresh({ ...current, routeBlocked: true }), false);
  assert.equal(canPreserveProjectRefresh({ ...current, requestedRunId: "r2", selectedRunId: "r1" }), false);
  assert.equal(canPreserveProjectRefresh({ ...current, requestedRunId: "r1", selectedRunId: "r1" }), true);
  assert.equal(canPreserveProjectRefresh({ ...current, projectId: "", activeProjectId: "", loadedProjectId: "" }), false);
});

function document(overrides = {}) {
  return {
    id: "doc-1",
    name: "资料.md",
    version: 1,
    active: true,
    document_role: "reference",
    story_scope: "global",
    narrative_context: {
      context_revision: 0,
      resolution_state: "unresolved",
      origin: "deterministic_import",
      publication_status: "unknown",
      scope: { schema_version: 1, timeline_key: "main" },
    },
    ...overrides,
  };
}

test("bulk imports use a neutral role until the creator confirms context", () => {
  const files = [{ name: "第一章.docx" }, { name: "设定.txt" }];
  assert.deepEqual(
    createImportFilePlan(files).map((entry) => entry.documentRole),
    ["reference", "reference"],
  );
});

test("context draft preserves release, branch and activity fields", () => {
  const source = document({
    document_role: "chapter",
    narrative_context: {
      revision: 3,
      resolution_state: "confirmed",
      origin: "explicit",
      publication_status: "published",
      scope: {
        schema_version: 1,
        timeline_key: "main",
        release: { key: "2.1", ordinal: 21 },
        branch: { path: ["主线", "北港"], exclusive_group: "choice_8" },
        activity_key: "summer_event",
      },
    },
  });
  assert.deepEqual(contextDraft(source), {
    documentRole: "chapter",
    publicationStatus: "published",
    timelineKey: "main",
    releaseKey: "2.1",
    releaseOrdinal: "21",
    branchPath: "主线 / 北港",
    exclusiveGroup: "choice_8",
    activityKey: "summer_event",
    confirmed: true,
  });
});

test("confirmed context payload includes document role and optimistic revision", () => {
  assert.deepEqual(
    narrativeContextPayload(
      {
        documentRole: "character_profile",
        publicationStatus: "published",
        timelineKey: "main",
        releaseKey: "v2",
        releaseOrdinal: "2",
        branchPath: "主线 / A线",
        exclusiveGroup: "ending",
        activityKey: "event_2",
        confirmed: true,
      },
      4,
    ),
    {
      document_role: "character_profile",
      resolution_state: "confirmed",
      publication_status: "published",
      scope: {
        schema_version: 1,
        timeline_key: "main",
        release: { key: "v2", ordinal: 2 },
        branch: { path: ["主线", "A线"], exclusive_group: "ending" },
        activity_key: "event_2",
      },
      expected_revision: 4,
    },
  );
  assert.throws(
    () =>
      narrativeContextPayload(
        {
          documentRole: "chapter",
          publicationStatus: "draft",
          timelineKey: "main",
          releaseKey: "v3",
          releaseOrdinal: "",
          branchPath: "",
          exclusiveGroup: "",
          activityKey: "",
          confirmed: false,
        },
        0,
      ),
    /版本顺序/,
  );
});

test("AI inference is never presented as human confirmation", () => {
  assert.deepEqual(
    contextStatus({
      revision: 2,
      resolution_state: "inferred",
      origin: "model_inferred",
      publication_status: "draft",
      scope: { schema_version: 1, timeline_key: "main" },
    }),
    {
      tone: "inferred",
      label: "AI 推断待确认",
      detail: "模型推断不会自动成为正式上下文，请核对后保存。",
    },
  );
});

test("a loaded context is editable only while it still belongs to the selected document", () => {
  assert.equal(isLoadedContextForDocument("doc-a", "doc-a"), true);
  assert.equal(isLoadedContextForDocument("doc-a", "doc-b"), false);
  assert.equal(isLoadedContextForDocument(null, "doc-a"), false);
});

test("context navigation locks only for mutations and stale responses cannot target another document", () => {
  assert.equal(contextNavigationLocked(true, false), true);
  assert.equal(contextNavigationLocked(false, true), true);
  assert.equal(contextNavigationLocked(false, false), false);
  assert.equal(responseBelongsToSelectedDocument("doc-a", "doc-a"), true);
  assert.equal(responseBelongsToSelectedDocument("doc-a", "doc-b"), false);
  assert.equal(responseBelongsToSelectedDocument("doc-a", null), false);
});

test("AI context inference keeps grounded evidence and remains unconfirmed", () => {
  const result = normalizeNarrativeContextInference({
    document_id: "doc-1",
    document_role: "character_profile",
    suggestion: {
      revision: 2,
      resolution_state: "inferred",
      origin: "model_inferred",
      authority_tier: "unresolved",
      publication_status: "published",
      scope: { schema_version: 1, timeline_key: "main" },
      inference: {
        confidence: 0.82,
        reasoning: "正文以角色档案形式列出固定偏好。",
        evidence: [{
          document_id: "doc-1",
          document_name: "角色资料.md",
          line_start: 2,
          line_end: 3,
          text: "角色：岚。长期偏好：蜜瓜。",
          supported_fields: ["document_role", "publication_status"],
        }],
        usage: { prompt_tokens: 100, completion_tokens: 40, total_tokens: 140 },
      },
    },
    usage: { prompt_tokens: 100, completion_tokens: 40, total_tokens: 140 },
  });
  assert.equal(result.document_role, "character_profile");
  assert.equal(result.suggestion.resolution_state, "inferred");
  assert.equal(contextDraft({ ...document(), document_role: result.document_role }, result.suggestion).confirmed, false);
  assert.equal(result.suggestion.inference.evidence[0].line_start, 2);
  assert.equal(result.suggestion.inference.usage.total_tokens, 140);
});

test("malformed AI context responses never become empty suggestions", () => {
  assert.throws(
    () => normalizeNarrativeContextInference({
      document_id: "doc-1",
      document_role: "chapter",
      suggestion: {
        revision: 1,
        resolution_state: "inferred",
        origin: "model_inferred",
        publication_status: "draft",
        scope: { schema_version: 1, timeline_key: "main" },
        inference: {
          confidence: 0.6,
          reasoning: "没有证据",
          evidence: [],
          usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
        },
      },
      usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 },
    }),
    /原文证据/,
  );
  assert.throws(
    () => normalizeNarrativeContextInference({ document_id: "doc-1" }),
    /建议不完整/,
  );
});

test("only confirmed canon, character profiles and published chapters can ready a baseline", () => {
  const documents = [
    document({ id: "canon", document_role: "canon" }),
    document({
      id: "history",
      document_role: "chapter",
      narrative_context: {
        revision: 1,
        resolution_state: "confirmed",
        publication_status: "published",
        scope: { schema_version: 1, timeline_key: "main" },
      },
    }),
    document({
      id: "draft",
      document_role: "chapter",
      narrative_context: {
        revision: 1,
        resolution_state: "confirmed",
        publication_status: "draft",
        scope: { schema_version: 1, timeline_key: "main" },
      },
    }),
    document({
      id: "reference",
      document_role: "reference",
      narrative_context: {
        revision: 1,
        resolution_state: "confirmed",
        publication_status: "published",
        scope: { schema_version: 1, timeline_key: "main" },
      },
    }),
    document({
      id: "retired",
      document_role: "chapter",
      narrative_context: {
        revision: 1,
        resolution_state: "confirmed",
        publication_status: "retired",
        scope: { schema_version: 1, timeline_key: "main" },
      },
    }),
  ];
  const state = guidedDocumentState(documents);
  assert.deepEqual(state.baseline.map((item) => item.id), ["canon", "history"]);
  assert.deepEqual(state.unresolvedBaseline.map((item) => item.id), ["canon"]);
  assert.deepEqual(state.confirmedDrafts.map((item) => item.id), ["draft"]);
});

test("missing and unrecognized publication statuses fail closed without hiding unresolved unknown canon", () => {
  const originalContext = document().narrative_context;
  const state = guidedDocumentState([
    document({ id: "unknown-canon", document_role: "canon" }),
    document({
      id: "published-chapter",
      document_role: "chapter",
      narrative_context: {
        ...originalContext,
        resolution_state: "confirmed",
        publication_status: "published",
      },
    }),
    document({ id: "absent-context-canon", document_role: "canon", narrative_context: undefined }),
    document({
      id: "missing-status-profile",
      document_role: "character_profile",
      narrative_context: { resolution_state: "confirmed", scope: originalContext.scope },
    }),
    document({
      id: "future-status-canon",
      document_role: "canon",
      narrative_context: {
        ...originalContext,
        resolution_state: "confirmed",
        publication_status: "superseded",
      },
    }),
    document({
      id: "malformed-status-profile",
      document_role: "character_profile",
      narrative_context: {
        ...originalContext,
        resolution_state: "confirmed",
        publication_status: 17,
      },
    }),
    document({
      id: "unknown-chapter",
      document_role: "chapter",
      narrative_context: { ...originalContext, resolution_state: "confirmed" },
    }),
  ]);

  assert.deepEqual(state.baseline.map((item) => item.id), ["unknown-canon", "published-chapter"]);
  assert.deepEqual(state.unresolvedBaseline.map((item) => item.id), ["unknown-canon"]);
  assert.deepEqual(state.unresolved.map((item) => item.id), ["unknown-canon", "absent-context-canon"]);
});

test("analysis requests keep baseline targets server-derived and draft targets explicit", () => {
  assert.deepEqual(analysisRunRequest("baseline_build", "balanced", ["ignored"]), {
    mode: "baseline_build",
    sensitivity: "balanced",
  });
  assert.deepEqual(
    analysisRunRequest("draft_review", "exploratory", [" doc-a ", "doc-a", "doc-b"]),
    {
      mode: "draft_review",
      sensitivity: "exploratory",
      target_document_ids: ["doc-a", "doc-b"],
    },
  );
  assert.throws(
    () => analysisRunRequest("draft_review", "conservative"),
    /至少选择一份/,
  );
  assert.deepEqual(
    analysisRunRequest("draft_review", "balanced", ["doc-a"], true),
    {
      mode: "draft_review",
      sensitivity: "balanced",
      target_document_ids: ["doc-a"],
      no_formal_context_expected: true,
    },
  );
});

test("unconfirmed and inferred draft chapters cannot bypass the explicit author publication step", () => {
  for (const resolution of ["unresolved", "inferred", "confirmed"]) {
    assert.equal(requiresDedicatedChapterPublish(
      "chapter", { resolution_state: resolution, publication_status: "draft" }, "chapter", "published",
    ), true);
    assert.equal(requiresDedicatedChapterPublish(
      "chapter", { resolution_state: resolution, publication_status: "in_review" }, "chapter", "published",
    ), true);
  }
  assert.equal(requiresDedicatedChapterPublish(
    "chapter", { resolution_state: "confirmed", publication_status: "draft" }, "chapter", "draft",
  ), false);
  assert.equal(requiresDedicatedChapterPublish(
    "reference", { resolution_state: "confirmed", publication_status: "published" }, "chapter", "published",
  ), false);
  assert.equal(requiresDedicatedChapterPublish(
    "chapter", { resolution_state: "confirmed", publication_status: "unknown" }, "chapter", "published",
  ), false);
});

test("draft-only entry fails closed for potential formal context but permits confirmed retirement", () => {
  const source = document().narrative_context;
  const role = (documentRole, resolutionState, publicationStatus, active = true) => document({
    active,
    document_role: documentRole,
    narrative_context: {
      ...source,
      resolution_state: resolutionState,
      publication_status: publicationStatus,
    },
  });
  assert.equal(blocksDraftOnlyReview(role("canon", "unresolved", "unknown")), true);
  assert.equal(blocksDraftOnlyReview(role("character_profile", "unresolved", "retired")), true);
  assert.equal(blocksDraftOnlyReview(role("character_profile", "confirmed", "retired")), false);
  assert.equal(blocksDraftOnlyReview(role("chapter", "unresolved", "published")), true);
  assert.equal(blocksDraftOnlyReview(role("chapter", "confirmed", "draft")), false);
  assert.equal(blocksDraftOnlyReview(role("reference", "confirmed", "published")), false);
  assert.equal(blocksDraftOnlyReview(role("canon", "unresolved", "published", false)), false);
  assert.equal(blocksDraftOnlyReview(document({ document_role: "canon", narrative_context: undefined })), true);
});

test("draft-only preflight rejects a changed selected draft before creating a run", () => {
  const confirmedDraft = document({
    id: "draft-a",
    version: 2,
    document_role: "chapter",
    narrative_context: {
      revision: 3,
      resolution_state: "confirmed",
      publication_status: "draft",
      scope_sha256: "scope-3",
      scope: { schema_version: 1, timeline_key: "main" },
    },
  });
  assert.equal(selectedDraftsStillCurrent([confirmedDraft], [confirmedDraft], ["draft-a"]), true);
  assert.equal(selectedDraftsStillCurrent([confirmedDraft], [{ ...confirmedDraft, version: 3 }], ["draft-a"]), false);
  assert.equal(selectedDraftsStillCurrent([confirmedDraft], [{
    ...confirmedDraft,
    narrative_context: { ...confirmedDraft.narrative_context, revision: 4 },
  }], ["draft-a"]), false);
  assert.equal(selectedDraftsStillCurrent([confirmedDraft], [{
    ...confirmedDraft,
    narrative_context: { ...confirmedDraft.narrative_context, resolution_state: "unresolved" },
  }], ["draft-a"]), false);
  assert.equal(selectedDraftsStillCurrent([confirmedDraft], [], ["draft-a"]), false);
  assert.equal(selectedDraftsStillCurrent([confirmedDraft], [confirmedDraft], []), false);
});

test("finite-coverage review keeps only unchanged confirmed formal background", () => {
  const confirmedHistory = document({
    id: "history",
    document_role: "chapter",
    narrative_context: {
      revision: 2,
      resolution_state: "confirmed",
      publication_status: "published",
      scope_sha256: "history-scope",
      scope: { schema_version: 1, timeline_key: "main" },
    },
  });
  const draft = document({
    id: "draft",
    document_role: "chapter",
    narrative_context: {
      revision: 1,
      resolution_state: "confirmed",
      publication_status: "draft",
      scope_sha256: "draft-scope",
      scope: { schema_version: 1, timeline_key: "main" },
    },
  });
  const source = [confirmedHistory, draft];
  assert.equal(formalBackgroundStillCurrent(source, source), true);
  assert.equal(formalBackgroundStillCurrent(source, [draft]), false);
  assert.equal(formalBackgroundStillCurrent(source, [{ ...confirmedHistory, version: 2 }, draft]), false);
  assert.equal(formalBackgroundStillCurrent(source, [{
    ...confirmedHistory,
    narrative_context: { ...confirmedHistory.narrative_context, resolution_state: "unresolved" },
  }, draft]), false);
  assert.equal(formalBackgroundStillCurrent(source, [confirmedHistory, draft,
    document({ id: "new-setting", document_role: "canon" }),
  ]), false);
  assert.equal(formalBackgroundStillCurrent([draft], [draft]), false);
});

test("completed baseline recovery uses the nested durable review batch contract", () => {
  assert.equal(
    hasCompletedBaselineRun([
      { status: "completed", mode: "baseline_build", review_batch: { mode: "full_review" } },
      { status: "completed", review_batch: { mode: "baseline_build" } },
    ]),
    true,
  );
  assert.equal(
    hasCompletedBaselineRun([
      { status: "running", review_batch: { mode: "baseline_build" } },
      { status: "completed", review_batch: { mode: "draft_review" } },
    ]),
    false,
  );
  assert.equal(
    hasCompletedBaselineRun([{ status: "completed", mode: "baseline_build" }]),
    true,
  );
});

test("only a frozen baseline matching current versions and context revisions stays current", () => {
  const canon = document({
    id: "canon",
    version: 3,
    document_role: "canon",
    narrative_context: {
      context_revision: 4,
      resolution_state: "confirmed",
      origin: "explicit",
      publication_status: "published",
      scope: { schema_version: 1, timeline_key: "main" },
      scope_sha256: "scope-4",
    },
  });
  const run = {
    id: "baseline-1",
    status: "completed",
    input_snapshot_available: true,
    review_batch: { mode: "baseline_build", background_document_ids: ["canon"] },
    input_documents: [{
      document_id: "canon",
      document_version: 3,
      document_role: "canon",
      batch_role: "background",
      narrative_context: {
        context_revision: 4,
        resolution_state: "confirmed",
        publication_status: "published",
        scope_sha256: "scope-4",
      },
    }],
  };
  assert.equal(findCurrentBaselineRun([canon], [run])?.id, "baseline-1");
  assert.equal(findCurrentBaselineRun([{ ...canon, version: 4 }], [run]), null);
  assert.equal(findCurrentBaselineRun([{
    ...canon,
    narrative_context: { ...canon.narrative_context, context_revision: 5 },
  }], [run]), null);
  assert.equal(findCurrentBaselineRun([canon, document({ id: "new-canon", document_role: "canon" })], [run]), null);
});

test("the current matching baseline follows completion time, not creation order", () => {
  const canon = document({
    id: "canon",
    document_role: "canon",
    narrative_context: {
      context_revision: 1,
      resolution_state: "confirmed",
      publication_status: "published",
      scope: { schema_version: 1, timeline_key: "main" },
      scope_sha256: "current-scope",
    },
  });
  const shared = {
    status: "completed",
    input_snapshot_available: true,
    review_batch: { mode: "baseline_build", background_document_ids: ["canon"] },
    input_documents: [{
      document_id: "canon",
      document_version: 1,
      document_role: "canon",
      batch_role: "background",
      narrative_context: {
        context_revision: 1,
        resolution_state: "confirmed",
        publication_status: "published",
        scope_sha256: "current-scope",
      },
    }],
  };
  const newerCreated = { ...shared, id: "run-B", created_at: "2026-09-26T10:02:00", completed_at: "2026-09-26T10:03:00" };
  const laterCompleted = { ...shared, id: "run-A", created_at: "2026-09-26T10:01:00", completed_at: "2026-09-26T10:05:00" };
  const oldLegacy = { ...shared, id: "run-old", created_at: "2026-09-26T10:04:00", completed_at: null };
  assert.equal(findCurrentBaselineRun([canon], [newerCreated, oldLegacy, laterCompleted])?.id, "run-A");
  const tied = { ...shared, id: "run-Z", created_at: laterCompleted.created_at, completed_at: laterCompleted.completed_at };
  assert.equal(findCurrentBaselineRun([canon], [laterCompleted, tied])?.id, "run-Z");
});

test("current baseline matches only the eligible documents in the API frozen input", () => {
  const source = (id, role, status) => document({
    id,
    name: `${id}.md`,
    version: 2,
    document_role: role,
    narrative_context: {
      context_revision: 3,
      resolution_state: "confirmed",
      origin: "explicit",
      publication_status: status,
      scope: { schema_version: 1, timeline_key: "main" },
      scope_sha256: `scope-${id}`,
    },
  });
  const eligible = [
    source("canon-unknown", "canon", "unknown"),
    source("profile-published", "character_profile", "published"),
    source("chapter-published", "chapter", "published"),
  ];
  const excluded = [
    source("reference-published", "reference", "published"),
    ...["canon", "character_profile"].flatMap((role) =>
      ["draft", "in_review", "retired"].map((status) => source(`${role}-${status}`, role, status)),
    ),
  ];
  const documents = [...eligible, ...excluded];
  const frozen = eligible.map((item) => ({
    document_id: item.id,
    document_version: item.version,
    document_role: item.document_role,
    batch_role: "background",
    narrative_context: {
      context_revision: item.narrative_context.context_revision,
      resolution_state: "confirmed",
      publication_status: item.narrative_context.publication_status,
      scope_sha256: item.narrative_context.scope_sha256,
    },
  }));
  const run = {
    id: "baseline-api-frozen",
    status: "completed",
    input_snapshot_available: true,
    review_batch: {
      mode: "baseline_build",
      background_document_ids: eligible.map((item) => item.id),
    },
    input_documents: frozen,
  };

  assert.deepEqual(guidedDocumentState(documents).baseline.map((item) => item.id), eligible.map((item) => item.id));
  assert.equal(findCurrentBaselineRun(documents, [run])?.id, run.id);
  assert.equal(findCurrentBaselineRun([
    ...eligible,
    { ...excluded[0], version: 99 },
    ...excluded.slice(1),
  ], [run])?.id, run.id);

  for (const changed of [
    { ...eligible[0], version: 3 },
    { ...eligible[1], narrative_context: { ...eligible[1].narrative_context, context_revision: 4 } },
    { ...eligible[2], narrative_context: { ...eligible[2].narrative_context, scope_sha256: "new-scope" } },
  ]) {
    const updated = documents.map((item) => item.id === changed.id ? changed : item);
    assert.equal(findCurrentBaselineRun(updated, [run]), null, `${changed.id} changed`);
  }
  const promoted = {
    ...excluded[1],
    narrative_context: { ...excluded[1].narrative_context, publication_status: "published" },
  };
  assert.equal(
    findCurrentBaselineRun(documents.map((item) => item.id === promoted.id ? promoted : item), [run]),
    null,
  );
  assert.equal(findCurrentBaselineRun([...documents, source("new-canon", "canon", "published")], [run]), null);
});
