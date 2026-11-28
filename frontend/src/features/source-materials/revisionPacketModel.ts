import type { RunInputSnapshot } from "../../runSnapshot.ts";
import { MAX_SOURCE_MATERIALS, selectedSourceIds, sourceMaterialsFailure } from "./sourceMaterialsModel.ts";

export const MAX_REVISION_PACKET_ISSUES = 50;

export function revisionPacketRequest(
  runId: string,
  issues: readonly { id: string }[],
  inputs: readonly RunInputSnapshot[],
  selectedIssues: ReadonlySet<string>,
  selectedDocuments: ReadonlySet<string>,
) {
  const reportIssueIds = issues.map(issue => issue.id);
  const allowedIssueIds = new Set(reportIssueIds);
  if (!runId || allowedIssueIds.size !== reportIssueIds.length || [...selectedIssues].some(id => !allowedIssueIds.has(id))) {
    throw new TypeError("勾选的问题与这份报告不一致。");
  }
  const issueIds = reportIssueIds.filter(id => selectedIssues.has(id));
  const documentIds = selectedSourceIds(inputs, selectedDocuments);
  if (issueIds.length < 1 || issueIds.length > MAX_REVISION_PACKET_ISSUES ||
      documentIds.length < 1 || documentIds.length > MAX_SOURCE_MATERIALS ||
      [...issueIds, ...documentIds].some(id => id.length < 1 || id.length > 200)) {
    throw new TypeError("请核对正式问题与原文的勾选范围。");
  }
  return {
    path: `/api/v1/analysis-runs/${encodeURIComponent(runId)}/revision-packet.zip`,
    body: JSON.stringify({ issue_ids: issueIds, document_ids: documentIds }),
  };
}

export function revisionPacketFailure(status: number, payload: unknown): string {
  const detail = payload && typeof payload === "object" && "detail" in payload ? payload.detail : null;
  const code = detail && typeof detail === "object" && "code" in detail ? detail.code : null;
  if (code === "revision_packet_issues_unavailable") return "有勾选的问题已无法在这份报告中核对。请刷新报告后重新勾选；本次未生成资料包。";
  if (code === "revision_packet_too_large") return "所选问题的任务说明过大，请减少问题后分批下载；本次没有截断资料。";
  if (status === 422 || code === "invalid_selection") return "请分别勾选 1 至 50 条正式问题、1 至 100 份当次原文，再下载资料包。";
  if (status === 403) return "本次下载未通过登录校验，请确认登录状态后重试。";
  if (status === 429) return "请求过于频繁，请稍等再下载。勾选已保留。";
  if (status === 401 || status === 404 || status === 413 || code === "run_not_completed" || code === "source_materials_unavailable") {
    return sourceMaterialsFailure(status, payload);
  }
  return "修订资料包下载失败，勾选仍保留，请稍后重试。";
}
