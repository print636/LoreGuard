import { useId, useLayoutEffect, useRef, useState } from "react";
import { ApiError, apiJson, SESSION_EXPIRED_EVENT } from "../../api/client";
import { documentRoles } from "../../documentContext";
import { revealWorkbenchTarget } from "../workbench/revealTarget";
import { publicationStatusNames } from "./libraryModel";
import {
  initialSourceSearch, normalizeSourceSearch, sourceHitKey, sourceSearchPath, sourceSearchRequest, sourceSearchScopeLabels,
  SOURCE_SEARCH_QUERY_LIMIT, type SourceSearchHit, type SourceSearchRequest, type SourceSearchScope, type SourceSearchState,
} from "./sourceSearchModel";

type Props = {
  projectId: string; disabled: boolean; state: SourceSearchState;
  activityOptions: string[];
  update: (apply: (state: SourceSearchState) => SourceSearchState) => void;
  onHit: (item: SourceSearchHit) => void;
};

function searchErrorCode(error: unknown): string | null {
  if (!(error instanceof ApiError) || !error.detail || typeof error.detail !== "object") return null;
  const payload = error.detail as { code?: unknown; detail?: { code?: unknown } };
  const code = payload.code ?? payload.detail?.code;
  return typeof code === "string" ? code : null;
}

function searchChanged(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409 && searchErrorCode(error) === "source_search_changed";
}

function searchActivityUnavailable(error: unknown): boolean {
  return error instanceof ApiError && error.status === 422 && searchErrorCode(error) === "source_search_activity_unavailable";
}

const identityLabel: Record<string, string> = { confirmed: "资料身份已确认", inferred: "资料身份未确认", unresolved: "资料身份未确认" };

