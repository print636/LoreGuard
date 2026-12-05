import { documentRoles } from "../../documentContext";
import { publicationStatuses, type AnalysisRunRequest } from "./guidedReview";
import { exactPublishedHistorySource, type FormatRevisionTarget, type ReviewFormatRepairOnly, type ReviewInputPlan, type ReviewInputSource,
  type RulesOnlyOffer, type RulesOnlyReviewPlan, type StructuredInputPreflight } from "./reviewInputPlan";

type FormatRevisionAction = {
  openTargetFormatRevision?: (item: FormatRevisionTarget) => void;
  canOpenTargetFormatRevision?: (item: FormatRevisionTarget) => boolean;
  openHistoryFormatRevision?: (item: FormatRevisionTarget) => void;
  canOpenHistoryFormatRevision?: (item: FormatRevisionTarget) => boolean;
};

export type InputPlanState =
  | { status: "idle" | "loading"; scope: string }
  | { status: "ready"; scope: string; plan: ReviewInputPlan }
  | { status: "repair_only"; scope: string; repairContext: string; repair: ReviewFormatRepairOnly }
  | { status: "rules_offer"; scope: string; repairContext: string; offer: RulesOnlyOffer }
  | { status: "rules_loading"; scope: string; repairContext: string }
  | { status: "rules_ready"; scope: string; repairContext: string; request: AnalysisRunRequest; plan: RulesOnlyReviewPlan }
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

function visibleFormatNotice(preflight: StructuredInputPreflight | undefined) {
  return preflight && (preflight.items.length > 0 || preflight.status !== "checked") ? preflight : undefined;
}

function FormatNotice({
  preflight, repairItems, kind, backgrounds, openTargetFormatRevision, canOpenTargetFormatRevision,
  openHistoryFormatRevision, canOpenHistoryFormatRevision,
}: {
  preflight?: StructuredInputPreflight; repairItems?: ReviewFormatRepairOnly["items"];
  kind: "target" | "background"; backgrounds?: ReviewInputSource[];
} & FormatRevisionAction) {
  const isTarget = kind === "target";
  const heading = isTarget ? "文稿格式提示" : "背景格式提示";
  const repairOnly = repairItems !== undefined;
  const items = repairItems ?? preflight?.items ?? [];
  return <section className="reviewInputPlanFormat" aria-label={heading}>
    <h5>{heading}</h5>
    {items.length > 0 && <>
      <ul>{items.map(target => {
        const { id, name, version, invalidItemIndex } = target;
        const openRevision = isTarget
          ? ((canOpenTargetFormatRevision?.(target) ?? !repairOnly) ? openTargetFormatRevision : undefined)
          : ((repairOnly || backgrounds && exactPublishedHistorySource(backgrounds, target)) &&
            (canOpenHistoryFormatRevision?.(target) ?? !repairOnly) ? openHistoryFormatRevision : undefined);
        const actionLabel = isTarget ? "打开这份稿件的修订入口" : "打开这份历史章的修订入口";
        return <li key={id}>
          <div><strong>{name}</strong> <span>v{version}</span></div>
          <p>JSON 指令数组第 {invalidItemIndex} 项应是文本。{repairOnly
            ? "可先修订这个格式问题。"
            : isTarget ? "按现行规则，这份稿件不会参与审查。" : "按现行规则，这份资料不会作为背景参与审查。"}</p>
          {openRevision
            ? <button type="button" aria-label={`${actionLabel}：${name} v${version}`}
              onClick={() => openRevision(target)}>{actionLabel}</button>
            : isTarget && <p>可在「文稿与资料」中打开这份稿件的修订入口。</p>}
        </li>;
      })}</ul>
      {isTarget ? <p>请先修稿，再重新核对用稿。</p>
        : <p>请在「文稿与资料」中按原流程修订、核对资料身份，再回来核对用稿。已发布背景的修订稿不会自动继承已发布状态；若要继续作为已发布剧情背景，须由作者手动定稿并发布。</p>}
    </>}
    {preflight && preflight.status !== "checked" && <p>这次未能核对 {preflight.uncheckedCount} 份{isTarget
      ? "所选新稿是否有这类格式问题，不能据此判断它们会参与审查。"
      : "适用背景是否有这类格式问题，不能据此判断它们会作为背景参与审查。"}</p>}
  </section>;
}

function HistoryReturnNotice({ expected, plan }: { expected: FormatRevisionTarget; plan?: ReviewInputPlan }) {
  const source = plan && exactPublishedHistorySource(plan.backgrounds, expected);
  const preflight = plan?.structuredBackgroundPreflight;
  const invalid = source && preflight?.items.some(item => item.id === source.id &&
    item.name === source.name && item.version === source.version);
  return <section className="reviewInputPlanFormat" aria-label="历史章回列核对">
    {!plan
      ? <p>尚未核实“{expected.name}”v{expected.version} 是否列入此次适用历史背景。</p>
      : source
        ? <>
          <p>“{source.name}”v{source.version} 已列入此次适用历史背景。</p>
          <p>{invalid
            ? "此版本仍有格式问题，按现行规则不会作为背景参与审查。"
            : preflight?.status === "checked"
              ? "本次预检未发现这类格式问题，尚未启动审查。"
              : "此版本的格式状态尚未核清；列入用稿清单不代表会参与审查。"}</p>
        </>
        : <p>“{expected.name}”v{expected.version} 未列入此次适用历史背景。</p>}
  </section>;
}

