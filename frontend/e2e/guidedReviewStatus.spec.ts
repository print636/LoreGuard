import path from "node:path";
import { reviewInputPlanFixture, type PlanRequestFixture } from "./reviewInputPlanFixture";
import { expect, test, type Locator, type Page } from "@playwright/test";

async function showReviewFoundations(review: Locator, loadedControl: Locator) {
  // Optional when the manuscript can already be reviewed. Wait for this
  // project's control before opening so a loading view cannot reset it.
  await loadedControl.waitFor({ state: "attached" });
  const details = review.locator("details.reviewFoundations");
  if ((await details.getAttribute("open")) === null) {
    await details.locator(":scope > summary").click();
  }
  await expect(loadedControl).toBeVisible();
}

const projectId = "guided-status-project";
const root = `/api/v1/projects/${projectId}`;
const secondProjectId = "guided-status-other-project";
const secondRoot = `/api/v1/projects/${secondProjectId}`;
const now = "2026-09-26T00:00:00Z";

const confirmedContext = (publication_status: "published" | "draft") => ({
  revision: 1,
  resolution_state: "confirmed",
  publication_status,
  scope_sha256: "scope-v1",
  scope: { schema_version: 1, timeline_key: "main" },
});

const documents = [
  { id: "canon-1", name: "正式世界设定.md", document_role: "canon", narrative_context: confirmedContext("published") },
  { id: "draft-1", name: "第一章.md", document_role: "chapter", narrative_context: confirmedContext("draft") },
  { id: "draft-2", name: "第二章.md", document_role: "chapter", narrative_context: confirmedContext("draft") },
].map((item) => ({
  ...item,
  project_id: projectId,
  version: 1,
  active: true,
  created_at: now,
  content: "原创剧情正文。",
  story_scope: "main",
}));

const baselineRun = {
  id: "baseline-current",
  project_id: projectId,
  status: "completed",
  created_at: now,
  completed_at: now,
  prompt_tokens: 10,
  completion_tokens: 10,
  estimated_cost_usd: 0,
  input_snapshot_available: true,
  input_documents: [{
    document_id: "canon-1",
    document_version: 1,
    document_role: "canon",
    batch_role: "background",
    narrative_context: {
      context_revision: 1,
      resolution_state: "confirmed",
      publication_status: "published",
      scope_sha256: "scope-v1",
    },
  }],
  review_batch: {
    mode: "baseline_build",
    sensitivity: "balanced",
    background_document_ids: ["canon-1"],
  },
};

type MockState = {
  emptyReason?: string;
  evidenceChecks?: string[];
  accountDeepReview?: boolean;
  confirmed?: number;
  pending?: number;
  total?: number;
  sourceRun?: string;
  coverage?: "full" | "partial" | "rules_only";
  statusFailures?: number;
  unconfirmFirstDraft?: boolean;
  userId?: string;
  workspaceId?: string;
  statusRequests?: string[];
  expectedBaselineRunId?: string;
  extraRuns?: Array<typeof baselineRun>;
  secondProject?: boolean;
  holdPreflight?: Promise<void>;
  planRequests?: number;
  planFailures?: number;
  postPlanConflict?: boolean;
  lastPlanSignature?: string;
  posts: unknown[];
  unexpected: string[];
};

