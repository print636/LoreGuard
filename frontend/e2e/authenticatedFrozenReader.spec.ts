import { execFileSync } from "node:child_process";
import { createHash, randomBytes, randomUUID } from "node:crypto";
import { mkdtempSync, rmdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page, type Response } from "@playwright/test";

const root = fileURLToPath(new URL("../../", import.meta.url)).replace(/\/$/, "");
const parentProject = "loreguard-e2e";
const boundAddress = "127.0.0.1:49183";
const origin = "http://" + boundAddress;
const services = ["migrate", "api", "worker", "web", "postgres", "redis"] as const;
const modelFlags = [
  "ENABLE_MODEL_EXTRACTION", "ENABLE_CHARACTER_CONSISTENCY", "ENABLE_EMBEDDINGS",
  "ENABLE_ISSUE_EVIDENCE_REVIEW", "ENABLE_EVIDENCE_INVESTIGATOR", "ENABLE_REVIEW_AGENT",
];
type Service = typeof services[number];
type Scope = {name: string; external?: boolean; internal?: boolean};
type PlanService = {
  image: string;
  ports?: {target: number; host_ip: string; published: string; protocol: string}[];
  networks: Record<string, unknown>;
  volumes?: {type: string; source: string; target: string}[];
  environment?: Record<string, string>;
  profiles?: string[];
  container_name?: string;
  privileged?: boolean;
  network_mode?: string;
  tmpfs?: string[];
};
type Plan = {
  name: string;
  services: Record<Service | "prometheus", PlanService>;
  networks: Record<string, Scope>;
  volumes: Record<string, Scope>;
};

function requireGate(pass: unknown, stage: string): asserts pass {
  if (!pass) throw new Error("authenticated browser E2E isolation failed: " + stage);
}
function sorted(values: readonly string[]) {
  return [...values].sort().join(",");
}

