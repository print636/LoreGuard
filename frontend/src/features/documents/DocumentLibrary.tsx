import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ApiError, apiJson } from "../../api/client";
import { documentRoles, type DocumentRole } from "../../documentContext";
import { revealWorkbenchTarget } from "../workbench/revealTarget";
import ProjectSourceSearch from "./ProjectSourceSearch";
import { sourceHitKey, sourceSearchReturn, type SourceSearchHit, type SourceSearchState } from "./sourceSearchModel";
import {
  activityFilterValue, currentLibraryActivityOptions, documentMatchesLibraryFilters, documentPreviewPath, filterDocumentGroups, groupDocuments, initialLibraryState,
  isCurrentPreviewRequest, libraryActivityOptions, libraryPage, libraryPlacementLabels, literalHighlightSegments,
  normalizeDocumentPreview, preferredGroupVersion, PREVIEW_PAGE_SIZE,
  PREVIEW_QUERY_LIMIT, publicationLabel,
  type DocumentPreview, type LibraryDocument, type LibraryState,
  type PreviewRequest, type VersionFilter,
} from "./libraryModel";
import "./document-library.css";

type Props = {
  projectId: string;
  documents: LibraryDocument[];
  loading: boolean;
  state: LibraryState;
  onStateChange: (state: LibraryState) => void;
  onCompare: (fromId: string, toId: string) => void;
  readingPositions?: Map<string, number>;
  readerOnly?: boolean;
  exactDocument?: Pick<LibraryDocument, "id" | "name" | "project_id" | "version">;
  exactDocumentInactive?: boolean;
  onExactPreviewError?: () => void;
  onPreview?: (document: DocumentPreview["document"]) => void;
  sourceSearch?: SourceSearchState;
  onSourceSearchChange?: (apply: (state: SourceSearchState) => SourceSearchState) => void;
  onRefreshSourceVersions?: (signal: AbortSignal) => Promise<boolean>;
};

type ReaderState = {
  request: PreviewRequest | null;
  status: "idle" | "loading" | "ready" | "error";
  preview: DocumentPreview | null;
  error: string;
};

function previewError(error: unknown, timedOut: boolean): string {
  if (timedOut) return "读取原文超时。请检查连接后重试。";
  if (error instanceof ApiError) {
    if (error.status === 401) return "登录已过期，请重新登录后阅读。";
    if (error.status === 403 || error.status === 404) return "这份文稿不存在，或当前账户无法访问。请刷新项目后重试。";
    if (error.status === 422) return "读取范围或搜索文字无效。请清除搜索后重试。";
    return "服务器暂时无法读取原文，请稍后重试。";
  }
  if (error instanceof TypeError && error.message.startsWith("返回的")) return error.message;
  return "读取原文失败。请检查连接后重试。";
}

function LiteralText({ text, query }: { text: string; query: string }) {
  return literalHighlightSegments(text, query).map((segment, index) =>
    segment.match ? <mark key={index}>{segment.text}</mark> : <Fragment key={index}>{segment.text}</Fragment>,
  );
}

function readableDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "时间未记录" : date.toLocaleString("zh-CN");
}

function narrativeIdentityLabel(document: Pick<LibraryDocument, "narrative_context">): string {
  const state = document.narrative_context?.resolution_state;
  if (state === "confirmed") return "资料身份已确认";
  if (state === "inferred") return "资料身份待确认（模型建议）";
  if (state === "unresolved") return "资料身份待确认";
  return "资料身份未记录";
}