export default function ProjectSourceSearch({ projectId, disabled, state, activityOptions, update, onHit }: Props) {
  const inputId = useId(), scopeId = useId(), activityId = useId(), helpId = useId();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const requestRef = useRef<AbortController | null>(null);
  const hitButtons = useRef(new Map<string, HTMLButtonElement>());
  const page = state.page;

  function cancelRequest() {
    const controller = requestRef.current;
    requestRef.current = null;
    controller?.abort();
  }

  useLayoutEffect(() => {
    const expire = () => { cancelRequest(); setLoading(false); setError(""); update(current => initialSourceSearch(current.owner)); };
    window.addEventListener(SESSION_EXPIRED_EVENT, expire);
    return () => { cancelRequest(); window.removeEventListener(SESSION_EXPIRED_EVENT, expire); };
  }, [projectId]);

  useLayoutEffect(() => {
    if (!state.open || !state.focusHit || disabled) return;
    const button = hitButtons.current.get(state.focusHit);
    revealWorkbenchTarget(button || null, "nearest");
    button?.focus({ preventScroll: true });
    update(current => ({ ...current, focusHit: null }));
  }, [state.open, state.focusHit, disabled]);

  async function fetchPage(request: SourceSearchRequest) {
    if (disabled || !request.q || requestRef.current) return;
    const controller = new AbortController();
    requestRef.current = controller;
    const timer = setTimeout(() => controller.abort(), 20_000);
    setLoading(true); setError("");
    try {
      const raw = await apiJson<unknown>(sourceSearchPath(projectId), { method: "POST", signal: controller.signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(request) });
      if (requestRef.current !== controller) return;
      if (controller.signal.aborted) throw new Error("timeout");
      const result = normalizeSourceSearch(raw, projectId, request);
      update(current => ({ ...current, page: result, changed: false }));
    } catch (failure) {
      if (requestRef.current !== controller) return;
      if (searchChanged(failure)) {
        update(current => ({ ...current, changed: true }));
      } else if (searchActivityUnavailable(failure)) {
        setError("所选活动标签已失效或不再可核实。已有结果仍保留；请选择“全作品”后重新查找。");
      } else {
        setError(controller.signal.aborted ? "查找超时。请缩小查询范围，或重试当前查找。" :
          failure instanceof ApiError && failure.status === 422 ? "查找内容或范围无效，请调整后重试。" :
            "暂时无法查找原文，请重试。已有结果仍保留。");
      }
    } finally {
      clearTimeout(timer);
      if (requestRef.current === controller) { requestRef.current = null; setLoading(false); }
    }
  }

  return <details className="projectSourceSearch" aria-label="跨文稿查找原文" open={state.open} onToggle={event => {
    const open = event.currentTarget.open;
    if (!open) { cancelRequest(); setLoading(false); }
    if (open !== state.open) update(current => ({ ...current, open }));
  }}>
    <summary>跨文稿查找原文</summary>
    <div className="projectSourceSearchBody">
      <p id={helpId}>按原文字面查找。活动选择独立于资料目录，默认全作品；选择活动后，只查当前身份已确认且活动标签精确匹配的资料，不含未标活动、身份待确认或共享主线资料。查找不会改变审查选材。</p>
      <form className="projectSourceSearchForm" onSubmit={event => {
        event.preventDefault();
        void fetchPage(sourceSearchRequest(state.query, state.scope, undefined, 0, state.activityKey));
      }}>
        <label htmlFor={inputId}>要查找的文字
          <input id={inputId} type="search" value={state.query} maxLength={SOURCE_SEARCH_QUERY_LIMIT} autoComplete="off"
            disabled={disabled || loading} aria-describedby={helpId} onChange={event => {
              const query = event.target.value;
              update(current => ({ ...current, query }));
            }} />
        </label>
        <label htmlFor={scopeId}>查找范围
          <select id={scopeId} value={state.scope} disabled={disabled || loading} onChange={event => {
            const scope = event.target.value as SourceSearchScope;
            update(current => ({ ...current, scope }));
          }}>
            {Object.entries(sourceSearchScopeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label htmlFor={activityId}>活动范围
          <select id={activityId} value={state.activityKey ?? ""} disabled={disabled || loading} onChange={event => {
            const activityKey = event.target.value || null;
            setError("");
            update(current => ({ ...current, activityKey }));
          }}>
            <option value="">全作品</option>
            {activityOptions.map(activity => <option key={activity} value={activity}>活动：{activity}</option>)}
            {state.activityKey && !activityOptions.includes(state.activityKey) &&
              <option value={state.activityKey} disabled>活动：{state.activityKey}（当前不可核实）</option>}
          </select>
        </label>
        <button type="submit" disabled={disabled || loading || !state.query.trim()}>{loading ? "正在查找…" : "查找原文"}</button>
      </form>
      <div aria-busy={loading}>
        {error && <p className="projectSourceSearchNotice" role="alert">{error}</p>}
          {state.changed && <p className="projectSourceSearchNotice" role="alert">资料版本或身份已变化。{page && "旧结果不能继续翻页，但仍可打开已有命中的原版本。"}请点“查找原文”重查当前资料。</p>}
        {page && <>
          <p className="projectSourceSearchSummary" role="status" aria-atomic="true">
            {sourceSearchScopeLabels[page.scope]} · {page.activityKey ? `活动：${page.activityKey}` : "全作品"}：{page.page.total ? `在已查范围内找到 ${page.page.total} 行匹配。` : "已查范围内没有匹配原文。"}
            结果对应查找时的版本；查看当前稿请重新查找。
          </p>
          {(page.q !== state.query.trim() || page.scope !== state.scope || page.activityKey !== state.activityKey) && <p>下方仍是上次查找的结果，提交后才使用新的文字、身份范围和活动范围。</p>}
          {page.scan.partial && <p className="projectSourceSearchNotice">仅扫描部分资料（已查 {page.scan.scanned_documents} / {page.scan.eligible_documents} 份），结果不能代表其余文稿。可缩小范围后重查。</p>}
          {!page.items.length && !page.page.total && <p>可以切回“全作品”或换一个关键词后再查；未标活动、身份待确认和共享主线资料不会进入活动范围结果。</p>}
          {page.items.length > 0 && <ol className="projectSourceSearchHits" aria-label="查找结果">
            {page.items.map(hit => {
              const key = sourceHitKey(hit);
              const role = documentRoles.find(([value]) => value === hit.document_role)?.[1] || "资料类型未记录";
              return <li key={key}>
                <h4>{hit.document_name} · v{hit.document_version} · 第 {hit.line_number} 行</h4>
                <p className="projectSourceSearchSourceMeta">{role} · {hit.publication_status === "unknown" ? "未标注发布状态" : publicationStatusNames[hit.publication_status] || "未标注发布状态"} · {identityLabel[hit.resolution_state] || "资料身份未记录"}</p>
                <p className="projectSourceSearchSourceMeta">{hit.scopeLabels.length ? hit.scopeLabels.join(" · ") : "范围未标明"}</p>
                <blockquote>{hit.excerpt_has_before && "…"}{hit.excerpt}{hit.excerpt_has_after && "…"}</blockquote>
                <button type="button" ref={node => { if (node) hitButtons.current.set(key, node); else hitButtons.current.delete(key); }}
                  disabled={disabled || loading} onClick={() => onHit(hit)}>查看匹配原文</button>
              </li>;
            })}
          </ol>}
          {(page.page.offset > 0 || page.page.has_more) && <nav className="projectSourceSearchPages" aria-label="查找结果分页">
            <button type="button" disabled={disabled || loading || state.changed || page.activityKey !== state.activityKey || page.page.offset === 0}
              onClick={() => void fetchPage(sourceSearchRequest(state.query, state.scope, page, Math.max(0, page.page.offset - page.page.limit)))}>上一页结果</button>
            <span>第 {Math.floor(page.page.offset / page.page.limit) + 1} 页</span>
            <button type="button" disabled={disabled || loading || state.changed || page.activityKey !== state.activityKey || !page.page.has_more}
              onClick={() => void fetchPage(sourceSearchRequest(state.query, state.scope, page, page.page.offset + page.page.limit))}>下一页结果</button>
          </nav>}
        </>}
      </div>
    </div>
  </details>;
}
