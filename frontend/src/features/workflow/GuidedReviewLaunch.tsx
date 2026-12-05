import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../../api/client";
import type { WorkspaceView } from "../../routing";
import type { ProviderConnectionView } from "../../providerConnection";
import { baselineEmptyMessage } from "./baselineEmpty";
import {
  baselineBuildSummary,
  fetchCharacterBaselineStatus,
  hasReadyCharacterBaseline,
  type CharacterBaselineStatus,
} from "./baselineStatus";
import {
  analysisRunRequest,
  blocksDraftOnlyReview,
  draftIdentityReviewTasks,
  findCurrentBaselineRun,
  guidedDocumentState,
  hasCompletedBaselineRun,
  isBaselineDocument,
  isConfirmed,
  type AnalysisRunRequest,
  type BaselineRunSummary,
  type ScopedGuidedDocument,
  type ReviewSensitivity,
} from "./guidedReview";
import ReviewInputPlanPanel from "./ReviewInputPlanPanel";
import { exactPublishedHistorySource, rulesOnlySubmitRequest, type FormatRevisionTarget } from "./reviewInputPlan";
import type { FormatRevisionReturn, FormatRevisionSelection } from "./formatRevisionHandoff";
import useReviewInputPlan, { planFailure } from "./useReviewInputPlan";

type RunSummary = BaselineRunSummary;

type Props = {
  projectId: string;
  selectionUserId: string;
  selectionWorkspaceId: string;
  documents: ScopedGuidedDocument[];
  runs: RunSummary[];
  busy: boolean;
  projectLoading: boolean;
  providerLabel: string;
  providerTone: string;
  characterReview?: ProviderConnectionView["characterReview"];
  onStart: (request: AnalysisRunRequest) => Promise<void>;
  onRefreshDocuments: (signal: AbortSignal) => Promise<boolean>;
  activeBaselineId?: string;
  onOpenRun: (id: string) => void;
  onNavigate: (view: WorkspaceView) => void;
  onConfirmDocumentIdentity: (documentId: string, documentVersion: number) => void;
  formatRevisionReturn?: FormatRevisionReturn;
  onOpenTargetFormatRevision?: (selection: FormatRevisionSelection) => void;
  canOpenTargetFormatRevision?: (target: FormatRevisionTarget) => boolean;
  onOpenHistoryFormatRevision?: (selection: FormatRevisionSelection) => void;
  canOpenHistoryFormatRevision?: (target: FormatRevisionTarget) => boolean;
};

type ProfileState = {
  loading: boolean;
  error: string;
  projectId: string | null;
  owner: string | null;
  requestedRunId: string | null;
  status: CharacterBaselineStatus | null;
};

const sensitivityOptions: Array<{
  value: ReviewSensitivity;
  label: string;
  detail: string;
}> = [
  { value: "conservative", label: "谨慎", detail: "证据不足时更少报告角色变化" },
  { value: "balanced", label: "平衡", detail: "角色变化的准确率与发现能力兼顾" },
  { value: "exploratory", label: "探索", detail: "发现更多角色变化线索，需更多人工复核" },
];
const maxReviewTargets = 256;

function selectionStorageKey(userId: string, workspaceId: string, projectId: string): string {
  return `loreguard:guided-review:drafts:${JSON.stringify([userId, workspaceId, projectId])}`;
}

function readDraftSelection(storageKey: string): string[] {
  try {
    const value = JSON.parse(window.sessionStorage.getItem(storageKey) || "[]");
    return Array.isArray(value)
      ? Array.from(new Set(value.filter((id): id is string => typeof id === "string" && id.length > 0 && id.length <= 200))).slice(0, 500)
      : [];
  } catch {
    return [];
  }
}

function saveDraftSelection(storageKey: string, ids: string[]): void {
  try {
    window.sessionStorage.setItem(storageKey, JSON.stringify(ids));
  } catch {
    // Session storage is optional; selection still works for this visit.
  }
}

