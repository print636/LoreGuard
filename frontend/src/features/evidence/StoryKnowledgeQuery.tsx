import { useMemo, useState, type ReactNode } from "react";
import {
  queryStoryKnowledge,
  storyKnowledgeCutoff,
  validStoryDateTime,
  type StoryKnowledgeEntry,
  type StoryKnowledgeQueryResult,
  type StoryTimeLink,
} from "./storyKnowledgeModel";

type StoryKnowledgeQueryProps = {
  entries: readonly StoryKnowledgeEntry[];
  links: readonly StoryTimeLink[];
  unavailableCount: number;
  renderSource: (entry: StoryKnowledgeEntry) => ReactNode;
  renderTimeEvidence: (recordId: string) => { label: string; source: ReactNode } | null;
};

type CandidateGroup = {
  key: string;
  character: string;
  fact: string;
  entries: StoryKnowledgeEntry[];
};

type CutoffMode = "record" | "date";

function candidateGroups(entries: readonly StoryKnowledgeEntry[]): CandidateGroup[] {
  const groups = new Map<string, CandidateGroup>();
  for (const entry of entries) {
    const key = JSON.stringify([entry.character, entry.fact]);
    const group = groups.get(key);
    if (group) group.entries.push(entry);
    else groups.set(key, { key, character: entry.character, fact: entry.fact, entries: [entry] });
  }
  return [...groups.values()];
}

function sourceLabel(entry: StoryKnowledgeEntry): string {
  const { document_name: name, line_start: start, line_end: end } = entry.row.evidence;
  return `${name} · v${entry.version} · L${start}${end !== start ? `–${end}` : ""}`;
}

function resultSummary(result: StoryKnowledgeQueryResult): string {
  const positive = result.included.filter(entry => entry.kind === "acquired" || entry.kind === "knownBy").length;
  const constraint = result.included.filter(entry => entry.kind === "unknownBefore" || entry.kind === "unknownThrough").length;
  if (positive && constraint) return "所选截止范围内同时有知情记录和不知情约束，请逐条核对原文。";
  if (positive) return "所选截止范围内只找到知情一侧；这不证明没有未返回或未选中的不知情约束。";
  if (constraint) return "所选截止范围内只找到不知情约束一侧；这不证明角色始终不知情。";
  if (result.included.length) return "进入截止范围的条目不足以判断知情与不知情两侧，请按记录性质核对。";
  return "所选条目尚未形成可放置在截止范围内的记录。";
}

