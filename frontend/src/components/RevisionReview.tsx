import { useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  apiJson,
  apiJsonIdempotent,
  apiUrl,
  createBoundedSessionProbe,
  createIdempotencyKey,
  SESSION_EXPIRED_EVENT,
} from "../api/client";
import { documentRoles, type DocumentRole } from "../documentContext";
import type { ProviderConnectionView } from "../providerConnection";
import {
  comparisonBelongsToRevision,
  comparisonOutcomes,
  comparisonPath,
  comparisonRetryDelay,
  createMutationGuard,
  mergeRevisionRouteState,
  pendingVisualizationKinds,
  recheckPath,
  revisionRouteStateFromSearch,
  revisionSearch,
  revisionSteps,
  type ComparisonOutcome,
  type RevisionComparisonIdentity,
  type RevisionDocument,
  type RevisionRouteState,
  validateRevisionUploadSelection,
} from "../revisionWorkflow";
import { runSnapshotDocuments, type RunInputSnapshot } from "../runSnapshot";
import TechnicalDetails from "./TechnicalDetails";
import { supportedUploadAccept, supportedUploadLabel } from "../uploadFormats";
import { importFailure, ImportResultUnknown, verifiedImportReceipt } from "../features/imports/importQueueModel";
import { frozenRevisionUpload, revisionUploadBelongsTo, revisionUploadMatchesInput, revisionUploadMaySend, type RevisionUploadOperation } from "../revisionUploadRecovery";
import { workspacePath } from "../routing";
import { MaterialImpactView } from "../features/material-impact/MaterialImpact";
import { useMaterialImpact } from "../features/material-impact/useMaterialImpact";
import { canPrepareRecheck } from "../features/material-impact/materialImpactModel";
import RevisionInspection from "../features/documents/RevisionInspection";
import { freshRecheckSignature, RecheckSelectionError, inspectionFromUpload, inspectionDocuments, type InspectionDocument } from "../features/documents/revisionInspectionModel";
import type { GuidedDocument, NarrativeContext } from "../features/workflow/guidedReview";

type Evidence = {
  document_id: string;
  document_name: string;
  line_start: number;
  line_end: number;
  text: string;
};

type RevisionIssue = {
  id: string;
  category: string;
  severity: string;
  confidence: number;
  title: string;
  explanation: string;
  suggestion: string;
  evidence: Evidence[];
};

type RevisionRun = {
  id: string;
  project_id: string;
  status: string;
  comparison_baseline_run_id?: string | null;
  input_documents?: RunInputSnapshot[];
  input_snapshot_available?: boolean;
  review_batch?: {
    mode: string;
    character_review_enabled?: boolean;
    character_baseline_run_id?: string | null;
  } | null;
};

type ComparisonIssue = RevisionIssue & { metadata?: unknown };

type ComparisonItem = {
  id?: string;
  outcome: Exclude<ComparisonOutcome, "all">;
  baseline_issue: ComparisonIssue | null;
  target_issue: ComparisonIssue | null;
  match_method?: string | null;
  match_score?: number | null;
  provenance?: unknown;
  baseline_latest_feedback?: {
    id: string;
    label: string;
    comment?: string | null;
    created_at: string;
  } | null;
};

type ComparisonResponse = {
  status: "pending" | "ready" | "failed" | "cancelled";
  project_id?: string;
  baseline_run_id?: string;
  target_run_id?: string;
  summary?: {
    no_longer_detected: number;
    persisting: number;
    new: number;
    unverifiable: number;
    total_baseline: number;
    total_target: number;
    actionable_no_longer_detected?: number;
    baseline_false_positive?: number;
  };
  items?: ComparisonItem[];
  page?: {
    outcome?: string | null;
    limit: number;
    offset: number;
    returned?: number;
    total: number;
    has_more: boolean;
  } | null;
  provenance?: {
    compatibility?: {
      status?: string;
      reasons?: string[];
    };
  } | null;
};

type ComparisonLoadResult =
  | { kind: "ok"; value: ComparisonResponse }
  | { kind: "retry" }
  | { kind: "fatal" }
  | { kind: "aborted" };

type RecheckCreated = RevisionRun & {
  deduplicated?: boolean;
  baseline_run_id: string;
  comparison_id: string;
  comparison_status: string;
};

type RevisionReviewProps = {
  projectId: string;
  projectName: string;
  baselineRun: RevisionRun | null;
  recheckRun?: RevisionRun | null;
  characterReview?: ProviderConnectionView["characterReview"];
  documents: InspectionDocument[];
  baselineIssues: RevisionIssue[];
  routeSearch: string;
  onRouteChange: (search: string, replace?: boolean) => void;
  onDocumentsChanged: () => Promise<boolean>;
  onContextSaved: (id: string, role: GuidedDocument["document_role"], context: NarrativeContext) => void;
  onOpenProvider: () => void;
};

const stepLabels: Record<RevisionRouteState["step"], string> = {
  review: "确认待修订问题",
  upload: "上传新版本",
  inspect: "核对新版本",
  run: "启动复检",
  compare: "查看复检差异",
};

const outcomeLabels: Record<ComparisonOutcome, string> = {
  all: "全部变化",
  no_longer_detected: "本次未再检出",
  persisting: "仍存在",
  new: "新增",
  unverifiable: "无法确认",
};

const issueCategoryLabels: Record<string, string> = {
  fact_conflict: "事实冲突",
  location_collision: "同刻多地点",
  knowledge_without_acquisition: "知识越权",
  item_ownership: "物品状态",
  world_rule_conflict: "世界规则",
};

const severityLabels: Record<string, string> = {
  high: "严重",
  medium: "中等",
  low: "轻微",
};

function frozenInputRole(document: RunInputSnapshot): string {
  if (document.batch_role === "target") return "待审稿";
  if (document.batch_role === "background") return "背景资料";
  return "本次冻结资料";
}

function FrozenInputList({ documents }: { documents: RunInputSnapshot[] }) {
  return <ul className="revisionFrozenInputs">
    {documents.map((document, index) => {
      const name = typeof document.document_name === "string" && document.document_name.trim()
        ? document.document_name.trim()
        : "文稿名称未知";
      const version = Number.isInteger(document.document_version) && document.document_version > 0
        ? `v${document.document_version}`
        : "版本未知";
      return <li key={`${document.document_id || "unknown"}:${document.document_version}:${index}`}>
        <span>{frozenInputRole(document)}</span>
        <b>{name} · {version}</b>
      </li>;
    })}
  </ul>;
}

function errorCopy(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "请求没有完成。请检查网络后重试，已上传的文档不会被删除。";
}

function comparisonUnavailableMessage(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  const payload = error.detail;
  if (!payload || typeof payload !== "object" || !("detail" in payload)) return null;
  const detail = payload.detail;
  return !!detail && typeof detail === "object" && "code" in detail &&
    detail.code === "comparison_unavailable" ? error.message : null;
}

function issueForItem(item: ComparisonItem): ComparisonIssue | null {
  return item.target_issue || item.baseline_issue;
}

function itemIdentifier(item: ComparisonItem, index: number): string {
  return item.id || item.target_issue?.id || item.baseline_issue?.id || `comparison-${index}`;
}

