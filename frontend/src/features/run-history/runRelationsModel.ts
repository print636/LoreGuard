export type RelatedRunKind = "retry" | "recheck";
export type RelatedRunStatus = "queued" | "running" | "completed" | "failed" | "cancelled" | "unknown";
export type RelatedRunTarget = { document_name: string; document_version: number };

export type RunRelation = {
  kind: RelatedRunKind;
  run: {
    id: string; project_id: string; status: RelatedRunStatus; created_at: string | null;
    frozen_targets: RelatedRunTarget[]; frozen_targets_has_more: boolean; frozen_targets_unavailable: boolean;
  };
};

export type RunRelations = {
  project_id: string; run_id: string; parents: RunRelation[]; children: RunRelation[];
  children_has_more: boolean; some_unavailable: boolean;
};

const statuses: readonly RelatedRunStatus[] = ["queued", "running", "completed", "failed", "cancelled", "unknown"];
const parentLimit = 2;
const childrenPerKindLimit = 6;
const targetLimit = 5;

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function identifier(value: unknown): value is string {
  return typeof value === "string" && value.length > 0 && value.length <= 200 && value.trim() === value &&
    !/[\u0000-\u001f\u007f]/u.test(value);
}

export function runRelationsPath(runId: string): string {
  return `/api/v1/analysis-runs/${encodeURIComponent(runId)}/relations`;
}

export function normalizeRunRelations(value: unknown, projectId: string, runId: string): RunRelations {
  const payload = record(value);
  const bad = () => new TypeError("本次审查的关联信息无法核对。");
  if (!payload || !identifier(projectId) || !identifier(runId) || payload.project_id !== projectId || payload.run_id !== runId ||
      typeof payload.children_has_more !== "boolean" || typeof payload.some_unavailable !== "boolean" ||
      !Array.isArray(payload.parents) || payload.parents.length > parentLimit || !Array.isArray(payload.children) ||
      payload.children.length > childrenPerKindLimit * 2) throw bad();

  const seen = new Set<string>([runId]);
  function group(values: unknown[], maxPerKind: number): RunRelation[] {
    let retryCount = 0, recheckCount = 0;
    return values.map(value => {
      const edge = record(value), peer = record(edge?.run);
      if (!edge || (edge.kind !== "retry" && edge.kind !== "recheck") || !peer || !identifier(peer.id) || seen.has(peer.id) ||
          peer.project_id !== projectId || typeof peer.status !== "string" || !statuses.includes(peer.status as RelatedRunStatus) ||
          !(peer.created_at === null || (typeof peer.created_at === "string" && peer.created_at.length <= 80)) ||
          !Array.isArray(peer.frozen_targets) || peer.frozen_targets.length > targetLimit ||
          typeof peer.frozen_targets_has_more !== "boolean" || typeof peer.frozen_targets_unavailable !== "boolean" ||
          (edge.kind === "retry" ? ++retryCount : ++recheckCount) > maxPerKind) throw bad();
      seen.add(peer.id);
      const frozen_targets = peer.frozen_targets.map(value => {
        const target = record(value);
        if (!target || typeof target.document_name !== "string" || !target.document_name.trim() || [...target.document_name].length > 255 ||
          typeof target.document_version !== "number" || !Number.isSafeInteger(target.document_version) || target.document_version < 1) throw bad();
        return { document_name: target.document_name, document_version: target.document_version };
      });
      return { kind: edge.kind, run: { id: peer.id, project_id: projectId, status: peer.status as RelatedRunStatus,
        created_at: peer.created_at, frozen_targets, frozen_targets_has_more: peer.frozen_targets_has_more,
        frozen_targets_unavailable: peer.frozen_targets_unavailable } };
    });
  }
  return { project_id: projectId, run_id: runId, parents: group(payload.parents, 1), children: group(payload.children, childrenPerKindLimit),
    children_has_more: payload.children_has_more, some_unavailable: payload.some_unavailable };
}
