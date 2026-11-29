import { ApiError, apiUrl } from "../../api/client.ts";

export type FeedbackRecord = {
  id: string;
  label: "accepted" | "false_positive" | "resolved";
  comment: string;
  created_at: string;
};

export type FeedbackHistoryValue = {
  latest: FeedbackRecord | null;
};

export type FeedbackReadDisposition =
  | { disposition: "degrade"; reason: "server" | "network" }
  | { disposition: "fatal" }
  | { disposition: "aborted" };

export type FeedbackReadScopeParts = {
  userId: string;
  workspaceId: string;
  projectId: string;
  runId: string;
  epoch: number;
  generation: number;
};

const labels = new Set(["accepted", "false_positive", "resolved"]);

export class FeedbackPayloadError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "FeedbackPayloadError";
  }
}

function isObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function parseFeedbackRecord(value: unknown): FeedbackRecord {
  if (!isObject(value)) throw new FeedbackPayloadError("反馈记录格式不完整");
  if (
    typeof value.id !== "string" || !value.id ||
    typeof value.label !== "string" || !labels.has(value.label) ||
    typeof value.comment !== "string" ||
    typeof value.created_at !== "string" || !value.created_at
  ) {
    throw new FeedbackPayloadError("反馈记录格式不完整");
  }
  return {
    id: value.id,
    label: value.label as FeedbackRecord["label"],
    comment: value.comment,
    created_at: value.created_at,
  };
}

/** A successful response must identify the same authorized issue. */
export function parseFeedbackHistoryPayload(
  issueId: string,
  payload: unknown,
): FeedbackHistoryValue {
  if (!isObject(payload) || payload.issue_id !== issueId ||
    !("latest" in payload) || !Array.isArray(payload.history)) {
    throw new FeedbackPayloadError("反馈读取响应与当前问题不匹配");
  }
  const latest = payload.latest === null ? null : parseFeedbackRecord(payload.latest);
  const history = payload.history.map(parseFeedbackRecord);
  if (
    (history.length === 0 && latest !== null) ||
    (history.length > 0 && (latest === null || history[0].id !== latest.id ||
      history[0].label !== latest.label || history[0].comment !== latest.comment ||
      history[0].created_at !== latest.created_at))
  ) {
    throw new FeedbackPayloadError("反馈读取响应的 latest 与 history 不一致");
  }
  return { latest };
}

export function classifyFeedbackReadError(
  error: unknown,
): FeedbackReadDisposition {
  if (
    (typeof DOMException !== "undefined" && error instanceof DOMException && error.name === "AbortError") ||
    (isObject(error) && error.name === "AbortError")
  ) {
    return { disposition: "aborted" };
  }
  if (error instanceof ApiError) {
    return error.status >= 500 && error.status <= 599
      ? { disposition: "degrade", reason: "server" }
      : { disposition: "fatal" };
  }
  if (error instanceof FeedbackPayloadError) return { disposition: "fatal" };
  if (error instanceof FeedbackTransportError) {
    return { disposition: "degrade", reason: "network" };
  }
  return { disposition: "fatal" };
}

class FeedbackTransportError extends Error {}

function onlyFeedbackTransport(error: unknown): never {
  // Only fetch or the response stream may produce this marker. A programming
  // TypeError elsewhere and malformed success payloads must fail closed.
  if (error instanceof TypeError) throw new FeedbackTransportError("无法连接反馈读取服务");
  throw error;
}

/** A caller must check its current report scope before acting on a 401. */
export async function readIssueFeedback(
  issueId: string,
  signal: AbortSignal,
): Promise<FeedbackHistoryValue> {
  const url = apiUrl(`/api/v1/issues/${encodeURIComponent(issueId)}/feedback`);
  const response = await fetch(url, { method: "GET", credentials: "include", signal })
    .catch(onlyFeedbackTransport);
  if (!response.ok) {
    throw new ApiError("暂时无法读取本次问题反馈", {
      status: response.status, statusText: response.statusText,
    });
  }
  const raw = await response.text().catch(onlyFeedbackTransport);
  let payload: unknown;
  try {
    payload = JSON.parse(raw);
  } catch {
    throw new FeedbackPayloadError("反馈读取响应不是有效 JSON");
  }
  return parseFeedbackHistoryPayload(issueId, payload);
}

export function feedbackReadScopeKey(parts: FeedbackReadScopeParts): string {
  return JSON.stringify([
    parts.userId,
    parts.workspaceId,
    parts.projectId,
    parts.runId,
    parts.epoch,
    parts.generation,
  ]);
}

export function isFeedbackReadScopeCurrent(
  expected: string,
  current: string | null | undefined,
): boolean {
  return Boolean(current) && expected === current;
}

export function feedbackReadRouteMatches(
  scope: Pick<FeedbackReadScopeParts, "projectId" | "runId">,
  route: { kind: string; projectId?: string | null; runId?: string | null },
  pathname: string,
  initialProjectPath: string | null,
): boolean {
  // Exact report, audit, revision and visualization URLs share the same run.
  // A project-level alias is valid only if it was the starting route, not
  // merely because another workspace page happens to have no run in its URL.
  return route.kind === "workspace" && route.projectId === scope.projectId &&
    (route.runId === scope.runId ||
      (route.runId === null && initialProjectPath !== null && pathname === initialProjectPath));
}