function compatibilityCopy(comparison: ComparisonResponse): string {
  const compatibility = comparison.provenance?.compatibility;
  const statusNames: Record<string, string> = {
    comparable: "可比较",
    degraded: "受限",
    unverifiable: "无法确认",
  };
  const reasonNames: Record<string, string> = {
    baseline_not_completed: "基线运行未完成",
    target_not_completed: "复检运行未完成",
    baseline_snapshot_incomplete: "基线冻结输入不完整",
    target_snapshot_incomplete: "复检冻结输入不完整",
    baseline_diagnostics_missing: "基线诊断记录缺失",
    target_diagnostics_missing: "复检诊断记录缺失",
    baseline_model_diagnostics_incomplete: "基线模型诊断不完整",
    target_model_diagnostics_incomplete: "复检模型诊断不完整",
    baseline_model_partial_fallback: "基线模型覆盖不完整",
    target_model_partial_fallback: "复检模型覆盖不完整",
    baseline_frozen_input_not_reviewed: "原审查有冻结文稿未参与",
    target_frozen_input_not_reviewed: "复检有冻结文稿未参与",
    baseline_investigator_incomplete: "基线证据调查未完成",
    target_investigator_incomplete: "复检证据调查未完成",
    runtime_provenance_missing: "运行环境记录缺失",
    runtime_capabilities_changed: "两次运行启用的能力不同",
    runtime_chat_provider_changed: "两次运行使用的模型服务不同",
    runtime_rag_changed: "两次运行使用的检索配置不同",
    documents_removed: "复检输入删除了文档",
    document_context_changed: "文档类型或故事作用域已变化",
    issue_limit_exceeded: "问题数量超过安全比较上限",
    ambiguous_identity: "问题身份存在歧义",
    comparison_internal_error: "比较过程未完整完成",
  };
  const status = compatibility?.status
    ? statusNames[compatibility.status] || "受限"
    : "状态未知";
  const reasons = (compatibility?.reasons || []).map(
    (reason) => reasonNames[reason] || "存在未识别的不可比条件，请核对两次运行配置",
  );
  return reasons.length ? `${status} · ${Array.from(new Set(reasons)).join("、")}` : status;
}

function feedbackCopy(item: ComparisonItem): string | null {
  const feedback = item.baseline_latest_feedback;
  if (!feedback) return null;
  if (feedback.label === "resolved") return "历史人工反馈：已标记处理；机器复检结论仍独立计算。";
  if (feedback.label === "false_positive") return "历史人工反馈：误报；不计入可行动的修订结果。";
  if (feedback.label === "accepted") return "历史人工反馈：已接受该问题。";
  return "存在一条历史人工反馈。";
}

function reportHref(projectId: string, runId: string, issueId?: string | null): string {
  const params = new URLSearchParams({ category: "all", status: "all" });
  if (issueId) params.set("issue", issueId);
  return `/app/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(runId)}/report?${params.toString()}`;
}

function isWorldRuleFieldMatch(item: ComparisonItem): boolean {
  return item.outcome === "persisting" && item.match_method === "rule_identity" &&
    item.baseline_issue?.category === "world_rule_conflict" &&
    item.target_issue?.category === "world_rule_conflict";
}

function matchDescription(item: ComparisonItem): string {
  const labels: Record<string, string> = {
    rule_identity: "依据规则字段确认是同一问题",
    evidence_signature: "依据原文证据确认是同一问题",
  };
  const method = item.match_method
    ? labels[item.match_method] || "系统已核对问题对应关系"
    : "未能确认问题对应关系";
  const reason =
    item.provenance && typeof item.provenance === "object" &&
    "reason" in item.provenance && typeof item.provenance.reason === "string"
      ? item.provenance.reason
      : null;
  const reasonNames: Record<string, string> = {
    ambiguous_identity: "问题身份映射存在歧义",
    runs_not_comparable: "两次运行不可直接比较",
    no_matching_issue_detected: "未找到可一一对应的复检问题",
    no_matching_baseline_issue: "未找到可一一对应的基线问题",
    comparison_internal_error: "比较过程未完整完成",
  };
  return reason ? `${method} · ${reasonNames[reason] || "证据不足，无法确认"}` : method;
}

