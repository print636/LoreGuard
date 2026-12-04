import { fulfillLegacyMaterialImpact } from "./materialImpactFixture";
import { expect, test, type Page } from "@playwright/test";

const projectId = "evidence-reader-project";
const otherProjectId = "evidence-reader-other-project";
const runId = "run-old-a";
const nextRunId = "run-next-b";
const otherRunId = "run-other-c";
const baselineRunId = "trait-source-old-run";
const primaryId = "issue-primary";
const traitIssueId = "issue-trait-source";
const reviewClueId = "71475dcc-1d0c-4dd2-a014-06941adf1bf3";
const provisionalClueId = `pc_${"a".repeat(32)}`;
const now = "2026-10-02T00:00:00Z";
const screenshotFolder = `${process.env.LOREGUARD_E2E_SCREENSHOT_DIR ?? "../artifacts/playwright/screenshots"}/report-evidence-v1`;
type EvidenceKind = "issue" | "review_clue" | "provisional_clue" | "habit_scope" | "material_gap" | "record";
type Evidence = { document_id: string; document_name: string; line_start: number; line_end: number; text: string };

function draftEvidence(activeRunId = runId): Evidence {
  return {
    document_id: activeRunId === runId ? "draft-frozen-v1" : "draft-current-v2",
    document_name: "北港新稿.md", line_start: 130, line_end: 130,
    text: activeRunId === runId ? "冻结V1证据：林澈把北港密钥交给守门人。"
      : activeRunId === nextRunId ? "第二次运行V2证据：林澈收回北港密钥。" : "另一项目冻结证据：青岚独自守门。",
  };
}

const acquired = { id: "received-coordinates", kind: "knows", attrs: { time: "14:00", character: "林澈", fact: "北港坐标" },
  evidence: { ...draftEvidence(nextRunId), line_start: 131, line_end: 131, text: "14:00，领航员告诉林澈北港坐标，林澈复述了具体位置。" } };
const claimed = { id: "claimed-coordinates", kind: "claims_knows", attrs: { time: "13:00", character: "林澈", fact: "北港坐标" },
  evidence: { ...draftEvidence(nextRunId), line_start: 122, line_end: 122, text: "13:00，林澈随口说自己知道北港坐标。" } };

const traitEvidence: Evidence = {
  document_id: "profile-shared-id", document_name: "林澈档案.md", line_start: 8, line_end: 8,
  text: "旧特征来源V1：林澈面对陌生人时通常沉默寡言。",
};

const habitScopeNote = {
  id: `hs_${"d".repeat(64)}`, character: "林澈", conditions: ["登台演说前"],
  action: "林澈用木柄抬起门栓", purpose: "抬起门栓",
  evidence: [
    { ...traitEvidence, text: "林澈登台演说前总会手握木柄。" },
    { ...draftEvidence(), text: "林澈用木柄抬起门栓。" },
  ],
};
const materialGapEvidence = {
  ...draftEvidence(), line_start: 1, line_end: 1, text: "上午，林澈把练习道具交给讲师，独自留在教室。",
};
const materialReview = {
  comparisons: [{ evidence_indices: [1], opinion: "contradicts" }],
  gaps: [
    { index: 0, count: 1, reason: "statement_unverified", location: "located", relation: "elsewhere", evidence: materialGapEvidence },
    { index: 1, count: 2, reason: "processing_incomplete", location: "unknown", relation: "unknown" },
  ],
  omitted_count: 0, total_count: 3,
};

function primaryIssue(activeRunId = runId) {
  return {
    id: primaryId, category: "fact_conflict", severity: "medium", confidence: 0.8,
    title: "密钥位置需要核对", explanation: "请核对本次分析的两侧原文。", suggestion: "结合前后剧情确认。",
    evidence: [draftEvidence(activeRunId)], metadata: {},
  };
}

const traitIssue = {
  id: traitIssueId, category: "character_drift", severity: "medium", confidence: 0.75,
  title: "角色档案与新稿表现需要核对", explanation: "正式问题仍需要作者核对原文。", suggestion: "核对档案与新稿上下文。",
  evidence: [traitEvidence, draftEvidence()], metadata: { dimension: "contextual_behavior", subtype: "situational_pattern_deviation" },
};
const reviewClue = {
  id: reviewClueId, report_class: "review_clue", category: "character_drift", severity: "low", confidence: 0.52,
  title: "一次不同表现仍待作者确认", explanation: "单次行为不能独立确认角色变化。", suggestion: "请对照前后原文。",
  evidence: [traitEvidence, draftEvidence()],
  metadata: { final_outcome: "needs_confirmation", review_reason: "single_behavior_is_not_drift", dimension: "contextual_behavior", subtype: "situational_pattern_deviation" },
};
const provisionalClue = {
  id: provisionalClueId, document_id: "draft-frozen-v1", document_version: 1, document_name: "北港新稿.md",
  line_start: 130, line_end: 130, evidence: draftEvidence().text, character: "林澈", dimension: "behavior_boundary",
  proposed_statement: "林澈的本次表现尚未验证。", reason: "partial_model_package",
};

