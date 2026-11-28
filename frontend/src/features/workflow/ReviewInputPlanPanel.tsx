import { documentRoles } from "../../documentContext";
import { publicationStatuses } from "./guidedReview";
import type { ReviewInputPlan, ReviewInputSource } from "./reviewInputPlan";

export type InputPlanState =
  | { status: "idle" | "loading"; scope: string }
  | { status: "ready"; scope: string; plan: ReviewInputPlan }
  | { status: "failed" | "changed"; scope: string; message: string };

function Sources({ title, rows, empty }: { title: string; rows: ReviewInputSource[]; empty?: string }) {
  const list = (sources: ReviewInputSource[]) => <ul>{sources.map(row => <li key={row.id}>
    <div><strong>{row.name}</strong> <span>v{row.version}</span></div>
    <p>{[documentRoles.find(([key]) => key === row.role)?.[1],
      row.publication === "unknown" ? undefined : publicationStatuses.find(([key]) => key === row.publication)?.[1],
      ...row.scopeLabels].filter(Boolean).join(" · ")}</p>
  </li>)}</ul>;
  return <div className="reviewInputPlanList"><h5>{title}{rows.length > 0 && `（${rows.length} 份）`}</h5>
    {rows.length > 0 ? list(rows.slice(0, 4)) : <p>{empty}</p>}
    {rows.length > 4 && <details><summary>查看其余 {rows.length - 4} 份</summary>{list(rows.slice(4))}</details>}
  </div>;
}

export default function ReviewInputPlanPanel({ state, selfCheck, refreshing, onRetry }: {
  state: InputPlanState; selfCheck: boolean; refreshing: boolean; onRetry: () => void;
}) {
  return <section className="reviewInputPlan" aria-label="核对本次用稿" aria-busy={state.status === "loading" || refreshing}>
    <h4>核对本次用稿</h4>
    {state.status === "idle" && <p>选好新稿后，这里会列出本次真正要用的文稿和版本。</p>}
    {state.status === "loading" && <p role="status">正在核对真正要用的文稿和版本，尚未启动审查…</p>}
    {(state.status === "changed" || state.status === "failed") && <>
      <p role="alert">{state.message}</p>
      <button type="button" onClick={onRetry} disabled={refreshing}>{refreshing ? "正在刷新资料…" :
        state.status === "changed" ? "刷新用稿并重新核对" : "重试核对用稿"}</button>
    </>}
    {state.status === "ready" && <>
      <p role="status">请核对文件名和版本。开始校验后，本次任务会固定使用这些文稿。</p>
      <div className="reviewInputPlanLists">
        <Sources title="本次要审查的新稿" rows={state.plan.targets} />
        <Sources title="本次会对照的背景" rows={state.plan.backgrounds} empty={selfCheck
          ? "没有正式背景。本次只自检所选新稿。"
          : "没有适用于这批新稿的正式背景。本次只能对照所选新稿；这不表示项目没有正式资料。"} />
      </div>
      {state.plan.excludedTotal > 0 && <details className="reviewInputPlanExcluded">
        <summary>查看 {state.plan.excludedTotal} 份未纳入资料和原因</summary>
        <ul>{state.plan.excluded.map((row, index) => <li key={index}><strong>{row.name}</strong><p>{row.reason}</p></li>)}</ul>
        {state.plan.excluded.length < state.plan.excludedTotal && <p>这里只显示前 {state.plan.excluded.length} 份。其余 {state.plan.excludedTotal - state.plan.excluded.length} 份也不会用于本次审查。</p>}
      </details>}
    </>}
  </section>;
}