async function withAuthenticatedStack(run: (address: string) => Promise<void>): Promise<void> {
  const project = "loreguard-e2e-auth-reader-" + randomBytes(8).toString("hex");
  const scratch = mkdtempSync(join(tmpdir(), "loreguard-e2e-reader-"));
  const secret = randomBytes(32).toString("hex");
  // No host Docker context, .env, model credentials, or extra Compose flags are inherited.
  const env = {
    PATH: process.env.PATH ?? "", HOME: scratch, LANG: "C", LC_ALL: "C",
    LOREGUARD_READER_E2E_SECRET: secret,
  };
  function docker(stage: string, args: string[], timeout = 8_000): string {
    try {
      return execFileSync("docker", ["--config", scratch, "--host", "unix:///var/run/docker.sock", ...args], {
        cwd: root, env, timeout, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"],
        maxBuffer: 1024 * 1024,
      }).trim();
    } catch {
      // Docker output can contain rendered temporary auth data. Never forward it.
      throw new Error("authenticated browser E2E Docker stage failed: " + stage);
    }
  }
  function compose(name: string, stage: string, args: string[], timeout?: number): string {
    const files = ["-f", "docker-compose.yml", "-f", "docker-compose.e2e.yml"];
    if (name === project) files.push("-f", "docker-compose.e2e-reader.yml");
    return docker(stage, [
      "compose", "--project-name", name, "--env-file", "tests/system/compose.env", ...files, ...args,
    ], timeout);
  }
  function childIsEmpty(): boolean {
    const filter = "label=com.docker.compose.project=" + project;
    return [
      ["ps", "-aq", "--filter", filter], ["volume", "ls", "-q", "--filter", filter],
      ["network", "ls", "-q", "--filter", filter],
      ["ps", "-aq", "--filter", "name=" + project + "-"],
      ["volume", "ls", "-q", "--filter", "name=" + project + "_"],
      ["network", "ls", "-q", "--filter", "name=" + project + "_"],
    ].map(args => docker("check child-owned resources", args)).every(result => !result);
  }
  function container(name: string, service: Service) {
    const id = compose(name, "find service " + service, ["ps", "-aq", service]);
    requireGate(/^[a-f0-9]{12,64}$/.test(id), "unique container " + service);
    const fields = docker("read scoped container " + service, ["container", "inspect", "--format", [
      "{{.Image}}", '{{index .Config.Labels "com.docker.compose.project"}}',
      '{{index .Config.Labels "com.docker.compose.service"}}',
      '{{index .Config.Labels "com.docker.compose.oneoff"}}',
      "{{.State.Status}}", "{{.State.ExitCode}}",
      '{{index .Config.Labels "com.docker.compose.project.working_dir"}}',
    ].join("|"), id]).split("|");
    requireGate(
      /^sha256:[a-f0-9]{64}$/.test(fields[0]) && fields[1] === name &&
      fields[2] === service && fields[3]?.toLowerCase() === "false" && fields[6] === root,
      "container source identity " + service,
    );
    return {image: fields[0], state: fields[4], exit: fields[5]};
  }

  let created = false;
  try {
    requireGate(childIsEmpty(), "fresh child project");
    const plan = JSON.parse(compose(project, "render isolated plan", ["config", "--format", "json"])) as Plan;
    requireGate(plan.name === project &&
      sorted(Object.keys(plan.services).filter(key => key !== "prometheus")) === sorted(services) &&
      (!plan.services.prometheus || plan.services.prometheus.profiles?.includes("observability")),
      "isolated service list");
    requireGate(
      sorted(Object.keys(plan.networks)) === "default,reader_ingress" &&
      Object.entries(plan.networks).every(([key, net]) => net.name === project + "_" + key && !net.external) &&
      plan.networks.default.internal === true && !plan.networks.reader_ingress.internal &&
      sorted(Object.keys(plan.volumes)) === "account_model_keys,postgres_data" &&
      Object.entries(plan.volumes).every(([key, volume]) => volume.name === project + "_" + key && !volume.external),
      "isolated networks and scratch volumes",
    );
    const serviceVolumes = {
      migrate: "", api: "account_model_keys:/app/data/account-model-keys",
      worker: "account_model_keys:/app/data/account-model-keys", web: "",
      postgres: "postgres_data:/var/lib/postgresql/data", redis: "",
    };
    const parentImages = new Map<Service, string>();
    for (const service of services) {
      const current = plan.services[service];
      const ports = current.ports ?? [];
      const networks = sorted(Object.keys(current.networks ?? {}));
      requireGate(
        !current.container_name && !current.privileged && !current.network_mode &&
        networks === (service === "web" ? "default,reader_ingress" : "default") &&
        (current.volumes ?? []).every((volume) => volume.type === "volume") &&
        sorted((current.volumes ?? []).map(volume => volume.source + ":" + volume.target)) === serviceVolumes[service] &&
        sorted(current.tmpfs ?? []) === (service === "redis" ? "/data" : ""),
        "ports/networks/mounts for " + service,
      );
      requireGate(service === "web"
        ? ports.length === 1 && ports[0].host_ip === "127.0.0.1" &&
          ports[0].target === 80 && String(ports[0].published) === "49183" && ports[0].protocol === "tcp"
        : ports.length === 0, "single loopback binding");
      const parent = container(parentProject, service);
      requireGate(service === "migrate" ? parent.state === "exited" && parent.exit === "0" : parent.state === "running",
        "ready original CI service " + service);
      requireGate(docker("read local image identity", ["image", "inspect", "--format", "{{.Id}}", current.image]) === parent.image,
        "reuse exact already-built CI image " + service);
      parentImages.set(service, parent.image);
    }
    for (const service of ["api", "worker"] as const) {
      const e = plan.services[service].environment;
      requireGate(e && e.DEPLOYMENT_ENVIRONMENT === "local" && e.AUTH_MODE === "required" &&
        e.AUTH_SECRET_KEY === secret && e.AUTH_COOKIE_SECURE === "false" &&
        e.AUTH_COOKIE_SAMESITE === "lax" && e.CORS_ALLOWED_ORIGINS === origin &&
        e.DATABASE_URL === "postgresql+psycopg://loreguard:loreguard@postgres:5432/loreguard" &&
        e.REDIS_URL === "redis://redis:6379/0" &&
        e.OPENAI_BASE_URL === "http://127.0.0.1:1/v1" &&
        ["OPENAI_API_KEY", "ACCOUNT_MODEL_KEYRING_JSON", "ACCOUNT_MODEL_KEYRING_FILE",
          "EMBEDDING_API_KEY", "EMBEDDING_BASE_URL"].every(key => e[key] === "") &&
        modelFlags.every(flag => e[flag] === "false"), "auth/model boundary for " + service);
    }

    // Cleanup is required even if create leaves only a subset of our child resources.
    created = true;
    compose(project, "create child without starting", ["create", "--no-build", "--pull", "never", ...services], 30_000);
    for (const service of services) {
      const child = container(project, service);
      requireGate(child.image === parentImages.get(service) && child.state === "created", "pre-start image " + service);
    }
    requireGate(docker("check backend network isolation",
      ["network", "inspect", "--format", "{{.Internal}}", project + "_default"]) === "true",
      "backend network is internal");
    compose(project, "start only verified child", ["up", "--detach", "--no-build", "--pull", "never", "--no-recreate", ...services], 90_000);
    for (const service of services) {
      const child = container(project, service);
      requireGate(child.image === parentImages.get(service) &&
        (service === "migrate" ? child.state === "exited" && child.exit === "0" : child.state === "running"),
        "running child image " + service);
    }
    requireGate(compose(project, "read child ingress", ["port", "web", "80"]) === boundAddress,
      "verified localhost ingress");
    await expect.poll(async () => {
      try {
        return (await fetch(origin + "/health", {redirect: "error", signal: AbortSignal.timeout(2_000)})).status;
      } catch {
        return 0;
      }
    }, {timeout: 12_000}).toBe(200);
    await run(origin);
  } finally {
    try {
      if (created) {
        compose(project, "remove only child containers and scratch volumes", ["down", "--volumes"], 25_000);
        requireGate(childIsEmpty(), "child fully removed");
      }
    } finally {
      rmdirSync(scratch);
    }
  }
}