function run(activeRunId = runId) {
  const old = activeRunId === runId;
  return {
    id: activeRunId, project_id: activeRunId === otherRunId ? otherProjectId : projectId,
    status: "completed", created_at: now, prompt_tokens: 12, completion_tokens: 4, estimated_cost_usd: 0,
    input_snapshot_available: true,
    input_documents: [
      { document_id: old ? "draft-frozen-v1" : "draft-current-v2", document_name: "北港新稿.md",
        document_version: old ? 1 : 2, document_role: "chapter", story_scope: "main", content_sha256: "a".repeat(64), batch_role: "target" },
      { document_id: "profile-shared-id", document_name: "林澈档案.md", document_version: 2,
        document_role: "character_profile", story_scope: "main", content_sha256: "b".repeat(64), batch_role: "background" },
    ],
    review_batch: { mode: "draft_review", no_formal_context_expected: false,
      target_document_ids: [old ? "draft-frozen-v1" : "draft-current-v2"], background_document_ids: ["profile-shared-id"] },
  };
}

function documents(activeProjectId: string) {
  return [
    { id: "draft-current-v2", project_id: activeProjectId, name: "北港新稿.md", version: 2, active: true,
      created_at: now, document_role: "chapter", story_scope: "main", narrative_context: {
        revision: 1, resolution_state: "confirmed", publication_status: "draft", origin: "explicit",
        scope: { schema_version: 1, timeline_key: "main" },
      } },
    { id: "profile-shared-id", project_id: activeProjectId, name: "林澈档案.md", version: 2, active: true,
      created_at: now, document_role: "character_profile", story_scope: "main", narrative_context: {
        revision: 1, resolution_state: "confirmed", publication_status: "published", origin: "explicit",
        scope: { schema_version: 1, timeline_key: "main" },
      } },
  ];
}

function initialState() {
  return {
    previews: [] as URL[], requests: [] as string[], writes: [] as string[], unexpected: [] as string[],
    failures: 0, excerptOnly: false, materialReview: false,
    knowledgeRecords: false, baselineOnlyComparison: false,
    delayedRunId: "", releaseDelayed: undefined as (() => void) | undefined, delayedSettled: false,
  };
}
type MockState = ReturnType<typeof initialState>;

function previewPayload(url: URL, activeRunId: string, state: MockState) {
  const kind = url.searchParams.get("kind") as EvidenceKind;
  const itemId = url.searchParams.get("item_id") || "";
  const evidenceIndex = Number(url.searchParams.get("evidence_index") || 0);
  const traitSource = (kind === "issue" && itemId === traitIssueId && evidenceIndex === 0)
    || ((kind === "review_clue" || kind === "habit_scope") && evidenceIndex === 0);
  const evidence = kind === "material_gap" ? materialGapEvidence
    : kind === "habit_scope" ? habitScopeNote.evidence[evidenceIndex]
    : kind === "record" ? (itemId === acquired.id ? acquired.evidence : claimed.evidence)
    : traitSource ? traitEvidence : draftEvidence(activeRunId);
  const sourceRunId = traitSource ? baselineRunId : activeRunId;
  const lineCount = traitSource ? 24 : 300;
  const sourceLines = Array.from({ length: lineCount }, (_, index) =>
    traitSource ? `旧特征来源V1第 ${index + 1} 行：作者已保存的角色档案。`
      : `${activeRunId === runId ? "冻结V1" : activeRunId === nextRunId ? "第二次运行V2" : "另一项目冻结"}第 ${index + 1} 行：原创剧情上下文。`);
  sourceLines[evidence.line_start - 1] = evidence.text;
  if (!traitSource) sourceLines[135] = `故事标识：${"LongUnbrokenFrozenStoryIdentifier".repeat(14)}`;
  const excerpt = state.excerptOnly && traitSource;
  const limit = Number(url.searchParams.get("limit") || 120);
  const offset = Number(url.searchParams.get("offset") ?? Math.max(0, evidence.line_start - 1 - 12));
  return {
    run: { id: activeRunId, project_id: activeRunId === otherRunId ? otherProjectId : projectId },
    reference: { kind, item_id: itemId, evidence_index: evidenceIndex, ...evidence },
    source: {
      availability: excerpt ? "excerpt_only" : "full_context",
      provenance: traitSource ? "confirmed_trait_source" : "run_input",
      source_run_id: excerpt ? null : sourceRunId,
      document_version: traitSource || activeRunId === runId ? 1 : 2,
      content_sha256: (traitSource ? "c" : "a").repeat(64),
      char_count: excerpt ? null : sourceLines.join("\n").length, line_count: excerpt ? null : sourceLines.length,
    },
    lines: excerpt ? [] : sourceLines.slice(offset, offset + limit).map((text, index) => ({
      line_number: offset + index + 1, text,
      is_evidence: offset + index + 1 >= evidence.line_start && offset + index + 1 <= evidence.line_end,
    })),
    page: excerpt ? null : { offset, limit, total: sourceLines.length, has_more: offset + limit < sourceLines.length },
    message: excerpt ? "完整原文快照已缺失，仅可查看已冻结的证据摘录。" : null,
  };
}

