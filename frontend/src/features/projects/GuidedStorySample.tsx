import { useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { ApiError, apiJson, apiUrl, createIdempotencyKey } from "../../api/client";
import { browserNavigate, workspacePath } from "../../routing";
import type { SessionIdentity } from "../../app/session";
import {
  parseStorySampleReceipt, pendingStorySampleKey, rememberStorySampleGuide, savePendingStorySample, storySampleCreatePath,
  storySampleCreationFailure, storySampleDraftName, storySampleGuideQuery, storySampleHistoryName, storySampleOwnerKey,
  storySampleRevisionPath,
} from "./guidedStorySampleModel";
import "./guided-story-sample.css";

type CreateClick = (event: MouseEvent<HTMLButtonElement>) => void;
type Status = { state: "idle" | "pending" | "failed" | "unknown"; message: string };

export function GuidedStorySampleGuide({ workbench = false, children, onIdentity, onReview }: {
  workbench?: boolean; children?: ReactNode; onIdentity?: () => void; onReview?: () => void;
}) {
  return <section className={`guidedStorySample ${workbench ? "guidedStorySampleWorkbench" : ""}`} aria-label="原创样例《薄雾渡口》">
    <header className="guidedStorySampleHead">
      <div>
        <h2>《薄雾渡口》</h2>
        <p>{workbench ? "用两份短稿核对周蔚何时知道渡船的停靠安排。"
          : "原创短篇试用：用两份短稿，走一遍发布旧章、审查新稿和回传修订的流程。"}</p>
      </div>
      {children}
    </header>
    <details className="guidedStorySampleSteps" open={workbench || undefined}>
      <summary>阅读《薄雾渡口》试用步骤</summary>
      <ol>
        <li><strong>确认资料，再手动发布旧章。</strong> 在「核对资料身份」将两份原稿确认为同一主线的故事正文；发布《{storySampleHistoryName}》，让它成为后续审查的历史背景。保留《{storySampleDraftName}》为草稿。</li>
        <li><strong>只选送药稿，核对用稿后再开始。</strong> 在「准备审查」只勾送药稿，核对背景里是已发布的旧章。无需开启角色深度审查；未配置模型时只能做有限预检。</li>
        <li><strong>对照证据，不只看问题数量。</strong> 在报告查找「知识越权」，分别打开当次原文，看角色是已经知情、只是声称知道，还是实际获知。是否识别到问题以当次材料和覆盖为准，零问题不等于通过。</li>
        <li><strong>修订可选。</strong> 想再试一轮，可下载修订稿，在资料页导入时手动对应原送药稿，保存为新版本；有原报告也可从「修订并复检」进入。不会自动上传或开始复检，旧报告仍指向原版本。</li>
      </ol>
      <div className="guidedStorySampleGuideActions">
        {onIdentity && <button type="button" onClick={onIdentity}>核对样例资料身份</button>}
        {onReview && <button type="button" onClick={onReview}>前往审查工作台</button>}
        <a href={apiUrl(storySampleRevisionPath)} download>下载修订稿（Markdown）</a>
      </div>
    </details>
  </section>;
}

export function GuestGuidedStorySample({ onCreate }: { onCreate: CreateClick }) {
  return <GuidedStorySampleGuide>
    <div className="guidedStorySampleAction">
      <button type="button" onClick={onCreate}>创建《薄雾渡口》样例</button>
      <p>可直接读步骤；创建需要登录。</p>
    </div>
  </GuidedStorySampleGuide>;
}

function SampleCreation({ identity, onReadCatalog }: { identity: SessionIdentity; onReadCatalog: () => void }) {
  const owner = { userId: identity.user.id, workspaceId: identity.workspace.id };
  const operationRef = useRef(pendingStorySampleKey(owner));
  const inFlight = useRef<AbortController | null>(null);
  const [status, setStatus] = useState<Status>(() => operationRef.current ? {
    state: "unknown", message: "还不能确认上次是否创建成功。请继续核对同一次操作，避免重复创建。",
  } : { state: "idle", message: "" });

  useLayoutEffect(() => () => {
    const current = inFlight.current;
    inFlight.current = null;
    current?.abort();
  }, []);

  async function createSample() {
    if (inFlight.current || identity.mode !== "required") return;
    const previous = operationRef.current;
    const operation = previous || createIdempotencyKey();
    operationRef.current = operation;
    savePendingStorySample(owner, operation);
    const controller = new AbortController();
    inFlight.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 15_000);
    setStatus({ state: "pending", message: previous ? "正在核对同一次创建，暂不能确定结果…" : "正在创建样例项目，尚未开始审查…" });
    try {
      const payload = await apiJson<unknown>(storySampleCreatePath, {
        method: "POST", headers: { "Idempotency-Key": operation }, signal: controller.signal,
      });
      if (inFlight.current !== controller) return;
      if (controller.signal.aborted) throw new Error("sample request timed out");
      const result = parseStorySampleReceipt(payload);
      if (!result) throw new Error("sample receipt did not confirm the seed drafts");
      rememberStorySampleGuide(owner, result.id);
      savePendingStorySample(owner, null);
      operationRef.current = null;
      browserNavigate(`${workspacePath("projects", result.id)}${storySampleGuideQuery}`);
    } catch (error) {
      if (inFlight.current !== controller) return;
      const failure = storySampleCreationFailure(error instanceof ApiError ? error.status : null,
        error instanceof ApiError ? error.detail : null, Boolean(previous));
      if (failure.state === "failed") {
        savePendingStorySample(owner, null);
        operationRef.current = null;
      }
      setStatus(failure);
    } finally {
      window.clearTimeout(timeout);
      if (inFlight.current === controller) inFlight.current = null;
    }
  }

  return <GuidedStorySampleGuide>
    <div className="guidedStorySampleAction">
      <button type="button" onClick={() => void createSample()} disabled={status.state === "pending"}>
        {status.state === "unknown" ? "继续核对创建结果" : status.state === "pending" ? "正在确认样例创建…" : "创建《薄雾渡口》样例"}
      </button>
      <p>只建立样例项目和两份初始稿；不发布、不启动审查。</p>
      {status.message && <p className={status.state === "pending" ? undefined : "guidedStorySampleNotice"}
        role={status.state === "pending" ? "status" : "alert"}>{status.message}</p>}
      {status.state === "unknown" && <button type="button" className="guidedStorySampleReadCatalog" onClick={onReadCatalog}>刷新项目列表</button>}
    </div>
  </GuidedStorySampleGuide>;
}

export function OwnerGuidedStorySample({ identity, onReadCatalog }: { identity: SessionIdentity; onReadCatalog: () => void }) {
  if (identity.mode !== "required") return <GuidedStorySampleGuide><p className="guidedStorySampleLocalNotice">本地免登录模式只读本指南。启用账号模式并登录后，可以创建自己的样例项目。</p></GuidedStorySampleGuide>;
  return <SampleCreation key={storySampleOwnerKey({ userId: identity.user.id, workspaceId: identity.workspace.id }, "pending")}
    identity={identity} onReadCatalog={onReadCatalog} />;
}