export default function DocumentLibrary({ projectId, documents, loading, state: savedState, onStateChange, onCompare, readingPositions, readerOnly = false, exactDocument, exactDocumentInactive, onExactPreviewError, onPreview,
  sourceSearch, onSourceSearchChange, onRefreshSourceVersions }: Props) {
  const previewCallback = useRef(onPreview);
  previewCallback.current = onPreview;
  const exactPreviewError = useRef(onExactPreviewError);
  exactPreviewError.current = readerOnly && exactDocument ? onExactPreviewError : undefined;
  const state = savedState.projectId === projectId ? savedState : initialLibraryState(projectId);
  const groups = useMemo(() => groupDocuments(documents, projectId), [documents, projectId]);
  const filtered = useMemo(() => filterDocumentGroups(groups, state), [groups, state.appliedFilenameQuery, state.roleFilter, state.versionFilter, state.activityFilter]);
  const activityOptions = useMemo(() => libraryActivityOptions(groups), [groups]);
  const sourceSearchActivityOptions = useMemo(() => currentLibraryActivityOptions(groups), [groups]);
  const activeActivityKey = state.activityFilter.startsWith("activity:") ? state.activityFilter.slice("activity:".length) : null;
  const page = libraryPage(filtered, state.page);
  const searchHit = readerOnly ? null : sourceSearch?.hit ?? null;
  const hit = searchHit?.item;
  // A verified write receipt selects its saved revision without relying on the directory cache.
  const pinned = readerOnly ? exactDocument : undefined;
  const readerPrefix = pinned ? "import-review" : "document-library";
  const readerHeadingId = pinned ? "import-review-reader-heading" : "document-reader-heading";
  const readerQueryId = pinned ? "import-review-text-query" : "library-text-query";
  const exactHit = (document: LibraryDocument) => Boolean(hit && document.id === hit.document_id &&
    document.name === hit.document_name && document.version === hit.document_version);
  const selectedGroup = (hit ? groups.find(group => group.versions.some(exactHit)) :
    filtered.find(group => group.key === state.selectedGroupKey)) || null;
  const listedSelection = selectedGroup?.versions.find(document => hit ? exactHit(document) : document.id === state.selectedDocumentId) || null;
  // A search may return a version that a previously loaded directory has not seen yet.
  const selected = pinned ?? (hit ? { id: hit.document_id, project_id: projectId, name: hit.document_name, version: hit.document_version } : listedSelection);
  const readerOffset = searchHit?.offset ?? state.offset;
  const readerQuery = hit ? "" : state.appliedQuery;
  const listedActive = hit ? undefined : listedSelection?.active;
  const listedContext = hit ? undefined : listedSelection?.narrative_context;
  const request = useMemo<PreviewRequest | null>(() => !loading && selected && selected.project_id === projectId ? {
    projectId, documentId: selected.id, version: selected.version, name: selected.name,
    offset: readerOffset, limit: PREVIEW_PAGE_SIZE, query: readerQuery,
    ...(hit ? { expectedContentSha256: hit.content_sha256, expectedSourceLine: hit.line_number,
      expectedSourceExcerpt: hit.excerpt, expectedSourceExcerptIsPartial: hit.excerpt_has_before || hit.excerpt_has_after } : {}),
  } : null, [loading, projectId, selected?.id, selected?.project_id, selected?.version, selected?.name,
    listedActive, listedContext, readerOffset, readerQuery, hit]);
  const [reader, setReader] = useState<ReaderState>({ request: null, status: "idle", preview: null, error: "" });
  const [retry, setRetry] = useState(0);
  const requestSequence = useRef(0);
  const catalogList = useRef<HTMLUListElement | null>(null);
  const readerHeading = useRef<HTMLHeadingElement | null>(null);
  const readerLines = useRef<HTMLOListElement | null>(null);
  const focusFrame = useRef<number | null>(null);
  const lastLocatedHit = useRef<string | null>(null);
  const refreshVersionsRef = useRef<AbortController | null>(null);
  const [refreshingVersions, setRefreshingVersions] = useState(false);
  const [refreshVersionsError, setRefreshVersionsError] = useState("");
  const [readingOnMobile, setReadingOnMobile] = useState(Boolean(state.selectedDocumentId));
  const currentReader = isCurrentPreviewRequest(reader.request, request) ? reader : null;
  const preview = currentReader?.status === "ready" ? currentReader.preview : null;
  const metadata = pinned && exactDocumentInactive && preview
    ? { ...preview.document, active: false }
    : preview?.document || (hit || pinned ? null : listedSelection);
  const readingKey = JSON.stringify([projectId, selected?.id, selected?.version, readerOffset, readerQuery, hit && sourceHitKey(hit)]);

  useLayoutEffect(() => {
    if (!hit) lastLocatedHit.current = null;
    if (!preview || !readerLines.current) return;
    const lines = readerLines.current;
    lines.scrollTop = readingPositions?.get(readingKey) || 0;
    const key = hit ? sourceHitKey(hit) : null;
    if (hit && key !== lastLocatedHit.current) {
      const line = lines.querySelector<HTMLElement>(`[data-source-hit-line="${hit.line_number}"]`);
      if (line) {
        lines.scrollTop += line.getBoundingClientRect().top - lines.getBoundingClientRect().top - 8;
        lastLocatedHit.current = key;
      }
    }
  }, [preview, readingKey, readingPositions, hit]);
  useLayoutEffect(() => () => {
    if (focusFrame.current !== null) cancelAnimationFrame(focusFrame.current);
    refreshVersionsRef.current?.abort();
    refreshVersionsRef.current = null;
  }, []);

  function update(next: Partial<LibraryState>) {
    onStateChange({ ...state, ...next, projectId });
  }

  function resetSelection(next: Partial<LibraryState>) {
    update({ ...next, page: 1, selectedGroupKey: "", selectedDocumentId: "", offset: 0, queryDraft: "", appliedQuery: "" });
  }

  function focusReaderHeading() {
    const previousFocus = globalThis.document.activeElement;
    if (focusFrame.current !== null) cancelAnimationFrame(focusFrame.current);
    focusFrame.current = requestAnimationFrame(() => {
      focusFrame.current = null;
      if (globalThis.document.activeElement !== previousFocus && globalThis.document.activeElement !== globalThis.document.body) return;
      readerHeading.current?.focus({ preventScroll: true });
      revealWorkbenchTarget(readerHeading.current);
    });
  }

  function stopRefreshingVersions() {
    const controller = refreshVersionsRef.current;
    refreshVersionsRef.current = null;
    controller?.abort();
    setRefreshingVersions(false);
    setRefreshVersionsError("");
  }

  function selectVersion(document: LibraryDocument, groupKey: string, focusReader = true) {
    if (hit) {
      stopRefreshingVersions();
      onSourceSearchChange?.(current => ({ ...current, hit: null, focusHit: null }));
    }
    update({ selectedGroupKey: groupKey, selectedDocumentId: document.id, offset: 0, queryDraft: "", appliedQuery: "" });
    setReadingOnMobile(true);
    if (focusReader) focusReaderHeading();
  }

  function openSearchHit(item: SourceSearchHit) {
    if (loading) return;
    stopRefreshingVersions();
    lastLocatedHit.current = null;
    onSourceSearchChange?.(current => ({ ...current, focusHit: null,
      hit: { item, offset: Math.floor((item.line_number - 1) / PREVIEW_PAGE_SIZE) * PREVIEW_PAGE_SIZE } }));
    focusReaderHeading();
  }

  function returnToSearchResults() {
    stopRefreshingVersions();
    setReadingOnMobile(false);
    onSourceSearchChange?.(sourceSearchReturn);
  }

  function updateReaderOffset(offset: number) {
    if (hit) onSourceSearchChange?.(current => current.hit ? { ...current, hit: { ...current.hit, offset } } : current);
    else update({ offset });
  }

  async function refreshVersionsForComparison() {
    if (!onRefreshSourceVersions || refreshVersionsRef.current) return;
    const controller = new AbortController();
    refreshVersionsRef.current = controller;
    const timeout = setTimeout(() => controller.abort(), 15_000);
    setRefreshingVersions(true); setRefreshVersionsError("");
    try {
      if (!await onRefreshSourceVersions(controller.signal)) throw new Error("scope changed");
    } catch {
      if (refreshVersionsRef.current === controller) setRefreshVersionsError("没能刷新版本。你可以继续阅读命中原文，或重试刷新。");
    } finally {
      clearTimeout(timeout);
      if (refreshVersionsRef.current === controller) { refreshVersionsRef.current = null; setRefreshingVersions(false); }
    }
  }

  useEffect(() => { if (catalogList.current) catalogList.current.scrollTop = 0; }, [page.page]);

  useEffect(() => {
    const sequence = ++requestSequence.current;
    if (!request) {
      setReader({ request: null, status: "idle", preview: null, error: "" });
      return;
    }
    const controller = new AbortController();
    let disposed = false;
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 15_000);
    setReader({ request, status: "loading", preview: null, error: "" });
    void apiJson<unknown>(documentPreviewPath(request), { signal: controller.signal })
      .then((response) => {
        if (disposed || controller.signal.aborted || sequence !== requestSequence.current) return;
        const preview = normalizeDocumentPreview(response, request);
        setReader({ request, status: "ready", preview, error: "" });
        previewCallback.current?.(preview.document);
      })
      .catch((error: unknown) => {
        if (disposed || sequence !== requestSequence.current) return;
        setReader({ request, status: "error", preview: null, error: previewError(error, timedOut) });
        exactPreviewError.current?.();
      })
      .finally(() => clearTimeout(timeout));
    return () => { disposed = true; controller.abort(); clearTimeout(timeout); };
  }, [request, retry]);

  const hasFilters = Boolean(state.appliedFilenameQuery || state.roleFilter !== "all" || state.versionFilter !== "all" || state.activityFilter !== "all");
  const metadataPlacement = metadata ? libraryPlacementLabels(metadata) : null;
  const outsideCatalogFilter = !hit && !readerOnly && Boolean(metadata && !documentMatchesLibraryFilters(metadata, state));
  const currentVersion = selectedGroup?.current;
  const canCompare = Boolean(listedSelection && !listedSelection.active && currentVersion && currentVersion.id !== listedSelection.id &&
    (!hit || preview?.document.active === false));

  return (
    <section className={`documentLibrary ${readerOnly ? "documentLibraryReaderOnly" : ""}`} aria-label={readerOnly ? "所选版本原文" : undefined} aria-labelledby={readerOnly ? undefined : "document-library-title"} aria-busy={loading}>
      {!readerOnly && <>
      <div className="documentLibraryHeading">
        <h3 id="document-library-title">资料库</h3>
        {!loading && projectId && <span>{groups.length} 份文稿，{documents.filter((document) => document.project_id === projectId).length} 个版本</span>}
      </div>
      {!hit && projectId && sourceSearch && onSourceSearchChange && <ProjectSourceSearch projectId={projectId}
        disabled={loading} state={sourceSearch} activityOptions={sourceSearchActivityOptions}
        update={onSourceSearchChange} onHit={openSearchHit} />}
      </>}
      <div className={`documentLibrarySurface ${(hit || readingOnMobile && selected) ? "readingOnMobile" : ""}`}>
        {!readerOnly && <div className="documentLibraryCatalog">
          <form className="documentLibrarySearch" onSubmit={(event) => {
            event.preventDefault();
            resetSelection({ appliedFilenameQuery: state.filenameQuery.trim() });
          }}>
            <label htmlFor="library-filename-query">按文件名找文稿</label>
            <div>
              <input id="library-filename-query" type="search" autoComplete="off" value={state.filenameQuery} maxLength={160}
                aria-label="搜索文件名" disabled={!projectId || loading} onChange={(event) => update({ filenameQuery: event.target.value })} />
              <button type="submit" disabled={!projectId || loading}>查找文稿</button>
            </div>
          </form>
          <div className="documentLibraryFilters">
            <label htmlFor="library-role-filter">资料类型
              <select id="library-role-filter" value={state.roleFilter} disabled={!projectId || loading}
                onChange={(event) => resetSelection({ roleFilter: event.target.value as DocumentRole | "all" })}>
                <option value="all">全部类型</option>
                {documentRoles.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <label htmlFor="library-version-filter">文件修订范围
              <select id="library-version-filter" value={state.versionFilter} disabled={!projectId || loading}
                onChange={(event) => resetSelection({ versionFilter: event.target.value as VersionFilter })}>
                <option value="all">全部修订</option>
                <option value="current">当前修订</option>
                <option value="history">历史修订</option>
              </select>
            </label>
            <label className="documentLibraryActivityFilter" htmlFor="library-activity-filter">活动标签
              <select id="library-activity-filter" value={state.activityFilter} disabled={!projectId || loading}
                aria-describedby="library-activity-help"
                onChange={event => resetSelection({ activityFilter: activityFilterValue(event.target.value) })}>
                <option value="all">全部活动</option>
                <option value="untagged">已确认 · 未标活动</option>
                <option value="pending">资料身份未确认</option>
                {activityOptions.map(activity => <option key={activity} value={`activity:${activity}`}>活动：{activity}</option>)}
                {activeActivityKey && !activityOptions.includes(activeActivityKey) &&
                  <option value={state.activityFilter}>活动：{activeActivityKey}（当前无资料）</option>}
              </select>
            </label>
            <p className="documentLibraryActivityHelp" id="library-activity-help">这里只筛资料目录，不改变审查用稿。已确认但未标活动的资料仍可能作为共享背景。</p>
          </div>
          <div className="documentLibraryListHeading">
            <h4>文稿</h4>
            {hasFilters && <button type="button" disabled={loading} onClick={() => resetSelection({ filenameQuery: "", appliedFilenameQuery: "", roleFilter: "all", versionFilter: "all", activityFilter: "all" })}>清除筛选</button>}
          </div>
          {loading ? <p className="documentLibraryNotice" role="status">正在读取文稿与版本…</p>
            : !projectId ? <p className="documentLibraryNotice">选择项目后查看文稿。</p>
            : groups.length === 0 ? <p className="documentLibraryNotice">项目中还没有文稿。导入文稿后，可在这里阅读正文与历史版本。</p>
            : page.total === 0 ? <p className="documentLibraryNotice" role="status">没有符合条件的文稿。可以调整文件名、资料类型、活动标签或文件修订范围。</p>
            : <>
              <ul className="documentLibraryList" aria-label="文稿列表" tabIndex={0} ref={catalogList}>
                {page.items.map((group) => {
                  const preferred = preferredGroupVersion(group, state);
                  const preferredPlacement = preferred ? libraryPlacementLabels(preferred) : null;
                  const showMatchingVersion = preferred && (state.activityFilter !== "all" || preferred.id !== group.current?.id);
                  return <li key={group.key}>
                    <button type="button" className={selectedGroup?.key === group.key ? "selected" : ""}
                      aria-pressed={selectedGroup?.key === group.key} aria-controls="document-library-reader"
                      onClick={() => { if (preferred) selectVersion(preferred, group.key); }}>
                      <strong>{group.name}</strong>
                      <span>{showMatchingVersion ? `匹配文件修订 v${preferred.version}（${preferred.active ? "当前" : "历史"}）` :
                        group.current ? `当前版本 v${group.current.version}` : "仅有历史版本"}<span>{group.versions.length} 个版本</span></span>
                      <small>{documentRoles.find(([value]) => value === preferred?.document_role)?.[1] || "资料类型未记录"}</small>
                      {preferredPlacement && <small className="documentLibraryPlacement">{preferredPlacement.activity}</small>}
                    </button>
                  </li>;
                })}
              </ul>
              <nav className="documentLibraryPagination" aria-label="文稿列表分页">
                <p role="status">第 {page.start + 1}–{Math.min(page.start + page.items.length, page.total)} 份，共 {page.total} 份</p>
                <div>
                  <button type="button" disabled={page.page === 1} onClick={() => update({ page: page.page - 1 })}>上一页</button>
                  <span>{page.page} / {page.pages}</span>
                  <button type="button" disabled={page.page === page.pages} onClick={() => update({ page: page.page + 1 })}>下一页</button>
                </div>
              </nav>
            </>}
        </div>}
        <section className="documentLibraryReader" id={`${readerPrefix}-reader`} aria-labelledby={readerHeadingId} aria-busy={Boolean(request && (!currentReader || currentReader.status === "loading"))}>
          {hit && <button type="button" className="projectSourceSearchBack" onClick={returnToSearchResults}>返回查找结果</button>}
          {selected && !readerOnly && !hit && <button type="button" className="documentLibraryBack" onClick={() => {
            setReadingOnMobile(false);
            const previousFocus = document.activeElement;
            if (focusFrame.current !== null) cancelAnimationFrame(focusFrame.current);
            focusFrame.current = requestAnimationFrame(() => {
              focusFrame.current = null;
              if (document.activeElement === previousFocus || document.activeElement === document.body) {
                catalogList.current?.focus({ preventScroll: true });
                revealWorkbenchTarget(catalogList.current);
              }
            });
          }}>返回文稿目录</button>}
          <div className="documentLibraryReaderHeading">
            <h4 id={readerHeadingId} ref={readerHeading} tabIndex={-1}>{!loading && selected ? selected.name : "文稿阅读"}</h4>
            {!readerOnly && metadata && <div className="documentLibraryReaderStatus" aria-label="当前文稿版本与身份">
              <span>v{metadata.version} · {metadata.active ? "当前版本" : "历史版本"}</span>
              <span>{publicationLabel(metadata)}</span>
              <span>{narrativeIdentityLabel(metadata)}</span>
              {!readerOnly && metadataPlacement && <span>{metadataPlacement.activity}</span>}
            </div>}
          </div>
          {loading ? <p className="documentLibraryNotice" role="status">正在读取项目资料…</p>
            : !selected || (!hit && !pinned && !selectedGroup) ? <p className="documentLibraryNotice">选择文稿，阅读当前或历史版本。</p>
            : <div className="documentLibraryReaderLayout">
              <div className="documentLibraryReadingPane">
                {!hit && <form className="documentLibraryTextSearch" onSubmit={(event) => {
                  event.preventDefault();
                  update({ appliedQuery: state.queryDraft.trim(), offset: 0 });
                }}>
                    <label htmlFor={readerQueryId}>在此版本中搜索原文</label>
                  <div>
                    <input id={readerQueryId} type="search" autoComplete="off" value={state.queryDraft} maxLength={PREVIEW_QUERY_LIMIT}
                      aria-describedby={`${readerQueryId}-help`} onChange={(event) => update({ queryDraft: event.target.value })} />
                    <button type="submit">查找</button>
                    {(state.appliedQuery || state.queryDraft) && <button type="button" onClick={() => update({ queryDraft: "", appliedQuery: "", offset: 0 })}>清除</button>}
                  </div>
                  <p id={`${readerQueryId}-help`}>只查当前选中的版本，不区分大小写；结果保留原文行号。</p>
                </form>}
                {!currentReader || currentReader.status === "loading" ? <p className="documentLibraryNotice documentLibraryReadingStatus" role="status">正在读取 v{selected.version} 的{readerQuery ? "匹配原文" : "正文"}…</p>
                  : currentReader.status === "error" ? <div className="documentLibraryError" role="alert">
                    <p>{currentReader.error}</p>
                    {pinned && <p>仍保留导入成功记录。只重读本次版本，不会重新上传或换成其他版本。</p>}
                    <button type="button" onClick={() => setRetry((value) => value + 1)}>{pinned ? "重新读取本次导入版" : "重试读取"}</button>
                  </div>
                  : preview && <>
                    <div className="documentLibraryReadingSummary" role="status">
                      {preview.query ? `找到 ${preview.page.total} 行匹配原文` : `正文共 ${preview.document.line_count} 行`}
                      {preview.lines.length > 0 && <span>本页原文第 {preview.lines[0].line_number}–{preview.lines[preview.lines.length - 1].line_number} 行</span>}
                    </div>
                    {preview.lines.length === 0 ? <div className="documentLibraryNotice">
                      <p>{preview.page.total > 0 ? "这一页已没有原文。" : preview.query ? "此版本中没有匹配文字。修改搜索文字，或清除搜索阅读全部正文。" : "此版本保存的正文为空。"}</p>
                      {readerOffset > 0 && <button type="button" onClick={() => updateReaderOffset(0)}>返回第一页</button>}
                    </div> : <ol className="documentLibraryLines" ref={readerLines} tabIndex={0}
                      onScroll={event => { if (readingPositions) {
                        readingPositions.set(readingKey, event.currentTarget.scrollTop);
                        if (readingPositions.size > 80) readingPositions.delete(readingPositions.keys().next().value!);
                      } }} aria-label={preview.query ? "匹配原文与原始行号" : "正文与原始行号"}>
                      {preview.lines.map((line) => <li key={line.line_number}
                        data-source-hit-line={hit?.line_number === line.line_number ? line.line_number : undefined}>
                        <span className="documentLibraryLineNumber" aria-label={`原文第 ${line.line_number} 行`}>{line.line_number}</span>
                        <p>{hit?.line_number === line.line_number && <small className="projectSourceHitLabel">查找命中</small>}
                          <LiteralText text={line.text} query={preview.query} /></p>
                      </li>)}
                    </ol>}
                    {preview.page.total > 0 && <nav className="documentLibraryPagination documentLibraryBodyPagination" aria-label="原文分页">
                      <p>{preview.query ? "匹配结果" : "原文"}第 {Math.min(preview.page.offset + 1, preview.page.total)}–{Math.min(preview.page.offset + preview.lines.length, preview.page.total)} 行，共 {preview.page.total} 行</p>
                      <div>
                        <button type="button" disabled={readerOffset === 0} onClick={() => updateReaderOffset(Math.max(0, readerOffset - PREVIEW_PAGE_SIZE))}>上一页原文</button>
                        <span>{Math.floor(readerOffset / PREVIEW_PAGE_SIZE) + 1} / {Math.ceil(preview.page.total / PREVIEW_PAGE_SIZE)}</span>
                        <button type="button" disabled={!preview.page.has_more} onClick={() => updateReaderOffset(readerOffset + PREVIEW_PAGE_SIZE)}>下一页原文</button>
                      </div>
                    </nav>}
                  </>}
              </div>
              <aside className="documentLibraryInspector" aria-label="所选文稿版本与资料身份">
                {!readerOnly && <h5>版本与资料身份</h5>}
                <div className="documentLibraryVersionPicker">
                {hit ? <p className="projectSourceSearchPinned">命中版本 v{hit.document_version} · 第 {hit.line_number} 行。此处读取查找时记录的版本。</p>
                  : selectedGroup && <label htmlFor="library-selected-version">阅读版本
                  <select id="library-selected-version" value={selected.id} onChange={(event) => {
                    const document = selectedGroup.versions.find((version) => version.id === event.target.value);
                    if (document) selectVersion(document, selectedGroup.key, false);
                  }}>
                    {selectedGroup.versions.map((document) => <option key={document.id} value={document.id}>
                      v{document.version} · {document.active ? "当前版本" : "历史版本"} · {publicationLabel(document)}
                    </option>)}
                  </select>
                </label>}
                {canCompare && !readerOnly && <button type="button" onClick={() => { if (currentVersion) onCompare(selected.id, currentVersion.id); }}>与当前版本比较</button>}
                {hit && preview?.document.active === false && !canCompare && onRefreshSourceVersions &&
                  <button type="button" disabled={refreshingVersions} onClick={() => void refreshVersionsForComparison()}>
                    {refreshingVersions ? "正在刷新版本…" : "刷新版本以比较"}
                  </button>}
                </div>
                {outsideCatalogFilter && <p className="documentLibrarySourceNote" role="status">当前阅读的文件修订不符合目录筛选。这里仍可阅读同名文稿的各版，返回目录时保留筛选。</p>}
                {refreshVersionsError && <p className="projectSourceSearchNotice" role="alert">{refreshVersionsError}</p>}
                {metadata && <dl className="documentLibraryMetadata">
                  <div><dt>文件修订状态</dt><dd>v{metadata.version} · {metadata.active ? "当前版本（在用）" : "历史版本（仅阅读）"}</dd></div>
                  <div><dt>发布状态</dt><dd>{publicationLabel(metadata)}</dd></div>
                  <div><dt>资料类型</dt><dd>{documentRoles.find(([value]) => value === metadata.document_role)?.[1] || metadata.document_role}</dd></div>
                  <div><dt>资料身份</dt><dd>{narrativeIdentityLabel(metadata)}</dd></div>
                  {!readerOnly && metadataPlacement && <>
                    <div><dt>活动标签</dt><dd>{metadataPlacement.activity}</dd></div>
                    <div><dt>故事发布版本</dt><dd>{metadataPlacement.release}</dd></div>
                  </>}
                  <div><dt>保存时间</dt><dd>{readableDate(metadata.created_at)}</dd></div>
                  {preview && <div><dt>正文规模</dt><dd>{preview.document.char_count.toLocaleString("zh-CN")} 字符，{preview.document.line_count.toLocaleString("zh-CN")} 行</dd></div>}
                </dl>}
                {/\.docx$/i.test(selected.name) && <p className="documentLibrarySourceNote">这里阅读的是导入后保存的正文，不还原 Word 排版。</p>}
              </aside>
            </div>}
        </section>
      </div>
    </section>
  );
}