async function mockApi(page: Page, state: MockState) {
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();
    state.requests.push(`${method} ${path}`);
    if (method !== "GET") state.writes.push(`${method} ${path}`);
    if (await fulfillLegacyMaterialImpact(route, [{ projectId, runId }, { projectId, runId: nextRunId }, { projectId: otherProjectId, runId: otherRunId }])) return;
    let body: unknown;
    if (path === "/api/v1/auth/me") body = {
      mode: "anonymous", user: { id: "evidence-author", email: "", display_name: "作者" },
      workspace: { id: "evidence-workspace", name: "剧情创作工作区", kind: "personal", role: "owner" },
    };
    else if (path === "/api/v1/account/model-provider") body = { configured: false, revision: 0 };
    else if (path === "/api/v1/project-catalog") {
      const all = [
        { id: projectId, name: "北港游戏剧情", description: "", created_at: now, active_document_count: 2, latest_run: run() },
        { id: otherProjectId, name: "另一部独立故事", description: "", created_at: now, active_document_count: 2, latest_run: run(otherRunId) },
      ];
      const filtered = all.filter((item) => !url.searchParams.get("project_id") || item.id === url.searchParams.get("project_id"));
      body = { page: 1, page_size: 40, total: filtered.length, items: filtered };
    }
    else if (/^\/api\/v1\/projects\/[^/]+\/documents$/.test(path)) {
      const current = documents(path.split("/")[4]);
      body = state.knowledgeRecords ? [{ ...current[0], id: "draft-current-v3", version: 3 },
        { ...current[0], active: false }, ...current.slice(1)] : current;
    }
    else if (/^\/api\/v1\/projects\/[^/]+\/analysis-runs$/.test(path)) {
      body = path.includes(otherProjectId) ? [run(otherRunId)] : [run(), run(nextRunId)];
    }
    else if ([projectId, otherProjectId].some((id) => path === `/api/v1/projects/${id}/run-catalog`) && method === "GET") {
      const activeProjectId = path.split("/")[4];
      const pageNumber = Number(url.searchParams.get("page") || 1);
      const pageSize = Number(url.searchParams.get("page_size") || 20);
      const status = url.searchParams.get("status") || "all";
      const all = (activeProjectId === otherProjectId ? [run(otherRunId)] : [run(), run(nextRunId)])
        .filter((item) => status === "all" || item.status === status)
        .sort((left, right) => right.created_at.localeCompare(left.created_at) || right.id.localeCompare(left.id));
      const offset = (pageNumber - 1) * pageSize;
      body = { project_id: activeProjectId, page: pageNumber, page_size: pageSize, total: all.length,
        has_more: offset + pageSize < all.length,
        items: all.slice(offset, offset + pageSize).map((item) => ({
          id: item.id, project_id: item.project_id, status: item.status, created_at: item.created_at,
          started_at: null, completed_at: now, input_chars: 0, prompt_tokens: item.prompt_tokens,
          completion_tokens: item.completion_tokens, estimated_cost_usd: item.estimated_cost_usd,
          frozen_document_count: item.input_documents.length, retried_from: null, batch_mode: item.review_batch.mode,
        })) };
    }
    else if (path.endsWith("/narrative-context")) {
      const parts = path.split("/");
      const document = documents(parts[4]).find((item) => item.id === parts.at(-2));
      body = { document_id: document?.id, current: document?.narrative_context, revision_count: 1 };
    }
    else if (path.startsWith("/api/v1/issues/") && path.endsWith("/feedback") && method === "GET") body = { issue_id: path.split("/")[4], latest: null, history: [] };
    else if (path.startsWith("/api/v1/analysis-runs/")) {
      const parts = path.split("/");
      const activeRunId = parts[4];
      const endpoint = parts[5];
      if (!endpoint) body = run(activeRunId);
      else if (state.baselineOnlyComparison && method === "GET" && activeRunId === nextRunId && endpoint === "comparison") {
        body = {
          project_id: projectId, baseline_run_id: runId, target_run_id: nextRunId, status: "ready",
          summary: { no_longer_detected: 1, persisting: 0, new: 0, unverifiable: 0, total_baseline: 1, total_target: 0 },
          provenance: { compatibility: { status: "comparable", reasons: [] } },
          page: { offset: 0, limit: 20, total: 1, returned: 1, has_more: false },
          items: [{ id: "baseline-only", outcome: "no_longer_detected", baseline_issue: primaryIssue(), target_issue: null }],
        };
      }
      else if (endpoint === "issues") body = activeRunId === runId ? [primaryIssue(), traitIssue] : [primaryIssue(activeRunId)];
      else if (endpoint === "records") body = { records: state.knowledgeRecords && activeRunId === nextRunId ? [claimed, acquired] : [], warnings: [] };
      else if (endpoint === "diagnostics") body = {};
      else if (endpoint === "clarifications") body = [];
      else if (endpoint === "review-clues") body = { items: activeRunId === runId ? [{ ...reviewClue, ...(state.materialReview ? { material_review: materialReview } : {}) }] : [], truncated: false, unavailable_count: 0,
        ...(activeRunId === runId ? { habit_scope_notes: [habitScopeNote] } : {}) };
      else if (endpoint === "provisional-clues") body = { items: activeRunId === runId ? [provisionalClue] : [], truncated: false };
      else if (endpoint === "evidence-preview") {
        state.previews.push(url);
        if (state.failures > 0) {
          state.failures -= 1;
          await route.fulfill({ status: 503, json: { detail: "冻结正文暂时无法读取" } });
          return;
        }
        if (state.delayedRunId === activeRunId) {
          await new Promise<void>((resolve) => { const earlier = state.releaseDelayed; state.releaseDelayed = () => { earlier?.(); resolve(); }; });
          try { await route.fulfill({ json: previewPayload(url, activeRunId, state) }); } catch { /* Cancelled old selection. */ }
          state.delayedSettled = true;
          return;
        }
        body = previewPayload(url, activeRunId, state);
      }
      else {
        state.unexpected.push(`${method} ${path}`);
        await route.fulfill({ status: 404, json: { detail: "unexpected mocked endpoint" } });
        return;
      }
    }
    else {
      state.unexpected.push(`${method} ${path}`);
      await route.fulfill({ status: 404, json: { detail: "unexpected mocked endpoint" } });
      return;
    }
    await route.fulfill({ json: body });
  });
}