export default function GuidedReviewLaunch({
  projectId,
  selectionUserId,
  selectionWorkspaceId,
  documents,
  runs,
  busy,
  projectLoading,
  providerLabel,
  providerTone,
  characterReview,
  onStart,
  onRefreshDocuments,
  activeBaselineId,
  onOpenRun,
  onNavigate,
  onConfirmDocumentIdentity,
  formatRevisionReturn,
  onOpenTargetFormatRevision,
  canOpenTargetFormatRevision,
  onOpenHistoryFormatRevision,
  canOpenHistoryFormatRevision,
}: Props) {
  const storageKey = selectionStorageKey(selectionUserId, selectionWorkspaceId, projectId);
  const documentState = useMemo(() => guidedDocumentState(documents), [documents]);
  const [sensitivity, setSensitivity] = useState<ReviewSensitivity>(formatRevisionReturn?.sensitivity ?? "balanced");
  const [draftSelection, setDraftSelection] = useState(() => ({
    storageKey,
    ids: formatRevisionReturn?.selectedIds ?? readDraftSelection(storageKey),
  }));
  const [action, setAction] = useState<"baseline" | "review" | null>(null);
  const [actionError, setActionError] = useState("");
  const [reviewError, setReviewError] = useState("");
  const [deepReviewSelection, setDeepReviewSelection] = useState<string | null>(null);
  const [statusRefresh, setStatusRefresh] = useState(0);
  const launchRef = useRef<symbol | null>(null);
  const [profiles, setProfiles] = useState<ProfileState>({
    loading: false,
    error: "",
    projectId: null,
    owner: null,
    requestedRunId: null,
    status: null,
  });
  const baselineRunCompleted = hasCompletedBaselineRun(runs);
  const currentBaselineRun = findCurrentBaselineRun(documents, runs);
  const unresolvedFormal = documentState.active.filter((document) =>
    blocksDraftOnlyReview(document) && (!isBaselineDocument(document) || !isConfirmed(document)),
  );

  const confirmedDraftIdKey = documentState.confirmedDrafts.map((document) => document.id).join(":");
  const confirmedDraftIds = new Set(documentState.confirmedDrafts.map((document) => document.id));
  const selectedDraftIds = draftSelection.storageKey === storageKey
    ? draftSelection.ids.filter((id) => confirmedDraftIds.has(id))
    : [];

  useEffect(() => {
    if (draftSelection.storageKey !== storageKey) {
      setDraftSelection({ storageKey, ids: readDraftSelection(storageKey) });
    }
  }, [storageKey, draftSelection.storageKey]);

  useEffect(() => {
    if (projectLoading || documents.length === 0 || draftSelection.storageKey !== storageKey) return;
    setDraftSelection((current) => {
      if (current.storageKey !== storageKey) return current;
      const next = current.ids.filter((id) => confirmedDraftIds.has(id));
      if (next.length === current.ids.length && !formatRevisionReturn) return current;
      saveDraftSelection(storageKey, next);
      return next.length === current.ids.length ? current : { storageKey, ids: next };
    });
  }, [storageKey, projectLoading, documents.length, confirmedDraftIdKey, draftSelection.storageKey, formatRevisionReturn]);

  useEffect(() => {
    if (!projectId || !currentBaselineRun || unresolvedFormal.length) {
      setProfiles({ loading: false, error: "", projectId: null, owner: null, requestedRunId: null, status: null });
      return;
    }
    const controller = new AbortController();
    setProfiles({ loading: true, error: "", projectId, owner: storageKey, requestedRunId: currentBaselineRun.id, status: null });
    void fetchCharacterBaselineStatus(projectId, currentBaselineRun.id, controller.signal)
      .then((status) => {
        if (controller.signal.aborted) return;
        setProfiles({
          loading: false,
          error: "",
          projectId,
          owner: storageKey,
          requestedRunId: currentBaselineRun.id,
          status,
        });
      })
      .catch((error) => {
        if (controller.signal.aborted || (error instanceof DOMException && error.name === "AbortError")) return;
        setProfiles({
          loading: false,
          error: "暂时无法读取角色基线汇总。未知状态不会视作 OOC 基线已就绪；已确认正式资料仍可用于其他一致性审查。",
          projectId,
          owner: storageKey,
          requestedRunId: currentBaselineRun.id,
          status: null,
        });
      });
    return () => controller.abort();
  }, [projectId, storageKey, currentBaselineRun?.id, unresolvedFormal.length, statusRefresh]);

  useEffect(() => {
    // The component can be reused when the selected project, account, or
    // baseline changes. Discard the previous scope's pending action and copy.
    setAction(null);
    setActionError("");
    setReviewError("");
    return () => {
      launchRef.current = null;
    };
  }, [projectId, currentBaselineRun?.id, storageKey]);

  const profileScopeMatches = profiles.projectId === projectId && profiles.owner === storageKey &&
    profiles.requestedRunId === currentBaselineRun?.id;
  const status = profileScopeMatches ? profiles.status : null;
  const profilesLoading = Boolean(currentBaselineRun) && (profiles.loading || !profileScopeMatches);
  const pendingCandidates = status?.pending_candidate_count ?? 0;
  const confirmedItems = status?.confirmed_trait_count ?? 0;
  const draftOnlyAvailable = !projectLoading &&
    documentState.active.length > 0 &&
    !documentState.active.some(blocksDraftOnlyReview);
  const identityReviewTasks = projectLoading ? [] : draftIdentityReviewTasks(documents);
  const identityReviewTaskIds = new Set(identityReviewTasks.map(task => task.id));
  const excludedDraftOnlyDocuments = documentState.active.filter((document) =>
    !documentState.confirmedDrafts.some((draft) => draft.id === document.id),
  );
  const otherExcludedDraftOnlyDocuments = excludedDraftOnlyDocuments.filter(document =>
    !identityReviewTaskIds.has(document.id),
  );
  const contextsReady =
    documentState.baseline.length > 0 &&
    unresolvedFormal.length === 0;
  const profilesReady =
    contextsReady &&
    Boolean(currentBaselineRun) &&
    !profilesLoading &&
    !profiles.error &&
    hasReadyCharacterBaseline(currentBaselineRun, status);
  const deepReviewKey = characterReview === "available" && profilesReady && currentBaselineRun
    ? JSON.stringify([storageKey, currentBaselineRun.id])
    : null;
  const deepReviewChecked = deepReviewKey !== null && deepReviewSelection === deepReviewKey;
  useEffect(() => { setDeepReviewSelection(null); }, [deepReviewKey]);
  const baselineActionDisabled = projectLoading || busy || Boolean(activeBaselineId) || Boolean(action) || characterReview === "needs_account_model";
  const emptyMessage = baselineEmptyMessage(status?.baseline_empty_reason, status?.baseline_evidence_checks);
  const buildSummary = baselineBuildSummary(status?.build_diagnostics);
  const formalFallbackAvailable = contextsReady && !profilesReady &&
    (!currentBaselineRun || !profilesLoading);
  const draftsReady = (profilesReady || draftOnlyAvailable || formalFallbackAvailable) &&
    documentState.confirmedDrafts.length > 0;
  const selectedDrafts = documentState.confirmedDrafts.filter(document => selectedDraftIds.includes(document.id));
  const draftRequest = draftsReady && !projectLoading && selectedDraftIds.length > 0 && selectedDraftIds.length <= maxReviewTargets ? {
    ...analysisRunRequest("draft_review", sensitivity, selectedDraftIds, draftOnlyAvailable),
    ...(deepReviewChecked && currentBaselineRun ? { character_review_enabled: true as const, character_baseline_run_id: currentBaselineRun.id } : {}),
  } : null;
  const planScope = draftRequest ? JSON.stringify([storageKey, draftRequest,
    selectedDrafts.map(document => [document.id, document.name, document.version])]) : "";
  // Only repair advice depends on the still-current active version and context.
  // Leave the normal signed plan's cache key and request unchanged.
  const repairContext = useMemo(() => JSON.stringify(documents.filter(row => row.active).map(row => {
    const context = row.narrative_context;
    return [row.project_id, row.id, row.name, row.version, row.document_role, context?.resolution_state,
      context?.publication_status, context?.context_revision, context?.revision, context?.scope_sha256];
  })), [documents]);
  const candidate = draftRequest ? { scope: planScope, request: draftRequest, selected: selectedDrafts, repairContext, documents } : null;
  const manualFormatCheck = formatRevisionReturn
    ? `“${formatRevisionReturn.target.name}”v${formatRevisionReturn.target.version} 的旧核对已失效。请刷新资料后重新核对本次用稿；没有启动审查。`
    : undefined;
  const inputPlan = useReviewInputPlan({ projectId, owner: storageKey, candidate, onRefreshDocuments, manualCheckMessage: manualFormatCheck });
  const expectedFormatRevision = formatRevisionReturn?.newer;
  const historyFormatReturn = formatRevisionReturn?.kind === "history" ? expectedFormatRevision ?? undefined : undefined;
  const exactReturnedRevision = expectedFormatRevision && selectedDrafts.some(row => row.id === expectedFormatRevision.id &&
    row.name === expectedFormatRevision.name && row.version === expectedFormatRevision.version);
  const returnNotice = formatRevisionReturn?.kind === "history"
    ? !historyFormatReturn ? "未能核实这份历史章的修订版；即使旧格式提示不再出现，也不能据此认定新版已经作为背景。" : null
    : formatRevisionReturn && (!exactReturnedRevision
    ? "原格式问题尚未由本次预览核清。没有把未能核实的修订自动加入；请在当前资料中核对版本和身份。"
    : inputPlan.state.status === "ready" && (!inputPlan.state.plan.structuredInputPreflight ||
      inputPlan.state.plan.structuredInputPreflight.status !== "checked")
      ? "本次预检没有核完所选新稿，不能把旧格式提示视为已修好。"
      : null);
  useEffect(() => { setReviewError(""); }, [planScope]);

  async function startBaseline() {
    if (!contextsReady || baselineActionDisabled) return;
    try {
      setAction("baseline");
      setActionError("");
      await onStart({
        ...analysisRunRequest("baseline_build", sensitivity),
        ...(characterReview === "available" ? { character_review_enabled: true } : {}),
      });
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "角色基线任务没有启动，请重试。");
    } finally {
      setAction(null);
    }
  }

  async function startDraftReview() {
    const confirmedState = inputPlan.state;
    if (!draftRequest || busy || action || launchRef.current || !planScope ||
      (confirmedState.status !== "ready" && confirmedState.status !== "rules_ready") || confirmedState.scope !== planScope) return;
    const launch = Symbol("draft review");
    const rulesOnly = confirmedState.status === "rules_ready";
    const submission = confirmedState.status === "rules_ready"
      ? rulesOnlySubmitRequest(confirmedState.request, confirmedState.plan)
      : { ...draftRequest, expected_review_plan_signature: confirmedState.plan.signature };
    launchRef.current = launch;
    try {
      setAction("review");
      setReviewError("");
      await onStart(submission);
      if (launchRef.current === launch) {
        if (rulesOnly) inputPlan.invalidate(planScope, { status: "changed", message: "已提交本次规则预检，请在任务与记录中核对结果。" });
        setDeepReviewSelection(null);
      }
    } catch (error) {
      if (launchRef.current !== launch) return;
      if (rulesOnly) {
        inputPlan.invalidate(planScope, { status: "changed", message: error instanceof ApiError && error.status === 409
          ? "这次规则用稿确认已不能提交。没有切换到其他审查方式，请重新核对用稿。"
          : "无法确认本次规则预检是否已创建。请先核对任务与记录，再决定是否重新核对用稿。" });
        return;
      }
      const failure = planFailure(error);
      if (failure.status === "changed" || error instanceof ApiError && error.status === 409) inputPlan.invalidate(planScope, failure);
      else setReviewError(error instanceof ApiError ? `无法启动新稿审查：${error.message}` : "无法确认任务是否已启动。请先到“任务与记录”核对，再决定是否重试。");
    } finally {
      if (launchRef.current === launch) {
        launchRef.current = null;
        setAction(null);
      }
    }
  }

  function toggleDraft(documentId: string) {
    setDraftSelection((current) => {
      const visible = current.storageKey === storageKey
        ? current.ids.filter((id) => confirmedDraftIds.has(id))
        : [];
      const next = visible.includes(documentId)
        ? visible.filter((id) => id !== documentId)
        : [...visible, documentId];
      saveDraftSelection(storageKey, next);
      return { storageKey, ids: next };
    });
    setReviewError("");
  }

  const reviewPreferences = <details className="reviewPreferences">
    <summary>审查偏好：{sensitivityOptions.find(option => option.value === sensitivity)?.label}</summary>
    <fieldset className="sensitivityControl">
      <legend>角色变化敏感度</legend>
      {sensitivityOptions.map((option) => (
        <label key={option.value} title={option.detail}>
          <input
            type="radio"
            name="review-sensitivity"
            value={option.value}
            checked={sensitivity === option.value}
            onChange={() => setSensitivity(option.value)}
            disabled={busy || Boolean(action)}
          />
          <span>{option.label}</span>
        </label>
      ))}
    </fieldset>
  </details>;

  const foundationPanel = !draftOnlyAvailable ? <details className="reviewFoundations" open={!draftsReady}>
    <summary><span>审查依据与角色覆盖</span><small>{draftsReady ? "已具备开始条件，可按需核对" : "需要先完成这些准备"}</small></summary>
    <ol className="guidedStages guidedFoundationStages" aria-label="审查依据准备">
      <li className={contextsReady ? "complete" : "current"}>
        <span className="stageNumber" aria-hidden="true">1</span>
        <div className="stageBody">
          <header>
            <div><h3>确认正式资料</h3><p>角色设定、世界观和已发布剧情先成为可靠依据。</p></div>
            <b>{contextsReady ? "已就绪" : "待处理"}</b>
          </header>
          {projectLoading ? (
            <p className="stageNotice">正在读取资料状态…</p>
          ) : documentState.baseline.length === 0 ? (
            <p className="stageNotice warning">还没有可建立基线的正式资料。请确认世界观、角色档案或已发布历史章节；参考材料不会自动成为基线。</p>
          ) : unresolvedFormal.length > 0 ? (
            <p className="stageNotice warning">
              {unresolvedFormal.length} 份可能作为正式背景的资料仍需核对类型、发布状态或确认：
              {unresolvedFormal.slice(0, 3).map((document) => document.name).join("、")}
              {unresolvedFormal.length > 3 ? " 等" : ""}
            </p>
          ) : (
            <p className="stageNotice success">{documentState.baseline.length} 份正式资料已确认，可建立角色基线。</p>
          )}
          {!contextsReady && <button type="button" onClick={() => onNavigate("projects")}>前往确认资料</button>}
        </div>
      </li>

      <li className={profilesReady ? "complete" : contextsReady ? "current" : "locked"}>
        <span className="stageNumber" aria-hidden="true">2</span>
        <div className="stageBody">
          <header>
            <div><h3>建立并确认角色基线</h3><p>{formalFallbackAvailable
              ? "可选增强：AI 从正式资料归纳候选，只有你确认的特征才用于提高角色 OOC 覆盖。其他一致性审查可先进行。"
              : "AI 从正式资料归纳候选；只有你确认的条目才进入角色档案。"}</p></div>
            <b>{activeBaselineId && contextsReady ? "建档中" : profilesReady ? "已就绪" : contextsReady ? "可选增强" : "待确认资料"}</b>
          </header>
          {characterReview === "available" && contextsReady && (
            <p className="stageNotice">建立或重新建立基线会调用你的账户模型。候选设定由你逐条确认。</p>
          )}
          {characterReview === "needs_account_model" && contextsReady && (
            <p className="stageNotice warning">建立角色基线需要账户模型。<button type="button" onClick={() => onNavigate("provider")}>前往模型设置</button></p>
          )}
          {!contextsReady ? (
            <p className="stageNotice">完成上一步后才能开始角色归纳，页面不会绕过未确认上下文。</p>
          ) : activeBaselineId ? (
            <div className="stageStatusRecovery">
              <p className="stageNotice" role="status">角色建档已提交，正在排队或处理资料。完成后可以回来核对设定。</p>
              <button type="button" onClick={() => onOpenRun(activeBaselineId)}>查看建档进度</button>
            </div>
          ) : !currentBaselineRun ? (
            <>
              <p className={`stageNotice ${baselineRunCompleted ? "warning" : ""}`}>
                {baselineRunCompleted
                  ? "旧建档和当前正式资料无法核对为同一次输入：资料可能已更新，或当时的依据未完整保存。旧结果不会作为当前角色深审的基线。"
                  : "正式资料只作为背景输入，不会被当作本次待审新稿。"}
              </p>
              {baselineRunCompleted && <div className="baselineRecoveryActions">
                <button type="button" onClick={() => onNavigate("audit")}>前往任务与记录</button>
              </div>}
              <div className="baselineRebuildAction">
                <button className="quietPrimary" type="button" disabled={baselineActionDisabled} onClick={() => void startBaseline()}>
                  {action === "baseline" ? "正在启动…" : baselineRunCompleted ? "重新建立角色基线" : "建立角色基线"}
                </button>
                {baselineRunCompleted && <small>重新建档会创建新任务，可能使用模型额度。</small>}
              </div>
            </>
          ) : profilesLoading ? (
            <p className="stageNotice" aria-busy="true">正在读取角色基线状态…</p>
          ) : profiles.error ? (
            <div className="stageStatusRecovery" role="alert">
              <p className="stageNotice warning">{profiles.error}</p>
              <button type="button" onClick={() => { setReviewError(""); setStatusRefresh((count) => count + 1); }}>重试读取基线状态</button>
            </div>
          ) : !status || status.baseline_run_id !== currentBaselineRun.id || status.baseline_run_status !== "completed" ? (
            <>
              <p className="stageNotice warning">无法核实这份汇总来自当前角色建档，不能据此开启角色深审。其他一致性审查仍可按现有条件运行。</p>
              <button className="quietPrimary" type="button" disabled={baselineActionDisabled} onClick={() => void startBaseline()}>重新建立角色基线</button>
            </>
          ) : status.readiness === "not_generated" && confirmedItems === 0 && pendingCandidates === 0 ? (
            <div className="stageStatusRecovery">
              <p className="stageNotice warning" role="status"><strong>{emptyMessage.title}。</strong> {emptyMessage.detail}</p>
              <div className="baselineRecoveryActions">
                {(status.baseline_empty_reason === "no_candidates" || status.baseline_empty_reason === "evidence_unconfirmed") &&
                  <button type="button" onClick={() => onNavigate("projects")}>查看正式资料</button>}
                {status.baseline_empty_reason === "provider_configuration" && characterReview !== "needs_account_model" && <button type="button" onClick={() => onNavigate("provider")}>检查模型设置</button>}
                <button type="button" onClick={() => onOpenRun(currentBaselineRun.id)}>查看本次建档记录</button>
                <button className="quietPrimary" type="button" disabled={baselineActionDisabled} onClick={() => void startBaseline()}>用现有资料重新建档</button>
              </div>
              <small>重新建档会创建新任务，可能使用模型额度。</small>
            </div>
          ) : status.model_coverage !== "full" ? (
            <div className="stageStatusRecovery">
              <div className="baselineBuildFacts" role="status">
                <p className="stageNotice warning"><strong>{status.model_coverage === "unknown" ? "角色建档范围暂无法核对" : "本次角色建档尚未覆盖完整资料"}。</strong> 这次建档只处理正式资料，还没有做本次新稿的角色深审；其他一致性审查仍可按现有条件运行。</p>
                {pendingCandidates > 0 && <p>本次建档保留了 {pendingCandidates} 条待确认候选。它们尚不是正式设定，确认候选也不会补齐未处理的资料。</p>}
                {confirmedItems > 0 && <p>项目角色档案已有 {confirmedItems} 条已确认特征；这些既有确认不表示本次建档已覆盖完整。</p>}
                {buildSummary.progress && <p>{buildSummary.progress}</p>}
                {buildSummary.reasons.length > 0 ? <>
                  <p>本次建档记录中的原因：</p>
                  <ul>{buildSummary.reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
                </> : <p>本次记录没有可核对的具体原因。</p>}
                <p>这些是运行层面的情况，未定位到具体文稿或行，也不代表某条候选有误。</p>
              </div>
              <div className="baselineRecoveryActions" role="group" aria-label="核对本次建档">
                {(pendingCandidates > 0 || confirmedItems > 0) && <button type="button" onClick={() => onNavigate("characters")}>前往项目角色档案</button>}
                <button type="button" onClick={() => onOpenRun(currentBaselineRun.id)}>查看本次建档记录</button>
              </div>
              <div className="baselineRebuildAction">
                <button className="quietPrimary" type="button" disabled={baselineActionDisabled} onClick={() => void startBaseline()}>
                  {action === "baseline" ? "正在启动…" : "用现有资料重新建档"}
                </button>
                <small>重新建档会创建新任务，可能使用模型额度；不会开始新稿审查。</small>
              </div>
            </div>
          ) : status.readiness !== "ready" ? (
            <>
              <p className="stageNotice warning">角色基线尚未就绪，可以打开本次建档记录查看处理情况。</p>
              <button type="button" onClick={() => onOpenRun(currentBaselineRun.id)}>查看本次建档记录</button>
              <button className="quietPrimary" type="button" disabled={baselineActionDisabled} onClick={() => void startBaseline()}>重新建立角色基线</button>
            </>
          ) : confirmedItems === 0 ? (
            <>
              <p className="stageNotice warning">项目级角色档案中暂无已确认特征{pendingCandidates > 0 ? `，还有 ${pendingCandidates} 条待确认候选` : ""}。这不代表资料中没有角色，也不能据此宣称角色审查已就绪。</p>
              <button type="button" onClick={() => onNavigate("characters")}>核对角色档案</button>
            </>
          ) : (
            <div className="stageBaselineSummary" aria-live="polite">
              <p className="stageNotice success">项目级汇总：{status.total_characters} 个角色、{confirmedItems} 条已确认特征；当前角色基线可用于新稿审查。</p>
              {pendingCandidates > 0 && (
                <div className="stagePendingNotice">
                  <p className="stageNotice warning">另有 {pendingCandidates} 条待确认的 AI 归纳候选。它们不会作为正式角色设定参与审查；你可以先审查新稿，之后再核对候选。</p>
                  <button type="button" onClick={() => onNavigate("characters")}>核对待确认候选</button>
                </div>
              )}
            </div>
          )}
        </div>
      </li>
    </ol>
  </details> : null;

  return (
    <div className="guidedReviewLaunch">
      <header className="guidedReviewHead">
        <div>
          <p className="guidedReviewKicker">本次核稿单</p>
          <h2 id="guided-review-heading" tabIndex={-1}>{draftOnlyAvailable ? "从新稿开始故事自检" : "从正式资料到新稿审查"}</h2>
        </div>
      </header>

      {actionError && <div className="guidedActionError" role="alert">{actionError}</div>}

      {!draftsReady && foundationPanel}

      <ol className="guidedStages guidedDraftStages" aria-label={draftOnlyAvailable ? "新稿自检" : "本次新稿审查"}>
        <li className={draftsReady ? "current" : "locked"}>
          <span className="stageNumber" aria-hidden="true">稿</span>
          <div className="stageBody">
            <header>
              <div><h3>{draftOnlyAvailable ? "选择本次待审稿" : "选择本次待审稿"}{selectedDraftIds.length ? `（${selectedDraftIds.length} 份）` : ""}</h3><p>{formalFallbackAvailable
                ? "已确认正式背景可用于其他一致性审查；一次可勾选一章或一批新稿。"
                : "一次可检查单章，也可勾选同一批次的多个章节。"}</p></div>
            <b>{draftsReady ? inputPlan.state.status === "ready" ? "可开始" : selectedDraftIds.length ? "待核对用稿" : "待选择新稿" : draftOnlyAvailable || formalFallbackAvailable ? "待确认新稿" : "未解锁"}</b>
            </header>
            {reviewError && <p className="stageReviewError" role="alert">{reviewError}</p>}
            {draftOnlyAvailable && (
              <div className="stageBaselineSummary">
                <p className="stageNotice warning">本次没有正式世界观或已发布剧情背景，草稿不会升格为设定。已有的已确认角色特征仍可能用于 OOC；若当前没有已确认特征，角色 OOC 将弃权。实际覆盖以运行诊断为准。</p>
                {otherExcludedDraftOnlyDocuments.length > 0 && (
                  <p className="stageNotice">另有 {otherExcludedDraftOnlyDocuments.length} 份资料不作正式依据（如参考、退役或其它类型的未确认文档）；如需纳入，请先核对用途。</p>
                )}
              </div>
            )}
            {formalFallbackAvailable && (
              <p className="stageNotice warning">正式背景已确认，但角色基线尚未达到完整可核对状态。本次仍可检查新稿的其他一致性问题；已确认角色特征可能参与 OOC，未覆盖角色不会被判为“通过”。实际背景与角色覆盖请以冻结输入和运行诊断为准。</p>
            )}
            {identityReviewTasks.length > 0 && (
              <section className="reviewIdentityTasks" aria-labelledby="review-identity-tasks-title">
                <div>
                  <h4 id="review-identity-tasks-title" tabIndex={-1}>以下正文还不能选：身份未确认</h4>
                  <p>这些是当前活动版本，仍需由作者核对正文身份与发布状态；核对后也不会自动勾选或开始审查。</p>
                </div>
                <ul>
                  {identityReviewTasks.map(task => (
                    <li key={`${task.id}:${task.version}`}>
                      <span>
                        <b>{task.name}</b>
                        <small>v{task.version} · {task.publicationStatus === "unknown"
                          ? "发布状态未确认"
                          : task.publicationStatus === "draft"
                            ? "草稿身份未确认"
                            : "审阅中身份未确认"}</small>
                      </span>
                      <button type="button" onClick={() => onConfirmDocumentIdentity(task.id, task.version)}>核对这份正文</button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {!profilesReady && !draftOnlyAvailable && !formalFallbackAvailable ? (
              <p className="stageNotice">完成角色基线确认后，才能用它审查新稿中的性格、偏好与行为漂移。</p>
            ) : documentState.confirmedDrafts.length === 0 ? (
              <>
                <p className="stageNotice warning">还没有已确认的草稿。将待审正文设为“故事正文 + 草稿/审阅中”，再确认上下文。</p>
                <button type="button" onClick={() => onNavigate("projects")}>前往设置新稿</button>
              </>
            ) : (
              <div className="draftReviewSelection">
                <p className="stageNotice draftReviewScopeNote">{draftOnlyAvailable
                  ? "仅分析勾选的新稿；其他草稿不会悄悄成为背景。其他一致性检查仍可运行。"
                  : formalFallbackAvailable
                    ? "仅把已确认且与所选新稿作用域兼容的正式资料作为背景；未选草稿不作背景，角色 OOC 可能弃权。"
                    : "角色建档汇总是项目级的，不保证所选章节中的每个角色都有已确认特征；未覆盖角色不会获得角色 OOC 判断，其他一致性检查仍可运行。"}</p>
                {selectedDraftIds.length >= maxReviewTargets && <p className="stageNotice warning" role="status">一次最多审查 {maxReviewTargets} 份新稿。要换一份，先取消勾选一份。</p>}
                <fieldset>
                  <legend>本次待审新稿</legend>
                  {documentState.confirmedDrafts.map((document) => (
                    <label key={document.id}>
                      <input
                        type="checkbox"
                        checked={selectedDraftIds.includes(document.id)}
                        onChange={() => toggleDraft(document.id)}
                        disabled={busy || Boolean(action) || !selectedDraftIds.includes(document.id) && selectedDraftIds.length >= maxReviewTargets}
                      />
                      <span><b>{document.name}</b><small>v{document.version} · {document.narrative_context?.publication_status === "draft" ? "草稿" : "审阅中"}</small></span>
                    </label>
                  ))}
                </fieldset>
                {characterReview && profilesReady && (
                  <fieldset>
                    <legend>本次审查范围</legend>
                    <label>
                      <input
                        type="checkbox"
                        checked={deepReviewChecked}
                        disabled={!deepReviewKey || busy || Boolean(action)}
                        onChange={event => setDeepReviewSelection(event.target.checked ? deepReviewKey : null)}
                        aria-describedby="deep-review-cost"
                      />
                      <span><b>角色深度审查</b><small id="deep-review-cost">{characterReview === "needs_account_model"
                        ? "先在模型设置中保存账户 API Key，即可核对角色设定与新稿行为。"
                        : "对照已确认的设定、剧情经历和新稿行为，将额外使用你的账户 API 额度。仅本次生效。"}</small></span>
                    </label>
                  </fieldset>
                )}
                {returnNotice && <p className="stageNotice" role="status">{returnNotice}</p>}
                <ReviewInputPlanPanel state={inputPlan.state} selfCheck={draftOnlyAvailable} refreshing={inputPlan.refreshing} onRetry={() => void inputPlan.retry()}
                  controlsLocked={busy || Boolean(action) || projectLoading}
                  onCheckRulesOnly={() => { if (!busy && !action && !projectLoading) void inputPlan.checkRulesOnly(); }}
                  onDismissRulesOnly={inputPlan.dismissRulesOnly}
                  historyFormatReturn={historyFormatReturn}
                  canOpenHistoryFormatRevision={target => !busy && !action && !projectLoading && !inputPlan.refreshing &&
                    (inputPlan.state.status === "ready" ? Boolean(exactPublishedHistorySource(inputPlan.state.plan.backgrounds, target))
                      : inputPlan.state.status === "repair_only" && inputPlan.state.repair.items.some(item =>
                          item.group === "background" && item.id === target.id && item.name === target.name && item.version === target.version)) &&
                    Boolean(canOpenHistoryFormatRevision?.(target))}
                  openHistoryFormatRevision={onOpenHistoryFormatRevision
                    ? target => onOpenHistoryFormatRevision({ kind: "history", target, selectedIds: selectedDraftIds, sensitivity }) : undefined}
                  canOpenTargetFormatRevision={target => !busy && !action && !projectLoading && !inputPlan.refreshing &&
                    selectedDrafts.some(row => row.id === target.id && row.name === target.name && row.version === target.version) &&
                    Boolean(canOpenTargetFormatRevision?.(target))}
                  openTargetFormatRevision={onOpenTargetFormatRevision
                    ? target => onOpenTargetFormatRevision({ kind: "target", target, selectedIds: selectedDraftIds, sensitivity }) : undefined} />
                <div className="reviewLaunchActions">
                  <button
                    className="startValidation"
                    type="button"
                    disabled={busy || Boolean(action) || inputPlan.refreshing ||
                      (inputPlan.state.status !== "ready" && inputPlan.state.status !== "rules_ready")}
                    onClick={() => void startDraftReview()}
                  >
                    {busy || action === "review" ? "正在提交审查…"
                      : inputPlan.state.status === "rules_ready" ? "开始规则预检（不调用模型）"
                      : `开始校验${selectedDraftIds.length ? `（${selectedDraftIds.length} 份）` : ""}`}
                  </button>
                  {inputPlan.state.status === "rules_ready"
                    ? <p><b>本次不调用模型</b><small>此选择只用于本次规则预检，不改变原设置。</small></p>
                    : <p><span className={`boundaryLight ${providerTone}`} aria-hidden="true" /><b>模型连接：{providerLabel}</b><small>{draftOnlyAvailable
                    ? "当前为无正式背景的有限自检；模型不可用时，规则结果不会冒充 AI 判断。"
                    : formalFallbackAvailable
                      ? "角色覆盖仍有限；模型不可用时，规则结果不会冒充 AI 判断。"
                      : "状态只表示连接准备情况；模型不可用时，规则结果不会冒充 AI 判断。"}</small></p>}
                </div>
              </div>
            )}
          </div>
        </li>
      </ol>

      <div className="reviewOptionalSettings" aria-label="可选审查设置">
        {reviewPreferences}
        {draftsReady && foundationPanel}
      </div>

      {!draftsReady && <footer className="guidedReviewBoundary">
        <span className={`boundaryLight ${providerTone}`} aria-hidden="true" />
        <p><b>模型连接：{providerLabel}</b><small>先完成上方资料准备；模型不可用时，规则结果不会冒充 AI 判断。</small></p>
      </footer>}

      <div className="storyReviewContinuity">
        <p>提交后任务在后台执行；关系图与时间线不会自动生成，可在需要时从侧栏打开。</p>
        <button type="button" onClick={() => onNavigate("audit")}>任务与记录</button>
      </div>
    </div>
  );
}