async function mockApi(page: Page, state: MockState) {
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();
    let body: unknown;
    if (path === "/api/v1/auth/me") body = {
      mode: "anonymous",
      user: { id: state.userId || "author", email: "", display_name: "作者" },
      workspace: { id: state.workspaceId || "workspace", name: "写作工作区", kind: "personal", role: "owner" },
    };
    else if (path === "/api/v1/account/model-provider") body = state.accountDeepReview ? {
      configured: true, revision: 1, base_url: "https://provider.example/v1",
      model: "demo-model", character_review_opt_in_available: true,
    } : {};
    else if (path === "/api/v1/project-catalog") {
      const items = [
        { id: projectId, name: "角色审查项目", description: "", created_at: now,
          active_document_count: 3, latest_run: null },
        ...(state.secondProject ? [{ id: secondProjectId, name: "另一故事项目", description: "",
          created_at: now, active_document_count: 1, latest_run: null }] : []),
      ].filter((item) => !url.searchParams.get("project_id") || item.id === url.searchParams.get("project_id"));
      body = { page: 1, page_size: Number(url.searchParams.get("page_size") || "40"),
        total: items.length, items };
    }
    else if (path === `${root}/documents`) body = documents.map((document) =>
      state.unconfirmFirstDraft && document.id === "draft-1"
        ? { ...document, narrative_context: { ...document.narrative_context, resolution_state: "unresolved" } }
        : document,
    );
    else if (state.secondProject && path === `${secondRoot}/documents`) body = [{
      ...documents[0], id: "canon-other", project_id: secondProjectId,
      name: "另一个故事的正式设定.md",
    }];
    else if (path === `${root}/analysis-runs` && method === "GET") body = [baselineRun, ...(state.extraRuns || [])];
    else if (state.secondProject && path === `${secondRoot}/analysis-runs` && method === "GET") body = [];
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}`) body = baselineRun;
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}/issues`) body = [];
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}/records`) body = { records: [], warnings: [] };
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}/diagnostics`) body = {};
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}/clarifications`) body = [];
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}/provisional-clues`) body = { items: [], truncated: false };
    else if (path === `/api/v1/analysis-runs/${baselineRun.id}/review-clues`) body = { items: [], truncated: false, unavailable_count: 0 };
    else if (path === `${root}/analysis-runs/input-plan` && method === "POST") {
      state.planRequests = (state.planRequests || 0) + 1;
      if (state.holdPreflight) await state.holdPreflight;
      if (state.planFailures) {
        state.planFailures -= 1;
        await route.fulfill({ status: 503, json: { detail: "用稿清单暂时不可用" } });
        return;
      }
      const input = route.request().postDataJSON() as PlanRequestFixture;
      const plan = reviewInputPlanFixture(projectId, input, documents, ["canon-1"], () => "draft_excluded_from_background");
      state.lastPlanSignature = plan.plan_signature;
      body = plan;
    }
    else if (path === `${root}/analysis-runs` && method === "POST") {
      state.posts.push(route.request().postDataJSON());
      await route.fulfill(state.postPlanConflict
        ? { status: 409, json: { detail: { code: "review_input_plan_changed", message: "作品资料已变化，请重新核对本次用稿。" } } }
        : { status: 503, json: { detail: "mocked run submit; request captured" } });
      return;
    }
    else if (path === `${root}/character-baseline-status`) {
      const requestedRunId = url.searchParams.get("baseline_run_id") || "";
      state.statusRequests?.push(requestedRunId);
      if (requestedRunId !== (state.expectedBaselineRunId || baselineRun.id)) {
        state.unexpected.push(`GET ${path}?baseline_run_id=${requestedRunId}`);
        await route.fulfill({ status: 400, json: { detail: "wrong baseline run" } });
        return;
      }
      if ((state.statusFailures || 0) > 0) {
        state.statusFailures = (state.statusFailures || 0) - 1;
        await route.fulfill({ status: 503, json: { detail: "暂时不可用" } });
        return;
      }
      body = {
        total_characters: state.total ?? 142,
        confirmed_trait_count: state.confirmed ?? 3,
        pending_candidate_count: state.pending ?? 206,
        baseline_run_id: state.sourceRun ?? "baseline-current",
        baseline_run_status: "completed",
        model_coverage: state.coverage ?? "full",
        coverage_detail: null,
        readiness: state.emptyReason ? "not_generated" : "ready",
        baseline_empty_reason: state.emptyReason,
        baseline_evidence_checks: state.evidenceChecks,
      };
    }
    else if (path === `${root}/characters` && state.emptyReason) {
      body = { items: [], total: 0, has_more: false, page: 1, page_size: 20, readiness: "not_generated", model_coverage: state.coverage ?? "full", coverage_detail: null, source_run_id: baselineRun.id, baseline_empty_reason: state.emptyReason, baseline_evidence_checks: state.evidenceChecks };
    }
    else {
      state.unexpected.push(`${method} ${path}`);
      await route.fulfill({ status: 404, json: { detail: "unexpected mocked endpoint" } });
      return;
    }
    await route.fulfill({ status: 200, json: body });
  });
}