async function openReport(page: Page, state: MockState, activeRunId = runId, query = "") {
  await mockApi(page, state);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`/app/projects/${activeRunId === otherRunId ? otherProjectId : projectId}/runs/${activeRunId}/report${query}`);
  await expect(page.locator(".issues")).toContainText(primaryIssue().title);
}

function primaryTrigger(page: Page) {
  return page.locator(`#issue-${primaryId}`).getByRole("button", { name: "查看分析时原文", exact: true });
}

function assertReadingOnly(state: MockState) {
  expect(state.writes, "阅读冻结原文不得写反馈、启动分析或调用Provider").toEqual([]);
  expect(state.unexpected).toEqual([]);
  expect(state.requests.some((request) => /\/documents\/[^/]+\/preview$/.test(request)), "不得使用当前文档preview冒充分析时原文").toBe(false);
  for (const url of state.previews) {
    expect(Array.from(url.searchParams.keys()).every((key) => ["kind", "item_id", "evidence_index", "offset", "limit"].includes(key))).toBe(true);
  }
}

test("知识获得与声称分开显示，两张记录卡可分别阅读生成报告时的冻结 V2", async ({ page }) => {
  const state = initialState();
  state.knowledgeRecords = true;
  await page.setViewportSize({ width: 375, height: 820 });
  await openReport(page, state, nextRunId);
  await page.locator(".storyReportSummary").getByRole("button", { name: "查看任务与记录" }).click();
  await page.getByText("查看系统实际抽取记录（2 条）", { exact: true }).click();
  const recordReads = () => state.previews.filter(url => url.searchParams.get("kind") === "record");
  expect(recordReads()).toHaveLength(0);
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  for (const [summary, record] of [["14:00，林澈得知“北港坐标”", acquired], ["13:00，林澈声称知道“北港坐标”", claimed]] as const) {
    const card = page.locator(".recordCard").filter({ has: page.getByText(summary, { exact: true }) });
    const trigger = card.getByRole("button", { name: "查看当次原文" });
    await expect(card).not.toContainText("首次");
    await trigger.focus();
    await trigger.press("Enter");
    await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v2");
    await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(record.evidence.text);
    await expect(dialog.locator(".evidenceReaderLines")).toContainText(`第二次运行V2第 ${record.evidence.line_start - 1} 行`);
    expect(state.previews.at(-1)?.pathname).toBe(`/api/v1/analysis-runs/${nextRunId}/evidence-preview`);
    expect(state.previews.at(-1)?.searchParams.get("kind")).toBe("record");
    expect(state.previews.at(-1)?.searchParams.get("item_id")).toBe(record.id);
    await dialog.press("Escape");
    await expect(dialog).not.toBeVisible();
    await expect(trigger).toBeFocused();
  }
  expect(recordReads()).toHaveLength(2);
  assertReadingOnly(state);
});

test("作者查看旧报告冻结V1，关闭后保留筛选、选中问题、反馈草稿和触发焦点", async ({ page }) => {
  const state = initialState();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await openReport(page, state, runId, `?category=fact_conflict&status=unreviewed&issue=${primaryId}`);
  const article = page.locator(`#issue-${primaryId}`);
  const note = article.locator(".note");
  await note.fill("我还需核对守门人前一段的对白，暂未提交。");
  const trigger = primaryTrigger(page);
  await trigger.focus();
  await trigger.press("Enter");
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("button", { name: "关闭阅读面板" })).toBeFocused();
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v1");
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("本次分析的冻结输入");
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence().text);
  await expect(dialog).not.toContainText("第二次运行V2证据");
  await expect(dialog).toContainText("文稿后续修改不会替换这里的原文");
  expect(documents(projectId)[0].version).toBe(2);
  expect(state.previews.at(-1)?.searchParams.get("kind")).toBe("issue");
  expect(state.previews.at(-1)?.searchParams.get("item_id")).toBe(primaryId);
  expect(state.previews.at(-1)?.searchParams.get("evidence_index")).toBe("0");
  await dialog.press("Escape");
  await expect(dialog).not.toBeVisible();
  await expect(trigger).toBeFocused();
  await expect(note).toHaveValue("我还需核对守门人前一段的对白，暂未提交。");
  await expect(page.locator(".reportFilters").getByRole("combobox", { name: "问题类别" })).toHaveValue("fact_conflict");
  await expect(page.locator(".reportFilters").getByRole("combobox", { name: "反馈状态" })).toHaveValue("unreviewed");
  await expect(article.getByRole("button", { name: "已定位此问题" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(".issues article")).toHaveCount(1);
  await expect(page).toHaveURL(new RegExp(`category=fact_conflict&status=unreviewed&issue=${primaryId}$`));
  assertReadingOnly(state);
});

