export type PreparationRunInput = {
  document_name?: string;
  document_version?: number;
  batch_role?: string;
};

export type PreparationRunSummary = {
  id: string;
  project_id: string;
  status: string;
  created_at?: string | null;
  mode?: string | null;
  input_snapshot_available?: boolean;
  input_documents?: PreparationRunInput[];
  review_batch?: { mode?: string | null } | null;
};

export type PreparationInputSummary = {
  verifiable: boolean;
  targets: number;
  backgrounds: number;
  rows: Array<{ name: string; version: number; role: "target" | "background" | "other" }>;
};

export type ReviewPreparationPresentation = {
  kind: "idle" | "checking" | "active" | "history";
  taskKind: "文稿审查" | "角色建档" | "分析任务";
  title: string;
  statusLabel: string;
  status: string | null;
  runId: string | null;
  createdAt: string | null;
  input: PreparationInputSummary;
};

const statusLabels: Record<string, string> = {
  queued: "等待处理",
  running: "正在处理",
  completed: "已完成",
  failed: "未能完成",
  cancelled: "已取消",
};

function emptyInput(): PreparationInputSummary {
  return { verifiable: false, targets: 0, backgrounds: 0, rows: [] };
}

function taskKind(run: PreparationRunSummary): ReviewPreparationPresentation["taskKind"] {
  const mode = run.review_batch?.mode ?? run.mode;
  if (mode === "baseline_build") return "角色建档";
  if (mode === "draft_review") return "文稿审查";
  return "分析任务";
}

function inputSummary(run: PreparationRunSummary): PreparationInputSummary {
  if (run.input_snapshot_available !== true || !Array.isArray(run.input_documents) || !run.input_documents.length) {
    return emptyInput();
  }
  const rows: PreparationInputSummary["rows"] = [];
  for (const row of run.input_documents) {
    if (!row || typeof row !== "object" || typeof row.document_name !== "string" || !row.document_name.trim() ||
        !Number.isSafeInteger(row.document_version) || Number(row.document_version) < 1) return emptyInput();
    rows.push({
      name: row.document_name,
      version: Number(row.document_version),
      role: row.batch_role === "target" ? "target" : row.batch_role === "background" ? "background" : "other",
    });
  }
  if (!rows.length) return emptyInput();
  return {
    verifiable: true,
    targets: rows.filter(row => row.role === "target").length,
    backgrounds: rows.filter(row => row.role === "background").length,
    rows,
  };
}

export function describeReviewPreparationRun({
  projectId,
  runId,
  projectLoading,
  routeBlocked,
  run,
}: {
  projectId: string;
  runId: string;
  projectLoading: boolean;
  routeBlocked: boolean;
  run: PreparationRunSummary | null;
}): ReviewPreparationPresentation {
  const base = {
    taskKind: "分析任务" as const,
    status: null,
    runId: null,
    createdAt: null,
    input: emptyInput(),
  };
  if (projectLoading || routeBlocked || (runId && (!run || run.id !== runId || run.project_id !== projectId))) {
    return { ...base, kind: "checking", title: routeBlocked ? "任务暂不可读" : "正在核对任务", statusLabel: routeBlocked ? "当前链接不可用" : "尚未确认" };
  }
  if (!projectId || !runId || !run) {
    return { ...base, kind: "idle", title: "尚未开始", statusLabel: "等待提交审查" };
  }
  const kind = ["queued", "running"].includes(run.status) ? "active" : "history";
  const runTaskKind = taskKind(run);
  return {
    kind,
    taskKind: runTaskKind,
    title: kind === "active" ? `本次${runTaskKind}` : `历史${runTaskKind}`,
    statusLabel: statusLabels[run.status] || "状态待确认",
    status: run.status,
    runId: run.id,
    createdAt: typeof run.created_at === "string" ? run.created_at : null,
    input: inputSummary(run),
  };
}