export default function ReviewInputPlanPanel({
  state, selfCheck, refreshing, onRetry, openTargetFormatRevision, canOpenTargetFormatRevision,
  openHistoryFormatRevision, canOpenHistoryFormatRevision, historyFormatReturn, onCheckRulesOnly, onDismissRulesOnly, controlsLocked,
}: {
  state: InputPlanState; selfCheck: boolean; refreshing: boolean; onRetry: () => void;
  historyFormatReturn?: FormatRevisionTarget;
  onCheckRulesOnly: () => void; onDismissRulesOnly: () => void; controlsLocked: boolean;
} & FormatRevisionAction) {
  const formatNotice = state.status === "ready" ? visibleFormatNotice(state.plan.structuredInputPreflight) : undefined;
  const backgroundNotice = state.status === "ready" ? visibleFormatNotice(state.plan.structuredBackgroundPreflight) : undefined;
  const repairTargets = state.status === "repair_only" ? state.repair.items.filter(item => item.group === "target") : [];
  const repairHistory = state.status === "repair_only" ? state.repair.items.filter(item => item.group === "background") : [];
  return <section className="reviewInputPlan" aria-label="核对本次用稿" aria-busy={state.status === "loading" || state.status === "rules_loading" || refreshing}>
    <h4>核对本次用稿</h4>
    {state.status === "idle" && <p>选好新稿后，这里会列出本次真正要用的文稿和版本。</p>}
    {state.status === "loading" && <p role="status">正在核对真正要用的文稿和版本，尚未启动审查…</p>}
    {(state.status === "changed" || state.status === "failed") && <>
      <p role="alert">{state.message}</p>
      <button type="button" onClick={onRetry} disabled={refreshing}>{refreshing ? "正在刷新资料…" :
        state.status === "changed" ? "刷新用稿并重新核对" : "重试核对用稿"}</button>
    </>}
    {state.status === "repair_only" && <>
      <p role="alert">这套设置下暂不能审查这份跨格式稿（未创建任务）。以下仅供修订，不是可提交的用稿清单。</p>
      {repairTargets.length > 0 && <FormatNotice repairItems={repairTargets} kind="target"
        openTargetFormatRevision={openTargetFormatRevision} canOpenTargetFormatRevision={canOpenTargetFormatRevision} />}
      {repairHistory.length > 0 && <FormatNotice repairItems={repairHistory} kind="background"
        openHistoryFormatRevision={openHistoryFormatRevision} canOpenHistoryFormatRevision={canOpenHistoryFormatRevision} />}
      <p>即使修订了格式，在这套设置下仍不能启动这类审查。这里没有核清其余稿件的格式。</p>
      <button type="button" onClick={onRetry} disabled={refreshing}>{refreshing ? "正在刷新资料…" : "刷新用稿并重新核对"}</button>
    </>}
    {state.status === "rules_offer" && <section className="reviewInputPlanFormat" aria-label="规则预检选项">
      <h5>仅用规则预检</h5>
      <p role="status">当前设置不能启动普通跨格式审查，未创建任务。你可以先按规则核对同一批用稿。</p>
      <p>规则预检不调用模型、角色深审或调查，只核查能定位到原文的事实和规则。没有列出问题，不代表全文通过。</p>
      <button type="button" onClick={onCheckRulesOnly} disabled={controlsLocked || refreshing}>按规则重新核对用稿</button>
    </section>}
    {state.status === "rules_loading" && <section className="reviewInputPlanFormat" aria-label="正在核对规则用稿">
      <p role="status">正在核对规则预检要用的文稿和版本，尚未创建任务…</p>
      <button type="button" onClick={onDismissRulesOnly} disabled={controlsLocked}>取消这次核对</button>
    </section>}
    {state.status === "rules_ready" && <section className="reviewInputPlanFormat" aria-label="规则预检用稿确认">
      <h5>确认规则预检用稿</h5>
      <p role="status">请核对文件名和版本。这次不会调用模型，也不会进行角色深审或调查；尚未创建任务。</p>
      <p>只核查下列用稿中能定位到原文的事实和规则。没有列出问题，不代表全文通过。</p>
      <div className="reviewInputPlanLists">
        <Sources title="规则预检的新稿" rows={state.plan.targets} />
        <Sources title="规则预检的背景" rows={state.plan.backgrounds} empty="本次没有适用的正式背景，只核查所选新稿。" />
      </div>
      <button type="button" onClick={onDismissRulesOnly} disabled={controlsLocked}>退出规则用稿核对</button>
    </section>}
    {historyFormatReturn && <HistoryReturnNotice expected={historyFormatReturn} plan={state.status === "ready" ? state.plan : undefined} />}
    {state.status === "ready" && <>
      <p role="status">{formatNotice || backgroundNotice || historyFormatReturn
        ? "请核对文件名和版本。这是启动前的核对，还没有固定用稿或开始审查。"
        : "请核对文件名和版本。开始校验后，本次任务会固定使用这些文稿。"}</p>
      {formatNotice && <FormatNotice preflight={formatNotice} kind="target"
        openTargetFormatRevision={openTargetFormatRevision} canOpenTargetFormatRevision={canOpenTargetFormatRevision} />}
      {backgroundNotice && <FormatNotice preflight={backgroundNotice} kind="background" backgrounds={state.plan.backgrounds}
        openHistoryFormatRevision={openHistoryFormatRevision} canOpenHistoryFormatRevision={canOpenHistoryFormatRevision} />}
      <div className="reviewInputPlanLists">
        <Sources title={formatNotice ? "本次选中的新稿" : "本次要审查的新稿"} rows={state.plan.targets} />
        <Sources title={backgroundNotice ? "本次适用的背景资料" : "本次会对照的背景"} rows={state.plan.backgrounds} empty={selfCheck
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
