import { useLayoutEffect, useRef, useState } from "react";
import { ApiError, apiJson } from "../../api/client";
import type { AnalysisRunRequest, GuidedDocument, ScopedGuidedDocument } from "./guidedReview";
import type { InputPlanState } from "./ReviewInputPlanPanel";
import { isReviewInputPlanMismatch, normalizeReviewFormatRepairOnly, normalizeReviewInputPlan, reviewFormatPlanErrorMessage, reviewInputPlanErrorCode, reviewInputPlanPath } from "./reviewInputPlan";

const changedText = "资料已变化，本次没有启动。请重新核对用稿。";

export function planFailure(error: unknown): { status: "changed" | "failed"; message: string } {
  const code = error instanceof ApiError ? reviewInputPlanErrorCode(error.detail) : null;
  const formatMessage = reviewFormatPlanErrorMessage(code);
  if (formatMessage) return { status: "changed", message: formatMessage };
  if (isReviewInputPlanMismatch(error) || (error instanceof ApiError && error.status === 404) || code === "review_input_plan_changed") {
    return { status: "changed", message: changedText };
  }
  if (code === "formal_context_present") return { status: "changed", message: "项目已有正式资料或待确认的正式资料，本次没有启动自检。请刷新用稿并核对审查方式。" };
  if (code === "invalid_draft_review_targets") return { status: "changed", message: "所选新稿的资料身份已变化，本次没有启动。请刷新资料，重新选择已确认的草稿。" };
  if (code === "character_review_model_unavailable") return { status: "failed", message: "账户模型目前不可用。检查模型设置，或关闭角色深度审查后再核对。" };
  if (code === "character_baseline_not_ready" || code === "character_formal_context_unconfirmed") {
    return { status: "changed", message: "正式资料或角色设定已变化，本次没有启动。请刷新用稿、重新核对角色状态，或关闭角色深度审查。" };
  }
  if (code === "character_profile_snapshot_limit_exceeded") return { status: "failed", message: "已确认角色档案超过单次审查上限，本次没有启动。" };
  if (code === "review_input_plan_unavailable") return { status: "failed", message: "部分资料身份或角色档案暂时不能核对，本次没有启动。请核对资料后重试。" };
  if (error instanceof ApiError && error.status === 429) return { status: "failed", message: "操作太频繁。本次没有启动，请稍等后重试核对。" };
  return { status: "failed", message: "没能核对本次用稿，未启动审查。请检查连接后重试。" };
}

type Candidate = { scope: string; request: AnalysisRunRequest; selected: GuidedDocument[];
  repairContext: string; documents: ScopedGuidedDocument[] };

export default function useReviewInputPlan({ projectId, owner, candidate, onRefreshDocuments, manualCheckMessage }: {
  projectId: string;
  owner: string;
  candidate: Candidate | null;
  onRefreshDocuments: (signal: AbortSignal) => Promise<boolean>;
  manualCheckMessage?: string;
}) {
  const scope = candidate?.scope || "";
  const scopeRef = useRef(scope);
  scopeRef.current = scope;
  const candidateRef = useRef(candidate);
  candidateRef.current = candidate;
  const [plan, setPlan] = useState<InputPlanState>({ status: "idle", scope: "" });
  const [attempt, setAttempt] = useState(0);
  const [manualCheckScope, setManualCheckScope] = useState<string | null>(null);
  const manualCheckHeld = Boolean(manualCheckMessage) && manualCheckScope !== scope;
  const [refreshing, setRefreshing] = useState(false);
  const refreshRef = useRef<AbortController | null>(null);

  useLayoutEffect(() => {
    setRefreshing(false);
    return () => { refreshRef.current?.abort(); refreshRef.current = null; };
  }, [owner]);

  useLayoutEffect(() => {
    const request = candidateRef.current;
    if (!request || !scope || request.scope !== scope) { setPlan({ status: "idle", scope: "" }); return; }
    if (manualCheckHeld) return;
    const controller = new AbortController();
    let active = true;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    setPlan({ status: "loading", scope });
    const debounce = setTimeout(() => {
      timeout = setTimeout(() => {
        controller.abort();
        if (active && scopeRef.current === scope) setPlan({ scope, ...planFailure(new Error("timeout")) });
      }, 15_000);
      void apiJson<unknown>(reviewInputPlanPath(projectId), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request.request), signal: controller.signal,
      }).then(value => {
        if (!active || controller.signal.aborted || scopeRef.current !== scope) return;
        setPlan({ status: "ready", scope, plan: normalizeReviewInputPlan(value, projectId, request.request, request.selected) });
      }).catch((error: unknown) => {
        if (!active || controller.signal.aborted || scopeRef.current !== scope) return;
        const repair = error instanceof ApiError && error.status === 409 &&
          candidateRef.current?.repairContext === request.repairContext
          ? normalizeReviewFormatRepairOnly(error.detail, projectId, request.request, request.selected, request.documents)
          : null;
        setPlan(repair ? { status: "repair_only", scope, repairContext: request.repairContext, repair } : { scope, ...planFailure(error) });
      }).finally(() => clearTimeout(timeout));
    }, 250);
    return () => { active = false; clearTimeout(debounce); clearTimeout(timeout); controller.abort(); };
  }, [projectId, scope, attempt, manualCheckHeld]);

  const state: InputPlanState = !scope ? { status: "idle", scope: "" }
    : manualCheckHeld && !(plan.scope === scope && plan.status === "changed")
      ? { status: "changed", scope, message: manualCheckMessage! }
      : plan.scope !== scope ? { status: "loading", scope }
        : plan.status === "repair_only" && plan.repairContext !== candidate?.repairContext
          ? { status: "changed", scope, message: changedText } : plan;

  async function retry() {
    if (refreshRef.current || !scope || (state.status !== "changed" && state.status !== "failed" && state.status !== "repair_only")) return;
    if (state.status === "failed") { setAttempt(count => count + 1); return; }
    const controller = new AbortController();
    refreshRef.current = controller;
    const timeout = setTimeout(() => controller.abort(), 15_000);
    setRefreshing(true);
    try {
      if (!await onRefreshDocuments(controller.signal)) throw new Error("项目资料未刷新");
      if (!controller.signal.aborted && scopeRef.current === scope) {
        if (manualCheckHeld) setManualCheckScope(scope);
        // No old plan or signature is available for this return.
        if (manualCheckHeld) setPlan({ status: "loading", scope });
        setAttempt(count => count + 1);
      }
    } catch {
      if (refreshRef.current === controller && scopeRef.current === scope) {
        setPlan({ status: "changed", scope, message: "还没能刷新资料，本次没有启动。请重试刷新用稿。" });
      }
    } finally {
      clearTimeout(timeout);
      if (refreshRef.current === controller) { refreshRef.current = null; setRefreshing(false); }
    }
  }

  function invalidate(expectedScope: string, failure: ReturnType<typeof planFailure>) {
    if (expectedScope && scopeRef.current === expectedScope) setPlan({ scope: expectedScope, ...failure });
  }

  return { state, refreshing, retry, invalidate };
}
