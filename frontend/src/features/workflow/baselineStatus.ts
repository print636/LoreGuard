import { apiJson } from "../../api/client.ts";
import { baselineEmptyReason, baselineEvidenceChecks, type BaselineEmptyReason, type BaselineEvidenceCheck } from "./baselineEmpty.ts";
import type { BaselineRunSummary } from "./guidedReview.ts";

const buildReasonLabels = {
  object_evidence_unverified: "部分描述涉及的对象还未按原文核实。",
  evidence_review_unconfirmed: "部分角色描述未通过原文依据核对。",
  budget_limited: "受本次模型调用的预算限制，部分资料未处理完。",
  chunk_limit_reached: "部分资料分段未纳入本次处理。",
  no_eligible_sources: "没有找到符合本次角色建档要求的资料。",
  provider_configuration: "需要检查本次使用的模型连接设置。",
  provider_unavailable: "本次建档没有收到可用的模型响应。",
  execution_incomplete: "本次建档的部分处理未完成。",
} as const;
type BuildReason = keyof typeof buildReasonLabels;
type BaselineBuildDiagnostics = {
  chunks?: { planned: number; completed: number };
  reasons: Array<{ code: BuildReason; count?: number }>;
};

export type CharacterBaselineStatus = {
  total_characters: number;
  confirmed_trait_count: number;
  pending_candidate_count: number;
  baseline_run_id: string | null;
  baseline_run_status: "completed" | null;
  model_coverage: "full" | "partial" | "rules_only" | "unknown";
  coverage_detail: string | null;
  baseline_empty_reason?: BaselineEmptyReason | null;
  baseline_evidence_checks?: BaselineEvidenceCheck[];
  build_diagnostics?: BaselineBuildDiagnostics;
  readiness: "ready" | "no_documents" | "no_completed_run" | "not_generated";
};

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function readBuildDiagnostics(value: unknown): BaselineBuildDiagnostics | undefined {
  const source = record(value);
  if (!source) return undefined;
  const chunks = record(source.chunks);
  const planned = chunks?.planned, completed = chunks?.completed;
  const reasons: BaselineBuildDiagnostics["reasons"] = [];
  const used = new Set<BuildReason>();
  for (const raw of Array.isArray(source.reasons) ? source.reasons.slice(0, 64) : []) {
    const reason = record(raw);
    if (!reason || typeof reason.code !== "string" || !Object.hasOwn(buildReasonLabels, reason.code)) continue;
    const code = reason.code as BuildReason;
    if (used.has(code)) continue;
    used.add(code);
    reasons.push({ code, ...(count(reason.count) && reason.count > 0 ? { count: reason.count } : {}) });
  }
  return {
    ...(count(planned) && planned > 0 && count(completed) && completed <= planned ? { chunks: { planned, completed } } : {}),
    reasons,
  };
}

export function baselineBuildSummary(diagnostics?: BaselineBuildDiagnostics) {
  const chunks = diagnostics?.chunks;
  return {
    progress: chunks ? `本次建档已完成 ${chunks.completed} / ${chunks.planned} 个资料分段。` : null,
    reasons: diagnostics?.reasons.map(reason => buildReasonLabels[reason.code]) ?? [],
  };
}

export function normalizeCharacterBaselineStatus(value: unknown): CharacterBaselineStatus {
  const source = record(value);
  if (
    !source ||
    !count(source.total_characters) ||
    !count(source.confirmed_trait_count) ||
    !count(source.pending_candidate_count) ||
    !(source.baseline_run_id === null || (typeof source.baseline_run_id === "string" && source.baseline_run_id.trim())) ||
    !(source.baseline_run_status === null || source.baseline_run_status === "completed") ||
    !["full", "partial", "rules_only", "unknown"].includes(String(source.model_coverage)) ||
    !(source.coverage_detail === null || typeof source.coverage_detail === "string") ||
    !["ready", "no_documents", "no_completed_run", "not_generated"].includes(String(source.readiness)) ||
    (source.baseline_run_id === null) !== (source.baseline_run_status === null)
  ) {
    throw new TypeError("角色基线汇总格式不完整，请重试读取；未知状态不会解锁新稿审查。");
  }
  return {
    ...source as CharacterBaselineStatus,
    baseline_empty_reason: baselineEmptyReason(source.baseline_empty_reason),
    baseline_evidence_checks: baselineEvidenceChecks(source.baseline_evidence_checks),
    build_diagnostics: source.baseline_run_status === "completed" && source.model_coverage !== "full"
      ? readBuildDiagnostics(source.build_diagnostics) : undefined,
  };
}

export async function fetchCharacterBaselineStatus(
  projectId: string,
  baselineRunId: string,
  signal?: AbortSignal,
): Promise<CharacterBaselineStatus> {
  return normalizeCharacterBaselineStatus(
    await apiJson<unknown>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/character-baseline-status?baseline_run_id=${encodeURIComponent(baselineRunId)}`,
      { signal },
    ),
  );
}

export function hasReadyCharacterBaseline(
  run: BaselineRunSummary | null,
  status: CharacterBaselineStatus | null,
): boolean {
  return Boolean(
    run &&
    status &&
    status.baseline_run_id === run.id &&
    status.baseline_run_status === "completed" &&
    status.readiness === "ready" &&
    status.model_coverage === "full" &&
    status.confirmed_trait_count > 0,
  );
}