export default function StoryKnowledgeQuery({
  entries,
  links,
  unavailableCount,
  renderSource,
  renderTimeEvidence,
}: StoryKnowledgeQueryProps) {
  const groups = useMemo(() => candidateGroups(entries), [entries]);
  const [candidateKey, setCandidateKey] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [anchorId, setAnchorId] = useState("");
  const [cutoffMode, setCutoffMode] = useState<CutoffMode>("record");
  const [cutoffRecordId, setCutoffRecordId] = useState("");
  const [dateTime, setDateTime] = useState("");
  const [error, setError] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const candidate = groups.find(group => group.key === candidateKey) ?? null;
  const selectedEntries = candidate?.entries.filter(entry => selectedIds.has(entry.row.id)) ?? [];
  const anchor = selectedEntries.find(entry => entry.row.id === anchorId) ?? null;
  const cutoffEntries = selectedEntries.filter(entry =>
    entry.scopeKey === anchor?.scopeKey && storyKnowledgeCutoff(entry));
  const result = useMemo(() => {
    if (!submitted || !candidate || !anchor || selectedIds.size === 0) return null;
    return queryStoryKnowledge(
      candidate.entries,
      selectedIds,
      anchorId,
      cutoffMode === "record" ? { recordId: cutoffRecordId } : { dateTime },
      links,
    );
  }, [anchor, anchorId, candidate, cutoffMode, cutoffRecordId, dateTime, links, selectedIds, submitted]);

  function clearResult() {
    setError("");
    setSubmitted(false);
  }

  function changeCandidate(next: string) {
    setCandidateKey(next);
    setSelectedIds(new Set());
    setAnchorId("");
    setCutoffRecordId("");
    clearResult();
  }

  function toggleEntry(entryId: string, checked: boolean) {
    const next = new Set(selectedIds);
    if (checked) next.add(entryId);
    else next.delete(entryId);
    setSelectedIds(next);
    const nextAnchorId = checked && !anchorId ? entryId
      : !checked && anchorId === entryId ? next.values().next().value ?? ""
        : anchorId;
    setAnchorId(nextAnchorId);
    const nextAnchor = candidate?.entries.find(entry => entry.row.id === nextAnchorId);
    const currentCutoff = candidate?.entries.find(entry => entry.row.id === cutoffRecordId);
    if ((!checked && cutoffRecordId === entryId) ||
      currentCutoff && currentCutoff.scopeKey !== nextAnchor?.scopeKey) setCutoffRecordId("");
    clearResult();
  }

  function runQuery() {
    if (!candidate || !anchor || selectedIds.size === 0) {
      setError("请先选择文字候选，并明确勾选至少一条属于同一角色、同一消息的记录。");
      setSubmitted(false);
      return;
    }
    if (cutoffMode === "record" && !cutoffEntries.some(entry => entry.row.id === cutoffRecordId)) {
      setError("请从已勾选记录中选择一个有明确故事时间的截止点。");
      setSubmitted(false);
      return;
    }
    if (cutoffMode === "date" && !validStoryDateTime(dateTime)) {
      setError("请按 YYYY-MM-DD HH:mm 或 YYYY-MM-DD HH:mm:ss 输入有效的故事时间。");
      setSubmitted(false);
      return;
    }
    setError("");
    setSubmitted(true);
  }

  const resultById = new Map(entries.map(entry => [entry.row.id, entry]));
  const timeEvidence = result
    ? result.timeEvidenceIds.map(renderTimeEvidence).filter((item): item is { label: string; source: ReactNode } => item !== null)
    : [];

  return (
    <details className="storyKnowledgeQuery">
      <summary>按故事内时间核对</summary>
      <div className="storyKnowledgeQueryBody">
        <p className="storyKnowledgeBoundary">
          这里只比较你明确选中的本次冻结记录，不自动认定同名文字指向同一角色，也不代表已查完整部作品。
        </p>
        {groups.length > 0 && unavailableCount > 0 && (
          <p className="storyKnowledgeBoundary">
            另有 {unavailableCount} 条已返回记录缺少可核的角色、消息、版本或资料范围，仍可在下方抽取列表查看，不参与这里的比较。
          </p>
        )}

        {groups.length ? (
          <label className="storyKnowledgeCandidatePicker" htmlFor="story-knowledge-candidate">
            <span>角色／消息文字候选</span>
            <select id="story-knowledge-candidate" value={candidateKey} onChange={event => changeCandidate(event.target.value)}>
              <option value="">请选择文字候选</option>
              {groups.map(group => (
                <option key={group.key} value={group.key}>
                  {group.character}／{group.fact}（{group.entries.length} 条可核对候选）
                </option>
              ))}
            </select>
          </label>
        ) : (
          <p className="storyKnowledgeEmpty">
            本次角色知情记录缺少可核的冻结身份、版本或剧情范围，页面不会把它们强行放进同一故事时间比较。
          </p>
        )}

        {candidate && (
          <fieldset className="storyKnowledgeCandidates" aria-describedby="story-knowledge-candidate-help">
            <legend>明确属于同一角色、同一消息的记录</legend>
            <p id="story-knowledge-candidate-help">
              每条默认不选。第一条勾选记录只作为本次剧情范围锚点；请先读出处、版本和冻结身份，必要时打开原文。
            </p>
            <div className="storyKnowledgeCandidateList">
              {candidate.entries.map(entry => {
                const selected = selectedIds.has(entry.row.id);
                return (
                  <div className="storyKnowledgeCandidate" key={entry.row.id}>
                    <label>
                      <input type="checkbox" checked={selected} onChange={event => toggleEntry(entry.row.id, event.target.checked)} />
                      <span>
                        <b>{entry.label}</b>
                        <small>{entry.time || "故事时间未记录"} · {entry.identity}</small>
                        <small>{entry.scopeLabel}</small>
                        <small>{sourceLabel(entry)}</small>
                      </span>
                    </label>
                    {anchorId === entry.row.id && <strong className="storyKnowledgeAnchor">本次范围锚点</strong>}
                    <blockquote>{entry.row.evidence.text}</blockquote>
                    <div className="storyKnowledgeSourceAction">{renderSource(entry)}</div>
                  </div>
                );
              })}
            </div>
          </fieldset>
        )}

        {candidate && (
          <fieldset className="storyKnowledgeCutoff">
            <legend>截至哪个故事时间（含该时点）</legend>
            <label className="storyKnowledgeMode">
              <input type="radio" name="story-knowledge-cutoff" checked={cutoffMode === "record"} onChange={() => { setCutoffMode("record"); clearResult(); }} />
              <span>选用已勾选记录里的时点</span>
            </label>
            {cutoffMode === "record" && (
              <label htmlFor="story-knowledge-cutoff-record">
                <span>已有时点</span>
                <select id="story-knowledge-cutoff-record" value={cutoffRecordId} onChange={event => { setCutoffRecordId(event.target.value); clearResult(); }}>
                  <option value="">请选择截止记录</option>
                  {cutoffEntries.map(entry => (
                    <option key={entry.row.id} value={entry.row.id}>{entry.time} · {entry.label} · {sourceLabel(entry)}</option>
                  ))}
                </select>
                {!cutoffEntries.length && <small>已勾选记录中没有可作截止点的明确时刻；可改用有日期的故事时间。</small>}
              </label>
            )}
            <label className="storyKnowledgeMode">
              <input type="radio" name="story-knowledge-cutoff" checked={cutoffMode === "date"} onChange={() => { setCutoffMode("date"); clearResult(); }} />
              <span>输入有日期的故事时间</span>
            </label>
            {cutoffMode === "date" && (
              <label htmlFor="story-knowledge-cutoff-date">
                <span>故事日期和时间</span>
                <input
                  id="story-knowledge-cutoff-date"
                  type="text"
                  autoComplete="off"
                  placeholder="YYYY-MM-DD HH:mm[:ss]"
                  value={dateTime}
                  onChange={event => { setDateTime(event.target.value); clearResult(); }}
                />
                <small>这是故事内时间，不使用浏览器时区或当前系统时间。</small>
              </label>
            )}
          </fieldset>
        )}

        {candidate && (
          <div className="storyKnowledgeQueryAction">
            <button type="button" onClick={runQuery}>按所选截止时间核对</button>
            {error && <p role="alert">{error}</p>}
          </div>
        )}

        {result && (
          <section className="storyKnowledgeResult" aria-labelledby="story-knowledge-result-heading">
            <h4 id="story-knowledge-result-heading">所选记录的时间核对结果</h4>
            <p>{resultSummary(result)}</p>
            {result.conflicts.length > 0 && (
              <div className="storyKnowledgeConflict" role="status">
                <b>所选证据中有 {result.conflicts.length} 组相抵记录</b>
                <p>这只是本次人工选择内的核对提示，不是新的正式一致性问题；页面不会判断哪条正确。</p>
                <ul>
                  {result.conflicts.map((conflict, index) => {
                    const positive = resultById.get(conflict.positiveId);
                    const constraint = resultById.get(conflict.constraintId);
                    return <li key={`${conflict.positiveId}:${conflict.constraintId}`}>
                      第 {index + 1} 组：{positive ? sourceLabel(positive) : "知情记录出处未核实"} ／ {constraint ? sourceLabel(constraint) : "不知情约束出处未核实"}
                    </li>;
                  })}
                </ul>
              </div>
            )}
            {result.included.length > 0 && (
              <div className="storyKnowledgeIncluded" aria-label="截止范围内的所选记录">
                <h5>截止范围内</h5>
                {result.included.map(entry => (
                  <div className="storyKnowledgeResultEntry" key={entry.row.id}>
                    <b>{entry.label}</b>
                    <span>{entry.time || "故事时间未记录"} · {entry.character}／{entry.fact}</span>
                    <small>{entry.identity} · {entry.scopeLabel}</small>
                    <small>{sourceLabel(entry)}</small>
                    <blockquote>{entry.row.evidence.text}</blockquote>
                    <div className="storyKnowledgeSourceAction">{renderSource(entry)}</div>
                  </div>
                ))}
              </div>
            )}
            {result.unplaced.length > 0 && (
              <div className="storyKnowledgeUnplaced" aria-label="暂不能放到截止范围的所选记录">
                <h5>暂不能放到同一截止范围</h5>
                {result.unplaced.map(({ entry, reason }) => (
                  <div className="storyKnowledgeResultEntry" key={entry.row.id}>
                    <b>{entry.label}</b>
                    <span>{reason}</span>
                    <small>{entry.identity} · {entry.scopeLabel}</small>
                    <small>{sourceLabel(entry)}</small>
                    <blockquote>{entry.row.evidence.text}</blockquote>
                    <div className="storyKnowledgeSourceAction">{renderSource(entry)}</div>
                  </div>
                ))}
              </div>
            )}
            {result.later > 0 && <p className="storyKnowledgeLater">另有 {result.later} 条所选记录晚于截止时点，未计入上方结果。</p>}
            {timeEvidence.length > 0 && (
              <div className="storyKnowledgeTimeBasis" aria-label="故事时钟依据">
                <h5>故事时钟依据</h5>
                <p>以下关系来自同一运行的冻结原文，只用于放置所选时点，不等于完整时间线。</p>
                <ul>
                  {timeEvidence.map((item, index) => <li key={`${item.label}:${index}`}>
                    <span>{item.label}</span>
                    {item.source}
                  </li>)}
                </ul>
              </div>
            )}
          </section>
        )}
      </div>
    </details>
  );
}