test("从修订返回基线报告，仍定位所选而非第一条正式问题", async ({ page }) => {
  const state = initialState();
  await page.setViewportSize({ width: 390, height: 844 });
  await openReport(page, state, runId, `?category=all&status=all&issue=${traitIssueId}`);
  const issue = page.locator(`#issue-${traitIssueId}`);
  const selected = issue.getByRole("button", { name: "已定位此问题", exact: true });
  await expect(selected).toHaveAttribute("aria-pressed", "true");
  await issue.getByRole("link", { name: "修订此问题", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/runs/${runId}/revise\\?`));
  await expect(page.locator(`#revision-issue-${traitIssueId} > button`)).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("link", { name: "返回基线报告", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/runs/${runId}/report\\?category=all&status=all&issue=${traitIssueId}$`));
  await expect(selected).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(`#issue-${primaryId}`)).not.toBeVisible();
  assertReadingOnly(state);
});

test("同次复检中仅原报告有的另一条问题，可直达该问题的冻结原文", async ({ page }) => {
  const state = initialState();
  state.baselineOnlyComparison = true;
  await mockApi(page, state);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const base = `/app/projects/${projectId}/runs/${runId}`;
  const report = (issue: string) => `${base}/report?category=all&status=all&issue=${issue}`;
  await page.goto(`${base}/revise?step=compare&issue=${traitIssueId}&recheck=${nextRunId}`);
  const item = page.locator(".comparisonList article").filter({ has: page.getByRole("heading", { name: primaryIssue().title, exact: true }) });
  await expect(item).toContainText("本次未再检出");
  await expect(page.getByRole("link", { name: "返回基线报告", exact: true })).toHaveAttribute("href", report(traitIssueId));
  await expect(item.getByRole("link", { name: "在复检报告中打开", exact: true })).toHaveCount(0);
  const original = item.getByRole("link", { name: "在原报告中打开", exact: true });
  await expect(original).toHaveAttribute("href", report(primaryId));
  await original.focus();
  await original.press("Enter");
  await expect(page).toHaveURL(url => url.pathname + url.search === report(primaryId));
  const selected = page.locator(`#issue-${primaryId}`);
  await expect(selected.getByRole("button", { name: "已定位此问题", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator(`#issue-${traitIssueId}`)).not.toBeVisible();
  const trigger = primaryTrigger(page);
  await trigger.click();
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v1");
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("本次分析的冻结输入");
  await expect(dialog.locator('[data-evidence-line="130"] p')).toHaveText(draftEvidence().text);
  await expect(dialog.locator(".evidenceReaderLines")).toContainText("冻结V1第 129 行");
  await expect(dialog).not.toContainText(draftEvidence(nextRunId).text);
  // The existing inline reader may also read this same frozen issue upon entering the report.
  expect(state.previews.length).toBeGreaterThan(0);
  for (const url of state.previews) {
    expect(url.pathname).toBe(`/api/v1/analysis-runs/${runId}/evidence-preview`);
    expect(url.searchParams.get("kind")).toBe("issue");
    expect(url.searchParams.get("item_id")).toBe(primaryId);
    expect(url.searchParams.get("evidence_index")).toBe("0");
  }
  expect(documents(projectId)[0].version).toBe(2);
  assertReadingOnly(state);
  console.log("P90 baseline-only comparison: selected other issue and read its frozen v1 without writes");
});

test("剧情策划核对旧特征来源与两类待复核证据，阅读不会升级线索或模型提案", async ({ page }) => {
  const state = initialState();
  await openReport(page, state);
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  await page.getByRole("combobox", { name: "当前问题" }).selectOption(traitIssueId);
  const traitTrigger = page.locator(`#issue-${traitIssueId}`).getByRole("button", { name: "查看分析时原文" }).first();
  await expect(page.locator(`#issue-${traitIssueId} .tag`)).toContainText("角色漂移 · 情境行为偏差");
  await traitTrigger.click();
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v1");
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("既有角色设定的冻结来源");
  const headerSummary = dialog.locator(".evidenceReaderHeading .evidenceReaderHeaderSummary");
  await expect(headerSummary).toHaveText("冻结 v1 · 既有设定 · 正式问题");
  const sourceRunCode = dialog.locator(".technicalDetails code").filter({ hasText: new RegExp(`^${baselineRunId}$`) });
  await expect(sourceRunCode).toHaveCount(1);
  await expect(sourceRunCode).not.toBeVisible();
  await dialog.locator(".technicalDetails > summary").click();
  await expect(sourceRunCode).toBeVisible();
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(traitEvidence.text);
  expect(run().input_documents[1].document_id).toBe(traitEvidence.document_id);
  expect(run().input_documents[1].document_version).toBe(2);
  await dialog.getByRole("button", { name: "关闭阅读面板" }).click();
  const clues = page.getByRole("region", { name: /待复核线索/ });
  await expect(clues.getByRole("heading", { name: "待复核线索 2" })).toBeVisible();
  await expect(clues.getByText("情境行为待核对")).toBeVisible();
  await expect(clues.getByText("情境行为偏差")).toHaveCount(0);
  await expect(page.locator(".issues article")).toHaveCount(2);
  const reviewTrigger = clues.locator(".reviewClueList").getByRole("button", { name: "查看分析时原文" }).first();
  await reviewTrigger.click();
  await expect(dialog).toContainText("角色审查线索的引用（待复核）");
  await expect(headerSummary).toHaveText("冻结 v1 · 既有设定 · 待复核");
  await expect(headerSummary).toBeInViewport({ ratio: 1 });
  await expect(dialog).toContainText("阅读不会改变线索或提案的审查结论");
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(traitEvidence.text);
  expect(state.previews.at(-1)?.searchParams.get("kind")).toBe("review_clue");
  await dialog.press("Escape");
  await expect(reviewTrigger).toBeFocused();
  const proposalTrigger = clues.locator(".provisionalClueList:not(.reviewClueList)").getByRole("button", { name: "查看分析时原文" });
  await proposalTrigger.click();
  await expect(dialog).toContainText("模型提案的引用（未验证）");
  await expect(headerSummary).toHaveText("冻结 v1 · 本次输入 · 未验证");
  await expect(headerSummary).toBeInViewport({ ratio: 1 });
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence().text);
  expect(state.previews.at(-1)?.searchParams.get("kind")).toBe("provisional_clue");
  await expect(dialog.getByRole("button", { name: /已接受|误报|已解决|导出/ })).toHaveCount(0);
  await expect(dialog.getByRole("textbox")).toHaveCount(0);
  await expect(dialog.getByRole("searchbox")).toHaveCount(0);
  await dialog.press("Escape");
  await expect(proposalTrigger).toBeFocused();
  await expect(clues.getByRole("heading", { name: "待复核线索 2" })).toBeVisible();
  await expect(page.locator(".issues article")).toHaveCount(2);
  await expect(clues.getByRole("button", { name: /已接受|误报|已解决|导出/ })).toHaveCount(0);
  assertReadingOnly(state);
});

test("作者能单独核对习惯的适用情境与本段用途，两侧引用不增加待复核或正式问题", async ({ page }) => {
  const state = initialState();
  await page.setViewportSize({ width: 375, height: 800 });
  await openReport(page, state);
  const scope = page.getByRole("region", { name: "习惯的适用情境" });
  await expect(scope).toContainText("林澈 · 这次动作不在习惯的适用情境内");
  await expect(scope).toContainText("登台演说前");
  await expect(scope).toContainText("“抬起门栓”交代了这次动作的用途");
  for (const [index, span] of habitScopeNote.evidence.entries()) {
    const quote = scope.locator("blockquote").nth(index);
    await expect(quote).toContainText(span.text);
    await quote.getByRole("button", { name: "查看分析时原文" }).click();
    const dialog = page.getByRole("dialog", { name: "分析时原文" });
    await expect(dialog.locator(".evidenceReaderHeaderSummary")).toContainText("情境说明");
    await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(span.text);
    expect(state.previews.at(-1)?.searchParams.get("kind")).toBe("habit_scope");
    expect(state.previews.at(-1)?.searchParams.get("evidence_index")).toBe(String(index));
    await dialog.press("Escape");
  }
  await expect(page.getByRole("heading", { name: "待复核线索 2" })).toBeVisible();
  await expect(page.locator(".issues article")).toHaveCount(2);
  assertReadingOnly(state);
});

test("作者查看已比较的事件和另处待核清材料，未知缺口按数量说明", async ({ page }) => {
  const state = initialState();
  state.materialReview = true;
  await page.setViewportSize({ width: 375, height: 800 });
  await openReport(page, state);
  const details = page.locator(".materialReviewDetails");
  await expect(details.getByRole("heading", { name: "本次比较" })).toBeVisible();
  await expect(details).toContainText("模型认为这件事与已确认设定相悖");
  await expect(details).toContainText("仍有 3 项材料核验未完成");
  await expect(details).toContainText("其中 2 项未能定位到具体原文");
  await expect(details.locator(".materialGap")).toHaveCount(1);
  await expect(details).not.toContainText("statement_unverified");
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  await details.locator(".materialComparisonList button").click();
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence().text);
  await dialog.press("Escape");
  const gap = details.locator(".materialGap");
  await gap.locator("summary").click();
  await expect(gap).toContainText("另一个原文位置仍未核清，尚未排除它对本次比较的影响");
  await expect(gap.locator("blockquote")).toContainText(materialGapEvidence.text);
  await gap.getByRole("button", { name: "查看分析时原文" }).click();
  await expect(dialog.locator(".evidenceReaderHeaderSummary")).toContainText("待核清材料");
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(materialGapEvidence.text);
  expect(state.previews.at(-1)?.searchParams.get("kind")).toBe("material_gap");
  expect(state.previews.at(-1)?.searchParams.get("item_id")).toBe(reviewClueId);
  expect(state.previews.at(-1)?.searchParams.get("evidence_index")).toBe("0");
  await dialog.press("Escape");
  await expect(page.getByRole("heading", { name: "待复核线索 2" })).toBeVisible();
  await expect(page.locator(".issues article")).toHaveCount(2);
  assertReadingOnly(state);
});

test("分页可返回引用位置；读取失败可重试；只剩冻结摘录时不能扩展", async ({ page }) => {
  const state = initialState();
  await openReport(page, state);
  await expect(page.locator(".evidenceReaderInline .evidenceReaderLines .referenced")).toContainText(draftEvidence().text);
  state.failures = 1;
  await primaryTrigger(page).click();
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  await expect(dialog.getByRole("alert")).toContainText("服务器暂时无法读取冻结原文");
  await expect(dialog.locator(".evidenceReaderExcerpt blockquote")).toContainText(draftEvidence().text);
  await expect(dialog.locator(".evidenceReaderLines > li")).toHaveCount(0);
  const retry = dialog.getByRole("button", { name: "重试读取原文" });
  await retry.focus();
  await retry.press("Enter");
  const lines = dialog.locator(".evidenceReaderLines > li");
  await expect(lines).toHaveCount(120);
  await expect(lines.first()).toHaveAttribute("data-evidence-line", "118");
  await expect(dialog.locator('[data-evidence-line="130"]')).toHaveClass("referenced");
  await dialog.getByRole("button", { name: "下一页原文" }).click();
  await expect(lines).toHaveCount(63);
  await expect(lines.first()).toHaveAttribute("data-evidence-line", "238");
  await expect(dialog.getByRole("button", { name: "下一页原文" })).toBeDisabled();
  await dialog.getByRole("button", { name: "返回引用位置" }).click();
  await expect(lines.first()).toHaveAttribute("data-evidence-line", "118");
  await expect(dialog.locator('[data-evidence-line="130"]')).toBeVisible();
  await expect(dialog.getByRole("region", { name: "冻结原文阅读区" })).toBeFocused();
  await dialog.press("Escape");

  state.excerptOnly = true;
  await page.getByRole("combobox", { name: "当前问题" }).selectOption(traitIssueId);
  const traitTrigger = page.locator(`#issue-${traitIssueId}`).getByRole("button", { name: "查看分析时原文" }).first();
  await traitTrigger.click();
  await expect(dialog).toContainText("只有冻结摘录，完整来源原文不可用");
  await expect(dialog).toContainText("无法向前后扩展阅读");
  await expect(dialog.locator(".evidenceReaderExcerpt blockquote")).toContainText(traitEvidence.text);
  await expect(dialog.locator(".evidenceReaderLines > li")).toHaveCount(0);
  await expect(dialog.getByRole("button", { name: /上一页原文|下一页原文|返回引用位置/ })).toHaveCount(0);
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v1");
  await dialog.press("Escape");
  await expect(traitTrigger).toBeFocused();
  assertReadingOnly(state);
});

test("切换运行与项目会清除旧阅读面板，迟到原文不能覆盖新报告", async ({ page }) => {
  const state = initialState();
  state.delayedRunId = runId;
  await openReport(page, state, nextRunId);
  await page.locator(".sideNav").getByRole("button", { name: "运行审计", exact: true }).click();
  const history = page.getByRole("region", { name: "运行历史", exact: true });
  await history.locator(`tr[data-run-id="${runId}"]`)
    .getByRole("button", { name: /^查看报告/ }).click();
  await expect(page).toHaveURL(new RegExp(`/runs/${runId}/report`));
  await primaryTrigger(page).click();
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  await expect(dialog).toContainText("正在读取这条证据的冻结原文");
  await expect.poll(() => Boolean(state.releaseDelayed)).toBe(true);
  await page.goBack();
  await expect(dialog).not.toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`/runs/${nextRunId}/report`));
  await primaryTrigger(page).click();
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence(nextRunId).text);
  state.releaseDelayed?.();
  await expect.poll(() => state.delayedSettled).toBe(true);
  await expect(dialog.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v2");
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence(nextRunId).text);
  await expect(dialog.locator(".evidenceReaderLines")).not.toContainText(draftEvidence().text);
  await dialog.press("Escape");
  await page.getByRole("button", { name: "项目中心", exact: true }).click();
  await page.locator(".projectList").getByRole("link", { name: /另一部独立故事/ }).click();
  await expect(page).toHaveURL(new RegExp(`/app/projects/${otherProjectId}/`));
  await page.locator(".sideNav").getByRole("button", { name: "完整报告", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await primaryTrigger(page).click();
  await expect(dialog.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence(otherRunId).text);
  await expect(dialog.locator(".evidenceReaderLines")).not.toContainText(draftEvidence(nextRunId).text);
  expect(state.previews.at(-1)?.pathname).toBe(`/api/v1/analysis-runs/${otherRunId}/evidence-preview`);
  await dialog.press("Escape");
  assertReadingOnly(state);
});

