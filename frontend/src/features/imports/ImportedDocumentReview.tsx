import { useLayoutEffect, useRef, useState } from "react";
import type { BrowserNavigationApproval } from "../../routing";
import DocumentLibrary from "../documents/DocumentLibrary";
import { initialLibraryState, type DocumentPreview } from "../documents/libraryModel";
import { revealWorkbenchTarget } from "../workbench/revealTarget";
import NarrativeContextWorkbench from "../workflow/NarrativeContextWorkbench";
import type { GuidedDocument, NarrativeContext } from "../workflow/guidedReview";
import type { ImportReceipt } from "./importQueueModel";

type Props = {
  receipt: ImportReceipt;
  disabled?: boolean;
  isCurrent: () => boolean;
  onBack: () => void;
  onContextSaved: (id: string, role: GuidedDocument["document_role"], context: NarrativeContext) => void;
  onOpenProvider: () => void;
  onLeaveGuardChange: (guard: (() => BrowserNavigationApproval | null) | null) => void;
};

type ReviewDocument = { document: DocumentPreview["document"]; hadActiveVersion: boolean; previewAvailable: boolean };

export default function ImportedDocumentReview({
  receipt, disabled, isCurrent, onBack, onContextSaved, onOpenProvider, onLeaveGuardChange,
}: Props) {
  const projectId = receipt.project_id;
  const [library, setLibrary] = useState(() => initialLibraryState(projectId));
  const [verified, setVerified] = useState<ReviewDocument | null>(null);
  const heading = useRef<HTMLHeadingElement | null>(null);
  useLayoutEffect(() => {
    heading.current?.focus({ preventScroll: true });
    revealWorkbenchTarget(heading.current);
  }, []);

  function acceptPreview(document: DocumentPreview["document"]) {
    if (!isCurrent() || document.project_id !== projectId || document.id !== receipt.id || document.version !== receipt.version) return;
    setVerified(previous => {
      // A response from a read that began earlier must never reactivate a superseded revision.
      const active = document.active && previous?.document.active !== false;
      return { document: { ...document, active }, hadActiveVersion: active || Boolean(previous?.hadActiveVersion), previewAvailable: true };
    });
  }

  function markInactive() {
    if (!isCurrent()) return;
    setVerified(previous => previous && { ...previous, document: { ...previous.document, active: false } });
  }

  function markPreviewUnavailable() {
    if (!isCurrent()) return;
    setVerified(previous => previous && { ...previous, previewAvailable: false });
  }

  const document = verified?.document;
  const editableDocument: GuidedDocument | undefined = document && {
    id: document.id, name: document.name, version: document.version,
    document_role: document.document_role, story_scope: document.story_scope, active: document.active,
  };

  return <section className="importedDocumentReview" aria-labelledby="imported-review-heading">
    <header>
      <div>
        <h3 id="imported-review-heading" ref={heading} tabIndex={-1}>核对本次导入版</h3>
        <p><strong>{receipt.name} · v{receipt.version}</strong></p>
        <p>先阅读这次保存的正文，再核对资料身份。打开页面不会修改文稿、确认身份、发布或开始审查。</p>
      </div>
      <button type="button" onClick={onBack}>返回导入队列</button>
    </header>
    {document?.active === false && <p className="importedDocumentHistory" role="status">
      本次导入版已不是当前版本，只能阅读。导入仍成功；不会替你改选新版。要处理其他文稿，请返回导入队列或资料库。
    </p>}
    <DocumentLibrary projectId={projectId} documents={[]} loading={false} readerOnly exactDocument={receipt}
      exactDocumentInactive={document?.active === false} onExactPreviewError={markPreviewUnavailable}
      state={library} onStateChange={setLibrary} onCompare={() => {}} onPreview={acceptPreview} />
    {document?.active && verified?.previewAvailable === false && <p role="status">
      暂时无法读取本次导入版，当前输入仍保留。请先重新读取本次导入版，再保存身份或发布。
    </p>}
    {editableDocument && verified?.hadActiveVersion && <NarrativeContextWorkbench
      projectId={projectId} documents={[editableDocument]} disabled={disabled || !editableDocument.active || !verified.previewAvailable}
      fixedDocument={{ id: receipt.id, version: receipt.version }}
      importReview={{ onInactive: markInactive }}
      onSaved={(id, role, context) => {
        if (!isCurrent() || id !== receipt.id) return;
        setVerified(previous => previous && { ...previous, document: { ...previous.document, document_role: role } });
        onContextSaved(id, role, context);
      }}
      onOpenProvider={onOpenProvider} onLeaveGuardChange={onLeaveGuardChange} />}
  </section>;
}