export default function RevisionReview({
  projectId,
  projectName,
  baselineRun,
  recheckRun,
  characterReview,
  documents,
  baselineIssues,
  routeSearch,
  onRouteChange,
  onDocumentsChanged,
  onContextSaved,
  onOpenProvider,
}: RevisionReviewProps) {
  const route = useMemo(() => revisionRouteStateFromSearch(routeSearch), [routeSearch]);
  const baselineDocuments = baselineRun ? runSnapshotDocuments(baselineRun) : [];
  const baselineReady = baselineRun?.status === "completed" && baselineDocuments.length > 0;
  const sourceBatch = baselineRun?.review_batch;
  const hasCharacterBaseline = baselineReady && sourceBatch?.mode === "draft_review" &&
    sourceBatch.character_review_enabled === true && Boolean(sourceBatch.character_baseline_run_id);
  const impact = useMaterialImpact(projectId, baselineRun?.id || null, documents, route.step === "run");
  const inspectionPair = route.inspection ? inspectionDocuments(projectId, route.inspection, documents) : null;
  const inspectionCurrent = !route.inspection || Boolean(inspectionPair?.saved.active);
  const inputsReady = canPrepareRecheck(impact.value) && inspectionCurrent;
  const selectedIssue = baselineIssues.find((issue) => issue.id === route.issueId) || null;
  const activeDocuments = documents.filter((document) => document.active);
  const [file, setFile] = useState<File | null>(null);
  const [uploadMode, setUploadMode] = useState<"replace" | "related">("replace");
  const [role, setRole] = useState<DocumentRole>("chapter");
  const [scope, setScope] = useState("global");
  const [uploading, setUploading] = useState(false);
  const [uploadOperation, setUploadOperation] = useState<RevisionUploadOperation | null>(null);
  const uploadOperationRef = useRef<RevisionUploadOperation | null>(null);
  const uploadEpochRef = useRef(0);
  const uploadAliveRef = useRef(true);
  const uploadControllerRef = useRef<AbortController | null>(null);
  const [starting, setStarting] = useState(false);
  const [pendingRecheck, setPendingRecheck] = useState<{ key: string; body: string | null; hasSignature: boolean } | null>(null);
  const [recheckPolicyRecovery, setRecheckPolicyRecovery] =
    useState<{ context: string; hasSignature: boolean; reason: string } | null>(null);
  const [comparison, setComparison] = useState<ComparisonResponse | null>(null);
  const [comparisonUnavailable, setComparisonUnavailable] =
    useState<(RevisionComparisonIdentity & { message: string }) | null>(null);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonRefresh, setComparisonRefresh] = useState(0);
  const [recheckProgress, setRecheckProgress] = useState(0);
  const [recheckMessage, setRecheckMessage] = useState("等待复检运行状态");
  const [streamInterrupted, setStreamInterrupted] = useState(false);
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState("");
  const [visualState, setVisualState] = useState<"idle" | "generating" | "ready" | "failed">("idle");
  const fileInput = useRef<HTMLInputElement | null>(null);
  const fileContext = `${projectId}:${baselineRun?.id || ""}`;
  const fileContextRef = useRef(fileContext);
  fileContextRef.current = fileContext;
  const visiblePolicyRecovery = recheckPolicyRecovery?.context === fileContext ? recheckPolicyRecovery : null;
  const previousFileContext = useRef(fileContext);
  const generatedVisuals = useRef(new Set<string>());
  const recheckGuard = useRef(createMutationGuard());
  const uploadGuard = useRef(createMutationGuard());
  const comparisonRequest = useRef<{
    epoch: number;
    controller: AbortController | null;
  }>({ epoch: 0, controller: null });
  const safeComparison =
    comparison && route.recheckRunId && baselineRun?.id &&
    comparisonBelongsToRevision(comparison, {
      projectId,
      baselineRunId: baselineRun.id,
      targetRunId: route.recheckRunId,
    })
      ? comparison
      : null;
  const unavailableForRoute = comparisonUnavailable && route.recheckRunId && baselineRun?.id &&
    comparisonBelongsToRevision(comparisonUnavailable, {
      projectId,
      baselineRunId: baselineRun.id,
      targetRunId: route.recheckRunId,
    }) ? comparisonUnavailable : null;
  const recheckDocuments = safeComparison?.status === "ready" && recheckRun?.project_id === projectId &&
    recheckRun.id === route.recheckRunId ? runSnapshotDocuments(recheckRun) : [];

  function updateRoute(next: Partial<RevisionRouteState>, replace = false) {
    onRouteChange(revisionSearch(mergeRevisionRouteState(route, next)), replace);
  }

  function requestComparisonRefresh() {
    setComparisonRefresh((current) => current + 1);
  }

  function changeUpload(next: RevisionUploadOperation | null) {
    uploadOperationRef.current = next;
    setUploadOperation(next);
  }

  function currentUpload(operation: RevisionUploadOperation, epoch: number): boolean {
    return uploadAliveRef.current && uploadEpochRef.current === epoch &&
      fileContextRef.current === `${operation.projectId}:${operation.baselineRunId}` &&
      uploadOperationRef.current?.entry.operationKey === operation.entry.operationKey;
  }

  useEffect(() => {
    uploadAliveRef.current = true;
    const expire = () => { uploadAliveRef.current = false; uploadEpochRef.current += 1; uploadControllerRef.current?.abort(); };
    window.addEventListener(SESSION_EXPIRED_EVENT, expire);
    return () => { expire(); window.removeEventListener(SESSION_EXPIRED_EVENT, expire); };
  }, []);

  useEffect(() => {
    comparisonRequest.current.epoch += 1;
    comparisonRequest.current.controller?.abort();
    comparisonRequest.current.controller = null;
    setComparison(null);
    setComparisonLoading(false);
    setRecheckProgress(0);
    setRecheckMessage("等待复检运行状态");
    setStreamInterrupted(false);
    setVisualState("idle");
    return () => {
      comparisonRequest.current.epoch += 1;
      comparisonRequest.current.controller?.abort();
      comparisonRequest.current.controller = null;
    };
  }, [projectId, baselineRun?.id, route.recheckRunId]);

  useEffect(() => {
    const contextChanged = previousFileContext.current !== fileContext;
    if (contextChanged) {
      uploadEpochRef.current += 1;
      uploadControllerRef.current?.abort();
      changeUpload(null);
      setUploading(false);
      setRecheckPolicyRecovery(null);
    }
    if (route.step !== "upload" || contextChanged) {
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
    }
    previousFileContext.current = fileContext;
  }, [fileContext, route.step]);

  useEffect(() => {
    if (!route.issueId) return;
    requestAnimationFrame(() => {
      document.getElementById(`revision-issue-${route.issueId}`)?.scrollIntoView({
        block: "nearest",
      });
    });
  }, [route.issueId, baselineIssues]);

  useEffect(() => {
    if (uploadOperationRef.current && ["uploading", "unknown", "succeeded"].includes(uploadOperationRef.current.entry.status)) return;
    if (route.documentId && activeDocuments.some((document) => document.id === route.documentId)) {
      const document = activeDocuments.find((row) => row.id === route.documentId)!;
      setRole((document.document_role || "chapter") as DocumentRole);
      setScope(document.story_scope || "global");
      return;
    }
  }, [route.documentId, route.step, selectedIssue?.id, documents]);

  async function loadComparison(runId: string, quiet = false): Promise<ComparisonLoadResult> {
    if (!baselineRun?.id) {
      setComparison(null);
      setProblem("无法核验复检基线，请返回报告后重新进入修订流程。");
      return { kind: "fatal" };
    }
    const epoch = comparisonRequest.current.epoch + 1;
    comparisonRequest.current.controller?.abort();
    const controller = new AbortController();
    comparisonRequest.current = { epoch, controller };
    if (!quiet) setComparisonLoading(true);
    try {
      const value = await apiJson<ComparisonResponse>(
        comparisonPath(runId, 20, (route.page - 1) * 20, route.outcome),
        { signal: controller.signal },
      );
      if (comparisonRequest.current.epoch !== epoch) return { kind: "aborted" };
      setComparisonUnavailable(null);
      if (!comparisonBelongsToRevision(value, {
        projectId,
        baselineRunId: baselineRun.id,
        targetRunId: runId,
      })) {
        setComparison(null);
        setProblem("服务器返回的比较结果不属于当前项目、基线或复检运行。为避免串用结果，本页已停止展示；请从基线报告重新进入。" );
        return { kind: "fatal" };
      }
      setComparison(value);
      setProblem("");
      if (value.status === "ready" && route.step !== "compare") {
        updateRoute({ step: "compare", recheckRunId: runId }, true);
      }
      return { kind: "ok", value };
    } catch (error) {
      if (controller.signal.aborted || (error instanceof DOMException && error.name === "AbortError")) {
        return { kind: "aborted" };
      }
      if (comparisonRequest.current.epoch !== epoch) return { kind: "aborted" };
      const unavailableMessage = comparisonUnavailableMessage(error);
      if (unavailableMessage !== null) {
        // This is a terminal comparison-read state, not a pending or failed run.
        // Clearing any prior pending result also closes its progress stream.
        setComparison(null);
        setProblem("");
        setComparisonUnavailable({
          project_id: projectId,
          baseline_run_id: baselineRun.id,
          target_run_id: runId,
          message: unavailableMessage,
        });
        return { kind: "fatal" };
      }
      setComparisonUnavailable(null);
      setProblem(`无法读取复检差异：${errorCopy(error)}`);
      if (!(error instanceof ApiError) || error.status === 429 || error.status >= 500) {
        return { kind: "retry" };
      }
      return { kind: "fatal" };
    } finally {
      if (!quiet && comparisonRequest.current.epoch === epoch) setComparisonLoading(false);
    }
  }

  useEffect(() => {
    setComparisonUnavailable(null);
    if (!route.recheckRunId) {
      setComparison(null);
      return;
    }
    let stopped = false;
    let timer: number | undefined;
    let failures = 0;
    let firstRequest = true;
    setComparison(null);
    const poll = async () => {
      const result = await loadComparison(route.recheckRunId!, !firstRequest);
      firstRequest = false;
      if (stopped || result.kind === "aborted" || result.kind === "fatal") return;
      if (result.kind === "retry") {
        failures += 1;
        timer = window.setTimeout(poll, comparisonRetryDelay(failures));
        return;
      }
      failures = 0;
      if (result.value.status === "pending") {
        timer = window.setTimeout(poll, 2_500);
      }
    };
    void poll();
    return () => {
      stopped = true;
      if (timer !== undefined) window.clearTimeout(timer);
      comparisonRequest.current.controller?.abort();
    };
  }, [route.recheckRunId, route.page, route.outcome, comparisonRefresh, projectId, baselineRun?.id]);

  useEffect(() => {
    if (!route.recheckRunId || safeComparison?.status !== "pending") return;
    const runId = route.recheckRunId;
    const source = new EventSource(
      apiUrl(`/api/v1/analysis-runs/${encodeURIComponent(runId)}/events`),
      { withCredentials: true },
    );
    const probeSession = createBoundedSessionProbe();
    source.addEventListener("progress", (event) => {
      try {
        const data = JSON.parse((event as MessageEvent).data) as {
          progress?: number;
          message?: string;
        };
        if (typeof data.progress === "number") setRecheckProgress(data.progress);
        if (typeof data.message === "string" && data.message.trim()) {
          setRecheckMessage(data.message);
        }
        setStreamInterrupted(false);
      } catch {
        setRecheckMessage("收到无法识别的进度事件，正在读取运行状态");
      }
    });
    source.addEventListener("terminal", (event) => {
      try {
        const data = JSON.parse((event as MessageEvent).data) as {
          status?: string;
          error?: string | null;
        };
        setRecheckProgress((current) =>
          data.status === "completed" ? 100 : current,
        );
        setRecheckMessage(
          data.error ||
            (data.status === "completed"
              ? "分析完成，正在生成复检差异"
              : `复检运行已${data.status === "cancelled" ? "取消" : "结束"}`),
        );
      } catch {
        setRecheckMessage("复检运行已经结束，正在读取比较结果");
      }
      source.close();
      requestComparisonRefresh();
    });
    source.onerror = () => {
      setStreamInterrupted(true);
      setRecheckMessage("进度连接暂时中断，浏览器正在自动重连");
      void probeSession().then((status) => {
        if (status === "expired") {
          source.close();
          setRecheckMessage("登录状态已失效，请重新登录后返回这个精确链接");
        }
      });
    };
    return () => source.close();
  }, [route.recheckRunId, safeComparison?.status]);

  useEffect(() => {
    if (
      safeComparison?.status !== "ready" ||
      !route.recheckRunId ||
      (!route.generateGraph && !route.generateTimeline)
    ) return;
    const kinds = pendingVisualizationKinds(
      route.recheckRunId,
      route.generateGraph,
      route.generateTimeline,
      generatedVisuals.current,
    );
    if (!kinds.length) {
      setVisualState("ready");
      return;
    }
    setVisualState("generating");
    const runId = route.recheckRunId;
    void Promise.allSettled(
      kinds.map(async (kind) => {
        await apiJson(`/api/v1/analysis-runs/${encodeURIComponent(runId)}/${kind}`);
        generatedVisuals.current.add(`${runId}:${kind}`);
      }),
    ).then((results) => {
      setVisualState(results.every((result) => result.status === "fulfilled") ? "ready" : "failed");
    });
  }, [safeComparison?.status, route.recheckRunId, route.generateGraph, route.generateTimeline]);

  async function refreshSavedUpload(operation: RevisionUploadOperation, epoch: number) {
    if (!operation.entry.receipt || !currentUpload(operation, epoch)) return;
    changeUpload({ ...operation, refresh: "reading" });
    try {
      const loaded = await onDocumentsChanged();
      if (!currentUpload(operation, epoch)) return;
      if (!loaded) throw new Error("Project documents were not refreshed");
      changeUpload({ ...operation, refresh: "ready" });
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      setProblem("");
      setNotice(operation.entry.receipt.deduplicated
        ? "已核对原上传记录，没有新增文档版本。项目资料已重新读取；请核对输入变化后自行启动复检。"
        : "新版本已保存，项目资料已重新读取。请核对输入变化后自行启动复检。");
      const inspection = inspectionFromUpload(operation);
      if (!inspection) throw new Error("Cannot bind saved version to upload receipt");
      updateRoute({ step: "inspect", inspection, recheckRunId: null, outcome: "all", page: 1 });
    } catch {
      if (!currentUpload(operation, epoch)) return;
      changeUpload({ ...operation, refresh: "failed" });
      setProblem("");
      setNotice("新版本已保存，但项目资料刷新未完成。请只重新读取项目资料，不要重复上传已保存的文稿。");
    }
  }

  async function reloadSavedUpload() {
    const operation = uploadOperationRef.current;
    if (!operation || operation.entry.status !== "succeeded" || uploading || operation.refresh === "reading") return;
    const epoch = ++uploadEpochRef.current;
    setUploading(true);
    await refreshSavedUpload(operation, epoch);
    if (currentUpload(operation, epoch)) setUploading(false);
  }

  async function sendRevisionUpload(explicitRetry = false) {
    if (uploading || !baselineRun?.id || !baselineReady) return;
    let operation = uploadOperationRef.current;
    if (operation?.entry.status === "succeeded") return;
    if (operation?.entry.status === "unknown" && !explicitRetry) return;
    if (operation?.entry.status !== "unknown" && !file) {
      setProblem("请选择要上传的新版本文件。");
      fileInput.current?.focus();
      return;
    }
    if (operation?.entry.status !== "unknown") {
      const validation = validateRevisionUploadSelection(uploadMode, file!.name, route.documentId, documents);
      if (!validation.ok) {
        setProblem(validation.message);
        document.getElementById(validation.field === "document" ? "revision-document" : validation.field === "mode" ? "revision-mode-replace" : "revision-file")?.focus();
        return;
      }
      try {
        const input = { projectId, baselineRunId: baselineRun.id, file: file!, documentRole: role, storyScope: scope,
          replaceDocumentId: uploadMode === "replace" ? route.documentId || "" : "" };
        if (!operation || !revisionUploadMatchesInput(operation, input)) {
          operation = frozenRevisionUpload({ ...input, replacement: validation.replacement });
        }
      } catch {
        setProblem("故事作用域格式不符合要求，请修改后再上传。");
        return;
      }
    }
    if (!operation || !revisionUploadBelongsTo(operation, projectId, baselineRun.id) || !revisionUploadMaySend(operation, explicitRetry)) return;
    const guard = uploadGuard.current;
    if (!guard.tryBegin()) return;
    const target = operation;
    const epoch = ++uploadEpochRef.current;
    const controller = new AbortController();
    uploadControllerRef.current = controller;
    changeUpload({ ...target, entry: { ...target.entry, status: "uploading", message: "" } });
    try {
      setUploading(true);
      setProblem("");
      setNotice("");
      const form = new FormData();
      form.append("file", target.entry.file);
      Object.entries(target.fields).forEach(([name, value]) => form.append(name, value));
      const response = await apiJson<unknown>("/api/v1/projects/" + encodeURIComponent(target.projectId) + "/documents", {
        method: "POST", headers: { "Idempotency-Key": target.entry.operationKey }, body: form, signal: controller.signal,
      });
      const receipt = verifiedImportReceipt(response, target.projectId, target.entry.file.name, target.entry.replacement);
      if (!receipt) throw new ImportResultUnknown();
      if (!currentUpload(target, epoch)) return;
      const saved: RevisionUploadOperation = { ...target, entry: { ...target.entry, status: "succeeded", receipt, message: "" } };
      changeUpload(saved);
      await refreshSavedUpload(saved, epoch);
    } catch (error) {
      if (!currentUpload(target, epoch)) return;
      const failure = importFailure(error);
      changeUpload({ ...target, entry: { ...target.entry, status: failure.status, message: failure.message } });
      setProblem((failure.status === "unknown" ? "上传结果待核对：" : "上传未完成：") + failure.message);
    } finally {
      if (currentUpload(target, epoch)) setUploading(false);
      if (uploadControllerRef.current === controller) uploadControllerRef.current = null;
      guard.end();
    }
  }

  async function uploadRevision(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await sendRevisionUpload();
  }

  function beginAnotherUpload() {
    if (uploadOperationRef.current?.entry.status !== "succeeded" || uploadOperationRef.current.refresh !== "ready") return;
    uploadEpochRef.current += 1;
    changeUpload(null);
    setFile(null);
    if (fileInput.current) fileInput.current.value = "";
    setNotice("");
    setProblem("");
    updateRoute({ documentId: null }, true);
  }

  async function startRecheck(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!baselineRun || !baselineReady || (!inputsReady && !pendingRecheck) || !recheckGuard.current.tryBegin()) return;
    const deepReview = hasCharacterBaseline && characterReview === "available" &&
      new FormData(event.currentTarget).has("character_review_enabled");
    let operation = pendingRecheck;
    try {
      setStarting(true);
      setProblem("");
      setRecheckPolicyRecovery(null);
      setNotice(pendingRecheck ? "正在核对同一次复检提交…" : "正在核对当前选材…");
      if (!operation) {
        const signature = route.inspection || impact.value?.recheck.input_signature
          ? await freshRecheckSignature(projectId, baselineRun.id, route.inspection, path => apiJson(path)) : null;
        if (!uploadAliveRef.current || fileContextRef.current !== fileContext) return;
        operation = { key: createIdempotencyKey(), hasSignature: Boolean(signature), body: deepReview || signature ? JSON.stringify({
          ...(deepReview ? { character_review_enabled: true } : {}),
          ...(signature ? { expected_input_signature: signature } : {}),
        }) : null };
        setPendingRecheck(operation);
      }
      setNotice("正在创建复检运行…");
      setRecheckProgress(0);
      setRecheckMessage("任务已提交，等待执行队列接收");
      const created = await apiJsonIdempotent<RecheckCreated>(
        recheckPath(baselineRun.id),
        { method: "POST", headers: { ...(operation.body ? { "Content-Type": "application/json" } : {}), "Idempotency-Key": operation.key }, ...(operation.body ? { body: operation.body } : {}) },
      );
      if (!uploadAliveRef.current || fileContextRef.current !== fileContext) return;
      setPendingRecheck(null);
      setNotice(
        created.deduplicated
          ? "相同复检请求已经存在，已恢复原运行。"
          : "复检已提交。页面会持续检查结果，可以安全刷新或稍后返回。",
      );
      updateRoute({ step: "run", recheckRunId: created.id, page: 1 });
    } catch (error) {
      if (!uploadAliveRef.current || fileContextRef.current !== fileContext) return;
      const code = error instanceof ApiError ? (error.detail as { detail?: { code?: string } } | null)?.detail?.code : null;
      if (error instanceof ApiError && error.status < 500) setPendingRecheck(null);
      if (error instanceof RecheckSelectionError) {
        setProblem(error.message);
        impact.refresh();
      } else if (error instanceof ApiError && error.status === 409 &&
        code === "recheck_rule_exception_policy_incompatible" && operation) {
        setNotice("");
        setRecheckPolicyRecovery({ context: fileContext, hasSignature: operation.hasSignature, reason: errorCopy(error) });
      } else if (code === "recheck_inputs_changed") {
        setPendingRecheck(null);
        setProblem("资料在核对后发生了变化，尚未创建复检。请重新核对当前版本与资料身份，再决定是否开始。");
        impact.refresh();
      } else if (deepReview && (code === "character_baseline_not_ready" || code === "character_formal_context_unconfirmed")) {
        setProblem("角色基线已无法用于本次复检。你可以取消勾选角色深度审查，继续普通复检。");
      } else if (deepReview && code === "character_review_model_unavailable") {
        setProblem("账户模型暂不可用。请检查模型设置，或取消勾选角色深度审查后复检。");
      } else {
        setProblem(`无法启动复检：${errorCopy(error)}`);
      }
    } finally {
      if (uploadAliveRef.current && fileContextRef.current === fileContext) setStarting(false);
      recheckGuard.current.end();
    }
  }

  const visibleUpload = uploadOperation && revisionUploadBelongsTo(uploadOperation, projectId, baselineRun?.id || "") ? uploadOperation : null;
  const uploadLocked = !baselineReady || uploading || !!visibleUpload && ["uploading", "unknown", "succeeded"].includes(visibleUpload.entry.status);
  const displayedMode = uploadLocked && visibleUpload ? visibleUpload.entry.replaceDocumentId ? "replace" : "related" : uploadMode;
  const displayedTarget = uploadLocked && visibleUpload ? visibleUpload.entry.replaceDocumentId : route.documentId || "";
  const previewFile = uploadLocked && visibleUpload ? visibleUpload.entry.file : file;
  const previewReplacement = uploadLocked && visibleUpload ? visibleUpload.entry.replacement : activeDocuments.find(document => document.id === displayedTarget);
  const visibleComparisonItems = safeComparison?.items || [];
  const originalReport = baselineRun?.project_id === projectId && baselineRun.status === "completed" ? baselineRun : null;
  const recheckReport = originalReport && recheckRun && recheckRun.project_id === projectId &&
    recheckRun.id === route.recheckRunId && recheckRun.status === "completed" &&
    recheckRun.comparison_baseline_run_id === originalReport.id ? recheckRun : null;
  const comparisonUnavailableNotice = unavailableForRoute && (route.step === "compare" || route.step === "run") ? (
    <div className="revisionEmpty" role="alert">
      <h3>这次复检比较暂不可核</h3>
      <p>{unavailableForRoute.message}</p>
      {(originalReport || recheckReport) && (
        <div className="revisionRunLinks">
          {originalReport && <a href={reportHref(projectId, originalReport.id, selectedIssue?.id)}>打开原报告</a>}
          {recheckReport && <a href={reportHref(projectId, recheckReport.id)}>打开复检报告</a>}
        </div>
      )}
    </div>
  ) : null;

  return (
    <section className="revisionReview workspaceView" aria-labelledby="revision-title">
      <header className="revisionHeader" data-baseline-run-id={baselineRun?.id || ""}>
        <div>
          <h1 id="revision-title">修订与复检</h1>
          <p>
            以你刚打开的报告为固定比较起点，上传修订稿后只比较这两次审查。
          </p>
        </div>
        {baselineRun ? (
          <a href={reportHref(projectId, baselineRun.id, selectedIssue?.id)}>
            返回基线报告
          </a>
        ) : (
          <span className="revisionBaselineUnavailable">基线运行不可用</span>
        )}
      </header>

      <nav className="revisionSteps" aria-label="修订与复检步骤">
        {revisionSteps.map((step, index) => (
          <button
            key={step}
            type="button"
            className={route.step === step ? "active" : ""}
            aria-current={route.step === step ? "step" : undefined}
            disabled={(step === "compare" && !route.recheckRunId) || (step === "inspect" && !route.inspection)}
            onClick={() => updateRoute({ step })}
          >
            <span>{index + 1}</span>
            {stepLabels[step]}
          </button>
        ))}
      </nav>

      <div className="revisionContext" aria-label="复检上下文">
        <span><small>项目</small><b>{projectName || "当前项目"}</b></span>
        <span><small>比较起点</small><b>{baselineRun ? "已固定原报告" : "原报告未加载"}</b></span>
        <span><small>冻结输入</small><b>{baselineDocuments.length} 份</b></span>
        <span><small>基线问题</small><b>{baselineIssues.length} 项</b></span>
      </div>
      <TechnicalDetails><p>原报告审查编号：<code>{baselineRun?.id || "未加载"}</code></p>{route.recheckRunId && <p>复检审查编号：<code>{route.recheckRunId}</code></p>}</TechnicalDetails>

      {!comparisonUnavailableNotice && (notice || problem) && (
        <div className={`revisionNotice ${problem ? "error" : ""}`} role={problem ? "alert" : "status"} aria-live="polite">
          <p>{problem || notice}</p>
          {problem && route.recheckRunId && (
            <button type="button" onClick={requestComparisonRefresh}>
              重新读取差异
            </button>
          )}
        </div>
      )}

      {visibleUpload && (
        <aside className="revisionTarget" aria-label="修订稿上传状态" role="status" aria-live="polite">
          <small>{visibleUpload.entry.status === "succeeded" ? "上传已保存" : visibleUpload.entry.status === "unknown" ? "上传结果待核对" : visibleUpload.entry.status === "uploading" ? "正在上传" : "本次上传"}</small>
          <b>{visibleUpload.entry.receipt?.name || visibleUpload.entry.file.name}{visibleUpload.entry.receipt ? ` · v${visibleUpload.entry.receipt.version}` : ""}</b>
          <p>上传文件：{visibleUpload.entry.file.name}</p>
          <p>{visibleUpload.entry.replaceDocumentId ? `替换 ${visibleUpload.replacementName} · v${visibleUpload.replacementVersion}` : "新增相关文档"} · {visibleUpload.entry.documentRole} · {visibleUpload.entry.storyScope}</p>
          {visibleUpload.entry.status === "unknown" && (
            <>
              <p>请求可能已经保存，请先核对项目文档；不要改换文件或版本关系重复提交。安全重试只发送同一份文件和同一操作标识，已保存时将返回原版本。</p>
              <div className="revisionFormActions">
                <button type="button" disabled={uploading || !baselineReady} onClick={() => void sendRevisionUpload(true)}>{uploading ? "正在核对上传…" : "安全重试同一上传"}</button>
                <a href={workspacePath("projects", projectId)} target="_blank" rel="noopener noreferrer">在新标签页核对项目文档</a>
              </div>
            </>
          )}
          {visibleUpload.entry.status === "succeeded" && visibleUpload.refresh === "failed" && (
            <>
              <p>新版本已保存，当前项目资料尚未重新读取。只需重新读取，不会再次上传或自动启动复检。</p>
              <button type="button" disabled={uploading} onClick={() => void reloadSavedUpload()}>{uploading ? "正在读取项目资料…" : "重新读取项目资料"}</button>
            </>
          )}
          {visibleUpload.entry.status === "succeeded" && visibleUpload.refresh === "reading" && <p>新版本已保存，正在重新读取项目资料…</p>}
          {visibleUpload.entry.status === "succeeded" && visibleUpload.refresh === "ready" && route.step === "upload" && (
            <button type="button" onClick={beginAnotherUpload}>上传另一份修订稿</button>
          )}
        </aside>
      )}

      {route.step === "review" && (
        <div className="revisionStage revisionIssueStage">
          <div className="revisionStageHead">
            <div><h2>选择要处理的问题</h2><p>选择只用于定位与记录修订目标，不会改变原报告或自动改写正文。</p></div>
            <b>{baselineIssues.length} 项</b>
          </div>
          {baselineReady && <section className="revisionRunLedger revisionBaselineLedger" aria-label="原报告与冻结用稿">
            <header><div><small>固定比较起点</small><h3>原报告与当次用稿</h3></div></header>
            <p>下列版本来自原报告的冻结记录，不会用当前文稿替代。</p>
            <FrozenInputList documents={baselineDocuments} />
          </section>}
          {!baselineReady ? (
            <div className="revisionEmpty">
              <h3>这个运行不能作为复检基线</h3>
              <p>复检需要一条已完成且包含冻结输入的运行，页面不会拿当前文档冒充历史输入。</p>
            </div>
          ) : baselineIssues.length === 0 ? (
            <div className="revisionEmpty"><h3>基线报告没有确认问题</h3><p>这里的零不代表故事没有问题或问题已经解决。可以返回报告查看待澄清项，或在文稿变化后重新开始普通校验。</p></div>
          ) : (
            <div className="revisionIssueList">
              {baselineIssues.map((issue) => (
                <article
                  id={`revision-issue-${issue.id}`}
                  key={issue.id}
                  className={route.issueId === issue.id ? "selected" : ""}
                >
                  <button type="button" aria-pressed={route.issueId === issue.id} onClick={() => updateRoute({ issueId: issue.id })}>
                    <span>{issueCategoryLabels[issue.category] || issue.category} · {severityLabels[issue.severity] || issue.severity} · {Math.round(issue.confidence * 100)}%</span>
                    <b>{issue.title}</b>
                    <p>{issue.explanation}</p>
                    <small>{issue.evidence[0] ? `${issue.evidence[0].document_name}:${issue.evidence[0].line_start}` : "证据待核对"}</small>
                  </button>
                  {route.issueId === issue.id && (
                    <div className="revisionIssueDetail">
                      {issue.evidence.map((evidence, index) => (
                        <blockquote key={`${evidence.document_id}:${evidence.line_start}:${index}`}>
                          <b>{evidence.document_name}:{evidence.line_start}{evidence.line_end !== evidence.line_start ? `–${evidence.line_end}` : ""}</b>
                          {evidence.text}
                        </blockquote>
                      ))}
                      <p><b>修订建议：</b>{issue.suggestion}</p>
                      <button
                        type="button"
                        onClick={() => updateRoute({
                          step: "upload",
                          documentId: null,
                        })}
                      >
                        上传处理此问题的新版本
                      </button>
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}
        </div>
      )}

      {route.step === "upload" && (
        <div className="revisionStage">
          <div className="revisionStageHead"><div><h2>上传修订后的文档</h2><p>所选文件及重试标识仅留在本页内存，不会写入浏览器存储。刷新后需要重新选择；若之前结果待核对，应先核对项目文档，避免重复导入。已成功上传的版本保存在项目中。</p></div></div>
          {!baselineReady && (
            <aside className="revisionTarget" role="status" aria-label="复检基线尚未核验">
              <b>基线尚未核验或不可用于复检</b>
              <p>仅已完成且包含冻结输入的基线运行可上传修订稿。请等待基线读取完成，或返回报告核对；当前上传字段和提交已禁用。</p>
              <a href={workspacePath("report", projectId, baselineRun?.id)}>{baselineRun ? "返回基线报告核对" : "返回项目报告核对"}</a>
            </aside>
          )}
          {selectedIssue && (
            <aside className="revisionTarget">
              <small>当前修订目标</small><b>{selectedIssue.title}</b>
              <p>{selectedIssue.evidence[0]?.document_name}:{selectedIssue.evidence[0]?.line_start} · {selectedIssue.suggestion}</p>
            </aside>
          )}
          <form className="revisionUpload" onSubmit={(event) => void uploadRevision(event)}>
            <fieldset disabled={uploadLocked}>
              <legend>版本关系</legend>
              <label htmlFor="revision-mode-replace"><input id="revision-mode-replace" type="radio" name="revision-mode" value="replace" checked={displayedMode === "replace"} onChange={() => {
                setUploadMode("replace");
                if (file) {
                  const validation = validateRevisionUploadSelection("replace", file.name, route.documentId, documents);
                  setProblem(validation.ok ? "" : validation.message);
                }
              }} />替换现有文档，生成新版本</label>
              <label htmlFor="revision-mode-related"><input id="revision-mode-related" type="radio" name="revision-mode" value="related" checked={displayedMode === "related"} onChange={() => {
                setUploadMode("related");
                if (file) {
                  const validation = validateRevisionUploadSelection("related", file.name, route.documentId, documents);
                  setProblem(validation.ok ? "" : validation.message);
                }
              }} />新增相关文档</label>
            </fieldset>
            {displayedMode === "replace" && (
              <label className="revisionField" htmlFor="revision-document">
                <span>替换目标</span>
                <select id="revision-document" name="document" value={displayedTarget || ""} disabled={uploadLocked} onChange={(event) => {
                  const documentId = event.target.value || null;
                  updateRoute({ documentId }, true);
                  if (file) {
                    const validation = validateRevisionUploadSelection("replace", file.name, documentId, documents);
                    setProblem(validation.ok ? "" : validation.message);
                  }
                }}>
                  <option value="">选择当前文档</option>
                  {visibleUpload?.entry.replaceDocumentId && !activeDocuments.some((document) => document.id === visibleUpload.entry.replaceDocumentId) && <option value={visibleUpload.entry.replaceDocumentId}>{visibleUpload.replacementName} · v{visibleUpload.replacementVersion}（本次固定目标）</option>}
                  {activeDocuments.map((document) => <option key={document.id} value={document.id}>{document.name} · v{document.version}</option>)}
                </select>
              </label>
            )}
            <label className="revisionField" htmlFor="revision-file">
              <span>修订稿文件</span>
              <input
                ref={fileInput}
                id="revision-file"
                name="file"
                type="file"
                accept={supportedUploadAccept}
                disabled={uploadLocked}
                onChange={(event) => {
                  const nextFile = event.target.files?.[0] || null;
                  setFile(nextFile);
                  if (!nextFile) {
                    setProblem("");
                    return;
                  }
                  const validation = validateRevisionUploadSelection(
                    uploadMode,
                    nextFile.name,
                    route.documentId,
                    documents,
                  );
                  setProblem(validation.ok ? "" : validation.message);
                }}
              />
              <small>支持 {supportedUploadLabel}；一次上传 1 份。改名或换格式后，请明确选择原文稿；保存时保留原文稿名称和版本链，不按新文件名猜测对应关系。</small>
            </label>
            {previewFile && displayedMode === "replace" && <aside className="revisionTarget revisionMappingPreview" aria-label="上传目标对应">
              <b>上传文件“{previewFile.name}” → {previewReplacement ? `将更新“${previewReplacement.name}” · v${previewReplacement.version}` : "请选择原文稿"}</b>
              <p>请核对对应关系。点击“保存新版本”后保留原文稿名称；文件仍按本次上传格式解析，不还原原 Word 的排版或批注。</p>
            </aside>}
            <label className="revisionField" htmlFor="revision-role">
              <span>文档类型</span>
              <select id="revision-role" name="role" value={uploadLocked && visibleUpload ? visibleUpload.entry.documentRole || role : role} disabled={uploadLocked} onChange={(event) => setRole(event.target.value as DocumentRole)}>
                {documentRoles.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label className="revisionField" htmlFor="revision-scope">
              <span>故事作用域</span>
              <input id="revision-scope" name="scope" autoComplete="off" maxLength={80} value={uploadLocked && visibleUpload ? visibleUpload.entry.storyScope : scope} disabled={uploadLocked} onChange={(event) => setScope(event.target.value)} placeholder="例如 global 或 route_a…" />
            </label>
            <div className="revisionFormActions">
              <button type="button" onClick={() => updateRoute({ step: "review" })}>返回问题</button>
              <button type="submit" disabled={uploadLocked}>{uploading ? "上传中…" : "保存新版本"}</button>
            </div>
          </form>
        </div>
      )}

      {route.step === "inspect" && (route.inspection
        ? <RevisionInspection key={JSON.stringify([projectId, baselineRun?.id, route.inspection])}
            projectId={projectId} coordinates={route.inspection} documents={documents}
            onRefresh={onDocumentsChanged} onContextSaved={onContextSaved} onOpenProvider={onOpenProvider}
            onContinue={() => updateRoute({ step: "run" })} />
        : <div className="revisionStage"><h2>尚未指定要核对的版本</h2><p>请从本次保存收据进入核对；不会自动选择最新文稿或恢复上传成功状态。</p></div>)}

      {route.step === "run" && (
        <div className="revisionStage">
          <div className="revisionStageHead"><div><h2>确认变化并启动复检</h2><p>复检会冻结当前符合范围的资料，并与上方原报告逐项比较。</p></div></div>
          <section className="revisionCurrentPreparation" aria-label="本次复检准备状态">
            <div><small>原报告</small><b>{baselineReady ? `${baselineDocuments.length} 份冻结用稿` : "冻结用稿暂不可核对"}</b><span>{baselineReady ? "比较起点已固定，不随当前资料变化。" : "不能用当前资料补成原报告输入。"}</span></div>
            <div><small>作者回传</small><b>{route.inspection ? `已选 v${route.inspection.savedVersion}，启动前重新核对` : "未从本次上传收据指定版本"}</b><span>{route.inspection ? (inspectionCurrent ? "当前仍是活动版本，提交时还会按选材签名校验。" : "所选版本已失效，不会自动改用其他新版。") : "不会猜测哪一份当前稿是本次回传。"}</span></div>
            <div><small>本次准备</small><b>当前选材尚未冻结</b><span>只有手动点击“开始复检”并成功创建任务后，才形成新的冻结输入。</span></div>
          </section>
          {route.inspection && <div className="revisionTarget">
            <p>{inspectionCurrent ? `已选择核对 v${route.inspection.savedVersion}；启动前还会核对当前选材。` : "所选版本已不可用或不再是活动稿。本旅程不能改用其他新版继续复检，请明确另选文稿。"}</p>
            <button type="button" onClick={() => updateRoute({ step: "inspect" })}>返回所选版本原文与身份</button>
          </div>}
          <MaterialImpactView model={impact} showPrepare={false} expanded />
          <fieldset className="revisionVisualOptions">
            <legend>复检完成后的按需视图</legend>
            <label><input type="checkbox" checked={route.generateGraph} onChange={(event) => updateRoute({ generateGraph: event.target.checked }, true)} />生成关系图</label>
            <label><input type="checkbox" checked={route.generateTimeline} onChange={(event) => updateRoute({ generateTimeline: event.target.checked }, true)} />生成时间线</label>
            <small>两项默认关闭；只在复检完成后请求所选视图，不影响问题比较。</small>
          </fieldset>
          {comparisonUnavailableNotice ?? (route.recheckRunId ? (
            <div className="recheckProgress" aria-live="polite">
              <span><i aria-hidden="true" />修订稿复检</span>
              <b>{safeComparison?.status === "ready" ? "比较完成" : safeComparison?.status === "failed" ? "运行失败" : safeComparison?.status === "cancelled" ? "运行已取消" : recheckMessage}</b>
              {safeComparison?.status === "pending" && (
                <div
                  className="recheckMeter"
                  role="progressbar"
                  aria-label="复检进度"
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Math.max(0, Math.min(100, recheckProgress))}
                >
                  <i style={{ width: `${Math.max(0, Math.min(100, recheckProgress))}%` }} />
                </div>
              )}
              {streamInterrupted && safeComparison?.status === "pending" && <small>比较状态仍会定时刷新，进度流恢复后继续显示命名阶段。</small>}
              <div>
                <button type="button" disabled={comparisonLoading} onClick={requestComparisonRefresh}>{comparisonLoading ? "读取中…" : "刷新状态"}</button>
                <a href={`/app/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(route.recheckRunId)}`}>打开精确运行详情</a>
                {safeComparison?.status === "ready" && <button type="button" onClick={() => updateRoute({ step: "compare" })}>查看复检差异</button>}
              </div>
            </div>
          ) : (
            <form onSubmit={(event) => void startRecheck(event)}>
              {hasCharacterBaseline && characterReview && (
                <fieldset className="revisionVisualOptions">
                  <legend>本次复检范围</legend>
                  <label>
                    <input type="checkbox" name="character_review_enabled"
                      key={JSON.stringify([sourceBatch?.character_baseline_run_id, characterReview, activeDocuments.map(doc => doc.id)])}
                      disabled={starting || !!pendingRecheck || !inputsReady || characterReview !== "available"}
                      aria-describedby="recheck-character-cost" autoComplete="off" />
                    角色深度审查
                  </label>
                  <small id="recheck-character-cost">{characterReview === "available"
                    ? "沿用上次审查的角色基线，核对修订稿中的角色行为。勾选后将额外使用你的账户 API 额度，仅本次复检生效。"
                    : "在模型设置中配置账户模型后，即可使用角色深度审查。现在可以继续普通复检。"}</small>
                </fieldset>
              )}
              {visiblePolicyRecovery && (
                <div className="revisionNotice error">
                  <div>
                    <p role="alert"><strong>这次没有创建复检。</strong> {visiblePolicyRecovery.reason}</p>
                    {visiblePolicyRecovery.hasSignature && <p>独立审查不会和原报告比较。请在审查准备页确认本次用稿。</p>}
                  </div>
                  {visiblePolicyRecovery.hasSignature ? (
                    <div className="revisionRunLinks">
                      <a href={workspacePath("check", projectId)}>前往准备独立审查</a>
                    </div>
                  ) : (
                    <button type="button" onClick={impact.refresh} disabled={impact.loading}>重新核对本次用稿</button>
                  )}
                </div>
              )}
              <div className="revisionLaunch">
                {pendingRecheck && !starting && <p role="status">提交结果尚待核对。安全重试沿用同一次操作、选材签名和深审选择，不自动换用新的资料；刷新页面不会恢复这次提交记录。</p>}
                <p>
                  {baselineReady && characterReview && sourceBatch?.mode === "draft_review" && !hasCharacterBaseline &&
                    "原审查没有可复用的角色基线，本次按普通复检运行。"}
                  {!baselineReady ? "基线运行缺少可复现输入，不能复检。" : !inputsReady ? "请先完成上方资料变化核对，再决定是否复检。" : "复检可能调用模型并消耗 Token，模型可用性与任务额度将在提交时核对。"}
                </p>
                <button className="revisionPrimaryAction" type="submit" disabled={!baselineReady || (!inputsReady && !pendingRecheck) || starting}>
                  {starting ? "提交复检中…" : pendingRecheck ? "安全重试同一复检" : "开始复检"}
                </button>
              </div>
            </form>
          ))}
        </div>
      )}

      {route.step === "compare" && (
        <div className="revisionStage revisionComparison">
          <div className="revisionStageHead">
            <div><h2>基线与复检结果</h2><p>“本次未再检出、仍存在、新增、无法确认”来自两次冻结报告的匹配，不等于对故事质量的最终裁决。</p></div>
            {route.recheckRunId && <button type="button" disabled={comparisonLoading} onClick={requestComparisonRefresh}>{comparisonLoading ? "刷新中…" : "刷新比较"}</button>}
          </div>
          <section className="revisionRunLedger revisionComparisonRuns" aria-label="两次审查与冻结用稿">
            <article>
              <small>比较起点</small><h3>原报告</h3>
              <code>{baselineRun?.id || "未加载"}</code>
              {baselineDocuments.length ? <FrozenInputList documents={baselineDocuments} /> : <p>原报告冻结用稿暂不可核对。</p>}
            </article>
            <article>
              <small>{safeComparison ? "本次复检" : "身份待核"}</small><h3>{safeComparison ? "复检运行" : "链接中的运行"}</h3>
              <code>{route.recheckRunId || "未创建"}</code>
              {recheckDocuments.length
                ? <FrozenInputList documents={recheckDocuments} />
                : <p>此处暂不能核对复检运行的完整冻结清单。本页没有拿当前资料补写版本；请到精确运行或完整报告核对。</p>}
              {safeComparison && route.recheckRunId && <div className="revisionRunLinks"><a href={`/app/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(route.recheckRunId)}`}>查看精确运行</a></div>}
            </article>
          </section>
          {comparisonUnavailableNotice ?? (safeComparison?.status === "ready" && safeComparison.summary ? (
            <>
              <p className="revisionComparisonBoundary">可比性：{compatibilityCopy(safeComparison)}。以下数字只表示两次冻结运行的匹配结果。“本次未再检出”不是机器确认已修复，“无法确认”也不是没有问题；历史人工反馈不会替代本次证据。{safeComparison.summary.persisting > 0 && "“仍存在”是原匹配计数，可包含按同一规则配对、尚未确认同一次行为的世界规则条目。"}</p>
              <div className="comparisonSummary" aria-label="复检差异摘要">
                {(["no_longer_detected", "persisting", "new", "unverifiable"] as const).map((outcome) => (
                  <button key={outcome} type="button" className={`${outcome} ${route.outcome === outcome ? "active" : ""}`} aria-pressed={route.outcome === outcome} onClick={() => updateRoute({ outcome, page: 1 }, true)}>
                    <span>{outcomeLabels[outcome]}</span><b>{safeComparison.summary![outcome]}</b>
                  </button>
                ))}
                <button type="button" className={route.outcome === "all" ? "active" : ""} aria-pressed={route.outcome === "all"} onClick={() => updateRoute({ outcome: "all", page: 1 }, true)}><span>查看全部</span><b>{route.outcome === "all" && safeComparison.page ? safeComparison.page.total : safeComparison.summary.no_longer_detected + safeComparison.summary.persisting + safeComparison.summary.new + safeComparison.summary.unverifiable}</b></button>
              </div>
              <div className="comparisonMeta">
                <span>基线 {safeComparison.summary.total_baseline} 项</span><span>复检 {safeComparison.summary.total_target} 项</span>
                {typeof safeComparison.summary.actionable_no_longer_detected === "number" && <span>本次未再检出中，可行动项 {safeComparison.summary.actionable_no_longer_detected}</span>}
                {!!safeComparison.summary.baseline_false_positive && <span>基线含 {safeComparison.summary.baseline_false_positive} 项历史误报反馈</span>}
                {visualState === "generating" && <span>正在生成所选视图…</span>}
                {visualState === "ready" && <span>所选关系视图已生成</span>}
                {visualState === "failed" && <span>关系视图生成失败，可稍后从关系与时间页重试</span>}
              </div>
              {safeComparison.page && safeComparison.page.total > safeComparison.page.limit && (
                <nav className="comparisonPagination" aria-label="复检差异分页">
                  <span>
                    第 {Math.floor(safeComparison.page.offset / safeComparison.page.limit) + 1} 页 · 共 {safeComparison.page.total} 项
                  </span>
                  <div>
                    <button type="button" disabled={safeComparison.page.offset === 0} onClick={() => updateRoute({ page: Math.max(1, route.page - 1) })}>上一页</button>
                    <button type="button" disabled={!safeComparison.page.has_more} onClick={() => updateRoute({ page: route.page + 1 })}>下一页</button>
                  </div>
                </nav>
              )}
              {visibleComparisonItems.length ? (
                <div className="comparisonList">
                  {visibleComparisonItems.map((item, index) => {
                    const issue = issueForItem(item);
                    const itemId = itemIdentifier(item, index);
                    const worldRuleFieldMatch = isWorldRuleFieldMatch(item);
                    const baselineIssueId = item.baseline_issue?.id;
                    const originalIssueHref = originalReport && safeComparison.baseline_run_id === originalReport.id &&
                      typeof baselineIssueId === "string" && baselineIssueId.trim()
                      ? reportHref(projectId, safeComparison.baseline_run_id, baselineIssueId)
                      : null;
                    return <article id={`comparison-${itemId}`} key={`${item.outcome}:${itemId}`} className={item.outcome}>
                      <header>
                        <span>{worldRuleFieldMatch ? "同规则匹配 · 未确认同一次行为" : outcomeLabels[item.outcome] || "无法确认"}</span>
                        <small>{worldRuleFieldMatch ? "按规则字段配对，请对照两侧原文。" : matchDescription(item)}</small>
                      </header>
                      <h3>{issue?.title || "问题记录不可用"}</h3>
                      {feedbackCopy(item) && <p className="comparisonFeedback">{feedbackCopy(item)}</p>}
                      <div className="comparisonEvidence">
                        <section><b>原报告证据</b>{item.baseline_issue?.evidence?.length ? item.baseline_issue.evidence.map((evidence, evidenceIndex) => <blockquote key={`before:${evidenceIndex}`}><b>{evidence.document_name}:{evidence.line_start}</b>{evidence.text}</blockquote>) : <p>原报告中没有对应问题。</p>}</section>
                        <section><b>复检证据</b>{item.target_issue?.evidence?.length ? item.target_issue.evidence.map((evidence, evidenceIndex) => <blockquote key={`after:${evidenceIndex}`}><b>{evidence.document_name}:{evidence.line_start}</b>{evidence.text}</blockquote>) : <p>{item.outcome === "no_longer_detected" ? "本次复检未再次检出；这不等同于机器确认问题已修复。" : "没有足够证据确认结果。"}</p>}</section>
                      </div>
                      {(originalIssueHref || item.target_issue) && (
                        <div className="revisionRunLinks">
                          {originalIssueHref && <a className="comparisonReportLink" href={originalIssueHref}>在原报告中打开</a>}
                          {item.target_issue && <a className="comparisonReportLink" href={reportHref(projectId, route.recheckRunId!, item.target_issue.id)}>在复检报告中打开</a>}
                        </div>
                      )}
                    </article>;
                  })}
                </div>
              ) : <div className="revisionEmpty"><h3>该分类下没有问题</h3><p>切换上方分类查看其它变化。</p></div>}
              <div className="comparisonActions">
                {route.recheckRunId && <a href={reportHref(projectId, route.recheckRunId)}>打开完整复检报告</a>}
                {route.recheckRunId && (route.generateGraph || route.generateTimeline) && <a href={`/app/projects/${encodeURIComponent(projectId)}/runs/${encodeURIComponent(route.recheckRunId)}/visuals`}>打开关系与时间视图</a>}
              </div>
            </>
          ) : (
            <div className="revisionEmpty">
              <h3>{safeComparison?.status === "failed" ? "复检运行失败" : safeComparison?.status === "cancelled" ? "复检运行已取消" : "复检结果尚未就绪"}</h3>
              <p>保留这个链接即可稍后返回；页面不会改用其他运行结果。</p>
              {route.recheckRunId && <button type="button" onClick={() => updateRoute({ step: "run" })}>查看复检状态</button>}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
