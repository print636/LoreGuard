import { useId, useLayoutEffect, useRef, useState } from "react";
import { apiJson } from "../../api/client";
import { reviewStatusLabel, reviewTimeLabel } from "../../productLanguage";
import { normalizeRunRelations, runRelationsPath, type RunRelation, type RunRelations } from "./runRelationsModel";
import "./run-relations.css";

type RelatedRunRef = Pick<RunRelation["run"], "id" | "project_id">;
type Props = {
  scope: string; projectId: string; runId: string;
  onOpen: (run: RelatedRunRef, signal: AbortSignal) => Promise<void>;
};
type ReadState = { key: string; status: "loading" | "error" } | { key: string; status: "ready"; data: RunRelations };

const kindNames = { retry: "按原冻结资料重试", recheck: "用当时确认的材料复检" } as const;
const TIMEOUT_MS = 15_000;

function Edge({ edge, opening, onOpen }: { edge: RunRelation; opening: string; onOpen: (run: RunRelation["run"]) => void }) {
  const { run, kind } = edge;
  const description = useId();
  return <li className="runRelationEdge">
    <div className="runRelationEdgeTitle" id={description}>
      <strong>{kindNames[kind]}</strong><span>{reviewStatusLabel(run.status)}</span>
    </div>
    <p>{reviewTimeLabel(run.created_at)}</p>
    <p>{kind === "retry" ? "从原任务的冻结材料重新执行，不是接着上次进度。"
      : "另用发起复检时冻结的材料。完成复检不代表问题已解决。"}</p>
    {run.frozen_targets.length > 0 && <><p className="runRelationTargetsTitle">当次冻结待审稿</p>
      <ul className="runRelationTargets">{run.frozen_targets.map((target, index) => <li key={index}>
        <span>{target.document_name}</span> <b>v{target.document_version}</b>
      </li>)}</ul></>}
    {run.frozen_targets_unavailable ? <p>{run.frozen_targets.length ? "还有待审版本无法核对，不会改用当前文稿。"
      : "待审冻结版本无法核对，不会改用当前文稿。"}</p>
      : run.frozen_targets.length === 0 && <p>未记录可展示的冻结待审稿。</p>}
    {run.frozen_targets_has_more && <p>还有未列出的冻结待审稿，可打开详情核对。</p>}
    <button type="button" disabled={Boolean(opening)} aria-describedby={description} onClick={() => onOpen(run)}>
      {opening === run.id ? "正在打开…" : run.status === "completed" ? "打开报告" : "查看任务"}
    </button>
  </li>;
}

export default function RunRelationsPanel({ scope, projectId, runId, onOpen }: Props) {
  const key = JSON.stringify([scope, projectId, runId]);
  const scopeRef = useRef(key);
  scopeRef.current = key;
  const openRef = useRef<AbortController | null>(null);
  const [opening, setOpening] = useState({ key: "", id: "", failed: false });
  const [read, setRead] = useState<ReadState>({ key: "", status: "loading" });
  const [retry, setRetry] = useState(0);
  const [expanded, setExpanded] = useState(false);

  useLayoutEffect(() => () => {
    const current = openRef.current;
    openRef.current = null;
    current?.abort();
  }, [key, expanded]);

  useLayoutEffect(() => {
    if (!expanded) return;
    const controller = new AbortController();
    let active = true;
    const currentScope = () => active && scopeRef.current === key;
    setRead({ key, status: "loading" });
    const deadline = setTimeout(() => {
      controller.abort();
      if (currentScope()) setRead({ key, status: "error" });
    }, TIMEOUT_MS);
    void apiJson<unknown>(runRelationsPath(runId), { signal: controller.signal }).then(payload => {
      if (currentScope() && !controller.signal.aborted) setRead({ key, status: "ready", data: normalizeRunRelations(payload, projectId, runId) });
    }).catch(() => {
      if (currentScope() && !controller.signal.aborted) setRead({ key, status: "error" });
    }).finally(() => clearTimeout(deadline));
    return () => { active = false; clearTimeout(deadline); controller.abort(); };
  }, [key, projectId, runId, retry, expanded]);

  async function open(related: RelatedRunRef) {
    if (openRef.current || scopeRef.current !== key || related.project_id !== projectId || related.id === runId) return;
    const controller = new AbortController();
    openRef.current = controller;
    const isCurrent = () => openRef.current === controller && scopeRef.current === key;
    const deadline = setTimeout(() => {
      controller.abort();
      if (isCurrent()) { openRef.current = null; setOpening({ key, id: "", failed: true }); }
    }, TIMEOUT_MS);
    setOpening({ key, id: related.id, failed: false });
    try { await onOpen(related, controller.signal); }
    catch { if (isCurrent()) setOpening({ key, id: "", failed: true }); }
    finally {
      clearTimeout(deadline);
      if (isCurrent()) {
        openRef.current = null;
        setOpening(previous => ({ ...previous, id: "" }));
      }
    }
  }

  const current = read.key === key ? read : null;
  const openState = opening.key === key ? opening : null;
  const loading = !current || current.status === "loading";
  const data = current?.status === "ready" ? current.data : null;
  const edges = (rows: RunRelation[]) => <ul>{rows.map(edge => <Edge key={edge.run.id} edge={edge} opening={openState?.id || ""}
    onOpen={run => void open(run)} />)}</ul>;
  return <section className="runRelationsPanel" aria-label="与本次审查相关">
    <details className="runRelationsDisclosure" onToggle={event => {
      setExpanded(event.currentTarget.open);
      if (!event.currentTarget.open) setOpening({ key, id: "", failed: false });
    }}>
    <summary>与本次审查相关</summary>
    {expanded && <div className="runRelationsBody" aria-busy={loading}>
    <p>只显示本次运行已记录的直接来源和后续，不是完整审查历史。</p>
    {loading ? <p role="status">正在读取直接关联…</p> : !data ? <>
      <p role="alert" className="runRelationsNotice">暂时无法读取直接关联，不能判断是否有相关审查。当前页面未改变。</p>
      <button type="button" onClick={() => setRetry(count => count + 1)}>重试读取关系</button>
    </> : <>
      {data.some_unavailable && <p className="runRelationsNotice" role="status">部分关系无法核对，只显示已经核实的记录。</p>}
      {openState?.failed && <p role="alert" className="runRelationsNotice">暂时无法打开这次关联运行。当前页面未改变，可重新点击。</p>}
      <div className="runRelationsGroups">
        <div className="runRelationGroup">
          <h3>直接来源</h3>
          {data.parents.length ? edges(data.parents)
            : <p>{data.some_unavailable ? "没有可核对的直接来源。" : "未记录直接来源。"}</p>}
        </div>
        <div className="runRelationGroup">
          <h3>直接后续</h3>
          {data.children.length ? edges(data.children.slice(0, 3))
            : <p>{data.some_unavailable || data.children_has_more ? "没有可核对的直接后续。" : "未记录直接后续。"}</p>}
          {data.children.length > 3 && <details><summary>查看其余 {data.children.length - 3} 次直接后续</summary>{edges(data.children.slice(3))}</details>}
          {data.children_has_more && <p>还有未列出的直接后续；可从原有运行历史查看其他记录。</p>}
        </div>
      </div>
    </>}
    </div>}
    </details>
  </section>;
}
