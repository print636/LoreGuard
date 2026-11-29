import { reviewTimeLabel } from "../../productLanguage";
import {
  describeReviewPreparationRun,
  type PreparationRunSummary,
} from "./reviewPreparationPresentation";

type Props = {
  projectId: string;
  runId: string;
  projectLoading: boolean;
  routeBlocked: boolean;
  run: PreparationRunSummary | null;
  progress: number;
  message: string;
  canRetry: boolean;
  retryLabel: string;
  retryIncludesCharacterReview: boolean;
  onCancel: () => void;
  onRetry: () => void;
  onOpenAudit: () => void;
  onOpenReport: () => void;
};

function InputSnapshot({ input }: { input: ReturnType<typeof describeReviewPreparationRun>["input"] }) {
  if (!input.verifiable) {
    return <p className="preparationInputUnknown">暂时无法核对这次任务的冻结输入版本，页面不会拿当前文稿冒充当时用稿。</p>;
  }
  const summary = input.targets > 0
    ? `${input.targets} 份待审稿 · ${input.backgrounds} 份背景`
    : `${input.rows.length} 份冻结资料`;
  const list = (rows: typeof input.rows) => <ul>{rows.map((row, index) => (
    <li key={`${row.name}:${row.version}:${index}`}>
      <b>{row.name}</b><span>v{row.version} · {row.role === "target" ? "待审" : row.role === "background" ? "背景" : "资料"}</span>
    </li>
  ))}</ul>;
  return <div className="preparationInputSnapshot">
    <p>{summary}</p>
    {list(input.rows.slice(0, 3))}
    {input.rows.length > 3 && <details><summary>查看其余 {input.rows.length - 3} 份冻结用稿</summary>{list(input.rows.slice(3))}</details>}
  </div>;
}

export default function ReviewPreparationRail(props: Props) {
  const state = describeReviewPreparationRun({
    projectId: props.projectId,
    runId: props.runId,
    projectLoading: props.projectLoading,
    routeBlocked: props.routeBlocked,
    run: props.run,
  });
  const hasReport = state.taskKind !== "角色建档";
  const canRetryStatus = state.status === "failed" || state.status === "cancelled";

  return <aside className="resultRail reviewPreparationRail" aria-label="审查任务状态">
    <header className="preparationRailHead">
      <p className="eyebrow">任务状态</p>
      <h2>{state.title}</h2>
      <p>{state.kind === "idle"
        ? "提交后，进度与结果入口会出现在这里。"
        : state.kind === "checking"
          ? "正在确认当前项目与任务，旧任务不会被贴到这次准备中。"
          : `${state.statusLabel}${state.createdAt ? ` · ${reviewTimeLabel(state.createdAt)}` : ""}`}</p>
    </header>

    {state.kind === "active" && <section className="preparationActive" aria-live="polite">
      <div><span>{state.statusLabel}</span><b>{props.progress}%</b></div>
      <div className="meter"><i style={{ width: `${props.progress}%` }} /></div>
      <p>{props.message || "任务已提交，正在等待新的进度。"}</p>
      <details className="preparationActiveInputs">
        <summary>查看任务提交时的冻结用稿</summary>
        <p>已提交任务使用当时冻结的文稿，不会改用本页之后的选择。</p>
        <InputSnapshot input={state.input} />
      </details>
      <button type="button" onClick={props.onCancel}>取消任务</button>
    </section>}

    {state.kind === "history" && <section className={`preparationHistory ${state.status || "unknown"}`}>
      <div className="preparationHistoryStatus"><span>{state.statusLabel}</span><small>这是历史任务，不代表本页勾选的新稿已运行。</small></div>
      <h3>当时实际用稿</h3>
      <InputSnapshot input={state.input} />
      {state.runId && <details className="preparationRunId"><summary>查看精确任务编号</summary><code>{state.runId}</code></details>}
      <div className="preparationRailActions">
        {state.status === "completed" && hasReport && <button type="button" className="quietPrimary" onClick={props.onOpenReport}>查看历史报告</button>}
        {canRetryStatus && <button type="button" disabled={!props.canRetry} title={props.canRetry ? "使用该任务的冻结输入" : props.retryLabel} onClick={props.onRetry}>{props.retryLabel}{props.retryIncludesCharacterReview && props.canRetry ? "（沿用角色审查，将使用账户 API 额度）" : ""}</button>}
        <button type="button" onClick={props.onOpenAudit}>{state.taskKind === "角色建档" ? "查看建档记录" : "查看任务记录"}</button>
      </div>
    </section>}

    {(state.kind === "idle" || state.kind === "checking") && <div className="preparationRailEmpty" role="status">
      <span aria-hidden="true">✦</span>
      <p>{state.kind === "idle"
        ? "先在本页核对待审稿与背景，再开始校验。"
        : props.routeBlocked
          ? "当前链接无法核对任务；页面不会显示旧任务的计数或结果。"
          : "核对完成前不显示历史计数或结果。"}</p>
    </div>}

    {state.kind === "active" && state.runId && <div className="preparationRailActions"><button type="button" onClick={props.onOpenAudit}>查看实时任务</button></div>}
  </aside>;
}
