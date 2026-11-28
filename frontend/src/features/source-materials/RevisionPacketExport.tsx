import { useId, useLayoutEffect, useRef, useState } from "react";
import { apiFetch, SESSION_EXPIRED_EVENT } from "../../api/client";
import type { RunInputSnapshot } from "../../runSnapshot";
import { MAX_REVISION_PACKET_ISSUES, revisionPacketFailure, revisionPacketRequest } from "./revisionPacketModel";
import { MAX_SOURCE_MATERIALS, SourceMaterialsError, sourceMaterialContext, sourceMaterialsBlob } from "./sourceMaterialsModel";
import "./source-materials.css";
import "./revision-packet.css";

type PacketIssue = { id: string; title: string; categoryLabel: string };
type Props = {
  userId: string;
  workspaceId: string;
  projectId: string;
  runId: string;
  issues: readonly PacketIssue[];
  inputs: readonly RunInputSnapshot[];
};

function ScopedRevisionPacket({ runId, issues, inputs }: Props) {
  const [open, setOpen] = useState(false);
  const [selectedIssues, setSelectedIssues] = useState<Set<string>>(() => new Set());
  const [selectedDocuments, setSelectedDocuments] = useState<Set<string>>(() => new Set());
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ error: boolean; text: string } | null>(null);
  const details = useRef<HTMLDetailsElement>(null);
  const active = useRef<AbortController | null>(null);
  const sessionExpired = useRef(false);
  const descriptionId = useId();
  const selectionId = useId();

  function cancel() {
    const controller = active.current;
    active.current = null;
    controller?.abort();
  }

  useLayoutEffect(() => {
    const expire = () => {
      sessionExpired.current = true;
      cancel();
      setSelectedIssues(new Set()); setSelectedDocuments(new Set()); setBusy(false); setNotice(null);
    };
    window.addEventListener(SESSION_EXPIRED_EVENT, expire);
    return () => { cancel(); window.removeEventListener(SESSION_EXPIRED_EVENT, expire); };
  }, []);

  const ready = selectedIssues.size > 0 && selectedDocuments.size > 0;
  const canSelect = issues.length > 0 && inputs.length > 0;

  function change(kind: "issue" | "document", id: string, checked: boolean) {
    const setSelection = kind === "issue" ? setSelectedIssues : setSelectedDocuments;
    const limit = kind === "issue" ? MAX_REVISION_PACKET_ISSUES : MAX_SOURCE_MATERIALS;
    setNotice(null);
    setSelection(previous => {
      if (checked && previous.size >= limit) return previous;
      const next = new Set(previous);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  }

  async function download() {
    if (!ready || !details.current?.open || sessionExpired.current || active.current) return;
    let request: ReturnType<typeof revisionPacketRequest>;
    try {
      request = revisionPacketRequest(runId, issues, inputs, selectedIssues, selectedDocuments);
    } catch {
      setNotice({ error: true, text: "勾选与这份报告不一致，请刷新报告后重新选择。" });
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    const applicable = () => active.current === controller && details.current?.open && details.current.isConnected;
    setBusy(true); setNotice(null);
    const timeout = setTimeout(() => controller.abort(), 60_000);
    try {
      const response = await apiFetch(request.path, {
        method: "POST", signal: controller.signal, headers: { Accept: "application/zip", "Content-Type": "application/json" },
        body: request.body,
      });
      const blob = await sourceMaterialsBlob(response, revisionPacketFailure);
      if (!applicable()) return;
      if (controller.signal.aborted) throw new SourceMaterialsError("下载超时");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      try {
        link.href = url; link.download = "LoreGuard-修订资料包.zip";
        document.body.append(link); link.click();
      } finally {
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60_000);
      }
      setNotice({ error: false, text: `已下载修订资料包，含 ${selectedIssues.size} 条问题和 ${selectedDocuments.size} 份原文。先打开 ZIP 里的“修订任务.md”核对。` });
    } catch (error) {
      if (applicable()) setNotice({ error: true, text: controller.signal.aborted
        ? "准备资料包超时，勾选仍保留，请重试。"
        : error instanceof SourceMaterialsError ? error.message : "修订资料包下载失败，勾选仍保留，请重试。" });
    } finally {
      clearTimeout(timeout);
      if (active.current === controller) { active.current = null; setBusy(false); }
    }
  }

  return <details ref={details} className="sourceMaterialsExport revisionPacketExport" aria-label="打包修订资料" aria-busy={busy}
    onToggle={event => {
      const next = event.currentTarget.open;
      if (!next) { cancel(); setBusy(false); setNotice(null); }
      setOpen(next);
    }}>
    <summary>打包修订资料</summary>
    {open && <div className="sourceMaterialsBody revisionPacketBody">
      <p id={descriptionId}>把要处理的问题和当次审查保存的原文放进同一个 ZIP。任务单包含所选问题的说明，正文只带走你勾选的版本。解压核对后，再由你决定是否分享给其他工具。</p>
      {canSelect ? <>
        <div className="revisionPacketGroups">
          <fieldset disabled={busy} aria-describedby={descriptionId}>
            <legend>选择正式问题（已选 {selectedIssues.size} 条）</legend>
            <p>这里列出报告的正式问题，不受页面筛选影响。</p>
            <ul>{issues.map(issue => <li key={issue.id}><label>
              <input type="checkbox" aria-label={issue.title} checked={selectedIssues.has(issue.id)}
                disabled={!selectedIssues.has(issue.id) && selectedIssues.size >= MAX_REVISION_PACKET_ISSUES}
                onChange={event => change("issue", issue.id, event.target.checked)} />
              <span><b>{issue.title}</b><small>{issue.categoryLabel}</small></span>
            </label></li>)}</ul>
          </fieldset>
          <fieldset disabled={busy} aria-describedby={descriptionId}>
            <legend>选择当次原文（已选 {selectedDocuments.size} 份）</legend>
            <p>仅这些版本会随包带走，系统不会自动补入其他原文或摘录。</p>
            <ul>{inputs.map(input => <li key={input.document_id}><label>
              <input type="checkbox" aria-label={`${input.document_name} · v${input.document_version}`} checked={selectedDocuments.has(input.document_id)}
                disabled={!selectedDocuments.has(input.document_id) && selectedDocuments.size >= MAX_SOURCE_MATERIALS}
                onChange={event => change("document", input.document_id, event.target.checked)} />
              <span><b>{input.document_name} · v{input.document_version}</b><small>{sourceMaterialContext(input)}</small></span>
            </label></li>)}</ul>
          </fieldset>
        </div>
        <p>每包最多 50 条问题、100 份原文；正文合计最多 20 MiB。包内不附完整报告、反馈备注或修改建议。</p>
        <div className="revisionPacketActions">
          <p id={selectionId} role="status">{ready ? `将打包 ${selectedIssues.size} 条问题和 ${selectedDocuments.size} 份原文。` : "问题和原文各勾选至少一项后即可下载。"}</p>
          <button type="button" aria-describedby={selectionId} disabled={!ready || busy} onClick={() => void download()}>{busy ? "正在核对并打包…" : "下载修订资料包"}</button>
          <button type="button" disabled={(!selectedIssues.size && !selectedDocuments.size) || busy} onClick={() => {
            setSelectedIssues(new Set()); setSelectedDocuments(new Set()); setNotice(null);
          }}>清空勾选</button>
        </div>
        {notice && <p className="sourceMaterialsNotice" role={notice.error ? "alert" : "status"}>{notice.text}</p>}
      </> : <p role="status">{!issues.length ? "这份报告没有正式问题可供打包。可单独下载本次资料。" : "这份报告没有可选的当次原文，无法打包。仍可下载审查报告。"}</p>}
    </div>}
  </details>;
}

export default function RevisionPacketExport(props: Props) {
  const key = JSON.stringify([props.userId, props.workspaceId, props.projectId, props.runId,
    props.issues.map(issue => issue.id), props.inputs.map(input => [input.document_id, input.document_version])]);
  return <ScopedRevisionPacket key={key} {...props} />;
}