test("空档案区分没有候选和模型中断，核对或重试由作者选择", async ({ page }) => {
  const state: MockState = { accountDeepReview: true, total: 0, confirmed: 0, pending: 0, emptyReason: "no_candidates", posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/characters`);
  await expect(page.getByRole("heading", { name: "这次没有提取到可确认的角色设定" })).toBeVisible();
  await expect(page.getByRole("button", { name: "查看正式资料" })).toBeVisible();
  await page.getByRole("button", { name: "返回文稿校验", exact: true }).click();
  const review = page.locator(".guidedReviewLaunch");
  await expect(review).toContainText("模型已读完本次资料");
  state.emptyReason = "provider_unavailable";
  state.coverage = "partial";
  await page.reload();
  await expect(review).toContainText("模型服务中途未能完成建档");
  await expect(review).not.toContainText("模型已读完本次资料");
  expect(state.posts).toEqual([]);
  await showReviewFoundations(review, review.getByText("用现有资料重新建档", { exact: true }));
  await review.getByRole("button", { name: "用现有资料重新建档" }).click();
  await expect.poll(() => state.posts.length).toBe(1);
  expect(state.posts[0]).toMatchObject({ mode: "baseline_build", character_review_enabled: true });
  expect(state.unexpected).toEqual([]);
});

test("有建档任务运行时不再次提供付费重试", async ({ page }) => {
  const state: MockState = { total: 0, confirmed: 0, pending: 0, emptyReason: "incomplete",
    extraRuns: [{ ...baselineRun, id: "active-baseline", status: "running" }], posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  await showReviewFoundations(review, review.getByText("查看建档进度", { exact: true }));
  await expect(review.getByRole("button", { name: "查看建档进度" })).toBeVisible();
  await expect(review.getByRole("button", { name: /重新建|建立角色基线/ })).toHaveCount(0);
  expect(state.posts).toEqual([]);
});

test("角色描述的原文依据未核实时可查看正式资料和本次建档记录", async ({ page }) => {
  const state: MockState = { confirmed: 0, pending: 0, total: 0, coverage: "partial", emptyReason: "evidence_unconfirmed",
    evidenceChecks: ["level_supported", "unknown_check", "actor", "actor"], posts: [], unexpected: [] };
  const details = "本次建档未能核实的内容包括描述的是哪位角色、原文是否足以支持长期设定。";
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/characters`);
  const profile = page.locator(".characterPrerequisite");
  await expect(profile.getByRole("heading")).toHaveText("提取到了角色描述，但还未核实原文依据");
  await expect(profile).toContainText(details);
  await expect(profile).not.toContainText(/actor|unknown_check|level_supported/);
  await expect(profile.getByRole("button", { name: "查看正式资料" })).toBeVisible();
  await profile.getByRole("button", { name: "查看本次建档记录" }).click();
  await expect(page).toHaveURL(new RegExp(`/projects/${projectId}/runs/${baselineRun.id}$`));
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  await expect(review).toContainText("提取到了角色描述，但还未核实原文依据");
  await expect(review).toContainText(details);
  await expect(review).not.toContainText(/actor|unknown_check|level_supported/);
  await showReviewFoundations(review, review.getByText("查看本次建档记录", { exact: true }));
  await expect(review.getByRole("button", { name: "查看正式资料" })).toBeVisible();
  await expect(review.getByRole("button", { name: "查看本次建档记录" })).toBeVisible();
  await expect(review.getByRole("button", { name: "用现有资料重新建档" })).toBeEnabled();
  expect(state.posts).toEqual([]);
});