// The anonymous suite remains unchanged. This child stack can start only in
// the existing hosted system-e2e job, never in a normal desktop Playwright run.
test.use({trace: "off", screenshot: "off", video: "off", serviceWorkers: "block"});
test("signed ordinary author reads both v1 sources in one real browser session", async ({page, context}) => {
  test.skip(process.env.GITHUB_ACTIONS !== "true" || process.env.RUNNER_OS !== "Linux" ||
    process.env.GITHUB_REPOSITORY !== "print636/LoreGuard" || process.env.GITHUB_JOB !== "system-e2e" ||
    process.env.LOREGUARD_E2E_COMPOSE_PROJECT !== parentProject, "only the existing isolated system-e2e CI job");
  test.setTimeout(210_000);
  await withAuthenticatedStack(async address => {
    let foreign = 0;
    let submissions = 0;
    await context.route("**/*", route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== address) {
        foreign += 1;
        return route.abort();
      }
      if (request.method() === "POST" && /^\/api\/v1\/projects\/[^/]+\/analysis-runs$/.test(url.pathname)) {
        submissions += 1;
      }
      return route.continue();
    });
    try {
      await exerciseFrozenReader(page, address);
      expect(foreign, "browser requests outside the verified child origin").toBe(0);
      expect(submissions, "ordinary review submissions in the browser").toBe(1);
    } finally {
      await page.close();
    }
  });
  console.log("P69 authenticated Chromium: one signed rule run and both frozen reader sources verified");
});

