import { useEffect, useMemo, useRef, useState } from "react";
import cytoscape, { type Core, type ElementDefinition, type StylesheetJson } from "cytoscape";

import type { GraphEdge, GraphResponse } from "../types/visualization";

type Props = { data: GraphResponse | null; focusedIssueId: string | null };
type CreativeTheme = "light" | "dark";

const EDGE_INDEX_LIMIT = 24;

function currentCreativeTheme(): CreativeTheme {
  return document.documentElement.dataset.creativeTheme === "dark" ? "dark" : "light";
}

function graphStyles(theme: CreativeTheme): StylesheetJson {
  const dark = theme === "dark";
  return [
    { selector: "node", style: { "background-color": dark ? "#31543f" : "#dfe9df", "border-color": dark ? "#c6e68f" : "#1c5848", "border-width": 1.5, "color": dark ? "#f2f5ec" : "#202820", "font-size": 11, "label": "data(label)", "text-wrap": "wrap", "text-max-width": "100px", "text-valign": "bottom", "text-margin-y": 7, "width": 34, "height": 34 } },
    { selector: "node[hasIssue = true]", style: { "border-color": dark ? "#f19a91" : "#9c3f37", "border-width": 3 } },
    { selector: "edge", style: { "curve-style": "bezier", "line-color": dark ? "#93a096" : "#526153", "target-arrow-color": dark ? "#93a096" : "#526153", "target-arrow-shape": "triangle", "width": 1.5, "label": "data(label)", "color": dark ? "#f2f5ec" : "#202820", "font-size": 9, "text-background-color": dark ? "#202723" : "#ffffff", "text-background-opacity": .9, "text-background-padding": "2px" } },
    { selector: "edge[hasIssue = true]", style: { "line-color": dark ? "#f19a91" : "#9c3f37", "target-arrow-color": dark ? "#f19a91" : "#9c3f37", "width": 3 } },
    { selector: "[focused = true]", style: { "border-color": dark ? "#f3b97a" : "#8c4b21", "line-color": dark ? "#f3b97a" : "#8c4b21", "target-arrow-color": dark ? "#f3b97a" : "#8c4b21", "z-index": 20 } },
    { selector: ".selectedEdge", style: { "line-color": dark ? "#c6e68f" : "#1c5848", "target-arrow-color": dark ? "#c6e68f" : "#1c5848", "width": 4, "z-index": 30 } },
  ];
}

function evidenceLocation(edge: GraphEdge): string {
  const end = edge.evidence.line_end !== edge.evidence.line_start ? `–${edge.evidence.line_end}` : "";
  return `${edge.evidence.document_name} · 第 ${edge.evidence.line_start}${end} 行`;
}

function authorNodeLabel(labels: Map<string, string>, id: string): string {
  const label = labels.get(id)?.trim();
  return label || "节点名称未记录";
}

