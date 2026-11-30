export type PublicationReviewCoverage = "partial" | "rules_only" | "model_report" | "unknown";

export type PublicationReviewReport = {
  run_id: string;
  coverage: PublicationReviewCoverage;
  character_review_enabled: boolean | null;
  no_formal_context_expected: boolean | null;
};

export type PublicationReviewStatus = {
  project_id: string;
  document_id: string;
  document_version: number;
  context_revision: number;
  status: "found" | "not_found" | "unknown";
  report: PublicationReviewReport | null;
};

export type PublicationReviewTarget = {
  projectId: string;
  documentId: string;
  documentVersion: number;
  contextRevision: number;
};

export type PublicationReviewPresentation = {
  tone: "checking" | "unknown" | "not-found" | "found";
  title: string;
  detail: string;
};

const coverageValues = new Set<PublicationReviewCoverage>(["partial", "rules_only", "model_report", "unknown"]);

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function positiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

function nullableBoolean(value: unknown): value is boolean | null {
  return value === null || typeof value === "boolean";
}

export function publicationReviewStatusPath(target: PublicationReviewTarget): string {
  return `/api/v1/projects/${encodeURIComponent(target.projectId)}/documents/${encodeURIComponent(target.documentId)}` +
    `/publication-review-status?document_version=${target.documentVersion}&context_revision=${target.contextRevision}`;
}

/** Keep only a status proven to belong to the exact publish confirmation target. */
export function normalizePublicationReviewStatus(value: unknown, target: PublicationReviewTarget): PublicationReviewStatus {
  const raw = record(value);
  if (!raw || raw.project_id !== target.projectId || raw.document_id !== target.documentId ||
    raw.document_version !== target.documentVersion || raw.context_revision !== target.contextRevision ||
    !positiveInteger(raw.document_version) || !positiveInteger(raw.context_revision) ||
    typeof raw.status !== "string" || !["found", "not_found", "unknown"].includes(raw.status)) {
    throw new TypeError("发布审查状态不属于当前文稿。");
  }
  const status = raw.status as PublicationReviewStatus["status"];
  if (status !== "found") {
    if (raw.report !== null) throw new TypeError("发布审查状态与报告信息矛盾。");
    return {
      project_id: target.projectId, document_id: target.documentId,
      document_version: target.documentVersion, context_revision: target.contextRevision,
      status, report: null,
    };
  }

  const report = record(raw.report);
  if (!report || typeof report.run_id !== "string" || !report.run_id || report.run_id.length > 200 ||
    typeof report.coverage !== "string" || !coverageValues.has(report.coverage as PublicationReviewCoverage) ||
    !nullableBoolean(report.character_review_enabled) || !nullableBoolean(report.no_formal_context_expected)) {
    throw new TypeError("发布审查报告信息无法核对。");
  }
  return {
    project_id: target.projectId, document_id: target.documentId,
    document_version: target.documentVersion, context_revision: target.contextRevision,
    status,
    report: {
      run_id: report.run_id,
      coverage: report.coverage as PublicationReviewCoverage,
      character_review_enabled: report.character_review_enabled,
      no_formal_context_expected: report.no_formal_context_expected,
    },
  };
}

function reportLimits(report: PublicationReviewReport): string {
  const limits: string[] = [];
  if (report.character_review_enabled === false) limits.push("该次未启用角色深审");
  if (report.no_formal_context_expected === true) limits.push("该次按无正式背景的新稿范围执行，这不是审查失败");
  return limits.length ? ` ${limits.join("；")}。` : "";
}

export function publicationReviewPresentation(
  state: "loading" | "request_unknown" | PublicationReviewStatus,
): PublicationReviewPresentation {
  if (state === "loading") return {
    tone: "checking", title: "正在核对本版审查状态",
    detail: "正在读取这份章节是否出现在可核对的已完成审查中；查询不会启动审查、改动文稿或阻止你确认发布。",
  };
  if (state === "request_unknown" || state.status === "unknown") return {
    tone: "unknown", title: "暂无法核实本版审查状态",
    detail: "暂时不能确认这份章节是否有可核对的已完成报告。这不等于没有问题；你仍可自行核稿后决定是否发布。",
  };
  if (state.status === "not_found") return {
    tone: "not-found", title: "未找到本版的已完成审查",
    detail: "当前核对范围内未找到本版作为待审稿的已完成报告。没有可核对报告不阻止作者发布，但不能据此称为已检查或已通过。",
  };

  const report = state.report!;
  const limits = reportLimits(report);
  if (report.coverage === "rules_only") return {
    tone: "found", title: "已找到本版的规则预检报告",
    detail: `这次记录只证明本版执行过规则预检，不代表模型审查、角色深审或全文无误。${limits}`.trim(),
  };
  if (report.coverage === "partial") return {
    tone: "found", title: "这次报告的审查覆盖不完整",
    detail: `已找到本版作为待审稿的报告，但只证明当次冻结用稿中实际完成的范围；未覆盖部分和整部作品不能据此判定。${limits}`.trim(),
  };
  if (report.coverage === "model_report") return {
    tone: "found", title: "已找到本版的已完成报告",
    detail: `这次报告只证明本版在当次冻结用稿和实际执行范围内经过检查；不能外推为全文、整部作品或未覆盖项目没有问题。${limits}`.trim(),
  };
  return {
    tone: "unknown", title: "已找到报告，但覆盖范围未记录",
    detail: `已找到本版作为待审稿的已完成报告，但不能核实实际执行了哪些检查；不能据此称为全文已检查或已通过。${limits}`.trim(),
  };
}