type FrozenFixtureDoc = { id: string; version: number; active: boolean; content: string; superseded_document_ids: string[] };
type FrozenFixtureBinding = { document_id: string; document_version: number; batch_role: string };
type FrozenFixtureIssue = {
  id: string;
  report_class: string;
  category: string;
  evidence: Array<{ document_id: string; document_name: string; line_start: number; line_end: number; text: string }>;
};
type FrozenFixtureRun = {
  id: string; project_id: string; status: string; input_snapshot_available: boolean;
  prompt_tokens: number; completion_tokens: number; input_documents: FrozenFixtureBinding[];
  review_batch: { character_review_enabled?: boolean };
};

async function exerciseFrozenReader(page: Page, origin: string): Promise<void> {
  const waitFor = (method: string, pathname: string) => page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === origin && url.pathname === pathname && response.request().method() === method;
  });
  async function api<T>(path: string, status: number, body?: unknown): Promise<T> {
    const reply = await page.evaluate(async ({ expectedOrigin, path, body }) => {
      if (location.origin !== expectedOrigin || new URL(path, location.origin).origin !== expectedOrigin) {
        throw new Error("unexpected browser fixture origin");
      }
      const headers = new Headers();
      if (body !== undefined) {
        const part = document.cookie.split(/;\s*/).find(item => item.startsWith("loreguard_csrf="));
        if (!part) throw new Error("the browser did not receive a CSRF cookie");
        headers.set("Content-Type", "application/json");
        headers.set("X-CSRF-Token", decodeURIComponent(part.slice("loreguard_csrf=".length)));
      }
      const response = await fetch(path, {
        method: body === undefined ? "GET" : "POST", credentials: "same-origin", redirect: "error",
        cache: "no-store", headers, body: body === undefined ? undefined : JSON.stringify(body),
      });
      return {
        status: response.status, origin: new URL(response.url).origin,
        data: response.ok ? await response.json() as unknown : null,
      };
    }, { expectedOrigin: origin, path, body });
    expect(reply.origin).toBe(origin);
    expect(reply.status).toBe(status);
    return reply.data as T;
  }

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(origin + "/register?returnTo=%2Fapp");
  await expect(page.getByRole("heading", { name: "创建账户", exact: true })).toBeVisible();
  await api<null>("/api/v1/auth/me", 401);
  const email = "frozen-" + randomUUID() + "@example.invalid";
  const password = "Fixture-" + randomBytes(18).toString("hex");
  const form = page.locator("#auth-form");
  await form.getByLabel("显示名称", { exact: true }).fill("独立冻结阅读验收");
  await form.getByLabel("邮箱", { exact: true }).fill(email);
  try {
    await form.getByLabel("密码", { exact: true }).fill(password);
    await form.getByLabel("确认密码", { exact: true }).fill(password);
  } catch {
    throw new Error("could not enter the temporary fixture password");
  }
  const [signup] = await Promise.all([
    waitFor("POST", "/api/v1/auth/register"),
    form.getByRole("button", { name: "创建账户", exact: true }).click(),
  ]);
  expect(signup.status()).toBe(201);
  await expect(page).toHaveURL(origin + "/app");
  const cookie = (await page.context().cookies(origin))
    .find(item => item.name === "loreguard_session" && item.httpOnly);
  if (!cookie?.value) throw new Error("the browser did not receive an HttpOnly author session");
  const cookieValue = cookie.value;

  async function assertAuthorRequest(response: Response, csrf = false) {
    const headers = await response.request().allHeaders();
    const sent = headers.cookie?.split(/;\s*/).find(item => item.startsWith("loreguard_session="));
    if (sent !== "loreguard_session=" + cookieValue || (csrf && !headers["x-csrf-token"])) {
      throw new Error("request did not carry the original author session and required CSRF");
    }
  }

  const identity = await api<{
    mode: string; user: { email: string }; workspace: { kind: string; role: string };
  }>("/api/v1/auth/me", 200);
  expect(identity.mode).toBe("required");
  expect(identity.user.email === email).toBe(true);
  expect(identity.workspace).toMatchObject({ kind: "personal", role: "owner" });
  const project = await api<{ id: string }>("/api/v1/projects", 201, {
    name: "独立双侧冻结校验-" + randomUUID(),
  });
  const projectPath = "/api/v1/projects/" + encodeURIComponent(project.id);
  const chapter = (name: string, content: string, publication: "draft" | "published", replacement?: string) =>
    api<FrozenFixtureDoc>(projectPath + "/documents/text", 201, {
      name, content, replace_document_id: replacement, document_role: "chapter",
      narrative_context: {
        resolution_state: "confirmed", publication_status: publication, scope: { timeline_key: "main" },
      },
    });

  const nameA = "sand-gauge-day-watch.md", nameB = "sand-gauge-night-watch.md";
  const lineA = "@fact subject=浮砂仪 predicate=套筒材质 value=青石";
  const lineB = "@fact subject=浮砂仪 predicate=套筒材质 value=赤陶";
  const bodyA = "日班翻开一页新记录。\n" + lineA;
  const bodyB = "夜班把笔记留在档案室。\n\n" + lineB;
  const history = await chapter("sand-gauge-prior-watch.md", "旧日的巡检册仍压在门房桌边。", "published");
  const a = await chapter(nameA, bodyA, "draft");
  const b = await chapter(nameB, bodyB, "draft");
  const launch = projectPath + "/analysis-runs";
  const intent = { mode: "draft_review", target_document_ids: [a.id, b.id] };
  const [planHttp, plan] = await Promise.all([
    waitFor("POST", launch + "/input-plan"),
    api<{ plan_signature: string; targets: FrozenFixtureBinding[]; backgrounds: FrozenFixtureBinding[] }>(
      launch + "/input-plan", 200, intent,
    ),
  ]);
  await assertAuthorRequest(planHttp, true);
  expect(plan.plan_signature.length > 0).toBe(true);
  expect(plan.targets.map(row => [row.document_id, row.document_version]).sort()).toEqual(
    [[a.id, 1], [b.id, 1]].sort(),
  );
  expect(plan.backgrounds.map(row => [row.document_id, row.document_version])).toEqual([[history.id, 1]]);

  const [startHttp, accepted] = await Promise.all([
    waitFor("POST", launch),
    api<{ id: string }>(launch, 202, { ...intent, expected_review_plan_signature: plan.plan_signature }),
  ]);
  await assertAuthorRequest(startHttp, true);
  const runPath = "/api/v1/analysis-runs/" + encodeURIComponent(accepted.id);
  await expect.poll(async () => (await api<FrozenFixtureRun>(runPath, 200)).status, {
    intervals: [300, 600, 1_000], timeout: 45_000,
  }).not.toMatch(/^(queued|running)$/);
  const report = await api<FrozenFixtureRun>(runPath, 200);
  expect(report).toMatchObject({
    id: accepted.id, project_id: project.id, status: "completed", input_snapshot_available: true,
    prompt_tokens: 0, completion_tokens: 0,
  });
  expect(report.review_batch.character_review_enabled ?? false).toBe(false);
  const diagnostics = await api<{
    model: { enabled: boolean }; character_consistency: { enabled: boolean; outcome: string };
  }>(runPath + "/diagnostics", 200);
  expect(diagnostics.model.enabled).toBe(false);
  expect(diagnostics.character_consistency).toMatchObject({ enabled: false, outcome: "disabled" });
  expect(report.input_documents.map(row =>
    [row.document_id, row.document_version, row.batch_role]).sort()).toEqual(
    [[history.id, 1, "background"], [a.id, 1, "target"], [b.id, 1, "target"]].sort(),
  );

  const nowText = "这份现稿已经改过。\n" + lineB;
  const current = await chapter(nameA, nowText, "draft", a.id);
  expect(current).toMatchObject({ version: 2, active: true, content: nowText, superseded_document_ids: [a.id] });
  expect(current.id).not.toBe(a.id);

  const issues = await api<FrozenFixtureIssue[]>(runPath + "/issues", 200);
  expect(issues).toHaveLength(1);
  const issue = issues[0];
  expect(issue).toMatchObject({ report_class: "formal", category: "fact_conflict" });
  const sides = new Map([
    [a.id, { name: nameA, text: bodyA, line: 2, quote: lineA }],
    [b.id, { name: nameB, text: bodyB, line: 3, quote: lineB }],
  ]);
  expect(issue.evidence.map(item => item.document_id).sort()).toEqual([a.id, b.id].sort());
  const reportUrl = origin + "/app/projects/" + encodeURIComponent(project.id) + "/runs/" +
    encodeURIComponent(accepted.id) + "/report?" +
    new URLSearchParams({ category: "all", status: "all", issue: issue.id }).toString();
  await page.goto(reportUrl);
  const card = page.locator('[id="issue-' + issue.id + '"]');
  await expect(card).toBeVisible();
  const sourceRows = card.locator(".storyIssueSources > div");
  await expect(sourceRows).toHaveCount(2);
  const readerPath = runPath + "/evidence-preview";
  const seen: string[] = [];
  const countReader = (response: Response) => {
    const url = new URL(response.url());
    if (url.pathname === readerPath) seen.push(response.request().method() + " " + url.origin);
  };
  page.on("response", countReader);
  try {
    for (const [index, citation] of issue.evidence.entries()) {
      const expected = sides.get(citation.document_id)!;
      expect(citation).toMatchObject({
        document_name: expected.name, line_start: expected.line, line_end: expected.line, text: expected.quote,
      });
      const row = sourceRows.filter({ has: page.getByText("依据 " + (index + 1) + " · " + expected.name, { exact: true }) });
      const trigger = row.getByRole("button", { name: "查看分析时原文", exact: true });
      const [wire] = await Promise.all([waitFor("GET", readerPath), trigger.click()]);
      await assertAuthorRequest(wire);
      expect(wire.status()).toBe(200);
      expect(wire.headers()["cache-control"]).toBe("no-store");
      expect(new URL(wire.url()).searchParams.toString()).toBe(new URLSearchParams({
        kind: "issue", item_id: issue.id, evidence_index: String(index), limit: "120",
      }).toString());
      const wireData = await wire.json();
      expect(wireData).toMatchObject({
        run: { id: accepted.id, project_id: project.id },
        reference: { kind: "issue", item_id: issue.id, evidence_index: index, ...citation },
        source: {
          availability: "full_context", provenance: "run_input", source_run_id: accepted.id, document_version: 1,
          content_sha256: createHash("sha256").update(expected.text, "utf8").digest("hex"),
        },
        lines: expected.text.split("\n").map((text, i) => ({
          line_number: i + 1, text, is_evidence: i + 1 === expected.line,
        })),
      });

      const dialog = page.getByRole("dialog", { name: "分析时原文", exact: true });
      await expect(dialog.getByText(expected.name, { exact: true })).toBeVisible();
      await expect(dialog.getByText("冻结版本 v1", { exact: true })).toBeVisible();
      await expect(dialog.getByText("本次分析的冻结输入", { exact: true })).toBeVisible();
      const lines = dialog.locator(".evidenceReaderLines");
      await expect(lines.locator("li > p")).toHaveText(expected.text.split("\n"));
      await expect(lines.locator('li[data-evidence-line="' + expected.line + '"].referenced > p'))
        .toHaveText(expected.quote);
      const close = dialog.getByRole("button", { name: "关闭阅读面板", exact: true });
      if (index === 0) await page.keyboard.press("Escape");
      else await close.click();
      await expect(dialog).toHaveCount(0);
      await expect(trigger).toBeFocused();
    }
    expect(seen).toEqual(["GET " + origin, "GET " + origin]);
  } finally {
    page.off("response", countReader);
  }
  const last = (await page.context().cookies(origin)).find(item => item.name === "loreguard_session");
  if (last?.value !== cookieValue) throw new Error("the browser session changed during the fixture");
}