test("360与1440阅读原文，375与横屏可操作；键盘Escape返回触发按钮", async ({ page }) => {
  const state = initialState();
  await page.setViewportSize({ width: 360, height: 900 });
  await openReport(page, state);
  const dialog = page.getByRole("dialog", { name: "分析时原文" });
  const trigger = primaryTrigger(page);
  for (const viewport of [{ width: 360, height: 900 }, { width: 375, height: 812 }, { width: 812, height: 375 }, { width: 1440, height: 1000 }]) {
    await page.setViewportSize(viewport);
    await trigger.focus();
    await trigger.press("Enter");
    await expect(dialog).toBeVisible();
    const close = dialog.getByRole("button", { name: "关闭阅读面板" });
    await expect(close).toBeFocused();
    await expect(dialog.locator('[data-evidence-line="130"]')).toContainText(draftEvidence().text);
    await expect(dialog.locator('[data-evidence-line="130"]')).toBeVisible();
    await expect(dialog.locator('[data-evidence-line="130"]')).toBeInViewport({ ratio: 0.5 });
    const headerSummary = dialog.locator(".evidenceReaderHeading .evidenceReaderHeaderSummary");
    await expect(headerSummary).toHaveText("冻结 v1 · 本次输入 · 正式问题");
    await expect(headerSummary).toBeInViewport({ ratio: 1 });
    const dialogBox = await dialog.boundingBox();
    const closeBox = await close.boundingBox();
    expect(dialogBox!.width).toBeLessThanOrEqual(viewport.width);
    expect(closeBox!.y).toBeGreaterThanOrEqual(0);
    expect(closeBox!.y + closeBox!.height).toBeLessThanOrEqual(viewport.height);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    expect(await dialog.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
    for (const name of ["上一页原文", "返回引用位置", "下一页原文"]) {
      const footerBox = await dialog.getByRole("button", { name, exact: true }).boundingBox();
      expect(footerBox!.y, `${viewport.width}×${viewport.height}的${name}应在视口内`).toBeGreaterThanOrEqual(0);
      expect(footerBox!.y + footerBox!.height, `${viewport.width}×${viewport.height}的${name}应完整可见`).toBeLessThanOrEqual(viewport.height);
    }
    await dialog.getByRole("button", { name: "上一页原文" }).click();
    await expect(dialog.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "1");
    await dialog.getByRole("button", { name: "下一页原文" }).click();
    await expect(dialog.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "121");
    const returnButton = dialog.getByRole("button", { name: "返回引用位置" });
    const returnBox = await returnButton.boundingBox();
    expect(returnBox!.y + returnBox!.height, "阅读面板分页操作应在视口内可见").toBeLessThanOrEqual(viewport.height);
    await returnButton.focus();
    await page.keyboard.press("Enter");
    await expect(dialog.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "118");
    const readingRegion = dialog.getByRole("region", { name: "冻结原文阅读区" });
    await expect(readingRegion).toBeFocused();
    await readingRegion.evaluate((element) => { element.scrollTop = element.scrollHeight; });
    await expect(headerSummary).toBeInViewport({ ratio: 1 });
    const summaryBox = await headerSummary.boundingBox();
    expect(summaryBox!.y).toBeGreaterThanOrEqual(0);
    expect(summaryBox!.y + summaryBox!.height).toBeLessThanOrEqual(viewport.height);
    await returnButton.focus();
    await page.keyboard.press("Enter");
    await expect(readingRegion).toBeFocused();
    await expect(dialog.locator('[data-evidence-line="130"]')).toBeInViewport({ ratio: 0.5 });
    if (viewport.width === 360 || viewport.width === 1440) {
      await page.screenshot({ path: `${screenshotFolder}/report-evidence-${viewport.width === 360 ? "mobile-360" : "desktop-1440"}.png` });
    }
    await page.keyboard.press("Escape");
    await expect(dialog).not.toBeVisible();
    await expect(trigger).toBeFocused();
  }
  assertReadingOnly(state);
});


test("当前问题嵌入冻结原文，切换双方和问题保留各自阅读页与反馈草稿", async ({ page }) => {
  const state = initialState();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await openReport(page, state);
  await page.getByRole("combobox", { name: "当前问题" }).selectOption(traitIssueId);
  const article = page.locator(`#issue-${traitIssueId}`);
  const desk = article.getByRole("region", { name: "当前问题的原文工作区" });
  await expect(page.getByRole("dialog", { name: "分析时原文" })).toHaveCount(0);
  await expect(desk.locator(".evidenceReaderInline:visible .evidenceReaderLines .referenced")).toContainText(traitEvidence.text);
  await desk.getByRole("button", { name: /依据 2/ }).click();
  const reader = desk.locator(".evidenceReaderInline:visible");
  await expect(reader.locator(".evidenceReaderMetadata")).toContainText("冻结版本 v1");
  await expect(reader.locator(".evidenceReaderLines .referenced")).toContainText(draftEvidence().text);
  await reader.getByRole("button", { name: "下一页原文" }).click();
  await expect(reader.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "238");
  await article.locator(".note").fill("保留这个问题的阅读进度");
  await desk.getByRole("button", { name: /依据 1/ }).click();
  await expect(reader.locator(".evidenceReaderLines .referenced")).toContainText(traitEvidence.text);
  await desk.getByRole("button", { name: /依据 2/ }).click();
  await expect(reader.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "238");
  const requestCount = state.previews.length;
  await page.getByRole("combobox", { name: "当前问题" }).selectOption(primaryId);
  await expect(article).not.toBeVisible();
  await page.getByRole("combobox", { name: "当前问题" }).selectOption(traitIssueId);
  await expect(reader.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "238");
  await expect(article.locator(".note")).toHaveValue("保留这个问题的阅读进度");
  expect(state.previews.length).toBe(requestCount);
  await article.evaluate(element => element.scrollIntoView({ block: "start", behavior: "instant" }));
  await page.screenshot({ path: `${screenshotFolder}/story-report-desktop-1440.png` });
  await page.setViewportSize({ width: 375, height: 812 });
  // The responsive navigation settles after viewport resize; persistent
  // overflow must still fail with the measured width difference.
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), {
    timeout: 2_000,
    message: "375px evidence workspace settles without horizontal overflow",
  }).toBeLessThanOrEqual(0);
  await desk.getByRole("button", { name: "单独阅读这份原文" }).click();
  await expect(page.getByRole("dialog", { name: "分析时原文" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(desk.getByRole("button", { name: "单独阅读这份原文" })).toBeFocused();
  await expect(reader.locator(".evidenceReaderLines > li").first()).toHaveAttribute("data-evidence-line", "238");
  await article.evaluate(element => element.scrollIntoView({ block: "start", behavior: "instant" }));
  await page.screenshot({ path: `${screenshotFolder}/story-report-mobile-375.png` });
  assertReadingOnly(state);
});