test("角色深度审查由作者逐次勾选，提交只绑定本次确认的基线", async ({ page }) => {
  const state: MockState = { accountDeepReview: true, posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  const deep = review.getByRole("checkbox", { name: /角色深度审查/ });
  const start = review.getByRole("button", { name: /^开始校验/ });
  await review.getByRole("checkbox", { name: /第一章.md/ }).check();
  await expect(deep).not.toBeChecked();
  await start.click();
  await expect.poll(() => state.posts.length).toBe(1);
  expect(state.posts[0]).toEqual({ mode: "draft_review", sensitivity: "balanced", target_document_ids: ["draft-1"],
    expected_review_plan_signature: state.lastPlanSignature });
  await deep.focus();
  await deep.press("Space");
  await expect(deep).toBeChecked();
  await page.reload();
  await expect(deep).not.toBeChecked();
  await deep.check();
  await start.click();
  await expect.poll(() => state.posts.length).toBe(2);
  expect(state.posts[1]).toEqual({
    mode: "draft_review", sensitivity: "balanced", target_document_ids: ["draft-1"],
    character_review_enabled: true, character_baseline_run_id: baselineRun.id,
    expected_review_plan_signature: state.lastPlanSignature,
  });
  // A rejected transport preserves the author's current draft choice; the
  // earlier reload above still proves a fresh visit defaults the opt-in off.
  expect(state.posts).toHaveLength(2);
  expect(state.unexpected).toEqual([]);
});

test("超过百名角色且有待确认候选时仍可选择单章或批量审查，未确认候选不成权威", async ({ page }) => {
  const state: MockState = { posts: [], unexpected: [], statusRequests: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  await expect(review).toContainText("项目级汇总：142 个角色、3 条已确认特征");
  await expect(review.locator(".stagePendingNotice")).toContainText("206 条待确认");
  await expect(review.locator(".stageBaselineSummary")).toHaveAttribute("aria-live", "polite");
  await expect(review.locator(".stagePendingNotice")).toContainText("不会作为正式角色设定参与审查");
  await expect(review).toContainText("未覆盖角色不会获得角色 OOC 判断");
  expect(state.statusRequests).toEqual(["baseline-current"]);
  const visualOutput = process.env.LOREGUARD_GUIDED_REVIEW_SCREENSHOTS_DIR;
  if (visualOutput) {
    await page.screenshot({ path: path.join(visualOutput, "guided-review-desktop.png"), fullPage: true });
    await review.getByRole("button", { name: /^开始校验/ }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(visualOutput, "guided-review-desktop-action.png"), fullPage: true });
    await page.setViewportSize({ width: 375, height: 812 });
    await review.scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(visualOutput, "guided-review-mobile-375.png"), fullPage: true });
    await review.getByRole("button", { name: /^开始校验/ }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: path.join(visualOutput, "guided-review-mobile-375-action.png"), fullPage: true });
    await page.setViewportSize({ width: 1280, height: 720 });
  }
  const start = review.getByRole("button", { name: /^开始校验/ });
  await expect(start).toBeDisabled();
  await review.getByRole("checkbox", { name: /第一章.md/ }).check();
  await expect(start).toBeEnabled();
  await expect(start).toHaveText("开始校验（1 份）");
  await page.reload();
  await expect(review.getByRole("checkbox", { name: /第一章.md/ })).toBeChecked();
  await review.getByRole("checkbox", { name: /第二章.md/ }).check();
  await expect(start).toHaveText("开始校验（2 份）");
  await review.getByRole("checkbox", { name: /第一章.md/ }).uncheck();
  await page.reload();
  await expect(review.getByRole("checkbox", { name: /第一章.md/ })).not.toBeChecked();
  await expect(review.getByRole("checkbox", { name: /第二章.md/ })).toBeChecked();
  await start.click();
  await expect.poll(() => state.posts.length).toBe(1);
  expect(state.posts[0]).toEqual({
    mode: "draft_review",
    sensitivity: "balanced",
    target_document_ids: ["draft-2"],
    expected_review_plan_signature: state.lastPlanSignature,
  });
  expect(state.unexpected).toEqual([]);
});