export default function RelationGraph({ data, focusedIssueId }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const graphRef = useRef<Core | null>(null);
  const [kind, setKind] = useState("all");
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [selected, setSelected] = useState<GraphEdge | null>(null);
  const kinds = useMemo(() => Array.from(new Set(data?.edges.map(edge => edge.type) || [])).sort(), [data]);
  const edges = useMemo(() => data?.edges.filter(edge => (kind === "all" || edge.type === kind) && (!onlyIssues || edge.issue_ids.length > 0)) || [], [data, kind, onlyIssues]);
  const nodeLabels = useMemo(() => new Map(data?.nodes.map(node => [node.id, node.label]) || []), [data]);
  const indexedEdges = edges.slice(0, EDGE_INDEX_LIMIT);
  const visibleSelected = selected && edges.some(edge => edge.id === selected.id) ? selected : null;

  useEffect(() => {
    if (!containerRef.current || !data) return;
    const nodeIds = new Set(edges.flatMap(edge => [edge.source, edge.target]));
    const nodes = data.nodes.filter(node => nodeIds.has(node.id));
    const elements: ElementDefinition[] = [
      ...nodes.map(node => ({ data: { id: node.id, label: node.label, nodeType: node.type, hasIssue: node.issue_ids.length > 0, focused: Boolean(focusedIssueId && node.issue_ids.includes(focusedIssueId)) } })),
      ...edges.map(edge => ({ data: { id: edge.id, source: edge.source, target: edge.target, label: edge.label, edgeType: edge.type, hasIssue: edge.issue_ids.length > 0, focused: Boolean(focusedIssueId && edge.issue_ids.includes(focusedIssueId)) } })),
    ];
    const cy = cytoscape({
      container: containerRef.current,
      elements,
      layout: { name: "cose", animate: false, padding: 24, nodeRepulsion: 6200, idealEdgeLength: 115 },
      style: graphStyles(currentCreativeTheme()),
    });
    graphRef.current = cy;
    if (visibleSelected) cy.getElementById(visibleSelected.id).addClass("selectedEdge");
    cy.on("tap", "edge", event => setSelected(data.edges.find(edge => edge.id === event.target.id()) || null));
    cy.on("tap", "node", event => {
      const first = event.target.connectedEdges().first();
      setSelected(first.nonempty() ? data.edges.find(edge => edge.id === first.id()) || null : null);
    });
    return () => {
      if (graphRef.current === cy) graphRef.current = null;
      cy.destroy();
    };
  }, [data, edges, focusedIssueId]);

  useEffect(() => {
    const paint = () => {
      const cy = graphRef.current;
      if (cy && !cy.destroyed()) cy.style(graphStyles(currentCreativeTheme()));
    };
    const observer = new MutationObserver(paint);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-creative-theme"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const cy = graphRef.current;
    if (!cy || cy.destroyed()) return;
    cy.elements().removeClass("selectedEdge");
    if (selected) cy.getElementById(selected.id).addClass("selectedEdge");
  }, [selected]);

  useEffect(() => {
    if (selected && !edges.some(edge => edge.id === selected.id)) setSelected(null);
  }, [edges, selected]);

  if (!data) return <div className="visualEmpty">关系图尚未加载。</div>;
  const trueEmpty = data.edges.length === 0;
  return <div className="graphPanel">
    <div className="visualControls">
      <label><span>关系类型</span><select value={kind} onChange={event => setKind(event.target.value)}><option value="all">全部关系</option>{kinds.map(value => <option key={value} value={value}>{value}</option>)}</select></label>
      <label className="visualCheck"><input type="checkbox" checked={onlyIssues} onChange={event => setOnlyIssues(event.target.checked)} />只看关联问题的关系</label>
      <span>{edges.length} 条当前关系 · {data.nodes.length} 个返回节点</span>
    </div>
    {data.truncated && <p className="visualLimit">关系投影已截断。画布和下方入口只代表服务端返回范围，不能据此判断没有其他关系。</p>}
    {data.warnings.map(warning => <p className="visualWarning" key={warning}>{warning}</p>)}
    <div className="visualReadingLayout">
      <div className="visualPrimary">
        {edges.length
          ? <><div ref={containerRef} className="graphCanvas" role="img" aria-label="关系图画布；下方提供相同关系的键盘入口" />
            <details className="graphEdgeIndex"><summary>用键盘选择当前关系（{edges.length}）</summary>
              <div>{indexedEdges.map(edge => <button type="button" key={edge.id} aria-pressed={visibleSelected?.id === edge.id} onClick={() => setSelected(edge)}>
                <b>{authorNodeLabel(nodeLabels, edge.source)} → {edge.label} → {authorNodeLabel(nodeLabels, edge.target)}</b>
                <small>{edge.type} · {evidenceLocation(edge)}{edge.issue_ids.length ? ` · 关联问题 ${edge.issue_ids.length} 项` : ""}</small>
              </button>)}</div>
              {edges.length > EDGE_INDEX_LIMIT && <p>当前只列前 {EDGE_INDEX_LIMIT} 条键盘入口；可用上方类型或问题筛选缩小范围。</p>}
            </details></>
          : <div className="visualEmpty">{trueEmpty
            ? data.truncated ? "已返回范围内没有可显示的关系；因为投影已截断，不能据此确认不存在关系。" : "这份已加载投影没有可显示的关系；它不代表作品中没有关系。"
            : "当前筛选下没有关系；清除筛选可继续核对已加载内容。"}</div>}
      </div>
      {visibleSelected && <div className="visualDetail" aria-live="polite">
        <span className="visualDetailLabel">来源摘录</span>
        <b>{authorNodeLabel(nodeLabels, visibleSelected.source)} → {visibleSelected.label} → {authorNodeLabel(nodeLabels, visibleSelected.target)}</b>
        <span>{visibleSelected.timestamp || "时间未标注"} · {evidenceLocation(visibleSelected)} · 版本未随摘录提供</span>
        <blockquote>{visibleSelected.evidence.text}</blockquote>
        {visibleSelected.issue_ids.length > 0 && <small>关联已保存问题 {visibleSelected.issue_ids.length} 项；关联不等于新增判定。</small>}
      </div>}
    </div>
  </div>;
}
