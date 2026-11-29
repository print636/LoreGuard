
import test from "node:test";
import assert from "node:assert/strict";
import { ApiError } from "../src/api/client.ts";
import { productRouteFromPath } from "../src/routing.ts";
import {
  FeedbackPayloadError,
  classifyFeedbackReadError,
  feedbackReadRouteMatches,
  feedbackReadScopeKey,
  isFeedbackReadScopeCurrent,
  parseFeedbackHistoryPayload,
  readIssueFeedback,
} from "../src/features/feedback/feedbackReadRecovery.ts";

const issue = "issue / A";
const feedback = { id: "op-1", label: "accepted", comment: "已看过原文", created_at: "2026-11-29T03:00:00Z" };
const envelope = (latest) => ({ issue_id: issue, latest, history: latest ? [latest] : [] });
const httpError = (status) => new ApiError("test", { status, statusText: "" });

test("authorized empty feedback is a distinct, explicitly successful history", () => {
  assert.deepEqual(parseFeedbackHistoryPayload(issue, envelope(null)), { latest: null });
  assert.deepEqual(parseFeedbackHistoryPayload(issue, envelope(feedback)), { latest: feedback });
});

test("malformed or mismatched feedback cannot become an unread or empty history", () => {
  const cases = [
    null, [], {}, { latest: null }, { latest: undefined }, { latest: {} },
    { ...envelope(null), issue_id: "other" },
    { issue_id: issue, latest: null },
    { ...envelope(null), history: [feedback] },
    { ...envelope(feedback), history: [{ ...feedback, label: "resolved" }] },
    envelope({ ...feedback, label: "unknown" }),
  ];
  for (const body of cases) {
    assert.throws(() => parseFeedbackHistoryPayload(issue, body), error => {
      assert.ok(error instanceof FeedbackPayloadError);
      assert.deepEqual(classifyFeedbackReadError(error), { disposition: "fatal" });
      return true;
    });
  }
});

test("only explicit 5xx and marked network transport are recoverable; a scoped denial fails closed", () => {
  for (const status of [401, 403, 404, 422, 429, 200]) {
    assert.deepEqual(classifyFeedbackReadError(httpError(status)), { disposition: "fatal" });
  }
  for (const status of [500, 502, 503, 599]) {
    assert.deepEqual(classifyFeedbackReadError(httpError(status)), { disposition: "degrade", reason: "server" });
  }
  assert.deepEqual(classifyFeedbackReadError(new TypeError("unrelated programming error")), { disposition: "fatal" });
  assert.deepEqual(classifyFeedbackReadError(new DOMException("obsolete scope", "AbortError")), { disposition: "aborted" });
});

test("scope matching rejects every stale account, workspace, project, run, epoch and read generation", () => {
  const scope = { userId: "author", workspaceId: "workspace", projectId: "project", runId: "run", epoch: 5, generation: 6 };
  const key = feedbackReadScopeKey(scope);
  assert.equal(isFeedbackReadScopeCurrent(key, feedbackReadScopeKey({ ...scope })), true);
  assert.equal(isFeedbackReadScopeCurrent(key, null), false);
  for (const [field, value] of Object.entries(scope)) {
    const replaced = typeof value === "string" ? "different" : value + 1;
    assert.equal(isFeedbackReadScopeCurrent(key, feedbackReadScopeKey({ ...scope, [field]: replaced })), false, field);
  }
});

test("pending feedback cannot follow a project alias or legacy route after leaving its report", () => {
  const scope = { projectId: "p", runId: "r" };
  const matches = (path, initial = null) =>
    feedbackReadRouteMatches(scope, productRouteFromPath(path), path, initial);
  for (const path of ["/app", "/app/settings/account", "/report", "/revision", "/check",
    "/app/projects/other/report", "/app/projects/p/runs/other/report",
    "/app/projects/p/check", "/app/projects/p/documents", "/app/projects/p/report"]) {
    assert.equal(matches(path), false, path);
  }
  for (const path of ["/app/projects/p/runs/r/report", "/app/projects/p/runs/r/visuals", "/app/projects/p/runs/r"]) {
    assert.equal(matches(path), true, path);
  }
  assert.equal(matches("/app/projects/p/report", "/app/projects/p/report"), true);
  assert.equal(matches("/app/projects/p/documents", "/app/projects/p/report"), false);
});

test("feedback GET is bound to its path and signal, separates network from invalid JSON, and does not dispatch a stale 401", async (ctx) => {
  const previousFetch = globalThis.fetch;
  const previousWindow = globalThis.window;
  ctx.after(() => { globalThis.fetch = previousFetch; globalThis.window = previousWindow; });
  let expiryEvents = 0;
  globalThis.window = { dispatchEvent: () => { expiryEvents++; } };
  const signal = new AbortController().signal;
  let result = new Response(JSON.stringify(envelope(null)));
  globalThis.fetch = async (url, init) => {
    assert.equal(url, "/api/v1/issues/issue%20%2F%20A/feedback");
    assert.equal(init.method, "GET");
    assert.equal(init.credentials, "include");
    assert.equal(init.signal, signal);
    if (result instanceof Error) throw result;
    return result;
  };
  assert.deepEqual(await readIssueFeedback(issue, signal), { latest: null });
  result = new TypeError("Failed to fetch");
  await assert.rejects(readIssueFeedback(issue, signal), err => {
    assert.deepEqual(classifyFeedbackReadError(err), { disposition: "degrade", reason: "network" });
    return true;
  });
  result = new Response("<html>invalid success</html>");
  await assert.rejects(readIssueFeedback(issue, signal), err => {
    assert.deepEqual(classifyFeedbackReadError(err), { disposition: "fatal" });
    return true;
  });
  for (const status of [401, 403, 404]) {
    result = new Response(null, { status });
    await assert.rejects(readIssueFeedback(issue, signal), err => err instanceof ApiError && err.status === status);
  }
  assert.equal(expiryEvents, 0, "only the active report owner can dispatch expiry after matching its scope");
});