test("基线读取失败可重试，选稿保留；窄屏下警告和键盘入口可操作", async ({ page }) => {
  const state: MockState = { posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  await expect(review.getByRole("checkbox", { name: /第一章.md/ })).toBeVisible();
  await review.getByRole("checkbox", { name: /第一章.md/ }).check();
  state.statusFailures = 1;
  await page.reload();
  const statusError = review.locator(".reviewFoundations [role=alert]");
  await showReviewFoundations(review, statusError);
  await expect(statusError).toContainText("无法读取角色基线汇总");
  await expect(review).toContainText("正式背景已确认，但角色基线尚未达到完整可核对状态");
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeEnabled();
  const retry = review.getByRole("button", { name: "重试读取基线状态" });
  await retry.focus();
  await retry.press("Enter");
  await expect(review.getByRole("checkbox", { name: /第一章.md/ })).toBeChecked();
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeEnabled();
  await page.setViewportSize({ width: 375, height: 812 });
  await showReviewFoundations(review, review.locator(".stagePendingNotice"));
  await expect(review.locator(".stagePendingNotice")).toBeVisible();
  await expect(review.getByRole("button", { name: "核对待确认候选" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(state.unexpected).toEqual([]);
});

test("零已确认特征或过期基线不能声称 OOC 就绪，但正式背景仍支持有限审查", async ({ page }) => {
  const state: MockState = { confirmed: 0, pending: 206, posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  await expect(review).toContainText("项目级角色档案中暂无已确认特征");
  await expect(review).toContainText("未覆盖角色不会被判为“通过”");
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeDisabled();
  await review.getByRole("checkbox", { name: /第一章.md/ }).check();
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeEnabled();
  state.confirmed = 3;
  state.sourceRun = "older-run";
  await page.reload();
  await expect(review).toContainText("无法核实这份汇总来自当前角色建档，不能据此开启角色深审");
  await expect(review).toContainText("正式背景已确认，但角色基线尚未达到完整可核对状态");
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeEnabled();
  expect(state.posts).toEqual([]);
  expect(state.unexpected).toEqual([]);
});

test("恢复的选稿必须仍是当前已确认草稿；失效后再次确认不会自动重选", async ({ page }) => {
  const state: MockState = { posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  const first = review.getByRole("checkbox", { name: /第一章.md/ });
  await expect(first).toBeVisible();
  await first.check();
  state.unconfirmFirstDraft = true;
  await page.reload();
  await expect(first).toHaveCount(0);
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeDisabled();
  state.unconfirmFirstDraft = false;
  await page.reload();
  await expect(first).toBeVisible();
  await expect(first).not.toBeChecked();
  expect(state.unexpected).toEqual([]);
});

test("同一标签页切换用户或工作区不会继承另一身份的选稿", async ({ page }) => {
  const state: MockState = { posts: [], unexpected: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const first = page.locator(".guidedReviewLaunch").getByRole("checkbox", { name: /第一章.md/ });
  await expect(first).toBeVisible();
  await first.check();
  state.userId = "different-author";
  await page.reload();
  await expect(first).toBeVisible();
  await expect(first).not.toBeChecked();
  state.userId = "author";
  state.workspaceId = "different-workspace";
  await page.reload();
  await expect(first).toBeVisible();
  await expect(first).not.toBeChecked();
  state.workspaceId = "workspace";
  await page.reload();
  await expect(first).toBeChecked();
  expect(state.unexpected).toEqual([]);
});

test("旧资料的基线晚完成，也不会盖过当前冻结资料的基线", async ({ page }) => {
  const staleLateRun = {
    ...baselineRun,
    id: "stale-late-run",
    created_at: "2026-09-25T10:00:00Z",
    completed_at: "2026-09-26T03:00:00Z",
    input_documents: [{ ...baselineRun.input_documents[0], document_version: 0 }],
  };
  const state: MockState = { posts: [], unexpected: [], statusRequests: [], extraRuns: [staleLateRun] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  await expect(page.locator(".guidedReviewLaunch")).toContainText("当前角色基线可用于新稿审查");
  expect(state.statusRequests).toEqual(["baseline-current"]);
  expect(state.unexpected).toEqual([]);
});

test("角色确认在预览后失效时，原签名不可启动；重新核对保留选稿", async ({ page }) => {
  const state: MockState = { accountDeepReview: true, posts: [], unexpected: [], statusRequests: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  const first = review.getByRole("checkbox", { name: /第一章.md/ });
  const start = review.getByRole("button", { name: /^开始校验/ });
  await first.check();
  await expect(start).toBeEnabled();
  state.confirmed = 0;
  state.postPlanConflict = true;
  await start.click();
  await expect(review.getByRole("alert").last()).toContainText("本次没有启动");
  await expect(start).toBeDisabled();
  expect(state.posts).toHaveLength(1);
  expect(state.posts[0]).toMatchObject({ expected_review_plan_signature: state.lastPlanSignature });
  state.postPlanConflict = false;
  await review.getByRole("button", { name: "刷新用稿并重新核对" }).click();
  await expect(first).toBeChecked();
  await expect(start).toBeEnabled();
  expect(state.posts).toHaveLength(1);
  expect(state.unexpected).toEqual([]);
});

test("用稿预览断线时保留选稿、不提交任务，并可重新读取", async ({ page }) => {
  const state: MockState = { planFailures: 1, posts: [], unexpected: [], statusRequests: [] };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  const first = review.getByRole("checkbox", { name: /第一章.md/ });
  const start = review.getByRole("button", { name: /^开始校验/ });
  await first.check();
  await expect(review.getByRole("alert").last()).toBeVisible();
  await expect(first).toBeChecked();
  await expect(start).toBeDisabled();
  expect(state.posts).toEqual([]);
  await review.getByRole("button", { name: "重试核对用稿" }).click();
  await expect(first).toBeChecked();
  await expect(start).toBeEnabled();
  expect(state.planRequests).toBe(2);
  expect(state.posts).toEqual([]);
  expect(state.unexpected).toEqual([]);
});

test("用稿预览未返回就切换项目时，旧请求不能提交或锁住新项目", async ({ page }) => {
  let releasePreflight!: () => void;
  const holdPreflight = new Promise<void>((resolve) => { releasePreflight = resolve; });
  const state: MockState = {
    posts: [], unexpected: [], statusRequests: [], secondProject: true, holdPreflight,
  };
  await mockApi(page, state);
  await page.goto(`/app/projects/${projectId}/check`);
  const review = page.locator(".guidedReviewLaunch");
  await expect(review.getByRole("checkbox", { name: /第一章.md/ })).toBeVisible();
  await review.getByRole("checkbox", { name: /第一章.md/ }).check();
  await expect(review.getByRole("button", { name: /^开始校验/ })).toBeDisabled();
  await expect.poll(() => state.planRequests).toBe(1);

  // Same-view route switch reuses the React workspace instead of reloading it.
  await page.evaluate((nextProjectId) => {
    const previous = window.history.state || {};
    const previousIndex = Number(previous.__loreguardHistoryIndex || 0);
    window.history.pushState(
      { ...previous, __loreguardHistoryIndex: previousIndex + 1 },
      "",
      `/app/projects/${nextProjectId}/check`,
    );
    window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
  }, secondProjectId);
  await expect(page).toHaveURL(new RegExp(`/app/projects/${secondProjectId}/check$`));
  await showReviewFoundations(review, review.getByText("建立角色基线", { exact: true }));
  const newBaselineButton = review.getByRole("button", { name: "建立角色基线", exact: true });
  await expect(newBaselineButton).toBeEnabled();
  releasePreflight();
  await expect(newBaselineButton).toBeEnabled();
  expect(state.posts).toEqual([]);
  expect(state.unexpected).toEqual([]);
});
