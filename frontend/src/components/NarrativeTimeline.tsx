import { useEffect, useMemo, useState } from "react";

import { recordKindName } from "../reviewPresentation";
import type { TimelineEntry, TimelineResponse } from "../types/visualization";

type Props = { data: TimelineResponse | null; focusedIssueId: string | null };

function precisionLabel(precision: TimelineEntry["precision"]): string {
  return ({ exact: "确切时点", date: "日期级时点", relative: "相对时间线索", unknown: "时间未提供" })[precision] || "时间精度未知";
}

function evidenceLocation(entry: TimelineEntry): string {
  const end = entry.evidence.line_end !== entry.evidence.line_start ? `–${entry.evidence.line_end}` : "";
  return `${entry.evidence.document_name} · 第 ${entry.evidence.line_start}${end} 行`;
}

function issueLabel(entry: TimelineEntry, focusedIssueId: string | null): string {
  if (!entry.issue_ids.length) return "";
  return focusedIssueId && entry.issue_ids.includes(focusedIssueId)
    ? ` · 关联已保存问题 ${entry.issue_ids.length} 项 · 包含当前报告问题`
    : ` · 关联已保存问题 ${entry.issue_ids.length} 项`;
}

export default function NarrativeTimeline({ data, focusedIssueId }: Props) {
  const [kind, setKind] = useState("all");
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [selected, setSelected] = useState<TimelineEntry | null>(null);
  const allEntries = useMemo(() => data ? [...data.groups.flatMap(group => group.entries), ...data.unscheduled] : [], [data]);
  const kinds = useMemo(() => Array.from(new Set(allEntries.map(entry => entry.kind))).sort(), [allEntries]);
  const visible = (entry: TimelineEntry) => (kind === "all" || entry.kind === kind) && (!onlyIssues || entry.issue_ids.length > 0);
  const groups = data?.groups.map(group => ({ ...group, entries: group.entries.filter(visible) })).filter(group => group.entries.length) || [];
  const unscheduled = data?.unscheduled.filter(visible) || [];
  const visibleSelected = selected && visible(selected) ? selected : null;

  useEffect(() => setSelected(null), [data]);
  useEffect(() => {
    if (selected && !visible(selected)) setSelected(null);
  }, [kind, onlyIssues, selected]);

  if (!data) return <div className="visualEmpty">时间线尚未加载。</div>;
  const visibleCount = groups.reduce((sum, group) => sum + group.entries.length, 0) + unscheduled.length;
  return <div className="timelinePanel">
    <div className="visualControls">
      <label><span>记录类型</span><select value={kind} onChange={event => setKind(event.target.value)}><option value="all">全部记录</option>{kinds.map(value => <option key={value} value={value}>{recordKindName(value)}</option>)}</select></label>
      <label className="visualCheck"><input type="checkbox" checked={onlyIssues} onChange={event => setOnlyIssues(event.target.checked)} />只看关联问题的记录</label>
      <span>{visibleCount} 条当前记录</span>
    </div>
    {data.warnings.map(warning => <p className="visualWarning" key={warning}>{warning}</p>)}
    <div className="visualReadingLayout">
      <div className="visualPrimary">
        <div className="timelineList">{groups.map(group => <section key={group.sort_key}><time>{group.timestamp}</time><div>{group.entries.map(entry => <button type="button" key={entry.id} aria-pressed={visibleSelected?.id === entry.id} className={`${entry.issue_ids.length ? "hasIssue " : ""}${focusedIssueId && entry.issue_ids.includes(focusedIssueId) ? "focused" : ""}`} onClick={() => setSelected(entry)}><b>{entry.title}</b><small>{recordKindName(entry.kind)} · {precisionLabel(entry.precision)} · {evidenceLocation(entry)}{issueLabel(entry, focusedIssueId)}</small></button>)}</div></section>)}
          {unscheduled.length > 0 && <section className="unscheduled"><time>未确定时间</time><div>{unscheduled.map(entry => <button type="button" key={entry.id} aria-pressed={visibleSelected?.id === entry.id} className={`${entry.issue_ids.length ? "hasIssue " : ""}${focusedIssueId && entry.issue_ids.includes(focusedIssueId) ? "focused" : ""}`} onClick={() => setSelected(entry)}><b>{entry.title}</b><small>{precisionLabel(entry.precision)}{entry.timestamp ? `：${entry.timestamp}` : ""} · {evidenceLocation(entry)}{issueLabel(entry, focusedIssueId)}</small></button>)}</div></section>}
        </div>
        {!visibleCount && <div className="visualEmpty">{allEntries.length
          ? "当前筛选下没有时间记录；清除筛选可继续核对已加载内容。"
          : "这份已加载投影没有可显示的时间记录；它不代表故事中没有事件或时间线。"}</div>}
      </div>
      {visibleSelected && <div className="visualDetail" aria-live="polite">
        <span className="visualDetailLabel">来源摘录</span>
        <b>{visibleSelected.title}</b>
        <span>{precisionLabel(visibleSelected.precision)}{visibleSelected.timestamp ? `：${visibleSelected.timestamp}` : ""} · {evidenceLocation(visibleSelected)} · 版本未随摘录提供</span>
        <blockquote>{visibleSelected.evidence.text}</blockquote>
        {visibleSelected.issue_ids.length > 0 && <small>关联已保存问题 {visibleSelected.issue_ids.length} 项；关联不等于新增判定。</small>}
      </div>}
    </div>
  </div>;
}
