export const STORY_SAMPLE_SLUG = "foggy-ferry";
const sampleBase = `/api/v1/story-samples/${STORY_SAMPLE_SLUG}`;
export const storySampleCreatePath = `${sampleBase}/projects`;
export const storySampleRevisionPath = `${sampleBase}/files/revision-v2`;
export const storySampleGuideQuery = `?sample=${STORY_SAMPLE_SLUG}`;
export const storySampleHistoryName = "薄雾渡口-值守旧记.md";
export const storySampleDraftName = "薄雾渡口-送药.md";

type SampleSeed = { document_id: string; filename: string; version: 1 };
type SampleReceipt = { id: string; documents: { history: SampleSeed; draft_v1: SampleSeed } };
type SampleOwner = { userId: string; workspaceId: string };
type SmallStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function object(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function identifier(value: unknown, max = 200): value is string {
  return typeof value === "string" && value.length <= max && /^[A-Za-z0-9_-]+$/.test(value);
}

export function storySampleOwnerKey(owner: SampleOwner, kind: "pending" | "guide"): string {
  return `loreguard:story-sample:${STORY_SAMPLE_SLUG}:${kind}:${JSON.stringify([owner.userId, owner.workspaceId])}`;
}

function storageForTab(): SmallStorage | undefined {
  try { return window.sessionStorage; } catch { return undefined; }
}

export function pendingStorySampleKey(owner: SampleOwner, storage = storageForTab()): string | null {
  try {
    const key = storage?.getItem(storySampleOwnerKey(owner, "pending"));
    return identifier(key, 128) ? key : null;
  } catch { return null; }
}

export function savePendingStorySample(owner: SampleOwner, operation: string | null, storage = storageForTab()) {
  try {
    const key = storySampleOwnerKey(owner, "pending");
    if (operation && identifier(operation, 128)) storage?.setItem(key, operation);
    else storage?.removeItem(key);
  } catch { /* The current page can still retry using its in-memory key. */ }
}

function rememberedGuides(owner: SampleOwner, storage?: SmallStorage): string[] {
  try {
    const value: unknown = JSON.parse(storage?.getItem(storySampleOwnerKey(owner, "guide")) || "[]");
    return Array.isArray(value) ? value.filter(id => identifier(id)).slice(0, 24) : [];
  } catch { return []; }
}

export function rememberStorySampleGuide(owner: SampleOwner, projectId: string, storage = storageForTab()) {
  if (!identifier(projectId)) return;
  try {
    const previous = rememberedGuides(owner, storage).filter(id => id !== projectId);
    storage?.setItem(storySampleOwnerKey(owner, "guide"), JSON.stringify([projectId, ...previous].slice(0, 24)));
  } catch { /* A direct entry link still has the non-authoritative guide hint. */ }
}

/** This hint opens instructions only; it cannot mark a document, grant access, or start a run. */
export function showStorySampleGuide(owner: SampleOwner, projectId: string, search: string, storage = storageForTab()): boolean {
  if (!identifier(projectId)) return false;
  return new URLSearchParams(search).get("sample") === STORY_SAMPLE_SLUG || rememberedGuides(owner, storage).includes(projectId);
}

export function parseStorySampleReceipt(value: unknown): SampleReceipt | null {
  const item = object(value), documents = object(item?.documents);
  const history = object(documents?.history), draft = object(documents?.draft_v1);
  if (!item || !identifier(item.id) || typeof item.name !== "string" || !item.name.trim() || item.document_count !== 2 ||
      typeof item.deduplicated !== "boolean" || !history || !draft || !identifier(history.document_id) || !identifier(draft.document_id) ||
      history.document_id === draft.document_id || history.filename !== storySampleHistoryName || draft.filename !== storySampleDraftName ||
      history.version !== 1 || draft.version !== 1) return null;
  return { id: item.id, documents: {
    history: { document_id: history.document_id, filename: history.filename, version: 1 },
    draft_v1: { document_id: draft.document_id, filename: draft.filename, version: 1 },
  } };
}

export function storySampleCreationFailure(status: number | null, detail: unknown, previousUnknown: boolean) {
  const code = (object(object(detail)?.detail) ?? object(detail))?.code;
  if (code === "story_sample_operation_conflict") return { state: "unknown" as const,
    message: "暂时无法核对这次创建。请先在项目列表查看是否已有样例，再核对同一次操作；不要另建一份。" };
  if (previousUnknown) return { state: "unknown" as const,
    message: status === 401 || status === 403 ? "暂时无法核对之前的创建结果。请用原账户登录，再继续核对同一次操作。"
      : "还不能确认上次是否创建成功。请继续核对同一次操作，避免重复创建。" };
  if (code === "story_sample_unavailable") return { state: "failed" as const,
    message: "样例正文暂时不可用，这次没有创建项目。请稍后再试。" };
  const wording = status === 401 || status === 403 ? "登录或权限确认未通过，这次没有创建项目。请重新登录后再试。"
    : status === 422 ? "提交未通过校验，这次没有创建项目。可以重试。"
    : status === 429 ? "操作太频繁，这次没有创建项目。请稍后再试。" : null;
  return wording ? { state: "failed" as const, message: wording } : { state: "unknown" as const,
    message: "没有收到创建确认，不能确定是否已创建。请继续核对同一次操作，避免重复创建。" };
}
