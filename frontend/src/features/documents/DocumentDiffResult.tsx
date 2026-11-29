import { emptyDocumentDiffMessage, type DocumentDiff } from "./documentDiff";

export default function DocumentDiffResult({ result, standalone = false }: { result: DocumentDiff; standalone?: boolean }) {
  const inputComplete = !result.summary.input_truncated &&
    result.summary.compared_old_lines >= result.summary.old_total_lines &&
    result.summary.compared_new_lines >= result.summary.new_total_lines;
  return <div className={`diffResult${standalone ? " standaloneDiffResult" : ""}`} aria-label={standalone ? "版本正文差异" : undefined}>
    {standalone && <div className="diffDocumentPair" aria-label="本次比较的文件修订">
      <div><small>旧文件版本</small><b>{result.from_document.name} · v{result.from_document.version}</b></div>
      <div><small>新文件版本</small><b>{result.to_document.name} · v{result.to_document.version}</b></div>
    </div>}
    <div className="diffSummary">
      <b>v{result.from_document.version} → v{result.to_document.version}</b>
      <span className="diffAdded">+{result.summary.added_lines}{standalone ? " 新增行" : ""}</span>
      <span className="diffRemoved">−{result.summary.removed_lines}{standalone ? " 删去行" : ""}</span>
      <span>{result.summary.changed_hunks} 个变更区块</span>
      <small>比较 {result.summary.compared_old_lines}/{result.summary.old_total_lines} → {result.summary.compared_new_lines}/{result.summary.new_total_lines} 行</small>
    </div>
    {standalone && <p className={`diffCoverage ${inputComplete && !result.summary.output_truncated ? "complete" : "limited"}`}>
      {result.summary.output_truncated
        ? "差异输出未完整返回；下方内容不能代表全部改动。"
        : inputComplete
          ? `正文读取范围完整：旧版 ${result.summary.compared_old_lines}/${result.summary.old_total_lines} 行，新版 ${result.summary.compared_new_lines}/${result.summary.new_total_lines} 行。`
          : `正文读取范围不完整：旧版 ${result.summary.compared_old_lines}/${result.summary.old_total_lines} 行，新版 ${result.summary.compared_new_lines}/${result.summary.new_total_lines} 行；未覆盖部分不能确认。`}
    </p>}
    {result.warnings.map((warning, index) => <p className="visualWarning" key={index}>{warning}</p>)}
    {result.hunks.length === 0 ? <div className="visualEmpty">{emptyDocumentDiffMessage(result.summary)}</div>
      : <div className="diffHunks">{result.hunks.map((hunk, index) => <div className="diffHunk" key={index}>
        <div className="diffHeader">@@ -{hunk.old_start},{hunk.old_lines} +{hunk.new_start},{hunk.new_lines} @@</div>
        {hunk.lines.map((line, lineIndex) => <div className={`diffLine ${line.type}`} key={lineIndex}>
          <code>{line.old_line ?? ""}</code><code>{line.new_line ?? ""}</code>
          <b>{standalone ? line.type === "added" ? "+ 新增" : line.type === "removed" ? "− 删去" : "= 未改"
            : line.type === "added" ? "+" : line.type === "removed" ? "−" : " "}</b><pre>{line.content || " "}</pre>
        </div>)}
      </div>)}</div>}
  </div>;
}
