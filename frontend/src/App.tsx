import DocumentDiffResult from "./features/documents/DocumentDiffResult";
import { documentDiffPath, documentDiffMatches, type DocumentDiff } from "./features/documents/documentDiff";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import {
  describeCombinedReviewStatus,
  describeModelStatus,
  describeRepairStatus,
  describeReviewAgentStatus,
  type ModelDiagnostics,
  type CharacterConsistencyDiagnostics,
  type RepairStatusView,
  type ReviewAgentStatusView,
} from "./modelStatus";
import { describeReportExtractionScope } from "./reportExtractionScope";
import NarrativeTimeline from "./components/NarrativeTimeline";
import type {
  Evidence,
  GraphResponse,
  TimelineResponse,
} from "./types/visualization";
import {
  certaintyNames,
  clarificationKindName,
  completedResultPaths,
  filterRecordsForReview,
  knowledgeRecordSnapshotVersion,
  modalityNames,
  recordDeveloperFields,
  recordKindName,
  sourceNames,
  summarizeRecord,
  tentativeSourceWording,
  visualizationPath,
  type ClarificationView,
  type RecordReviewFilter,
  type RecordView,
} from "./reviewPresentation";
import {
  documentContext,
  documentRoles,
  quickTextDocuments,
  type DocumentRole,
} from "./documentContext";
import {
  retryState,
  runInputState,
  runSnapshotDocuments,
  snapshotDocumentLabels,
  unparsedJsonDirectiveItem,
  type RunInputSnapshot,
} from "./runSnapshot";
import { describeRunUsage, type RunUsageInfo } from "./runUsage";
import {
  describeRunModelExecution,
  type RunModelExecutionView,
} from "./runModelExecution";
import {
  dispatchFailureRecovery,
  resolveRunSelection,
  terminalRunPath,
} from "./runContinuity";
import {
  docxImportBoundary,
  supportedUploadAccept,
  supportedUploadLabel,
} from "./uploadFormats";
import ImportQueuePanel from "./features/imports/ImportQueuePanel";
import ImportedDocumentReview from "./features/imports/ImportedDocumentReview";
import { importedReviewStatus, type ImportEntry, type ImportReceipt, type ImportReviewStateSource } from "./features/imports/importQueueModel";
import { useImportQueue } from "./features/imports/useImportQueue";
import ProjectMetadataEditor from "./features/projects/ProjectMetadataEditor";
import { GuidedStorySampleGuide } from "./features/projects/GuidedStorySample";
import { showStorySampleGuide } from "./features/projects/guidedStorySampleModel";
import type { ProjectMetadata } from "./features/projects/projectMetadata";
import {
  unknownProviderConnection,
  type ProviderConnectionView,
} from "./providerConnection";
import {
  describeAccountProviderConnection,
  parseAccountModelProvider,
} from "./app/modelProviderSettings";
import IssueEvidenceReview from "./components/IssueEvidenceReview";
import StoryKnowledgeQuery from "./features/evidence/StoryKnowledgeQuery";
import {
  storyKnowledgeEntries,
  type StoryTimeLink,
} from "./features/evidence/storyKnowledgeModel";
import { revisionRouteStateFromSearch, revisionSearch } from "./revisionWorkflow";
import {
  describeIssueEvidenceReview,
  describeIssueEvidenceReviewDiagnostic,
  type IssueEvidenceReviewDiagnosticView,
} from "./issueEvidenceReview";
import {
  fetchProvisionalClues,
  provisionalClueDimensionLabel,
  type ProvisionalClue,
} from "./provisionalClues";
import { fetchReviewClues, reviewClueOutcomeLabel, type ReviewClueResult } from "./reviewClues";
import {
  ApiError,
  createIdempotencyKey,
  apiFetch,
  apiJson,
  apiJsonIdempotent,
  apiUrl,
  createBoundedSessionProbe,
  dispatchSessionExpired,
} from "./api/client";
import {
  browserNavigate,
  reportRouteStateFromSearch,
  reportSearch,
  useWorkspaceRoute,
  workspacePath,
  productRouteFromPath,
  type IssueStatusFilter,
  type BrowserNavigationApproval,
  type WorkspaceView,
} from "./routing";
import type { SessionIdentity } from "./app/session";
import NarrativeContextWorkbench from "./features/workflow/NarrativeContextWorkbench";
import GuidedReviewLaunch from "./features/workflow/GuidedReviewLaunch";
import { exactFormatDraft, exactFormatHistory, exactFormatReplacement, type FormatRevisionReturn, type FormatRevisionSelection } from "./features/workflow/formatRevisionHandoff";
import {
  reviewFormatPlanErrorMessage, reviewInputPlanErrorCode, type FormatRevisionTarget,
} from "./features/workflow/reviewInputPlan";
import ReviewPreparationRail from "./features/workflow/ReviewPreparationRail";
import { ThemeToggle } from "./app/appearance/ThemeToggle";
import "./app/creative-workspace.css";
import {
  exactDraftIdentityReviewTask,
  guidedDocumentState,
  canPreserveProjectRefresh,
  resolveDraftIdentityHandoffTarget,
  type AnalysisRunRequest,
  type NarrativeContext,
} from "./features/workflow/guidedReview";
import { documentNameKey, initialLibraryState } from "./features/documents/libraryModel";
import EvidenceReader from "./features/evidence/EvidenceReader";
import type { EvidenceKind, EvidenceSelection } from "./features/evidence/evidenceReaderModel";
import MaterialReviewDetails from "./features/evidence/MaterialReviewDetails";
import UserGuide from "./features/help/UserGuide";
import type { UserGuideTopicId } from "./features/help/userGuideContent";
import { useQuickTextDraft } from "./features/drafts/useQuickTextDraft";
import DraftNotice from "./features/drafts/DraftNotice";
import {
  draftLease, draftLeaseActive, readTabDraft, removeTabDraft, verifiedFeedbackNotes, writeTabDraft,
  type DraftScope, type DraftWriteStatus, type FeedbackDraft,
} from "./features/drafts/sessionDraftStorage";
import {
  classifyFeedbackReadError, feedbackReadRouteMatches, feedbackReadScopeKey, isFeedbackReadScopeCurrent, readIssueFeedback,
  type FeedbackReadScopeParts,
} from "./features/feedback/feedbackReadRecovery";
import "./features/feedback/feedback-read.css";
import RunHistoryPanel from "./features/run-history/RunHistoryPanel";
import RunRelationsPanel from "./features/run-history/RunRelationsPanel";
import CharacterObservationsPanel from "./features/character-observations/CharacterObservationsPanel";
import { OBSERVATION_SECTION_ID, observationScope } from "./features/character-observations/observationModel";
import { runMatchesReference, type RunCatalogItem } from "./features/run-history/runHistoryModel";
import TechnicalDetails from "./components/TechnicalDetails";
import StoryNavigation from "./features/workbench/StoryNavigation";
import ReportContents from "./features/workbench/ReportContents";
import EvidenceWorkspace from "./features/workbench/EvidenceWorkspace";
import OperationMessage from "./features/workbench/OperationMessage";
import { MaterialImpactCatalog, MaterialImpactPanel } from "./features/material-impact/MaterialImpact";
import SourceMaterialsExport from "./features/source-materials/SourceMaterialsExport";
import RevisionPacketExport from "./features/source-materials/RevisionPacketExport";
import { journeyRoute, journeySearch } from "./features/item-journey/itemJourneyModel";
import { revealWorkbenchTarget } from "./features/workbench/revealTarget";
import { isSituationalPattern, issueSeverityLabel, reviewStatusLabel, reviewTimeLabel } from "./productLanguage";
import { initialSourceSearch, sourceSearchReturn, type SourceSearchState } from "./features/documents/sourceSearchModel";
import { frozenReportChapters, matchesReportChapter, reportChapterFilter, type ReportChapterFilter, type ReportChapterMembership } from "./batchReportChapters";

const RelationGraph = lazy(() => import("./components/RelationGraph"));
const ItemJourney = lazy(() => import("./features/item-journey/ItemJourney"));
const RevisionReview = lazy(() => import("./components/RevisionReview"));
const CharacterWorkspace = lazy(
  () => import("./features/characters/CharacterWorkspace"),
);
const DocumentLibrary = lazy(() => import("./features/documents/DocumentLibrary"));

type FeedbackState = {
  id: string;
  label: string;
  comment: string;
  created_at: string;
};
type FeedbackReadPhase = "idle" | "loading" | "unavailable" | "retrying" | "ready";
type FeedbackReadBatch = {
  key: string;
  scope: FeedbackReadScopeParts;
  initialProjectPath: string | null;
  phase: FeedbackReadPhase;
  controller: AbortController;
  issueIds: string[];
  missing: string[];
  values: Record<string, FeedbackState | null>;
  draft: {
    memory: Record<string, string>;
    status: DraftWriteStatus | "invalid";
  };
};
type Issue = ReportChapterMembership & {
  id: string;
  category: string;
  severity: string;
  confidence: number;
  title: string;
  explanation: string;
  suggestion: string;
  evidence: Evidence[];
  metadata?: unknown;
};
type EvidenceReaderSelection = {
  selection: EvidenceSelection;
  scope: string;
  trigger: HTMLButtonElement;
};
type UserGuideSelection = {
  topic: UserGuideTopicId;
  scope: string;
  trigger: HTMLButtonElement;
};
type ProvisionalClueState = {
  runId: string | null;
  status: "not_loaded" | "loading" | "ready" | "error";
  items: ProvisionalClue[];
  truncated: boolean;
};
type ReviewClueState = ReviewClueResult & {
  runId: string | null;
  status: "not_loaded" | "loading" | "ready" | "error";
};
type RecordRow = RecordView;
type Doc = {
  id: string;
  project_id: string;
  name: string;
  version: number;
  active: boolean;
  created_at: string;
  content: string;
  document_role: DocumentRole;
  story_scope: string;
  context_explicit?: boolean;
  narrative_context?: NarrativeContext;
};
type RunInfo = RunUsageInfo & {
  id: string;
  project_id: string;
  prompt_tokens: number;
  completion_tokens: number;
  estimated_cost_usd: number | null;
  error?: string | null;
  created_at: string;
  input_documents?: RunInputSnapshot[];
  input_snapshot_available?: boolean;
  retried_from?: string | null;
  attempt_no?: number | null;
  mode?: "baseline_build" | "draft_review" | string | null;
  sensitivity?: "conservative" | "balanced" | "exploratory" | string | null;
  review_batch?: {
    character_review_enabled?: boolean;
    character_baseline_run_id?: string | null;
    mode: "baseline_build" | "draft_review" | string;
    sensitivity: "conservative" | "balanced" | "exploratory" | string;
    target_document_ids?: string[];
    background_document_ids?: string[];
    no_formal_context_expected?: boolean;
  } | null;
  model_execution?: unknown;
};
type AcceptedRunInfo = {
  id: string;
  project_id: string;
  status: string;
  retried_from?: string | null;
  model_execution?: unknown;
};
type Project = {
  id: string;
  name: string;
  description: string;
  created_at: string;
  active_document_count: number;
  latest_run: { id: string; status: string; created_at: string; model_execution?: unknown } | null;
};
type ProjectCatalog = {
  page: number;
  page_size: number;
  total: number;
  items: Project[];
};
const CATALOG_PAGE_SIZE = 40;
type Diagnostics = {
  model?: ModelDiagnostics;
  character_consistency?: CharacterConsistencyDiagnostics;
  chunking?: {
    total_chunks: number;
    documents: Array<{
      document_name: string;
      chunk_count: number;
      chars: number;
      would_truncate_model_chunks: boolean;
    }>;
  };
  aliases?: {
    declaration_count: number;
    trace_count: number;
    traces: Array<Record<string, unknown>>;
  };
  retrieval?: {
    candidate_count: number;
    consumed_count: number;
    traces: Array<Record<string, unknown>>;
    boundary?: string;
  };
  timings?: {
    chunk_ms: number;
    extract_ms: number;
    index_ms: number;
    check_ms: number;
    report_ms: number;
    total_ms: number;
    first_progress_ms: number;
  };
  ai_evidence_review?: unknown;
};

function RepairDiagnostic({ status }: { status: RepairStatusView }) {
  return (
    <section className={`repairDiagnostic ${status.state}`}>
      <span>固定语义标签 repair</span>
      <code>{status.label}</code>
      <small>
        {status.detail}
        {status.counts && (
          <>
            <br />
            {status.counts}
          </>
        )}
      </small>
    </section>
  );
}

function ReviewAgentDiagnostic({ status }: { status: ReviewAgentStatusView }) {
  return (
    <section className={`agentDiagnostic ${status.state}`}>
      <span>受限证据修复 Agent</span>
      <code>{status.label}</code>
      <small>
        {status.counts}
        <br />
        {status.detail}
        <br />
        覆盖证明：{status.proofDetail}
      </small>
      {status.runs.length > 0 && (
        <div className="agentRuns">
          {status.runs.map((agentRun) => (
            <section className="agentRun" key={agentRun.index}>
              <b>
                RUN {agentRun.index} · {agentRun.outcome}
              </b>
              <strong>{agentRun.protocol}</strong>
              <small>
                {agentRun.orchestrator}
                <br />
                {agentRun.activity}
                <br />
                {agentRun.tokens}
                <br />
                最终原因：{agentRun.finalReason}
                <br />
                {agentRun.traceCount}
              </small>
              {agentRun.trace.length > 0 && (
                <details className="agentTrace">
                  <summary>查看精简 Trace</summary>
                  <ol>
                    {agentRun.trace.map((trace, index) => (
                      <li key={index}>
                        <b>{trace.label}</b>
                        <small>{trace.metrics}</small>
                      </li>
                    ))}
                  </ol>
                </details>
              )}
            </section>
          ))}
        </div>
      )}
    </section>
  );
}

function IssueEvidenceReviewDiagnostic({
  status,
}: {
  status: IssueEvidenceReviewDiagnosticView;
}) {
  return (
    <section className={`issueReviewDiagnostic ${status.state}`}>
      <span>AI 证据复核</span>
      <code>{status.label}</code>
      <small>
        {status.detail}
        <br />
        {status.counts}
        <br />
        复核结果只作独立注释，不会覆盖规则问题。
      </small>
    </section>
  );
}

const defaultWorld = `# 世界观设定

林澈的发色是银色。
星门只能由潮汐晶核驱动。
1026-04-03 08:00，苏弦保管星门钥匙。
1026-04-03 12:00，林澈得知星门口令。`;
const defaultChapter = `# 第一章

林澈的发色是黑色。
1026-04-03 10:00，林澈在北港。
1026-04-03 10:00，林澈在南塔。
1026-04-03 09:00，林澈说出星门口令。
1026-04-03 09:30，林澈使用星门钥匙。
星门由普通火焰驱动。`;
const categoryNames: Record<string, string> = {
  fact_conflict: "事实冲突",
  location_collision: "同刻多地点",
  knowledge_without_acquisition: "知识越权",
  item_ownership: "物品状态",
  world_rule_conflict: "世界规则",
  character_drift: "角色漂移",
};

function issueCategoryLabel(issue: Issue): string {
  return issue.category === "character_drift" && isSituationalPattern(issue.metadata)
    ? "角色漂移 · 情境行为偏差"
    : categoryNames[issue.category] || "其他类型（待核对）";
}
const clarificationCategoryNames: Record<string, string> = {
  scope_unknown: "适用范围未确定",
  missing_causal_bridge: "缺少因果衔接",
  missing_state_transition: "缺少状态变化过程",
  ambiguous_reference: "指代不明确",
  insufficient_evidence: "证据不足",
};
const feedbackNames: Record<string, string> = {
  accepted: "已接受",
  false_positive: "误报",
  resolved: "已解决",
};

function RunModelExecutionNote({
  view,
  compact = false,
}: {
  view: RunModelExecutionView;
  compact?: boolean;
}) {
  return (
    <span className={`runModelExecution ${view.tone} ${compact ? "compact" : ""}`}>
      <strong>{view.label}</strong>
      <small>{view.detail}</small>
    </span>
  );
}

type AppProps = {
  identity: SessionIdentity;
  onLoggedOut: () => void;
};

type DraftIdentityHandoff = {
  owner: string;
  projectId: string;
  documentId: string;
  documentName: string;
  documentVersion: number;
  verifiedDocument: Doc;
  saved: boolean;
  invalidated: boolean;
};

export default function App({ identity, onLoggedOut }: AppProps) {
  const [activeView, setActiveView, routedProjectId, routedRunId, routeSearch] =
    useWorkspaceRoute();
  const [projects, setProjects] = useState<Project[]>([]);
  const [catalogPage, setCatalogPage] = useState(1);
  const [catalogTotal, setCatalogTotal] = useState(0);
  const [catalogQuery, setCatalogQuery] = useState("");
  const [catalogAppliedQuery, setCatalogAppliedQuery] = useState("");
  const [catalogSort, setCatalogSort] = useState<"recent" | "name">("recent");
  const [catalogError, setCatalogError] = useState("");
  const [selectedProjectSummary, setSelectedProjectSummary] = useState<Project | null>(null);
  const [selectedProjectError, setSelectedProjectError] = useState("");
  const [project, setProject] = useState("");
  const [projectName, setProjectName] = useState("");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [visitedEvidenceIssues, setVisitedEvidenceIssues] = useState<string[]>([]);
  const [readingClue, setReadingClue] = useState<string | null>(null);
  const materialFocusFrame = useRef<number | null>(null);
  const materialToolsRef = useRef<HTMLDetailsElement | null>(null);
  const documentReadingPositions = useRef(new Map<string, number>());
  const [documentLibraryState, setDocumentLibraryState] = useState(() => initialLibraryState(""));
  const sourceSearchOwner = JSON.stringify([identity.user.id, identity.workspace.id, project]);
  const sourceSearchOwnerRef = useRef(sourceSearchOwner);
  sourceSearchOwnerRef.current = sourceSearchOwner;
  const [sourceSearchMemory, setSourceSearchMemory] = useState<SourceSearchState | null>(null);
  const sourceSearch = sourceSearchMemory?.owner === sourceSearchOwner ? sourceSearchMemory : initialSourceSearch(sourceSearchOwner);
  const [runs, setRuns] = useState<RunInfo[]>([]);
  const [replaceId, setReplaceId] = useState("");
  const importQueue = useImportQueue(`workspace:${identity.user.id}:${identity.workspace.id}:${project}`);
  const [formatEdit, setFormatEdit] = useState<(FormatRevisionSelection & { owner: string; projectId: string; entryIds: string[] }) | null>(null);
  const [formatReturn, setFormatReturn] = useState<(FormatRevisionReturn & { owner: string; projectId: string }) | null>(null);
  const seenFormatReturn = useRef<typeof formatReturn>(null);
  const currentFormatEdit = formatEdit?.owner === sourceSearchOwner && formatEdit.projectId === project &&
    routedProjectId === project && activeView === "projects" ? formatEdit : null;
  const currentFormatReturn = formatReturn?.owner === sourceSearchOwner && formatReturn.projectId === project &&
    routedProjectId === project && activeView === "check" ? formatReturn : null;
  const formatOriginal = currentFormatEdit && (currentFormatEdit.kind === "history" ? exactFormatHistory : exactFormatDraft)(docs, project, currentFormatEdit.target);
  const formatEntries = currentFormatEdit ? importQueue.entries.filter(entry =>
    !currentFormatEdit.entryIds.includes(entry.id) && entry.replaceDocumentId === currentFormatEdit.target.id &&
    entry.replacement?.id === currentFormatEdit.target.id && entry.replacement.version === currentFormatEdit.target.version &&
    entry.replacement.name === currentFormatEdit.target.name) : [];
  const formatReceipt = formatEntries.length === 1 && formatEntries[0].status === "succeeded" ? formatEntries[0].receipt : null;
  const formatUploaded = currentFormatEdit && exactFormatReplacement(docs, project, currentFormatEdit.target, formatReceipt ?? undefined);
  const formatReady = currentFormatEdit?.kind === "target" && formatUploaded && exactFormatDraft(docs, project, formatUploaded);
  const formatPublishedHistory = currentFormatEdit?.kind === "history" && formatUploaded && exactFormatHistory(docs, project, formatUploaded);
  const [importReviewWrites, setImportReviewWrites] = useState<{ owner: string; rows: Map<string, ImportReviewStateSource> } | null>(null);
  const importReviewScope = JSON.stringify([identity.user.id, identity.workspace.id, project, routedProjectId, activeView]);
  const importReviewScopeRef = useRef(importReviewScope);
  importReviewScopeRef.current = importReviewScope;
  const [importReviewSelection, setImportReviewSelection] = useState<{
    scope: string; queueId: string; receipt: ImportReceipt; trigger: HTMLButtonElement;
  } | null>(null);
  const currentImportReview = importReviewSelection?.scope === importReviewScope ? importReviewSelection : null;
  const currentImportReviewRef = useRef(currentImportReview);
  currentImportReviewRef.current = currentImportReview;
  const [metadataEditor, setMetadataEditor] = useState<{ projectId: string; trigger: HTMLButtonElement } | null>(null);
  const [draftIdentityHandoff, setDraftIdentityHandoff] = useState<DraftIdentityHandoff | null>(null);
  const currentDraftIdentityHandoff = draftIdentityHandoff?.owner === sourceSearchOwner &&
    draftIdentityHandoff.projectId === project && routedProjectId === project && activeView === "projects"
    ? draftIdentityHandoff : null;
  const draftIdentityHandoffTarget = currentDraftIdentityHandoff
    ? resolveDraftIdentityHandoffTarget(
      currentDraftIdentityHandoff.verifiedDocument,
      docs,
      {
        projectId: currentDraftIdentityHandoff.projectId,
        documentId: currentDraftIdentityHandoff.documentId,
        documentVersion: currentDraftIdentityHandoff.documentVersion,
      },
      currentDraftIdentityHandoff,
    )
    : null;
  const [diffFrom, setDiffFrom] = useState("");
  const [diffTo, setDiffTo] = useState("");
  const [documentDiff, setDocumentDiff] = useState<DocumentDiff | null>(null);
  const [diffBusy, setDiffBusy] = useState(false);
  const [diffError, setDiffError] = useState("");
  const draftOwner = useMemo(() => ({ userId: identity.user.id, workspaceId: identity.workspace.id }), [identity.user.id, identity.workspace.id]);
  const feedbackLease = useMemo(() => draftLease(draftOwner), [draftOwner]);
  const quickDraft = useQuickTextDraft(draftOwner, { world: defaultWorld, chapter: defaultChapter }, identity.mode === "required");
  const { world, chapter, mode: quickMode, role: quickRole, scope: quickScope } = quickDraft;
  const [run, setRun] = useState("");
  const [progress, setProgress] = useState(0);
  const [message, setMessage] = useState("准备就绪");
  const [issues, setIssues] = useState<Issue[]>([]);
  const [provisionalClues, setProvisionalClues] = useState<ProvisionalClueState>({
    runId: null,
    status: "not_loaded",
    items: [],
    truncated: false,
  });
  const [reviewClues, setReviewClues] = useState<ReviewClueState>({
    runId: null,
    status: "not_loaded",
    items: [],
    truncated: false,
    unavailable_count: 0,
    scan_limited: false,
  });
  const [records, setRecords] = useState<RecordRow[]>([]);
  const [storyTimeLinks, setStoryTimeLinks] = useState<{
    scope: string;
    links: StoryTimeLink[];
  } | null>(null);
  const [recordReviewFilters, setRecordReviewFilters] =
    useState<Record<string, RecordReviewFilter>>({});
  const [warnings, setWarnings] = useState<string[]>([]);
  const [filter, setFilter] = useState("all");
  const [chapterSelection, setChapterSelection] = useState<{ scope: string; filter: ReportChapterFilter } | null>(null);
  const [issueStatusFilter, setIssueStatusFilter] =
    useState<IssueStatusFilter>("all");
  const [busy, setBusy] = useState(false);
  const [runInfo, setRunInfo] = useState<RunInfo | null>(null);
  const [acceptedModelExecution, setAcceptedModelExecution] =
    useState<unknown>(null);
  const [action, setAction] = useState("");
  const [feedbacks, setFeedbacks] = useState<
    Record<string, FeedbackState | null>
  >({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const notesRef = useRef<Record<string, string>>({});
  const feedbackDraftScopeRef = useRef<DraftScope | null>(null);
  const [notesDraftStatus, setNotesDraftStatus] = useState<DraftWriteStatus | "invalid">("empty");
  const [notesRestored, setNotesRestored] = useState(false);
  const [feedbackReadPhase, setFeedbackReadPhase] = useState<FeedbackReadPhase>("idle");
  const feedbackReadRef = useRef<FeedbackReadBatch | null>(null);
  const feedbackReadGeneration = useRef(0);
  const [runCatalogRefresh, setRunCatalogRefresh] = useState(0);
  const [feedbackPending, setFeedbackPending] = useState<
    Record<string, boolean>
  >({});
  const [exportPending, setExportPending] = useState(false);
  const [exportStatus, setExportStatus] = useState("");
  const [diagnostics, setDiagnostics] = useState<Diagnostics>({});
  const [clarifications, setClarifications] = useState<ClarificationView[]>([]);
  const [graph, setGraph] = useState<GraphResponse | null>(null);
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [visualTab, setVisualTab] = useState<"graph" | "timeline" | "items">("graph");
  const focusedReportLocation = useRef("");
  const [focusedIssue, setFocusedIssue] = useState<string | null>(null);
  const [evidenceReaderSelection, setEvidenceReaderSelection] = useState<EvidenceReaderSelection | null>(null);
  const [userGuideSelection, setUserGuideSelection] = useState<UserGuideSelection | null>(null);
  const [visualLoading, setVisualLoading] = useState<
    "graph" | "timeline" | null
  >(null);
  const [visualError, setVisualError] = useState<{ kind: "graph" | "timeline"; message: string } | null>(null);
  const [uploadRole, setUploadRole] = useState<DocumentRole | null>(null);
  const [uploadScope, setUploadScope] = useState("");
  const [projectLoading, setProjectLoading] = useState(false);
  const [projectRefreshProblem, setProjectRefreshProblem] = useState("");
  const [projectsLoading, setProjectsLoading] = useState(false);
  const [providerConnection, setProviderConnection] =
    useState<ProviderConnectionView>(unknownProviderConnection);
  const [logoutPending, setLogoutPending] = useState(false);
  const [routeProblem, setRouteProblem] = useState<{
    projectId: string;
    runId: string | null;
    message: string;
    feedbackReadFailure?: true;
  } | null>(null);
  const streamRef = useRef<EventSource | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const viewEpochRef = useRef(0);
  const provisionalClueRequestRef = useRef(0);
  const provisionalClueAbortRef = useRef<AbortController | null>(null);
  const reviewClueRequestRef = useRef(0);
  const reviewClueAbortRef = useRef<AbortController | null>(null);
  const loadedRouteRef = useRef("");
  const runMutationRef = useRef(false);
  const quickMutationRef = useRef(false);
  const terminalHandledRef = useRef(new Set<string>());
  const catalogRequestRef = useRef(0);
  const catalogBusyRef = useRef(false);
  const selectedProjectRequestRef = useRef(0);
  const catalogSearchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const catalogCriteriaRef = useRef({ page: 1, query: "", sort: "recent" as "recent" | "name" });
  const currentProjectRef = useRef("");
  const loadedProjectRef = useRef("");
  const contextLeaveGuardRef = useRef<(() => BrowserNavigationApproval | null) | null>(null);
  const evidenceReaderScope = JSON.stringify([project, run, activeView, routedProjectId, routedRunId, routeSearch]);
  const diffAbortRef = useRef<AbortController | null>(null);
  const diffRequestRef = useRef(0);
  const modelStatus = useMemo(
    () => describeCombinedReviewStatus(
      diagnostics.model,
      diagnostics.character_consistency,
      runInfo?.review_batch,
    ),
    [diagnostics.model, diagnostics.character_consistency, runInfo?.review_batch],
  );
  const reportModelExecution = useMemo(() => describeModelStatus(diagnostics.model), [diagnostics.model]);
  const currentProvisionalClueCount = provisionalClues.status === "ready" && provisionalClues.runId === run
    ? provisionalClues.items.length
    : null;
  const currentReviewClueCount = reviewClues.status === "ready" && reviewClues.runId === run
    ? reviewClues.items.length
    : null;
  const unavailableReviewClueCount = reviewClues.status === "ready" && reviewClues.runId === run
    ? reviewClues.unavailable_count
    : 0;
  const currentPendingClueCount = currentProvisionalClueCount !== null && currentReviewClueCount !== null
    ? currentProvisionalClueCount + currentReviewClueCount
    : null;
  const currentPendingCluesTruncated = currentPendingClueCount !== null &&
    (provisionalClues.truncated || reviewClues.truncated);
  const pendingClueCountLabel = currentPendingClueCount === null
    ? "—"
    : `${currentPendingClueCount}${currentPendingCluesTruncated ? "+" : ""}`;
  const reviewClueCountLabel = currentReviewClueCount === null
    ? "—"
    : `${currentReviewClueCount}${reviewClues.truncated ? "+" : ""}`;
  const provisionalClueCountLabel = currentProvisionalClueCount === null
    ? "—"
    : `${currentProvisionalClueCount}${provisionalClues.truncated ? "+" : ""}`;
  let provisionalClueCaveat = "待复核线索的读取状态见下方；不能据此断定剧情无误。";
  if (currentPendingClueCount === 0) {
    provisionalClueCaveat = "本次没有可安全定位的待复核线索，但不代表剧情无误或审查完整。";
  } else if (currentPendingClueCount !== null && currentPendingCluesTruncated) {
    provisionalClueCaveat = `另有至少 ${currentPendingClueCount} 条待复核线索列于下方，部分未展示，未计入正式问题，请人工核对。`;
  } else if (currentPendingClueCount !== null) {
    provisionalClueCaveat = `另有 ${currentPendingClueCount} 条待复核线索列于下方，未计入正式问题，请人工核对。`;
  } else if (
    (provisionalClues.status === "error" && provisionalClues.runId === run) ||
    (reviewClues.status === "error" && reviewClues.runId === run)
  ) {
    provisionalClueCaveat = "部分待复核线索读取失败，无法确认完整数量；请在下方重试。";
  }
  if (unavailableReviewClueCount > 0) {
    provisionalClueCaveat += ` 另有 ${unavailableReviewClueCount} 条历史线索因证据不足无法展示，建议重新分析。`;
  }
  if (reviewClues.status === "ready" && reviewClues.runId === run && reviewClues.scan_limited) {
    provisionalClueCaveat += " 历史线索数量超过单页安全扫描上限，后续条目尚未核对；建议重新分析。";
  }
  const selectedRunHasUnparsedInput = Boolean(runInfo && runSnapshotDocuments(runInfo)
    .some(input => unparsedJsonDirectiveItem(input) !== undefined));
  const formalIssueEmptyText = runInfo?.status === "completed"
    ? `${selectedRunHasUnparsedInput ? "参与审查的文稿未生成正式一致性问题；未参与的文稿没有审查结论。" : "本次未生成正式一致性问题。"}${provisionalClueCaveat}${modelStatus.emptyCaveat ? ` ${modelStatus.emptyCaveat}` : ""}`
    : null;
  const characterStageStatus = modelStatus.character;
  const reportSelectionCurrent = !projectLoading && !routeProblem && runInfo?.id === run &&
    runInfo?.project_id === project && routedProjectId === project && routedRunId === run;
  const reportIssueCountLabel = reportSelectionCurrent && runInfo?.status === "completed" ? String(issues.length) : "—";
  const reportFormalIssueEmptyText = reportSelectionCurrent && runInfo?.status !== "completed"
    ? runInfo?.status === "failed"
      ? "本次审查未完成，正式问题数量无法核实。请先查看任务与记录中的失败原因。"
      : "任务尚未完成，正式问题数量暂不可核实。"
    : formalIssueEmptyText;
  const completedBaselineSelected = reportSelectionCurrent && runInfo?.status === "completed" &&
    (runInfo.review_batch?.mode ?? runInfo.mode) === "baseline_build";
  const runRelationScope = JSON.stringify([identity.user.id, identity.workspace.id, project, run]);
  const chapterScope = JSON.stringify([identity.user.id, identity.workspace.id, routedProjectId, routedRunId]);
  const reportChapters = useMemo(() => activeView === "report" && reportSelectionCurrent && runInfo ? frozenReportChapters(runInfo) : [],
    [activeView, reportSelectionCurrent, runInfo]);
  const chapterTargetIds = useMemo(() => new Set(reportChapters.map(chapter => chapter.id)), [reportChapters]);
  const chapterFilter = reportChapterFilter(chapterSelection?.scope === chapterScope ? chapterSelection.filter : "all", chapterTargetIds);
  const chapterFilterActive = chapterFilter !== "all";
  const chapterFilterUnavailable = reportSelectionCurrent && runInfo?.status === "completed" &&
    runInfo.review_batch?.mode !== "baseline_build" && reportChapters.length < 2 &&
    (!Array.isArray(runInfo.review_batch?.target_document_ids) || runInfo.review_batch.target_document_ids.length >= 2 ||
      runSnapshotDocuments(runInfo).length === 0 || runSnapshotDocuments(runInfo).filter(input => input.batch_role === "target").length >= 2);
  const activeFeedbackRead = feedbackReadRef.current;
  const feedbackReadReady = feedbackReadPhase === "ready" && activeFeedbackRead !== null &&
    activeFeedbackRead.scope.runId === run && feedbackReadCurrent(activeFeedbackRead);
  // Retain the desired URL filter, but never interpret an unread feedback state as
  // "未反馈" or let a paused feedback filter hide evidence from this report.
  const effectiveFeedbackFilter = feedbackReadReady ? issueStatusFilter : "all";
  const visibleIssues = useMemo(() => issues.filter((issue) => {
    if (filter !== "all" && issue.category !== filter) return false;
    const feedback = feedbacks[issue.id]?.label || "unreviewed";
    return (effectiveFeedbackFilter === "all" || feedback === effectiveFeedbackFilter) && matchesReportChapter(issue, chapterFilter, chapterTargetIds);
  }), [issues, filter, effectiveFeedbackFilter, feedbacks, chapterFilter, chapterTargetIds]);
  const visibleIssueCountLabel = reportSelectionCurrent && runInfo?.status === "completed" ? String(visibleIssues.length) : "—";
  const visibleReviewClues = useMemo(() => reviewClues.items.filter(clue => matchesReportChapter(clue, chapterFilter, chapterTargetIds)),
    [reviewClues.items, chapterFilter, chapterTargetIds]);
  const visibleProvisionalClues = useMemo(() => provisionalClues.items.filter(clue => matchesReportChapter(clue, chapterFilter, chapterTargetIds)),
    [provisionalClues.items, chapterFilter, chapterTargetIds]);
  const visiblePendingClueCount = currentPendingClueCount === null ? null : visibleReviewClues.length + visibleProvisionalClues.length;
  const canOpenObservationSection = runInfo?.status === "completed" &&
    observationScope(identity, project, run, reportSelectionCurrent) !== null;
  const sampleGuideAvailable = Boolean(project && project === routedProjectId && !projectLoading && !routeProblem &&
    showStorySampleGuide({ userId: identity.user.id, workspaceId: identity.workspace.id }, project, routeSearch));
  const reportFrozenInputs = reportSelectionCurrent && runInfo ? runSnapshotDocuments(runInfo) : [];
  const reportFrozenInputsVerified = reportFrozenInputs.length > 0 && reportFrozenInputs.every(input =>
    typeof input.document_id === "string" && input.document_id.length > 0 &&
    typeof input.document_name === "string" && input.document_name.trim().length > 0 &&
    Number.isSafeInteger(input.document_version) && input.document_version > 0,
  );
  const reportExtractionScope = reportSelectionCurrent && runInfo?.status === "completed" &&
    runInfo.review_batch?.mode === "draft_review"
    ? describeReportExtractionScope(reportFrozenInputsVerified ? reportFrozenInputs : [],
      runInfo.review_batch.target_document_ids, diagnostics)
    : null;
  const reportInputById = useMemo(() => new Map(
    (reportSelectionCurrent && runInfo?.status === "completed" ? runSnapshotDocuments(runInfo) : [])
      .map(input => [input.document_id, input] as const),
  ), [reportSelectionCurrent, runInfo]);
  const repairStatus = useMemo(
    () => describeRepairStatus(diagnostics.model),
    [diagnostics.model],
  );
  const reviewAgentStatus = useMemo(
    () => describeReviewAgentStatus(diagnostics.model),
    [diagnostics.model],
  );
  const documentNames = useMemo(
    () =>
      Object.fromEntries(docs.map((document) => [document.id, document.name])),
    [docs],
  );
  const issueReviewCount = useMemo(
    () =>
      issues.filter(
        (issue) =>
          describeIssueEvidenceReview(issue.metadata, documentNames) !== null,
      ).length,
    [issues, documentNames],
  );
  const issueReviewDiagnostic = useMemo(
    () =>
      describeIssueEvidenceReviewDiagnostic(
        diagnostics.ai_evidence_review,
        issueReviewCount,
      ),
    [diagnostics.ai_evidence_review, issueReviewCount],
  );
  const selectedRunUsage = useMemo(() => describeRunUsage(runInfo), [runInfo]);
  const selectedRunModelExecution = useMemo(
    () =>
      describeRunModelExecution(
        runInfo?.model_execution ?? acceptedModelExecution,
        runInfo?.status ?? (acceptedModelExecution ? "queued" : null),
      ),
    [runInfo, acceptedModelExecution],
  );
  const selectedProject = projects.find((row) => row.id === project)
    ?? (selectedProjectSummary?.id === project ? selectedProjectSummary : null);
  const projectOptions = selectedProject && !projects.some((row) => row.id === selectedProject.id)
    ? [selectedProject, ...projects]
    : projects;
  const activeDocuments = useMemo(
    () => docs.filter((row) => row.active),
    [docs],
  );
  const guidedState = useMemo(() => guidedDocumentState(docs), [docs]);
  const activeBaseline = runs.find(row => row.project_id === project &&
    (row.review_batch?.mode ?? row.mode) === "baseline_build" && ["queued", "running"].includes(row.status));
  const revisionRoute = activeView === "revision" ? revisionRouteStateFromSearch(routeSearch) : null;
  const revisionRecheckRun = revisionRoute?.recheckRunId
    ? runs.find(row => row.project_id === project && row.id === revisionRoute.recheckRunId) || null
    : null;

  function clearNotesView() {
    notesRef.current = {};
    feedbackDraftScopeRef.current = null;
    setNotes({});
    setNotesDraftStatus("empty");
    setNotesRestored(false);
    feedbackReadRef.current?.controller.abort();
    feedbackReadRef.current = null;
    setFeedbackReadPhase("idle");
  }

  function persistNotes(next: Record<string, string>) {
    const scope = feedbackDraftScopeRef.current;
    if (!scope || scope.projectId !== project || scope.runId !== run || !draftLeaseActive(feedbackLease)) return;
    const pendingNotes = Object.fromEntries(Object.entries(next).filter(([id, comment]) =>
      comment.length > 0 && (feedbacks[id]?.comment || "") !== comment,
    ));
    setNotesDraftStatus(Object.keys(pendingNotes).length
      ? writeTabDraft(scope, feedbackLease, { notes: pendingNotes })
      : removeTabDraft(scope, feedbackLease));
  }

  function editNote(id: string, value: string) {
    const feedback = feedbackReadRef.current;
    if (!feedback || feedback.phase !== "ready" || !feedbackReadCurrent(feedback) || !feedback.issueIds.includes(id)) return;
    const next = { ...notesRef.current, [id]: value };
    notesRef.current = next;
    setNotes(next);
    setNotesRestored(false);
    if (identity.mode === "required") persistNotes(next);
  }

  function discardNotes() {
    const feedback = feedbackReadRef.current;
    if (!feedback || feedback.phase !== "ready" || !feedbackReadCurrent(feedback)) return;
    if (!window.confirm("丢弃本次运行中未提交的暂存备注？已提交的反馈不会改变。")) return;
    const scope = feedbackDraftScopeRef.current;
    if (!scope) return;
    const result = removeTabDraft(scope, feedbackLease);
    setNotesDraftStatus(result);
    if (result !== "empty") return;
    notesRef.current = {};
    setNotes({});
    setNotesRestored(false);
  }

  function clearPendingClues() {
    ++provisionalClueRequestRef.current;
    provisionalClueAbortRef.current?.abort();
    provisionalClueAbortRef.current = null;
    setProvisionalClues({ runId: null, status: "not_loaded", items: [], truncated: false });
    ++reviewClueRequestRef.current;
    reviewClueAbortRef.current?.abort();
    reviewClueAbortRef.current = null;
    setReviewClues({ runId: null, status: "not_loaded", items: [], truncated: false, unavailable_count: 0, scan_limited: false });
  }

  function clearAnalysisView() {
    streamRef.current?.close();
    streamRef.current = null;
    setBusy(false);
    setAction("");
    setRun("");
    setRunInfo(null);
    setAcceptedModelExecution(null);
    setProgress(0);
    setIssues([]);
    clearPendingClues();
    setClarifications([]);
    setRecords([]);
    setWarnings([]);
    setFeedbacks({});
    setFeedbackPending({});
    clearNotesView();
    setDiagnostics({});
    setGraph(null);
    setTimeline(null);
    setVisualLoading(null);
    setVisualError(null);
    setFocusedIssue(null);
  }
  async function loadSelectedProjectSummary(id: string) {
    const request = ++selectedProjectRequestRef.current;
    if (!id) {
      setSelectedProjectSummary(null);
      setSelectedProjectError("");
      return;
    }
    setSelectedProjectError("");
    try {
      const params = new URLSearchParams({
        page: "1",
        page_size: String(CATALOG_PAGE_SIZE),
        project_id: id,
      });
      const result = await apiJson<ProjectCatalog>(`/api/v1/project-catalog?${params}`);
      if (request !== selectedProjectRequestRef.current || currentProjectRef.current !== id) return;
      setSelectedProjectSummary(result.items[0] || null);
    } catch (error) {
      if (request !== selectedProjectRequestRef.current || currentProjectRef.current !== id) return;
      setSelectedProjectError(`当前项目摘要加载失败：${String(error)}`);
    }
  }

  async function loadProjects(next: Partial<typeof catalogCriteriaRef.current> = {}): Promise<"loaded" | "failed" | "stale"> {
    const criteria = { ...catalogCriteriaRef.current, ...next };
    catalogCriteriaRef.current = criteria;
    const request = ++catalogRequestRef.current;
    catalogBusyRef.current = true;
    setCatalogPage(criteria.page);
    setCatalogAppliedQuery(criteria.query);
    setProjectsLoading(true);
    setCatalogError("");
    setProjects([]);
    const params = new URLSearchParams({
      page: String(criteria.page),
      page_size: String(CATALOG_PAGE_SIZE),
      query: criteria.query,
      sort: criteria.sort,
    });
    try {
      const result = await apiJson<ProjectCatalog>(`/api/v1/project-catalog?${params}`);
      if (request !== catalogRequestRef.current) return "stale";
      setProjects(result.items);
      setCatalogPage(result.page);
      setCatalogTotal(result.total);
      const currentId = currentProjectRef.current;
      if (currentId) {
        const current = result.items.find((row) => row.id === currentId);
        if (current) {
          ++selectedProjectRequestRef.current;
          setSelectedProjectSummary(current);
        }
        else void loadSelectedProjectSummary(currentId);
      }
      return "loaded";
    } catch (error) {
      if (request !== catalogRequestRef.current) return "stale";
      setCatalogError(`项目列表加载失败：${String(error)}`);
      return "failed";
    } finally {
      if (request === catalogRequestRef.current) {
        catalogBusyRef.current = false;
        setProjectsLoading(false);
      }
    }
  }

  function searchCatalog(value: string) {
    setCatalogQuery(value);
    setCatalogPage(1);
    ++catalogRequestRef.current;
    catalogBusyRef.current = true;
    setProjectsLoading(true);
    setProjects([]);
    setCatalogError("");
    if (catalogSearchTimerRef.current) clearTimeout(catalogSearchTimerRef.current);
    catalogSearchTimerRef.current = setTimeout(() => {
      catalogSearchTimerRef.current = null;
      void loadProjects({ page: 1, query: value.trim() });
    }, 300);
  }

  function sortCatalog(value: "recent" | "name") {
    if (catalogSearchTimerRef.current) clearTimeout(catalogSearchTimerRef.current);
    catalogSearchTimerRef.current = null;
    setCatalogSort(value);
    void loadProjects({ page: 1, query: catalogQuery.trim(), sort: value });
  }
  async function loadProviderHealth() {
    try {
      const profile = parseAccountModelProvider(await apiJson("/api/v1/account/model-provider"));
      setProviderConnection({
        ...describeAccountProviderConnection(profile),
        characterReview: profile.characterReviewOptIn
          ? (profile.configured ? "available" : "needs_account_model")
          : undefined,
      });
    } catch {
      setProviderConnection({
        ...unknownProviderConnection,
        tone: "error",
        label: "无法读取模型配置状态",
        detail: "LoreGuard API 暂时不可用；页面没有发起模型调用。",
        suggestions: ["确认 API 服务正常运行后刷新页面。"],
      });
    }
  }
  async function refreshProjects() {
    if (catalogSearchTimerRef.current) clearTimeout(catalogSearchTimerRef.current);
    catalogSearchTimerRef.current = null;
    const result = await loadProjects({ query: catalogQuery.trim() });
    if (result !== "stale") setMessage(result === "loaded" ? "当前页项目已刷新" : "刷新项目失败，请重试");
  }
  async function loadProject(
    id: string,
    syncRoute = true,
    requestedRunId: string | null = null,
    approval?: BrowserNavigationApproval | null,
  ): Promise<boolean> {
    requestedRunId = requestedRunId || null;
    const sameProject = currentProjectRef.current === id;
    const sameProjectRefresh = canPreserveProjectRefresh({ projectId: id, activeProjectId: currentProjectRef.current,
      loadedProjectId: loadedProjectRef.current, requestedRunId, selectedRunId: run, routeBlocked: !!routeProblem });
    if (syncRoute) {
      const nextPath = workspacePath(activeView, id || null);
      if (window.location.pathname !== nextPath && !browserNavigate(nextPath, { approval })) return false;
    }
    const epoch = ++viewEpochRef.current;
    cancelDocumentComparison();
    currentProjectRef.current = id;
    if (!sameProject) loadedProjectRef.current = "";
    const knownProject = projects.find((row) => row.id === id);
    if (knownProject) setSelectedProjectSummary(knownProject);
    else if (selectedProjectSummary?.id !== id) setSelectedProjectSummary(null);
    void loadSelectedProjectSummary(id);
    loadedRouteRef.current = `${id}:${requestedRunId || ""}`;
    setRouteProblem(null);
    setProjectRefreshProblem("");
    setProject(id);
    setDocumentDiff(null);
    if (!sameProject) setDocs([]);
    if (!sameProjectRefresh) setRuns([]);
    setDiffFrom("");
    setDiffTo("");
    if (!sameProjectRefresh) clearAnalysisView();
    if (!id) {
      setMessage("已取消项目选择");
      return true;
    }
    try {
      setProjectLoading(true);
      setMessage("正在加载项目…");
      const [documents, history] = await Promise.all([
        apiJson<Doc[]>(
          `/api/v1/projects/${id}/documents?include_history=true`,
        ),
        apiJson<RunInfo[]>(`/api/v1/projects/${id}/analysis-runs`),
      ]);
      if (epoch !== viewEpochRef.current) return false;
      loadedProjectRef.current = id;
      const documentRows = documents as Doc[];
      setDocs(documentRows);
      setRuns(history);
      const versionGroup = (
        documentRows
          .map((row) =>
            documentRows.filter(
              (candidate) =>
                candidate.name.toLocaleLowerCase() ===
                row.name.toLocaleLowerCase(),
            ),
          )
          .find((group) => group.length >= 2) || []
      ).sort((a, b) => a.version - b.version);
      if (versionGroup.length >= 2) {
        setDiffFrom(versionGroup[0].id);
        setDiffTo(versionGroup[versionGroup.length - 1].id);
      }
      const selection = resolveRunSelection(history, id, requestedRunId);
      if (selection.kind === "not-found") {
        if (sameProjectRefresh) {
          setProjectRefreshProblem("刷新目录中暂未找到当前运行。仍保留原选中报告，没有改为其他运行；请重新加载项目资料核对。");
          setMessage("当前运行目录需要核对");
          return false;
        }
        setRouteProblem({
          projectId: id,
          runId: requestedRunId,
          message: "这次运行不存在，或不属于当前项目。页面没有改为显示其他运行。",
        });
        setMessage("无法打开指定运行");
        return false;
      }
      if (selection.kind === "selected") {
        await restoreRun(selection.run, true, epoch);
      } else {
        setMessage(
          documentRows.length
            ? "项目已加载，尚未运行分析"
            : "项目已加载，请先上传剧情文档",
        );
      }
    } catch (error) {
      if (epoch === viewEpochRef.current) {
        if (sameProjectRefresh && !(error instanceof ApiError && [401, 403, 404].includes(error.status))) {
          setProjectRefreshProblem("项目资料刷新未完成。仍显示上次读取的资料列表；未保存资料身份修改保持在本页。请重新加载核对，当前列表不保证是最新状态。");
          setMessage("项目资料刷新未完成，本页修改仍保留");
          return false;
        }
        loadedProjectRef.current = "";
        // A failed permission check must also clear any report preview that a
        // same-project refresh had kept while waiting for the response.
        clearAnalysisView();
        setRouteProblem({
          projectId: id,
          runId: requestedRunId,
          message:
            error instanceof ApiError && error.status === 404
              ? "这个项目不存在，或当前账户没有访问权限。"
              : `暂时无法读取这个项目：${String(error)}`,
        });
        setMessage("加载项目失败");
      }
      return false;
    } finally {
      if (epoch === viewEpochRef.current) setProjectLoading(false);
    }
    return epoch === viewEpochRef.current;
  }
  function feedbackReadCurrent(batch: FeedbackReadBatch) {
    const pathname = window.location.pathname.replace(/\/+$/, "");
    const route = productRouteFromPath(pathname);
    return feedbackReadRouteMatches(batch.scope, route, pathname, batch.initialProjectPath) && isFeedbackReadScopeCurrent(batch.key, feedbackReadRef.current?.key) &&
      !batch.controller.signal.aborted && viewEpochRef.current === batch.scope.epoch &&
      currentProjectRef.current === batch.scope.projectId &&
      draftOwner.userId === batch.scope.userId && draftOwner.workspaceId === batch.scope.workspaceId &&
      (identity.mode !== "required" || draftLeaseActive(feedbackLease));
  }

  async function readFeedbackBatch(batch: FeedbackReadBatch, ids: string[]) {
    const results = await Promise.all(ids.map(async (id) => {
      try {
        const { latest } = await readIssueFeedback(id, batch.controller.signal);
        return { id, latest } as const;
      } catch (error) {
        if (classifyFeedbackReadError(error).disposition !== "degrade") throw error;
        return { id } as const;
      }
    }));
    if (!feedbackReadCurrent(batch)) return false;
    batch.missing = [];
    for (const item of results) {
      if (item.latest === undefined) batch.missing.push(item.id);
      else batch.values[item.id] = item.latest;
    }
    batch.phase = batch.missing.length > 0 ? "unavailable" : "ready";
    setFeedbacks({ ...batch.values });
    setFeedbackReadPhase(batch.phase);
    if (batch.phase === "ready") restoreNotesAfterFeedback(batch);
    return true;
  }

  function restoreNotesAfterFeedback(batch: FeedbackReadBatch) {
    const { scope, draft } = batch;
    const noteScope: DraftScope = {
      userId: scope.userId, workspaceId: scope.workspaceId, projectId: scope.projectId, runId: scope.runId, kind: "feedback",
    };
    feedbackDraftScopeRef.current = noteScope;
    if (identity.mode !== "required") return;
    const cached = readTabDraft<FeedbackDraft>(noteScope, feedbackLease);
    const restored = Object.fromEntries(Object.entries(verifiedFeedbackNotes(
      { notes: { ...(cached.draft?.notes || {}), ...draft.memory } }, batch.issueIds,
    )).filter(([id, text]) => (batch.values[id]?.comment || "") !== text));
    notesRef.current = restored;
    setNotes(restored);
    setNotesRestored(Object.keys(restored).length > 0 && Object.keys(draft.memory).length === 0);
    setNotesDraftStatus(Object.keys(draft.memory).length > 0 && ["unavailable", "too_large"].includes(draft.status) ? draft.status :
      cached.status === "ready" ? (Object.keys(restored).length ? "saved" : "empty") :
      cached.status === "invalid" ? "invalid" : cached.status === "unavailable" ? "unavailable" : "empty");
  }

  function blockFeedbackRead(error: unknown, batch: FeedbackReadBatch) {
    if (!feedbackReadCurrent(batch)) return;
    clearAnalysisView();
    const code = error instanceof ApiError ? error.status : null;
    const message = code === 401 ? "登录状态已失效，请重新登录后查看。" :
      code === 403 || code === 404 ? "本次问题的访问权限或归属无法核实，未继续显示报告。" :
      "本次反馈读取结果无法核实，未继续显示报告。请从运行历史重新打开。";
    setRouteProblem({ projectId: batch.scope.projectId, runId: batch.scope.runId, message, feedbackReadFailure: true });
    setMessage(message);
    if (code === 401) dispatchSessionExpired();
  }

  async function retryFeedbackRead() {
    const batch = feedbackReadRef.current;
    if (!batch || batch.phase !== "unavailable" || !feedbackReadCurrent(batch) ||
      batch.scope.runId !== run || batch.scope.projectId !== project || routeProblem) return;
    batch.phase = "retrying";
    setFeedbackReadPhase(batch.phase);
    try {
      await readFeedbackBatch(batch, [...batch.missing]);
    } catch (error) {
      blockFeedbackRead(error, batch);
    }
  }
  async function loadProvisionalClues(runId: string, epoch: number) {
    if (epoch !== viewEpochRef.current) return;
    provisionalClueAbortRef.current?.abort();
    const controller = new AbortController();
    provisionalClueAbortRef.current = controller;
    const request = ++provisionalClueRequestRef.current;
    setProvisionalClues({ runId, status: "loading", items: [], truncated: false });
    try {
      const result = await fetchProvisionalClues(runId, controller.signal);
      if (epoch !== viewEpochRef.current || request !== provisionalClueRequestRef.current || controller.signal.aborted) return;
      setProvisionalClues({ runId, status: "ready", ...result });
    } catch {
      if (epoch !== viewEpochRef.current || request !== provisionalClueRequestRef.current || controller.signal.aborted) return;
      setProvisionalClues({ runId, status: "error", items: [], truncated: false });
    } finally {
      if (provisionalClueAbortRef.current === controller) provisionalClueAbortRef.current = null;
    }
  }
  async function loadReviewClues(runId: string, epoch: number) {
    if (epoch !== viewEpochRef.current) return;
    reviewClueAbortRef.current?.abort();
    const controller = new AbortController();
    reviewClueAbortRef.current = controller;
    const request = ++reviewClueRequestRef.current;
    setReviewClues({ runId, status: "loading", items: [], truncated: false, unavailable_count: 0, scan_limited: false });
    try {
      const result = await fetchReviewClues(runId, controller.signal);
      if (epoch !== viewEpochRef.current || request !== reviewClueRequestRef.current || controller.signal.aborted) return;
      setReviewClues({ runId, status: "ready", ...result });
    } catch {
      if (epoch !== viewEpochRef.current || request !== reviewClueRequestRef.current || controller.signal.aborted) return;
      setReviewClues({ runId, status: "error", items: [], truncated: false, unavailable_count: 0, scan_limited: false });
    } finally {
      if (reviewClueAbortRef.current === controller) reviewClueAbortRef.current = null;
    }
  }
  async function loadCompleted(runId: string, epoch = viewEpochRef.current) {
    const projectId = currentProjectRef.current;
    const pathname = window.location.pathname.replace(/\/+$/, "");
    const route = productRouteFromPath(pathname);
    const initialProjectPath = route.kind === "workspace" && route.projectId === projectId && route.runId === null ? pathname : null;
    const existingNotes = feedbackDraftScopeRef.current;
    const draft = {
      memory: existingNotes?.runId === runId && existingNotes.projectId === projectId ? { ...notesRef.current } : {},
      status: notesDraftStatus,
    };
    feedbackReadRef.current?.controller.abort();
    feedbackReadRef.current = null;
    setFeedbackReadPhase("loading");
    setStoryTimeLinks(null);
    void loadProvisionalClues(runId, epoch);
    void loadReviewClues(runId, epoch);
    const paths = completedResultPaths(runId);
    const [loadedIssues, rec, status, diag, reviewItems] = await Promise.all([
      apiJson<Issue[]>(paths.issues),
      apiJson<{ records: RecordRow[]; warnings: string[]; story_time_links?: unknown }>(paths.records),
      apiJson<RunInfo>(paths.status),
      apiJson<Diagnostics>(paths.diagnostics),
      apiJson<ClarificationView[]>(paths.clarifications),
    ]).catch((error) => { if (epoch === viewEpochRef.current) setFeedbackReadPhase("idle"); throw error; });
    if (epoch !== viewEpochRef.current || currentProjectRef.current !== projectId ||
      (identity.mode === "required" && !draftLeaseActive(feedbackLease))) return false;
    if (status.id !== runId || status.project_id !== projectId || status.status !== "completed") {
      setFeedbackReadPhase("idle");
      throw new Error("报告与当前作品或运行不匹配。");
    }
    const issueIds = loadedIssues.map(row => row.id);
    if (issueIds.some(id => typeof id !== "string" || !id) || new Set(issueIds).size !== issueIds.length) {
      setFeedbackReadPhase("idle");
      throw new Error("无法核对这份报告中的问题身份。");
    }
    const scope = { ...draftOwner, projectId, runId, epoch, generation: ++feedbackReadGeneration.current };
    const batch: FeedbackReadBatch = {
      scope, key: feedbackReadScopeKey(scope), controller: new AbortController(), issueIds, draft, initialProjectPath,
      phase: "loading", missing: [], values: Object.create(null),
    };
    feedbackReadRef.current = batch;
    if (!feedbackReadCurrent(batch)) {
      batch.controller.abort();
      return false;
    }
    try {
      if (!await readFeedbackBatch(batch, batch.issueIds)) return false;
    } catch (error) {
      blockFeedbackRead(error, batch);
      return false;
    }
    if (!feedbackReadCurrent(batch)) return false;
    setIssues(loadedIssues);
    setClarifications(reviewItems);
    setRecords(rec.records);
    setStoryTimeLinks({
      scope: JSON.stringify([identity.user.id, identity.workspace.id, projectId, runId]),
      links: Array.isArray(rec.story_time_links) ? rec.story_time_links as StoryTimeLink[] : [],
    });
    setWarnings(rec.warnings);
    setRunInfo(status);
    setDiagnostics(diag);
    setGraph(null);
    setTimeline(null);
    setVisualLoading(null);
    setVisualError(null);
    return true;
  }
  function subscribe(
    runId: string,
    projectId: string,
    epoch = viewEpochRef.current,
  ) {
    streamRef.current?.close();
    const es = new EventSource(
      apiUrl(`/api/v1/analysis-runs/${runId}/events`),
      { withCredentials: true },
    );
    const probeSession = createBoundedSessionProbe();
    streamRef.current = es;
    es.addEventListener("progress", (event) => {
      if (epoch !== viewEpochRef.current) return;
      const data = JSON.parse((event as MessageEvent).data);
      setProgress(data.progress);
      setMessage(data.message);
    });
    es.addEventListener("terminal", async (event) => {
      const data = JSON.parse((event as MessageEvent).data);
      es.close();
      if (epoch !== viewEpochRef.current) return;
      if (terminalHandledRef.current.has(runId)) return;
      terminalHandledRef.current.add(runId);
      streamRef.current = null;
      setBusy(false);
      setAction("");
      setMessage(
        data.error
          ? `${reviewStatusLabel(data.status)}：${data.error}`
          : reviewStatusLabel(data.status),
      );
      try {
        const status = await apiJson<RunInfo>(
          `/api/v1/analysis-runs/${runId}`,
        );
        if (epoch !== viewEpochRef.current) return;
        setRunInfo(status);
        if (data.status === "completed") {
          if (!await loadCompleted(runId, epoch) || epoch !== viewEpochRef.current) return;
          loadedRouteRef.current = `${projectId}:${runId}`;
          browserNavigate(terminalRunPath(data.status, projectId, runId));
        }
        await Promise.all([loadProjects(), loadProjectRuns(projectId)]);
      } catch (error) {
        terminalHandledRef.current.delete(runId);
        if (epoch === viewEpochRef.current)
          setMessage(
            `任务已结束，但结果加载失败：${String(error)}。可从运行历史再次恢复。`,
          );
      }
    });
    es.onerror = () => {
      if (epoch !== viewEpochRef.current || streamRef.current !== es) {
        es.close();
        return;
      }
      // Keep this EventSource alive so the browser can reconnect with its
      // native Last-Event-ID cursor. Closing here silently disabled that
      // recovery path and could make an active run look idle.
      setMessage("连接暂时中断，正在自动重连");
      setBusy(true);
      void probeSession().then((status) => {
        if (status !== "expired") return;
        if (streamRef.current === es) streamRef.current = null;
        es.close();
        if (epoch === viewEpochRef.current) {
          setBusy(false);
          setMessage("登录状态已失效，请重新登录");
        }
      });
    };
  }

  async function logout() {
    if (contextLeaveGuardRef.current && !contextLeaveGuardRef.current()) return;
    try {
      setLogoutPending(true);
      await apiJson("/api/v1/auth/logout", { method: "POST" });
      streamRef.current?.close();
      streamRef.current = null;
      onLoggedOut();
      browserNavigate("/login", { replace: true, bypassBlockers: true });
    } catch (error) {
      setMessage(`退出失败：${String(error)}`);
      setLogoutPending(false);
    }
  }
  async function loadProjectRuns(id: string) {
    if (!id) return;
    setRuns(
      await apiJson<RunInfo[]>(`/api/v1/projects/${id}/analysis-runs`),
    );
    setRunCatalogRefresh((current) => current + 1);
  }
  async function restoreRun(
    info: RunInfo,
    subscribeIfActive = true,
    existingEpoch?: number,
  ) {
    if (existingEpoch === undefined) {
      streamRef.current?.close();
      streamRef.current = null;
      setBusy(false);
    }
    const epoch = existingEpoch ?? ++viewEpochRef.current;
    if (epoch !== viewEpochRef.current) return;
    setRun(info.id);
    setRunInfo(info);
    setAcceptedModelExecution(null);
    setProgress(info.status === "completed" ? 100 : 0);
    setMessage(info.error || `历史审查：${reviewStatusLabel(info.status)}`);
    setIssues([]);
    clearPendingClues();
    setClarifications([]);
    setRecords([]);
    setWarnings([]);
    setFeedbacks({});
    setFeedbackPending({});
    clearNotesView();
    setDiagnostics({});
    setGraph(null);
    setTimeline(null);
    setVisualLoading(null);
    setVisualError(null);
    setFocusedIssue(null);
    if (info.status === "completed") {
      if (!await loadCompleted(info.id, epoch)) return;
    } else if (subscribeIfActive && ["queued", "running"].includes(info.status)) {
      setBusy(true);
      subscribe(info.id, info.project_id, epoch);
    }
    if (activeView === "report") {
      const routed = reportRouteStateFromSearch(window.location.search);
      setFilter(routed.category);
      setIssueStatusFilter(routed.status);
      setFocusedIssue(routed.issueId);
    }
  }
  function restoreSelectedRun(info: RunInfo) {
    const view = info.status === "completed" ? "report" : "audit";
    const query =
      view === "report"
        ? reportSearch({ category: "all", status: "all", issueId: null })
        : "";
    browserNavigate(`${workspacePath(view, info.project_id, info.id)}${query}`);
    if (info.id === run && info.project_id === project) {
      void restoreRun(info, true).catch((error) => {
        setMessage(`恢复运行失败：${String(error)}`);
      });
    }
  }
  async function openCatalogRun(row: Pick<RunCatalogItem, "id" | "project_id">, signal?: AbortSignal) {
    const epoch = viewEpochRef.current;
    const info = await apiJson<RunInfo>(`/api/v1/analysis-runs/${encodeURIComponent(row.id)}`, { signal });
    if (signal?.aborted || epoch !== viewEpochRef.current || row.project_id !== project) return;
    if (!runMatchesReference(info, row)) throw new Error("运行身份不一致，页面没有切换。请重试读取详情。");
    restoreSelectedRun(info);
  }
  async function runProject(id: string, request?: AnalysisRunRequest) {
    if (!id) throw new Error("请先选择项目");
    if (runMutationRef.current) return;
    runMutationRef.current = true;
    const hasInputPlan = Boolean(request?.expected_review_plan_signature);
    let epoch = hasInputPlan ? viewEpochRef.current : ++viewEpochRef.current;
    setBusy(true);
    function prepareRunView() {
      setProject(id);
      setRun("");
      setIssues([]);
      clearPendingClues();
      setClarifications([]);
      setRecords([]);
      setDiagnostics({});
      setGraph(null);
      setTimeline(null);
      setVisualLoading(null);
      setVisualError(null);
      setFocusedIssue(null);
      setRunInfo(null);
      setAcceptedModelExecution(null);
      setProgress(0);
    }
    if (!hasInputPlan) prepareRunView();
    setMessage(hasInputPlan ? "正在提交已核对的用稿…" : "审查已开始；使用模型时可能产生费用。");
    try {
      const rulesOnly = request?.review_execution === "deterministic_rules_v1";
      // The explicit rules action sends exactly one request. A lost response
      // does not implicitly resubmit, switch modes, or reuse another action.
      const submit = rulesOnly ? apiJson : apiJsonIdempotent;
      const headers = new Headers({ "Content-Type": "application/json" });
      if (rulesOnly) headers.set("Idempotency-Key", createIdempotencyKey());
      const created = await submit<AcceptedRunInfo>(
        `/api/v1/projects/${id}/analysis-runs`,
        request ? { method: "POST", headers, body: JSON.stringify(request) } : { method: "POST" },
      );
      if (epoch !== viewEpochRef.current) return;
      if (hasInputPlan) {
        epoch = ++viewEpochRef.current;
        prepareRunView();
      }
      setRun(created.id);
      setAcceptedModelExecution(created.model_execution ?? null);
      terminalHandledRef.current.delete(created.id);
      loadedRouteRef.current = `${id}:${created.id}`;
      browserNavigate(workspacePath("audit", id, created.id));
      setMessage(
        `任务已提交：${describeRunModelExecution(created.model_execution, created.status).label}`,
      );
      subscribe(created.id, id, epoch);
      try {
        const status = await apiJson<RunInfo>(
          `/api/v1/analysis-runs/${created.id}`,
        );
        if (epoch !== viewEpochRef.current) return;
        setRunInfo(status);
        await loadProjectRuns(id);
      } catch (error) {
        if (epoch === viewEpochRef.current) {
          setMessage(
            `任务已启动，但输入快照或运行历史暂时无法刷新：${String(error)}`,
          );
        }
      }
    } finally {
      runMutationRef.current = false;
    }
  }
  async function startGuidedReview(request: AnalysisRunRequest) {
    try {
      await runProject(project, request);
    } catch (error) {
      setBusy(false);
      const recovery = dispatchFailureRecovery(error);
      if (recovery && project) {
        setMessage(`${recovery.message} 正在打开可恢复的失败运行。`);
        browserNavigate(workspacePath("audit", project, recovery.runId));
        return;
      }
      const formatMessage = error instanceof ApiError
        ? reviewFormatPlanErrorMessage(reviewInputPlanErrorCode(error.detail)) : null;
      const message = formatMessage ?? (request.expected_review_plan_signature
        ? "未收到任务创建确认，请查看用稿核对或任务记录。" : `启动分析失败：${String(error)}`);
      setMessage(message);
      throw error;
    }
  }
  async function createProject() {
    if (!projectName.trim()) return;
    const approval = contextLeaveGuardRef.current?.();
    if (approval === null) return;
    try {
      setAction("create");
      const created = await apiJson<Project>("/api/v1/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: projectName.trim(),
          description: "本地工作台项目",
        }),
      });
      setProjectName("");
      await loadProjects();
      await loadProject(created.id, true, null, approval);
    } catch (error) {
      setMessage(`新建项目失败：${String(error)}`);
    } finally {
      setAction("");
    }
  }
  async function uploadDocuments(retryId?: string) {
    const targetProject = project;
    const targetEpoch = viewEpochRef.current;
    try {
      if (!targetProject || importQueue.busy || importQueue.entries.length === 0) return;
      if (currentFormatEdit) {
        const entry = formatEntries.length === 1 ? formatEntries[0] : null;
        if (!entry || (retryId !== undefined && retryId !== entry.id) ||
          (!formatOriginal && entry.status !== "unknown") ||
          (entry.status === "unknown" && retryId !== entry.id) ||
          !["queued", "failed", "unknown"].includes(entry.status) || projectLoading || routeProblem) {
          setMessage("无法核实当前修订上传目标；没有发送其他文稿。请核对原稿与队列。");
          return;
        }
        retryId = entry.id;
      }
      const result = await importQueue.run(targetProject, retryId);
      if (targetProject !== currentProjectRef.current || targetEpoch !== viewEpochRef.current) return;
      if (result.uploaded > 0) {
        const refreshed = await loadProjects();
        if (targetProject !== currentProjectRef.current || targetEpoch !== viewEpochRef.current) return;
        if (refreshed === "failed") importQueue.setNotice("文稿已导入，但项目目录暂未刷新。导入成功项不会重传；请重试加载列表。");
        await loadProject(targetProject, false, run);
      }
      if (targetProject === currentProjectRef.current) setMessage("导入状态已更新。请在逐文件队列核对成功、失败或待核对项；尚未启动分析或发布。");
    } catch (error) {
      if (targetProject === currentProjectRef.current) setMessage("导入状态保留在队列中。列表未能更新，请重试加载；不要重复上传已导入文稿。");
    }
  }
  async function metadataSaved(metadata: ProjectMetadata) {
    if (metadata.id !== currentProjectRef.current) return;
    setProjects((current) => current.map((row) => row.id === metadata.id ? { ...row, name: metadata.name, description: metadata.description } : row));
    setSelectedProjectSummary((current) => current?.id === metadata.id ? { ...current, name: metadata.name, description: metadata.description } : current);
    if (catalogSearchTimerRef.current) clearTimeout(catalogSearchTimerRef.current);
    catalogSearchTimerRef.current = null;
    const loaded = await loadProjects({ query: catalogQuery.trim() });
    if (loaded === "failed") throw new Error("Catalog refresh failed after metadata save");
  }
  function applyNarrativeContext(
    documentId: string,
    documentRole: DocumentRole,
    narrativeContext: NarrativeContext,
  ) {
    setDocs((current) =>
      current.map((document) =>
        document.id === documentId
          ? {
              ...document,
              document_role: documentRole,
              narrative_context: narrativeContext,
            }
          : document,
      ),
    );
  }

  function importReviewStatusFor(receipt: ImportReceipt) {
    const listed = docs.find(row => row.project_id === project && row.id === receipt.id && row.version === receipt.version);
    const saved = importReviewWrites?.owner === sourceSearchOwner
      ? importReviewWrites.rows.get(JSON.stringify([receipt.id, receipt.version])) : undefined;
    return importedReviewStatus(project, receipt, listed, saved);
  }

  function applyImportedNarrativeContext(id: string, role: DocumentRole, context: NarrativeContext) {
    const receipt = currentImportReview?.receipt;
    if (!receipt || receipt.id !== id || receipt.project_id !== project ||
      currentImportReviewRef.current !== currentImportReview || sourceSearchOwnerRef.current !== sourceSearchOwner) return;
    applyNarrativeContext(id, role, context);
    // The precise preview can be reachable even when the directory refresh failed.
    // Keep only verified write results in this view's memory, not whole source documents.
    const key = JSON.stringify([receipt.id, receipt.version]);
    setImportReviewWrites(previous => {
      const rows = new Map(previous?.owner === sourceSearchOwner ? previous.rows : undefined);
      rows.delete(key);
      rows.set(key, { id, project_id: project, version: receipt.version, document_role: role, narrative_context: context });
      if (rows.size > 64) rows.delete(rows.keys().next().value!);
      return { owner: sourceSearchOwner, rows };
    });
  }
  async function demo(kind: "simple" | "advanced") {
    const approval = contextLeaveGuardRef.current?.();
    if (approval === null) return;
    try {
      setAction(kind);
      const url =
        kind === "advanced" ? "/api/v1/demo/advanced" : "/api/v1/demo";
      const created = await apiJson<Project>(url, { method: "POST" });
      await loadProjects();
      if (await loadProject(created.id, true, null, approval)) await runProject(created.id);
      else setAction("");
    } catch (error) {
      setBusy(false);
      setAction("");
      setMessage(String(error));
    }
  }
  async function custom() {
    if (quickMutationRef.current) return;
    const approval = contextLeaveGuardRef.current?.();
    if (approval === null) return;
    quickMutationRef.current = true;
    const submitted = { world, chapter, mode: quickMode, role: quickRole, scope: quickScope };
    try {
      const inputs = quickTextDocuments({
        mode: quickMode,
        world,
        chapter,
        role: quickRole,
        scope: quickScope,
      });
      setBusy(true);
      setAction("custom");
      const created = await apiJson<Project>("/api/v1/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: `自然文本审查 ${new Date().toLocaleString()}`,
          description:
            quickMode === "body" ? "单篇正文审查" : "设定与章节审查",
        }),
      });
      for (const input of inputs)
        await apiJson(`/api/v1/projects/${created.id}/documents/text`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(input),
        });
      quickDraft.markSubmitted(submitted);
      await loadProjects();
      if (await loadProject(created.id, true, null, approval)) await runProject(created.id);
      else { setBusy(false); setAction(""); }
    } catch (error) {
      setBusy(false);
      setAction("");
      setMessage(String(error));
    } finally {
      quickMutationRef.current = false;
    }
  }
  async function cancel() {
    try {
      if (!run) return;
      await apiJson(`/api/v1/analysis-runs/${run}/cancel`, {
        method: "POST",
      });
      setMessage("取消请求已提交");
    } catch (error) {
      setMessage(String(error));
    }
  }
  async function retry() {
    if (runMutationRef.current) return;
    try {
      if (!run || !runInfo || !retryState(runInfo).allowed) return;
      runMutationRef.current = true;
      const projectId = runInfo.project_id;
      const epoch = ++viewEpochRef.current;
      const created = await apiJsonIdempotent<AcceptedRunInfo>(
        `/api/v1/analysis-runs/${run}/retry`,
        { method: "POST" },
      );
      if (epoch !== viewEpochRef.current) return;
      setRun(created.id);
      setRunInfo(null);
      clearPendingClues();
      setAcceptedModelExecution(created.model_execution ?? null);
      setBusy(true);
      terminalHandledRef.current.delete(created.id);
      loadedRouteRef.current = `${projectId}:${created.id}`;
      browserNavigate(workspacePath("audit", projectId, created.id));
      setMessage(
        `已按上次使用的文稿重新发起审查；${describeRunModelExecution(created.model_execution, created.status).label}`,
      );
      subscribe(created.id, projectId, epoch);
      try {
        const status = await apiJson<RunInfo>(
          `/api/v1/analysis-runs/${created.id}`,
        );
        if (epoch !== viewEpochRef.current) return;
        setRunInfo(status);
        await loadProjectRuns(projectId);
      } catch (error) {
        if (epoch === viewEpochRef.current)
          setMessage(
            `重试已启动，但输入快照或运行历史暂时无法刷新：${String(error)}`,
          );
      }
    } catch (error) {
      setBusy(false);
      const recovery = dispatchFailureRecovery(error);
      const recoveryProjectId = runInfo?.project_id || project;
      if (recovery && recoveryProjectId) {
        setMessage(`${recovery.message} 正在打开可恢复的失败运行。`);
        browserNavigate(
          workspacePath("audit", recoveryProjectId, recovery.runId),
        );
        return;
      }
      setMessage(String(error));
    } finally {
      runMutationRef.current = false;
    }
  }
  async function submitFeedback(id: string, label: string) {
    const feedback = feedbackReadRef.current;
    if (!feedback || feedback.phase !== "ready" || !feedbackReadCurrent(feedback) ||
      !feedback.issueIds.includes(id) || feedbackPending[id]) return;
    const submittedRun = run;
    const submittedProject = project;
    const submittedEpoch = viewEpochRef.current;
    const submittedScope = feedbackDraftScopeRef.current;
    try {
      setFeedbackPending((current) => ({ ...current, [id]: true }));
      const comment = notes[id] || "";
      const value = await apiJson<
        FeedbackState & { duplicate_ignored?: boolean }
      >(`/api/v1/issues/${id}/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label, comment }),
      });
      if (!feedbackReadCurrent(feedback) || submittedEpoch !== viewEpochRef.current || submittedRun !== run || submittedProject !== project) return;
      setFeedbacks((current) => ({ ...current, [id]: value }));
      // Remove only this successfully submitted comment; other drafts and newer in-flight edits survive.
      if (identity.mode === "required" && notesRef.current[id] === comment && submittedScope) {
        const next = { ...notesRef.current };
        delete next[id];
        notesRef.current = next;
        setNotes(next);
        const pending = Object.fromEntries(Object.entries(next).filter(([noteId, text]) => text.length > 0 && (feedbacks[noteId]?.comment || "") !== text));
        setNotesDraftStatus(Object.keys(pending).length ? writeTabDraft(submittedScope, feedbackLease, { notes: pending }) : removeTabDraft(submittedScope, feedbackLease));
        setNotesRestored(false);
      }
      setMessage(
        value.duplicate_ignored
          ? "相同反馈已存在，未重复写入"
          : "反馈已记录并保留审计历史",
      );
    } catch (error) {
      if (feedbackReadCurrent(feedback)) setMessage(`提交反馈失败：${String(error)}`);
    } finally {
      if (feedbackReadCurrent(feedback)) setFeedbackPending((current) => ({ ...current, [id]: false }));
    }
  }
  async function exportMarkdownReport() {
    if (!run || runInfo?.status !== "completed" || exportPending) return;
    setExportPending(true);
    setExportStatus("正在准备报告…");
    try {
      const response = await apiFetch(
        `/api/v1/analysis-runs/${run}/export.md`,
        { headers: { Accept: "text/markdown" } },
      );
      if (!response.ok) {
        const explanation = response.status === 404
          ? "运行不存在或无权访问"
          : response.status === 409
            ? "运行尚未完成，请稍后重试"
            : "服务器暂时无法提供报告，请稍后重试";
        throw new Error(explanation);
      }
      const blob = await response.blob();
      if (!blob.size) throw new Error("服务器返回了空文件");
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "LoreGuard-审查报告.md";
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      setExportStatus("报告已下载：包含本次正式问题、待澄清项及最新反馈；不包含待复核线索。");
    } catch (error) {
      setExportStatus(`报告下载失败：${error instanceof Error ? error.message : "请稍后重试"}`);
    } finally {
      setExportPending(false);
    }
  }
  function cancelDocumentComparison() {
    diffAbortRef.current?.abort();
    diffAbortRef.current = null;
    ++diffRequestRef.current;
    setDiffBusy(false);
    setDiffError("");
  }
  function selectDiffFrom(id: string) {
    cancelDocumentComparison();
    setDiffFrom(id);
    setDocumentDiff(null);
    const source = docs.find((row) => row.id === id);
    const candidates = source
      ? docs.filter(
          (row) =>
            row.name.toLocaleLowerCase() === source.name.toLocaleLowerCase() &&
            row.id !== id,
        )
      : [];
    setDiffTo(candidates.sort((a, b) => b.version - a.version)[0]?.id || "");
  }
  async function compareVersions(fromId = diffFrom, toId = diffTo) {
    if (!project || !fromId || !toId) return;
    cancelDocumentComparison();
    const sequence = ++diffRequestRef.current;
    const epoch = viewEpochRef.current;
    const projectId = project;
    const controller = new AbortController();
    diffAbortRef.current = controller;
    const source = docs.find((document) => document.id === fromId);
    const destination = docs.find((document) => document.id === toId);
    setDocumentDiff(null);
    try {
      setDiffBusy(true);
      const result = await apiJson<DocumentDiff>(
        documentDiffPath(projectId, fromId, toId),
        { signal: controller.signal },
      );
      if (controller.signal.aborted || sequence !== diffRequestRef.current || epoch !== viewEpochRef.current || currentProjectRef.current !== projectId) return;
      if (!source || !destination || !documentDiffMatches(result, projectId, source, destination)) {
        throw new TypeError("比较结果与所选文稿版本不一致，请重试。");
      }
      setDocumentDiff(result);
    } catch (error) {
      if (controller.signal.aborted || sequence !== diffRequestRef.current || epoch !== viewEpochRef.current) return;
      setDiffError(error instanceof TypeError && error.message.startsWith("比较结果") ? error.message : "读取版本差异失败，请检查连接后重试。");
      setDocumentDiff(null);
    } finally {
      if (sequence === diffRequestRef.current && epoch === viewEpochRef.current) {
        setDiffBusy(false);
        diffAbortRef.current = null;
      }
    }
  }
  function openLibraryComparison(fromId: string, toId: string) {
    const source = docs.find((document) => document.id === fromId && document.project_id === project);
    const destination = docs.find((document) => document.id === toId && document.project_id === project);
    if (!source || !destination || source.active || !destination.active || fromId === toId || documentNameKey(source.name) !== documentNameKey(destination.name)) return;
    setDiffFrom(fromId);
    setDiffTo(toId);
    setDocumentDiff(null);
    navigateWorkspace("diff");
    void compareVersions(fromId, toId);
  }
  function updateSourceSearch(apply: (state: SourceSearchState) => SourceSearchState) {
    setSourceSearchMemory(previous => sourceSearchOwnerRef.current === sourceSearchOwner
      ? apply(previous?.owner === sourceSearchOwner ? previous : initialSourceSearch(sourceSearchOwner)) : previous);
  }
  async function refreshCurrentProjectDocuments(signal: AbortSignal): Promise<boolean> {
    const projectId = project;
    const epoch = viewEpochRef.current;
    if (!projectId || projectId !== routedProjectId || currentProjectRef.current !== projectId || projectLoading || routeProblem) return false;
    const rows = await apiJson<Doc[]>(`/api/v1/projects/${encodeURIComponent(projectId)}/documents?include_history=true`, { signal });
    if (signal.aborted || epoch !== viewEpochRef.current || currentProjectRef.current !== projectId ||
      sourceSearchOwnerRef.current !== sourceSearchOwner || !Array.isArray(rows) || rows.some(row => !row || row.project_id !== projectId)) return false;
    setDocs(rows);
    return true;
  }
  function selectReplacement(id: string) {
    setReplaceId(id);
    const selected = docs.find((row) => row.id === id);
    if (selected) {
      setUploadRole(selected.document_role || "chapter");
      setUploadScope(selected.story_scope || "global");
    }
  }
  async function loadVisualization(kind: "graph" | "timeline") {
    setVisualTab(kind);
    if (activeView === "visual") {
      const params = new URLSearchParams(routeSearch); params.set("view", kind);
      browserNavigate(`${workspacePath("visual", project, run)}?${params}`, { replace: true });
    }
    if (!run || !reportSelectionCurrent || runInfo?.status !== "completed") return;
    if ((kind === "graph" && graph?.run_id === run) || (kind === "timeline" && timeline?.run_id === run))
      return;
    const epoch = viewEpochRef.current;
    const requestedRun = run;
    try {
      setVisualLoading(kind);
      setVisualError(null);
      const data = await apiJson<GraphResponse | TimelineResponse>(
        visualizationPath(requestedRun, kind),
      );
      if (epoch !== viewEpochRef.current) return;
      if (!data || data.run_id !== requestedRun) {
        throw new Error("返回内容与当前所选审查不一致，页面没有显示这份投影。请重试。");
      }
      if (kind === "graph") setGraph(data as GraphResponse);
      else setTimeline(data as TimelineResponse);
    } catch (error) {
      if (epoch === viewEpochRef.current)
        setVisualError({
          kind,
          message: `加载${kind === "graph" ? "关系图" : "时间线"}失败：${String(error)}`,
        });
    } finally {
      if (epoch === viewEpochRef.current) setVisualLoading(null);
    }
  }

  function updateReportRoute(
    next: {
      category?: string;
      status?: IssueStatusFilter;
      issueId?: string | null;
    },
    replace = false,
  ) {
    const state = {
      category: next.category ?? filter,
      status: next.status ?? issueStatusFilter,
      issueId: next.issueId === undefined ? focusedIssue : next.issueId,
    };
    browserNavigate(
      `${workspacePath("report", project || routedProjectId, run || routedRunId)}${reportSearch(state)}`,
      { replace },
    );
  }

  function navigateWorkspace(view: WorkspaceView) {
    if (["audit", "report", "visual", "revision"].includes(view) && project && run) {
      const query =
        view === "report"
          ? reportSearch({
              category: filter,
              status: issueStatusFilter,
              issueId: focusedIssue,
            })
          : view === "revision"
            ? revisionSearch({
                step: "review",
                issueId: reportRevisionIssueId,
                documentId: null,
                recheckRunId: null,
                outcome: "all",
                generateGraph: false,
                generateTimeline: false,
                page: 1,
              })
            : "";
      browserNavigate(`${workspacePath(view, project, run)}${query}`);
      return;
    }
    setActiveView(view);
  }

  useEffect(() => {
    if (activeView !== "visual") return;
    const view = new URLSearchParams(routeSearch).get("view");
    if (view === "items" || view === "graph" || view === "timeline") setVisualTab(view);
  }, [activeView, routeSearch]);

  function openEvidenceReader(kind: EvidenceKind, itemId: string, evidenceIndex: number, expected: Evidence, trigger: HTMLButtonElement, expectedVersion?: number) {
    if (!project || !run || projectLoading || routeProblem || runInfo?.id !== run || runInfo.project_id !== project || runInfo.status !== "completed") return;
    if ((kind === "review_clue" || kind === "habit_scope" || kind === "material_gap") && (reviewClues.status !== "ready" || reviewClues.runId !== run)) return;
    if (kind === "provisional_clue" && (provisionalClues.status !== "ready" || provisionalClues.runId !== run)) return;
    setEvidenceReaderSelection({
      scope: evidenceReaderScope, trigger,
      selection: { projectId: project, runId: run, kind, itemId, evidenceIndex, expected: { ...expected },
        ...(expectedVersion !== undefined ? { expectedVersion } : {}) },
    });
  }

  function recordSourceTrigger(item: Pick<RecordView, "id" | "evidence">, expectedVersion?: number) {
    return <button type="button" className="evidenceReaderTrigger" onClick={event =>
      openEvidenceReader("record", item.id, 0, item.evidence, event.currentTarget, expectedVersion)
    }>查看当次原文</button>;
  }

  function clarificationSourceTrigger(item: ClarificationView) {
    const input = reportInputById.get(item.evidence.document_id);
    if (!input) return null;
    const version = input.document_version;
    return recordSourceTrigger(item, Number.isSafeInteger(version) && version > 0 ? version : undefined);
  }

  function knowledgeRecordSourceTrigger(row: RecordView) {
    const version = knowledgeRecordSnapshotVersion(row, reportInputById.get(row.evidence.document_id));
    return version === null ? null : recordSourceTrigger(row, version);
  }

  function storyTimeEvidenceTrigger(recordId: string) {
    const matches = records.filter(row => row.id === recordId && row.kind === "narrative_time_scope");
    if (matches.length !== 1) return null;
    const row = matches[0];
    const input = reportInputById.get(row.evidence.document_id);
    if (!input || input.document_name !== row.evidence.document_name ||
      !Number.isSafeInteger(input.document_version) || input.document_version < 1) return null;
    const lines = row.evidence.line_end === row.evidence.line_start
      ? `L${row.evidence.line_start}`
      : `L${row.evidence.line_start}–${row.evidence.line_end}`;
    return {
      label: `${row.evidence.document_name} · v${input.document_version} · ${lines}`,
      source: recordSourceTrigger(row, input.document_version),
    };
  }

  function openImportedReview(entry: ImportEntry, trigger: HTMLButtonElement) {
    const receipt = entry.receipt;
    if (entry.status !== "succeeded" || !receipt || !project || receipt.project_id !== project ||
      activeView !== "projects" || routedProjectId !== project || projectLoading || importQueue.busy || routeProblem) return;
    if (currentImportReview?.queueId === entry.id) {
      const heading = document.getElementById("imported-review-heading");
      heading?.focus({ preventScroll: true });
      revealWorkbenchTarget(heading);
      return;
    }
    const guard = contextLeaveGuardRef.current;
    if (guard && !guard()?.stillValid()) return;
    setImportReviewSelection({ scope: importReviewScope, queueId: entry.id, receipt, trigger });
  }

  function closeImportedReview() {
    if (!currentImportReview) return;
    const guard = contextLeaveGuardRef.current;
    if (guard && !guard()?.stillValid()) return;
    const { scope, trigger } = currentImportReview;
    currentImportReviewRef.current = null;
    setImportReviewSelection(null);
    requestAnimationFrame(() => {
      if (importReviewScopeRef.current !== scope || currentImportReviewRef.current) return;
      const target = trigger.isConnected && !trigger.disabled ? trigger :
        materialToolsRef.current?.querySelector<HTMLElement>("summary") ?? null;
      target?.focus({ preventScroll: true });
      revealWorkbenchTarget(target, "nearest");
    });
  }

  function openMaterialTools(fieldId?: string) {
    const previousFocus = document.activeElement;
    const destination = workspacePath("projects", project || null);
    if (materialFocusFrame.current !== null) cancelAnimationFrame(materialFocusFrame.current);
    navigateWorkspace("projects");
    materialFocusFrame.current = requestAnimationFrame(() => {
      materialFocusFrame.current = null;
      if (window.location.pathname !== destination || !materialToolsRef.current) return;
      materialToolsRef.current.open = true;
      if (document.activeElement !== previousFocus && document.activeElement !== document.body) return;
      const target = fieldId ? document.getElementById(fieldId) : materialToolsRef.current;
      revealWorkbenchTarget(target);
      if (fieldId) target?.focus({ preventScroll: true });
    });
  }

  function canOpenFormatRevision(target: FormatRevisionTarget, kind: FormatRevisionSelection["kind"]) {
    return Boolean(project && routedProjectId === project && currentProjectRef.current === project &&
      sourceSearchOwnerRef.current === sourceSearchOwner && activeView === "check" && !projectLoading && !routeProblem &&
      !importQueue.busy && !importQueue.entries.some(entry => entry.status !== "succeeded") &&
      (kind === "history" ? exactFormatHistory : exactFormatDraft)(docs, project, target));
  }

  function openFormatRevision(selection: FormatRevisionSelection) {
    if (!canOpenFormatRevision(selection.target, selection.kind) ||
      (selection.kind === "target" ? !selection.selectedIds.includes(selection.target.id) : selection.selectedIds.includes(selection.target.id))) {
      setMessage("当前无法核实这份稿件的版本或导入状态。没有改选其他文稿；可在文稿与资料中手动核对。");
      return;
    }
    const scoped = { ...selection, owner: sourceSearchOwner, projectId: project };
    const destination = workspacePath("projects", project);
    if (!browserNavigate(destination)) return;
    setFormatEdit({ ...scoped, entryIds: importQueue.entries.map(entry => entry.id) });
    // A normal navigation back must not reuse or silently refresh the previous preview either.
    setFormatReturn({ ...scoped, newer: null });
    requestAnimationFrame(() => {
      if (window.location.pathname !== destination || sourceSearchOwnerRef.current !== scoped.owner) return;
      const heading = document.getElementById("format-revision-handoff-title");
      if (heading) {
        revealWorkbenchTarget(heading);
        heading.focus({ preventScroll: true });
      }
    });
  }

  function addMaterialFiles(files: FileList | null) {
    if (!files) return;
    if (!currentFormatEdit) {
      importQueue.add(files, { documentRole: uploadRole, storyScope: uploadScope, replaceDocumentId: replaceId,
        replacement: docs.find(row => row.id === replaceId && row.active) || null });
      return;
    }
    // Never let a stale prefilled choice fall through to automatic same-name upload.
    if (!formatOriginal || files.length !== 1 || !files[0].name.toLowerCase().endsWith(".json") ||
      formatEntries.length || importQueue.busy || projectLoading || routeProblem) {
      setMessage("请仅选择一份与当前修订目标对应的 JSON。版本无法核实时没有添加文稿，也不会按文件名替换。");
      return;
    }
    importQueue.add(files, { documentRole: null, storyScope: "",
      replaceDocumentId: currentFormatEdit.target.id, replacement: currentFormatEdit.target });
  }

  function returnFromFormatRevision(bringRevision: boolean) {
    const current = currentFormatEdit;
    if (!current || projectLoading || routeProblem || importQueue.busy ||
      sourceSearchOwnerRef.current !== current.owner || currentProjectRef.current !== current.projectId ||
      (bringRevision && !formatReady)) return;
    const approval = contextLeaveGuardRef.current?.();
    if (approval === null) return;
    const destination = workspacePath("check", current.projectId);
    if (!browserNavigate(destination, { approval })) return;
    const confirmedReplacement = current.kind === "history" ? formatUploaded : bringRevision && formatReady;
    const newer = confirmedReplacement ? { id: confirmedReplacement.id, name: confirmedReplacement.name, version: confirmedReplacement.version } : null;
    const selectedIds = current.kind === "target" && newer ? current.selectedIds.map(id => id === current.target.id ? newer.id : id) : current.selectedIds;
    setFormatReturn({ owner: current.owner, projectId: current.projectId, kind: current.kind, target: current.target,
      selectedIds, sensitivity: current.sensitivity, newer });
    setFormatEdit(null);
    requestAnimationFrame(() => {
      if (window.location.pathname !== destination || sourceSearchOwnerRef.current !== current.owner) return;
      const title = document.getElementById("guided-review-heading");
      revealWorkbenchTarget(title);
      title?.focus({ preventScroll: true });
    });
  }

  function openDraftIdentityHandoff(documentId: string, documentVersion: number) {
    if (!project || routedProjectId !== project || activeView !== "check" || projectLoading) return;
    const task = exactDraftIdentityReviewTask(docs, documentId, documentVersion);
    const source = docs.find(document => document.id === documentId && document.version === documentVersion && document.active);
    if (!task || !source || source.project_id !== project) {
      setMessage("这份正文的版本或身份状态已经变化。没有按文件名改选其他文稿，请重新核对当前资料。");
      return;
    }
    const handoff: DraftIdentityHandoff = {
      owner: sourceSearchOwner,
      projectId: project,
      documentId: task.id,
      documentName: task.name,
      documentVersion: task.version,
      verifiedDocument: source,
      saved: false,
      invalidated: false,
    };
    const destination = workspacePath("projects", project);
    const previousFocus = document.activeElement;
    setDraftIdentityHandoff(handoff);
    if (!browserNavigate(destination)) {
      setDraftIdentityHandoff(current => current === handoff ? null : current);
      return;
    }
    if (materialFocusFrame.current !== null) cancelAnimationFrame(materialFocusFrame.current);
    materialFocusFrame.current = requestAnimationFrame(() => {
      materialFocusFrame.current = null;
      if (window.location.pathname !== destination || sourceSearchOwnerRef.current !== handoff.owner ||
        currentProjectRef.current !== handoff.projectId) return;
      if (document.activeElement !== previousFocus && document.activeElement !== document.body) return;
      materialToolsRef.current?.setAttribute("open", "");
      const heading = document.getElementById("draft-identity-handoff-title");
      revealWorkbenchTarget(heading);
      heading?.focus({ preventScroll: true });
    });
  }

  function returnFromDraftIdentityHandoff() {
    const handoff = currentDraftIdentityHandoff;
    if (!handoff) return;
    const approval = contextLeaveGuardRef.current?.();
    if (approval === null) return;
    const destination = workspacePath("check", handoff.projectId);
    const previousFocus = document.activeElement;
    if (!browserNavigate(destination, { approval })) return;
    setDraftIdentityHandoff(null);
    requestAnimationFrame(() => {
      if (window.location.pathname !== destination || sourceSearchOwnerRef.current !== handoff.owner ||
        currentProjectRef.current !== handoff.projectId) return;
      if (document.activeElement !== previousFocus && document.activeElement !== document.body) return;
      const target = document.getElementById("review-identity-tasks-title") || document.getElementById("guided-review-heading");
      revealWorkbenchTarget(target);
      target?.focus({ preventScroll: true });
    });
  }

  function closeDraftIdentityHandoffAfterAccessLoss(handoff: DraftIdentityHandoff) {
    if (sourceSearchOwnerRef.current !== handoff.owner || currentProjectRef.current !== handoff.projectId) return;
    setDraftIdentityHandoff(current => current?.owner === handoff.owner &&
      current.documentId === handoff.documentId && current.documentVersion === handoff.documentVersion
      ? null : current);
    setDocs([]);
    setSourceSearchMemory(null);
    setImportReviewWrites(null);
    setRouteProblem({
      projectId: handoff.projectId,
      runId: null,
      message: "当前账户已无法核实这个项目或正文的访问权限。定向核对和本页私有输入已关闭；请返回项目中心重新确认访问范围。",
    });
    setMessage("正文访问权限无法核实，已关闭定向核对");
  }

  function openUserGuide(topic: UserGuideTopicId, trigger: HTMLButtonElement) {
    setUserGuideSelection({ topic, trigger, scope: evidenceReaderScope });
  }

  useEffect(() => {
    setEvidenceReaderSelection((current) => current && (current.scope !== evidenceReaderScope || projectLoading || routeProblem) ? null : current);
  }, [evidenceReaderScope, projectLoading, routeProblem]);

  useEffect(() => {
    setUserGuideSelection((current) => current && current.scope !== evidenceReaderScope ? null : current);
  }, [evidenceReaderScope]);

  useEffect(() => {
    void loadProjects().catch((error) => setMessage(String(error)));
    void loadProviderHealth();
    const intent = new URLSearchParams(window.location.search).get("intent");
    if (intent === "create" || intent === "import") {
      openMaterialTools(intent === "create" ? "project-name" : "document-upload");
    }
    return () => {
      if (materialFocusFrame.current !== null) cancelAnimationFrame(materialFocusFrame.current);
      streamRef.current?.close();
      ++catalogRequestRef.current;
      ++selectedProjectRequestRef.current;
      provisionalClueAbortRef.current?.abort();
      reviewClueAbortRef.current?.abort();
      feedbackReadRef.current?.controller.abort();
      if (catalogSearchTimerRef.current) clearTimeout(catalogSearchTimerRef.current);
    };
  }, []);

  useEffect(() => {
    const targetProjectId = routedProjectId || "";
    const targetRoute = `${targetProjectId}:${routedRunId || ""}`;
    if (targetRoute === loadedRouteRef.current) return;
    void loadProject(targetProjectId, false, routedRunId);
  }, [routedProjectId, routedRunId]);

  useEffect(() => {
    if (activeView !== "report") return;
    const routed = reportRouteStateFromSearch(routeSearch);
    setFilter(routed.category);
    setIssueStatusFilter(routed.status);
    setFocusedIssue(routed.issueId);
  }, [activeView, routeSearch]);

  useEffect(() => {
    setExportStatus("");
  }, [run]);

  useEffect(() => {
    setSourceSearchMemory(previous => previous?.owner !== sourceSearchOwner ? null : previous);
    setImportReviewWrites(previous => previous?.owner !== sourceSearchOwner ? null : previous);
    setDraftIdentityHandoff(previous => previous?.owner !== sourceSearchOwner ? null : previous);
    setFormatEdit(previous => previous?.owner !== sourceSearchOwner ? null : previous);
    setFormatReturn(previous => previous?.owner !== sourceSearchOwner ? null : previous);
  }, [sourceSearchOwner]);
  useEffect(() => {
    if (formatEdit && activeView !== "projects" &&
      window.location.pathname !== workspacePath("projects", formatEdit.projectId)) setFormatEdit(null);
  }, [activeView, formatEdit]);
  useEffect(() => {
    if (currentFormatReturn) {
      seenFormatReturn.current = currentFormatReturn;
      return;
    }
    if (!formatReturn) {
      seenFormatReturn.current = null;
      return;
    }
    const path = window.location.pathname;
    if (path !== workspacePath("check", formatReturn.projectId) &&
      (seenFormatReturn.current === formatReturn || path !== workspacePath("projects", formatReturn.projectId))) {
      setFormatReturn(previous => previous === formatReturn ? null : previous);
    }
  }, [activeView, currentFormatReturn, formatReturn]);
  useEffect(() => {
    setImportReviewSelection(previous => previous?.scope === importReviewScope ? previous : null);
  }, [importReviewScope]);
  useEffect(() => {
    if (draftIdentityHandoff && activeView !== "projects" &&
      window.location.pathname !== workspacePath("projects", draftIdentityHandoff.projectId)) {
      setDraftIdentityHandoff(null);
    }
  }, [activeView, draftIdentityHandoff]);
  useEffect(() => {
    if (projectLoading || !currentDraftIdentityHandoff || !draftIdentityHandoffTarget?.latchReadOnly) return;
    setDraftIdentityHandoff(current => current?.owner === currentDraftIdentityHandoff.owner &&
      current.documentId === currentDraftIdentityHandoff.documentId &&
      current.documentVersion === currentDraftIdentityHandoff.documentVersion
      ? { ...current, invalidated: true } : current);
  }, [projectLoading, draftIdentityHandoffTarget?.latchReadOnly,
    currentDraftIdentityHandoff?.owner, currentDraftIdentityHandoff?.documentId,
    currentDraftIdentityHandoff?.documentVersion]);

  useEffect(() => {
    setChapterSelection(current => current && current.scope !== chapterScope ? null : current);
  }, [chapterScope]);

  useEffect(() => {
    if (activeView !== "report" || !focusedIssue) return;
    const location = `${run}:${focusedIssue}`;
    if (focusedReportLocation.current === location) return;
    const previousFocus = document.activeElement;
    const frame = requestAnimationFrame(() => {
      const target = document.getElementById(`issue-${focusedIssue}`);
      if (!target || target.hidden) return;
      focusedReportLocation.current = location;
      if (document.activeElement !== previousFocus && document.activeElement !== document.body) return;
      revealWorkbenchTarget(target, "nearest");
      target.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(frame);
  }, [activeView, run, focusedIssue, issues]);

  const currentReportIssueId = visibleIssues.find(issue => issue.id === focusedIssue)?.id || visibleIssues[0]?.id;
  const reportRevisionIssueId = chapterFilterActive ? currentReportIssueId || null : focusedIssue;
  const creativeWorkspaceActive = ["check", "report", "projects", "characters", "revision", "diff", "audit", "visual"].includes(activeView);
  const creativeWorkspaceClass = activeView === "characters" ? "characterMode creativeWorkspace creativeCharacterWorkspace"
    : activeView === "projects" ? "documentMode creativeWorkspace creativeDocumentsWorkspace"
    : activeView === "report" ? "storyReportMode creativeWorkspace creativeReportWorkspace"
    : activeView === "check" ? "reviewPreparationMode creativeWorkspace creativeReviewWorkspace"
    : activeView === "revision" ? "revisionMode creativeWorkspace creativeRevisionWorkspace"
    : activeView === "diff" ? "diffMode creativeWorkspace creativeTraceWorkspace creativeDiffWorkspace"
    : activeView === "audit" ? "auditMode creativeWorkspace creativeTraceWorkspace creativeAuditWorkspace"
    : activeView === "visual" ? "visualMode creativeWorkspace creativeVisualWorkspace"
    : "";
  const selectedRunResultsVerified = reportSelectionCurrent && runInfo?.status === "completed";
  const recordReviewFilter = recordReviewFilters[runRelationScope] ?? "all";
  const knowledgeRecords = useMemo(
    () => selectedRunResultsVerified ? filterRecordsForReview(records, "knowledge") : [],
    [records, selectedRunResultsVerified],
  );
  const storyKnowledgeQueryEntries = useMemo(
    () => selectedRunResultsVerified && runInfo
      ? storyKnowledgeEntries(records, runSnapshotDocuments(runInfo))
      : [],
    [records, runInfo, selectedRunResultsVerified],
  );
  const currentStoryTimeLinks = selectedRunResultsVerified && storyTimeLinks?.scope === runRelationScope
    ? storyTimeLinks.links
    : [];
  const visibleReviewRecords = selectedRunResultsVerified
    ? recordReviewFilter === "knowledge" ? knowledgeRecords : records
    : [];
  const visualRunReady = reportSelectionCurrent && runInfo?.status === "completed";
  const currentGraph = visualRunReady && graph?.run_id === run ? graph : null;
  const currentTimeline = visualRunReady && timeline?.run_id === run ? timeline : null;
  useEffect(() => {
    if (activeView !== "report" || !currentReportIssueId || !run) return;
    const key = `${run}:${currentReportIssueId}`;
    setVisitedEvidenceIssues(current => current.includes(key) ? current : [...current.filter(item => item.startsWith(`${run}:`)), key].slice(-24));
  }, [activeView, currentReportIssueId, run]);

  return (
    <>
      {!creativeWorkspaceActive && <div className="ambientDecor" aria-hidden="true">
        <i />
        <i />
        <i />
        <span>✦</span>
      </div>}
      <header className={`topBar storyTopBar${creativeWorkspaceActive ? " creativeWorkspace creativeWorkbenchTop" : ""}`}>
        <button
          className="brand"
          onClick={() => navigateWorkspace("check")}
          aria-label="返回文稿校验台"
        >
          <span className="brandSeal" aria-hidden="true">
            <i>LG</i>
          </span>
          <span>
            <strong>LoreGuard</strong>
            <small>剧情一致性审查</small>
          </span>
        </button>
        <div className="topContext">
          <button onClick={() => navigateWorkspace("projects")}>
            <small>当前项目</small>
            <b>{selectedProject?.name || "尚未选择项目"}</b>
            <span>
              {selectedProject
                ? `${selectedProject.active_document_count} 份文档 · ${reviewStatusLabel(selectedProject.latest_run?.status)}`
                : "点击选择或新建"}
            </span>
          </button>
          <button
            className={`providerPill ${providerConnection.tone}`}
            onClick={() => navigateWorkspace("provider")}
          >
            <i aria-hidden="true" />
            <span>{providerConnection.label}</span>
          </button>
        </div>
        <div className="topActions">
          {creativeWorkspaceActive && <ThemeToggle />}
          <button
            className="projectCenterAction"
            onClick={() => browserNavigate("/app")}
          >
            项目中心
          </button>
          {identity.mode === "required" && (
            <button
              className="accountSettingsAction"
              onClick={() => browserNavigate("/app/settings/account")}
            >
              账户安全
            </button>
          )}
          {identity.mode === "required" && (
            <button
              className="logoutAction"
              disabled={logoutPending}
              onClick={() => void logout()}
            >
              {logoutPending ? "退出中…" : "退出"}
            </button>
          )}
          <button
            className="workspaceSecondaryAction"
            onClick={() => {
              openMaterialTools("project-name");
            }}
          >
            新建项目
          </button>
          <button
            className="workspaceSecondaryAction"
            onClick={() => {
              if (!project) setMessage("请先新建或选择项目，再导入文稿");
              openMaterialTools("document-upload");
            }}
          >
            导入文稿
          </button>
          <button
            className="reportShortcut workspaceSecondaryAction"
            onClick={() => navigateWorkspace("report")}
          >
            查看报告
          </button>
        </div>
      </header>
      <main className={`appShell storyWorkbench ${creativeWorkspaceClass}`}>
        <aside className="sideNav" aria-label="创作工作台导航">
          <div className="sideNavTitle">
            <span>当前作品</span>
            <b>{selectedProject?.name || "故事工作台"}</b>
          </div>
          <StoryNavigation view={activeView} onNavigate={navigateWorkspace} busy={busy} />
          {activeView === "report" && <ReportContents issues={visibleIssues} focusedIssue={currentReportIssueId || null}
            onIssue={(id) => updateReportRoute({ issueId: id })} />}

          <div className="sideNavBottom">
            <button
              className={`navProvider ${providerConnection.tone}`}
              onClick={() => navigateWorkspace("provider")}
            >
              <i aria-hidden="true" />
              <span>
                <small>模型与密钥</small>
                <b>{providerConnection.label}</b>
              </span>
            </button>
            <details className="sampleShelf">
              <summary>样例与帮助</summary>
              <button type="button" onClick={(event) => openUserGuide("start", event.currentTarget)}>阅读使用指南</button>
              <p>原创演示文本；使用模型时可能产生费用。</p>
              <button disabled={busy} onClick={() => demo("simple")}>
                {action === "simple" ? "分析中…" : "运行简单样例"}
              </button>
              <button disabled={busy} onClick={() => demo("advanced")}>
                {action === "advanced" ? "分析中…" : "运行复杂样例"}
              </button>
            </details>
          </div>
        </aside>

        <div className="mainCanvas">
          <OperationMessage message={activeView === "report" && reportSelectionCurrent && runInfo?.status === "completed" &&
            message === `历史审查：${reviewStatusLabel("completed")}` ? "" : message} />
          {busy && (
            <section className="mobileRunStrip" aria-live="polite">
              <span><i aria-hidden="true" />校验中 · {progress}%</span>
              <div className="meter"><i style={{ width: `${progress}%` }} /></div>
              <button onClick={cancel}>取消</button>
            </section>
          )}
          {activeView === "check" && (
            <section className="workbenchIntro">
              <div>
                <p className="eyebrow">本次审查</p>
                <div className="workbenchTitleLine">
                  <h1>文稿校验台</h1>
                  <button className="userGuideTrigger" type="button" onClick={(event) => openUserGuide("review", event.currentTarget)}>使用指南</button>
                </div>
                <p>选好本次新稿和作为依据的资料，再开始审查。</p>
              </div>
              <span className="workbenchMascot" aria-hidden="true">
                <i />
                <i />
                <b>··</b>
                <em>✦</em>
              </span>
            </section>
          )}

          {routeProblem && (
            <section className="routeProblem workspaceView" role="status">
              <p className="routeProblemCode">{routeProblem.feedbackReadFailure ? "反馈读取中止" : "404 · 精确链接未找到"}</p>
              <h2>{routeProblem.runId ? "无法打开这次运行" : "无法打开这个项目"}</h2>
              <p>{routeProblem.message}</p>
              <div>
                <button
                  type="button"
                  onClick={() =>
                    browserNavigate(workspacePath("audit", routeProblem.projectId))
                  }
                >
                  查看该项目的运行历史
                </button>
                <button type="button" onClick={() => browserNavigate("/app")}>
                  返回项目中心
                </button>
              </div>
            </section>
          )}

          {!routeProblem && projectRefreshProblem && (
            <section className="contextDraftNotice" role="status" aria-label="项目资料刷新未完成">
              <p>{projectRefreshProblem}</p>
              <button type="button" disabled={projectLoading} onClick={() => void loadProject(project, false, run)}>重新加载项目资料</button>
            </section>
          )}

          {!routeProblem && (activeView === "projects" ||
            activeView === "diff" ||
            activeView === "audit") && (
            <section
              className="projectPanel workspaceView"
              aria-busy={projectLoading}
            >
              {activeView === "projects" && <header className="storyDocumentHeader">
                <div><h1>{selectedProject?.name || "作品与资料"}</h1>
                  <p>{selectedProject?.description || "把章节、设定和参考资料放在一起，按版本阅读。"}</p></div>
                <div className="storyDocumentActions">
                  <button className="creativeDocumentsPrimaryAction" type="button" onClick={() => openMaterialTools("document-upload")}>导入文稿</button>
                  <button type="button" onClick={() => openMaterialTools()}>核对资料身份</button>
                  <button type="button" disabled={!project} onClick={() => navigateWorkspace("check")}>准备审查</button>
                </div>
              </header>}
              {activeView === "audit" && <header className="creativeTraceHeading">
                <div><p className="eyebrow">运行档案</p><h1>任务与记录</h1><p>先从历史中选定一次真实运行，再核对它的状态、冻结用稿、直接关系和已保存记录。</p></div>
              </header>}
              {activeView === "projects" && (
                    <Suspense fallback={<p role="status">正在打开资料库…</p>}>
                      <DocumentLibrary
                        key={sourceSearchOwner}
                        projectId={project}
                        documents={docs}
                        loading={projectLoading}
                        readingPositions={documentReadingPositions.current}
                        state={documentLibraryState}
                        onStateChange={setDocumentLibraryState}
                        onCompare={openLibraryComparison}
                        sourceSearch={routedProjectId === project ? sourceSearch : undefined}
                        onSourceSearchChange={updateSourceSearch}
                        onRefreshSourceVersions={refreshCurrentProjectDocuments}
                      />
                    </Suspense>
                  )}
              {activeView === "projects" && sampleGuideAvailable && <GuidedStorySampleGuide workbench
                onIdentity={() => openMaterialTools()} onReview={() => navigateWorkspace("check")} />}
              {activeView === "projects" && !projectLoading && project && <MaterialImpactCatalog key={project} projectId={project} refreshKey={docs} />}
              {activeView === "projects" && (
                <details className="projectSetup storyMaterialTools" ref={materialToolsRef} open={!project || docs.length === 0 || importQueue.entries.length > 0 || Boolean(currentImportReview) || Boolean(currentDraftIdentityHandoff) || Boolean(currentFormatEdit)}>
                  <summary>导入与资料身份 <span>添加文稿、核对用途和发布状态</span></summary>
                  <div className="sectionHead">
                    <div>
                      <p className="eyebrow">资料管理</p>
                      <h2>导入与整理</h2>
                    </div>
                    <button
                      disabled={projectsLoading}
                      onClick={refreshProjects}
                    >
                      {projectsLoading ? "刷新中…" : "刷新列表"}
                    </button>
                  </div>
                  <div className="projectControls">
                    <div className="workspaceCatalogTools">
                      <label>
                        <span>搜索项目</span>
                        <input
                          type="search"
                          value={catalogQuery}
                          maxLength={160}
                          onChange={(event) => searchCatalog(event.target.value)}
                          placeholder="名称或说明"
                        />
                      </label>
                      <label>
                        <span>排序</span>
                        <select
                          value={catalogSort}
                          onChange={(event) => sortCatalog(event.target.value as "recent" | "name")}
                        >
                          <option value="recent">最近创建</option>
                          <option value="name">按名称</option>
                        </select>
                      </label>
                    </div>
                    <select
                      aria-label="选择项目"
                      aria-busy={projectsLoading}
                      disabled={projectLoading}
                      value={project}
                      onChange={(event) => void loadProject(event.target.value)}
                    >
                      <option value="">选择当前页项目</option>
                      {projectOptions.map((row) => (
                        <option key={row.id} value={row.id}>
                          {row.id === project && !projects.some((item) => item.id === row.id) ? "当前项目 · " : ""}{row.name} · {row.active_document_count} 文档 ·{" "}
                          {reviewStatusLabel(row.latest_run?.status)}
                        </option>
                      ))}
                    </select>
                    <input
                      id="project-name"
                      value={projectName}
                      onChange={(event) => setProjectName(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" && projectName.trim())
                          void createProject();
                      }}
                      placeholder="新项目名称"
                    />
                    <button
                      disabled={!projectName.trim() || action === "create"}
                      onClick={createProject}
                    >
                      {action === "create" ? "创建中…" : "新建项目"}
                    </button>
                  </div>
                  <div className="workspaceCatalogFeedback" aria-busy={projectsLoading}>
                    {projectsLoading && catalogTotal === 0 ? (
                      <span role="status">正在加载项目…</span>
                    ) : null}
                    {catalogError ? (
                      <span role="alert">{catalogError} <button type="button" onClick={() => void refreshProjects()}>重试</button></span>
                    ) : !projectsLoading && catalogTotal === 0 ? (
                      <span role="status">{catalogAppliedQuery ? `没有匹配“${catalogAppliedQuery}”的项目。` : "还没有项目。"}</span>
                    ) : !projectsLoading && projects.length === 0 ? (
                      <span role="status">这一页没有项目。<button type="button" onClick={() => void loadProjects({ page: 1 })}>返回第一页</button></span>
                    ) : null}
                    {catalogTotal > 0 && (
                      <nav className="workspaceCatalogPagination" aria-label="工作区项目分页" aria-busy={projectsLoading}>
                        <span role="status">{projectsLoading ? `正在加载第 ${catalogPage} 页…` : catalogError ? "这一页加载失败" : `第 ${(catalogPage - 1) * CATALOG_PAGE_SIZE + 1}–${Math.min(catalogPage * CATALOG_PAGE_SIZE, catalogTotal)} 项，共 ${catalogTotal} 项`}</span>
                        <div>
                          <button type="button" aria-disabled={projectsLoading || catalogPage <= 1} onClick={() => { if (!catalogBusyRef.current && catalogPage > 1) void loadProjects({ page: catalogPage - 1 }); }}>上一页</button>
                          <span>{projectsLoading || catalogError ? `第 ${catalogPage} 页` : `第 ${catalogPage} / ${Math.ceil(catalogTotal / CATALOG_PAGE_SIZE)} 页`}</span>
                          <button type="button" aria-disabled={projectsLoading || catalogPage * CATALOG_PAGE_SIZE >= catalogTotal} onClick={() => { if (!catalogBusyRef.current && catalogPage * CATALOG_PAGE_SIZE < catalogTotal) void loadProjects({ page: catalogPage + 1 }); }}>下一页</button>
                        </div>
                      </nav>
                    )}
                  </div>
                  {selectedProjectError && <p className="hint" role="alert">{selectedProjectError} <button type="button" onClick={() => void loadSelectedProjectSummary(project)}>重试</button></p>}
                  {projectLoading ? (
                    <p className="hint">正在读取文档版本和运行历史…</p>
                  ) : (
                    selectedProject && (
                      <div className="workbenchMetadataSummary"><p className="hint">
                        当前：{selectedProject.name} ·{" "}
                        {selectedProject.description || "无描述"}
                      </p><button type="button" data-project-metadata-id={project} onClick={(event) => setMetadataEditor({ projectId: project, trigger: event.currentTarget })}>编辑项目信息</button></div>
                    )
                  )}
                  {currentFormatEdit && <section className="draftIdentityHandoff" aria-labelledby="format-revision-handoff-title">
                    <div className="draftIdentityHandoffHead">
                      <div>
                        <p className="eyebrow">{currentFormatEdit.kind === "history" ? "准备审查 · 已发布历史章修订" : "准备审查 · 回传修订"}</p>
                        <h3 id="format-revision-handoff-title" tabIndex={-1}>{currentFormatEdit.target.name}</h3>
                        <p>原稿 v{currentFormatEdit.target.version}。在本机修好 JSON，再通过下方原有导入入口回传一份文件。只会按这个原稿 ID 更新，不会按近似名称改稿。</p>
                        {currentFormatEdit.kind === "history" && <p>保存修订会让原版退出后续的活动选材；旧报告仍读取原冻结版本。新版不会继承发布状态，请手动核对资料身份与适用范围，再决定是否定稿发布。</p>}
                      </div>
                      <button type="button" disabled={projectLoading || importQueue.busy} onClick={() => returnFromFormatRevision(false)}>返回准备审查</button>
                    </div>
                    {formatPublishedHistory ? <p role="status">历史章 v{formatPublishedHistory.version} 已发布。返回准备审查后，仍需重新核对是否列入这次适用背景。</p>
                      : currentFormatEdit.kind === "history" && formatUploaded ? <p role="status">{formatUploaded.document_role === "chapter" &&
                        (formatUploaded.narrative_context?.publication_status === "draft" || formatUploaded.narrative_context?.publication_status === "in_review")
                        ? <>修订版 v{formatUploaded.version} 尚未发布，不会作为已发布历史章参与审查。请核对资料身份与适用范围；如需继续作为正式历史，可用原有入口手动定稿并发布。</>
                        : <>尚未核实修订版 v{formatUploaded.version} 为已发布历史章，不能认定它会作为本次历史背景。</>}</p>
                      : formatReady ? <p role="status">已核实“{formatReady.name}”v{formatReady.version} 的导入和资料身份。格式仍须回准备审查重新核对。</p>
                      : formatUploaded ? <p role="status">已导入 v{formatUploaded.version}，但是否仍是可审查新稿尚未确认。请在导入记录中核对这份修订的资料身份。</p>
                      : !formatOriginal ? <p role="status">原活动版本已变化或暂不可核对，不会按名称转到新稿；请通过文稿与资料核对当前版本和导入记录。</p>
                      : null}
                    {formatReady && <button type="button" disabled={projectLoading || importQueue.busy}
                      onClick={() => returnFromFormatRevision(true)}>将 v{formatReady.version} 带回准备审查</button>}
                  </section>}
                  <div className="uploadRow">
                    <input
                      id="document-upload"
                      ref={fileInputRef}
                      type="file"
                      multiple={!currentFormatEdit}
                      accept={currentFormatEdit ? ".json" : supportedUploadAccept}
                      aria-label={`选择${supportedUploadLabel}文件`}
                      disabled={importQueue.busy || !project || Boolean(currentFormatEdit && (!formatOriginal || formatEntries.length || projectLoading))}
                      onChange={(event) => { addMaterialFiles(event.target.files); event.target.value = ""; }}
                    />
                    <select
                      aria-label="文档版本处理方式"
                      value={currentFormatEdit?.target.id ?? replaceId}
                      disabled={importQueue.busy || Boolean(currentFormatEdit)}
                      onChange={(event) =>
                        selectReplacement(event.target.value)
                      }
                    >
                      <option value="">同名自动新版本 / 新文件</option>
                      {currentFormatEdit && !formatOriginal && <option value={currentFormatEdit.target.id}>
                        原目标 {currentFormatEdit.target.name} v{currentFormatEdit.target.version}
                      </option>}
                      {docs
                        .filter((row) => row.active)
                        .map((row) => (
                          <option key={row.id} value={row.id}>
                            明确替换 {row.name} v{row.version}
                          </option>
                        ))}
                    </select>
                    <select
                      aria-label="上传文档类型"
                      value={currentFormatEdit ? "" : uploadRole || ""}
                      disabled={importQueue.busy || Boolean(currentFormatEdit)}
                      onChange={(event) =>
                        setUploadRole((event.target.value || null) as DocumentRole | null)
                      }
                    >
                      <option value="">新选文件沿用默认类型</option>
                      {documentRoles.map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                    <input
                      aria-label="上传文档故事作用域"
                      maxLength={80}
                      value={currentFormatEdit ? "" : uploadScope}
                      disabled={importQueue.busy || Boolean(currentFormatEdit)}
                      onChange={(event) => setUploadScope(event.target.value)}
                      placeholder="新选文件沿用默认作用域"
                    />
                    <button
                      disabled={
                        !project ||
                        (currentFormatEdit ? !formatOriginal || formatEntries.length !== 1 ||
                          !["queued", "failed"].includes(formatEntries[0].status) : importQueue.counts.pending === 0) ||
                        importQueue.busy ||
                        projectLoading
                      }
                      onClick={() => void uploadDocuments()}
                    >
                      {importQueue.busy
                        ? "上传中…"
                        : "导入待处理文稿"}
                    </button>
                  </div>
                  <p className="contextHint">
                    支持 {supportedUploadLabel}。{docxImportBoundary} 上方选项只决定新选文件的默认设置，已有队列可逐文件调整。上传后请在下方核对资料身份，系统不会根据文件名冒充 AI 判断。
                  </p>
                  <ImportQueuePanel entries={currentFormatEdit ? formatEntries : importQueue.entries} lockFields={Boolean(currentFormatEdit)} busy={importQueue.busy} notice={importQueue.notice} replacements={docs.filter((row) => row.active).map((row) => ({ id: row.id, name: row.name, version: row.version }))} onEdit={importQueue.edit} onRemove={importQueue.remove} onClearCompleted={currentFormatEdit
                    ? () => formatEntries.filter(entry => entry.status === "succeeded").forEach(entry => importQueue.remove(entry.id))
                    : importQueue.clearCompleted} onRetry={(id) => void uploadDocuments(id)} onCheckDocuments={() => document.getElementById("document-library-title")?.scrollIntoView({ block: "start" })} onReviewImported={project && routedProjectId === project ? openImportedReview : undefined} reviewStatus={project && routedProjectId === project ? importReviewStatusFor : undefined} />
                  {currentImportReview ? <ImportedDocumentReview
                    key={JSON.stringify([currentImportReview.scope, currentImportReview.queueId])}
                    receipt={currentImportReview.receipt}
                    disabled={projectLoading || importQueue.busy}
                    isCurrent={() => currentImportReviewRef.current === currentImportReview}
                    onBack={closeImportedReview}
                    onContextSaved={applyImportedNarrativeContext}
                    onOpenProvider={() => navigateWorkspace("provider")}
                    onLeaveGuardChange={(guard) => { contextLeaveGuardRef.current = guard; }}
                  /> : currentDraftIdentityHandoff ? (
                    <section className="draftIdentityHandoff" aria-labelledby="draft-identity-handoff-title">
                      <div className="draftIdentityHandoffHead">
                        <div>
                          <p className="eyebrow">准备审查 · 正文身份核对</p>
                          <h3 id="draft-identity-handoff-title" tabIndex={-1}>{currentDraftIdentityHandoff.documentName}</h3>
                          <p>精确目标：v{currentDraftIdentityHandoff.documentVersion}。这里只核对这份正文的身份与发布状态，不会按近似文件名改选、自动勾选或开始审查。</p>
                        </div>
                        <button type="button" onClick={returnFromDraftIdentityHandoff}>返回准备审查</button>
                      </div>
                      {draftIdentityHandoffTarget ? (
                        <>
                          {!draftIdentityHandoffTarget.writable && (
                            <div className="draftIdentityHandoffStale" role="status">
                              <h4>这份正文已变化，当前核对已锁定</h4>
                              <p>仍保留“{currentDraftIdentityHandoff.documentName}”v{currentDraftIdentityHandoff.documentVersion} 的本页输入，便于查看或复制；不能保存、AI 识别或发布，也不会套到其他版本。离开前如有未保存修改，仍会按原规则请你确认。</p>
                            </div>
                          )}
                        <NarrativeContextWorkbench
                          key={JSON.stringify([currentDraftIdentityHandoff.owner, currentDraftIdentityHandoff.documentId, currentDraftIdentityHandoff.documentVersion])}
                          projectId={project}
                          documents={[draftIdentityHandoffTarget.document]}
                          disabled={projectLoading || importQueue.busy}
                          readOnly={!draftIdentityHandoffTarget.writable}
                          fixedDocument={{ id: currentDraftIdentityHandoff.documentId, version: currentDraftIdentityHandoff.documentVersion }}
                          requireActive={{ onInactive: () => setDraftIdentityHandoff(current => current?.owner === currentDraftIdentityHandoff.owner &&
                            current.documentId === currentDraftIdentityHandoff.documentId && current.documentVersion === currentDraftIdentityHandoff.documentVersion
                            ? { ...current, invalidated: true } : current) }}
                          onSaved={(id, role, context) => {
                            if (id !== currentDraftIdentityHandoff.documentId) return;
                            applyNarrativeContext(id, role, context);
                            setDraftIdentityHandoff(current => current?.owner === currentDraftIdentityHandoff.owner &&
                              current.documentId === id && current.documentVersion === currentDraftIdentityHandoff.documentVersion
                              ? { ...current, saved: true, verifiedDocument: {
                                ...current.verifiedDocument,
                                document_role: role,
                                narrative_context: context,
                              } } : current);
                          }}
                          onOpenProvider={() => navigateWorkspace("provider")}
                          onAccessLost={() => closeDraftIdentityHandoffAfterAccessLoss(currentDraftIdentityHandoff)}
                          onLeaveGuardChange={(guard) => { contextLeaveGuardRef.current = guard; }}
                        />
                        </>
                      ) : (
                        <div className="draftIdentityHandoffStale" role="status">
                          <h4>这份正文已变化，当前核对已停止</h4>
                          <p>无法再证明“{currentDraftIdentityHandoff.documentName}”v{currentDraftIdentityHandoff.documentVersion} 是刚才那份活动正文。已停止对这份正文的核对，本页输入不会按文件名套到其他版本。</p>
                          <button type="button" onClick={returnFromDraftIdentityHandoff}>返回准备审查并重新核对</button>
                        </div>
                      )}
                    </section>
                  ) : project && (
                    <NarrativeContextWorkbench
                      key={project}
                      projectId={project}
                      documents={docs}
                      disabled={projectLoading || importQueue.busy}
                      onSaved={applyNarrativeContext}
                      onOpenProvider={() => navigateWorkspace("provider")}
                      onLeaveGuardChange={(guard) => { contextLeaveGuardRef.current = guard; }}
                    />
                  )}
                </details>
              )}
              {activeView !== "diff" && (
                <div className="tables">
                  {activeView === "audit" && (
                    <RunHistoryPanel
                      projectId={project}
                      selectedRunId={run}
                      search={routeSearch}
                      refreshKey={runCatalogRefresh}
                      onOpen={openCatalogRun}
                      disabled={projectLoading}
                    />
                  )}
                </div>
              )}
              {activeView === "diff" && (
                <div className="diffPanel">
                  <div className="sectionHead">
                    <div>
                      <p className="eyebrow">正文修订</p>
                      <h3>版本内容差异</h3>
                      <p>核对同一文件的两个已保存修订，逐行显示服务端实际读取的范围。</p>
                    </div>
                    <div className="creativeTraceActions">
                      <button type="button" onClick={() => navigateWorkspace("projects")}>返回资料库</button>
                      {sourceSearch.hit && <button type="button" onClick={() => {
                        updateSourceSearch(sourceSearchReturn);
                        navigateWorkspace("projects");
                      }}>返回查找结果</button>}
                    </div>
                  </div>
                  <div className="diffControls">
                    <label><span>旧文件版本</span><select
                        aria-label="旧文件版本"
                        value={diffFrom}
                        onChange={(event) => selectDiffFrom(event.target.value)}
                      >
                        <option value="">选择旧版本</option>
                        {docs.map((row) => (
                          <option key={row.id} value={row.id}>
                            {row.name} · v{row.version}
                          </option>
                        ))}
                      </select></label>
                    <span className="diffDirection" aria-hidden="true">→</span>
                    <label><span>新文件版本</span><select
                        aria-label="新文件版本"
                        value={diffTo}
                        onChange={(event) => {
                          cancelDocumentComparison();
                          setDiffTo(event.target.value);
                          setDocumentDiff(null);
                        }}
                      >
                        <option value="">选择新版本</option>
                        {docs
                          .filter((row) => {
                            const source = docs.find(
                              (item) => item.id === diffFrom,
                            );
                            return (
                              source &&
                              row.id !== source.id &&
                              row.name.toLocaleLowerCase() ===
                                source.name.toLocaleLowerCase()
                            );
                          })
                          .map((row) => (
                            <option key={row.id} value={row.id}>
                              {row.name} · v{row.version}
                            </option>
                          ))}
                      </select></label>
                    <button
                      disabled={!diffFrom || !diffTo || diffBusy}
                      onClick={() => void compareVersions()}
                    >
                      {diffBusy ? "比较中…" : "查看差异"}
                    </button>
                  </div>
                  <p className="diffBoundary">这里只比较解析后的逐行正文，不比较 Word 排版、批注、文件字节、故事发布版或复检结论，也不会调用模型。</p>
                  {diffError && <p role="alert">{diffError}</p>}
                  {documentDiff ? <DocumentDiffResult result={documentDiff} standalone />
                    : !diffBusy && !diffError && <div className="diffAwaiting">{diffFrom && diffTo ? "两个版本已经选定。点击“查看差异”后读取正文，不会自动比较。" : "选择同一文件的两个修订后，再主动查看逐行差异。"}</div>}
                </div>
              )}
            </section>
          )}

          {!routeProblem && activeView === "check" && (
            <section className="workspace workspaceView">
              {project ? (
                <GuidedReviewLaunch
                  projectId={project}
                  selectionUserId={identity.user.id}
                  selectionWorkspaceId={identity.workspace.id}
                  documents={docs}
                  runs={runs}
                  busy={busy}
                  projectLoading={projectLoading}
                  providerLabel={providerConnection.label}
                  providerTone={providerConnection.tone}
                  characterReview={providerConnection.characterReview}
                  onStart={startGuidedReview}
                  onRefreshDocuments={refreshCurrentProjectDocuments}
                  activeBaselineId={activeBaseline?.id}
                  onOpenRun={(id) => browserNavigate(workspacePath("audit", project, id))}
                  onNavigate={navigateWorkspace}
                  onConfirmDocumentIdentity={openDraftIdentityHandoff}
                  formatRevisionReturn={currentFormatReturn ?? undefined}
                  canOpenTargetFormatRevision={target => canOpenFormatRevision(target, "target")}
                  onOpenTargetFormatRevision={openFormatRevision}
                  canOpenHistoryFormatRevision={target => canOpenFormatRevision(target, "history")}
                  onOpenHistoryFormatRevision={openFormatRevision}
                />
              ) : (
                <div className="legacyQuickReview">
                  <div className="sectionHead">
                    <div>
                      <p className="eyebrow">QUICK TEXT</p>
                      <h2>快速自然文本实验台</h2>
                      <p>这是无项目的快捷入口；开始后会创建一个独立项目，不会写入已有项目。</p>
                    </div>
                    <button className="startValidation" disabled={busy} onClick={custom}>
                      {action === "custom" ? "正在校验…" : "开始校验"}
                    </button>
                  </div>
                  <div className="quickMode">
                    <button className={quickMode === "body" ? "active" : ""} onClick={() => quickDraft.update("mode", "body")}>只有故事正文</button>
                    <button className={quickMode === "advanced" ? "active" : ""} onClick={() => quickDraft.update("mode", "advanced")}>高级：设定 + 章节</button>
                    <select aria-label="快速文本类型" disabled={quickMode === "advanced"} value={quickMode === "advanced" ? "chapter" : quickRole} onChange={(event) => quickDraft.update("role", event.target.value as DocumentRole)}>
                      {documentRoles.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                    <input aria-label="快速文本故事作用域" maxLength={80} value={quickScope} onChange={(event) => quickDraft.update("scope", event.target.value)} placeholder="故事作用域，默认 global" />
                  </div>
                  {quickMode === "body" ? (
                    <div className="editors single"><label><span>需要审查的故事正文 / chapter.md</span><textarea value={chapter} onChange={(event) => quickDraft.update("chapter", event.target.value)} /></label></div>
                  ) : (
                    <div className="editors">
                      <label><span>可选权威设定 / world.md</span><textarea value={world} onChange={(event) => quickDraft.update("world", event.target.value)} /></label>
                      <label><span>待审章节 / chapter.md</span><textarea value={chapter} onChange={(event) => quickDraft.update("chapter", event.target.value)} /></label>
                    </div>
                  )}
                  <DraftNotice status={quickDraft.status} restored={quickDraft.restored} kind="正文" hasDraft={quickDraft.hasDraft} onDiscard={quickDraft.discard} enabled={identity.mode === "required"} />
                  <p className="contextHint">高级模式会把设定标为“权威世界观”、章节标为“故事正文”；只有正文时无需提前准备世界观。使用模型时可能产生费用。</p>
                </div>
              )}
            </section>
          )}

          {activeView === "audit" && (
            <div className="creativeAuditDetail">
            {!routeProblem && <>
              <section className="status" aria-live="polite" data-run-id={run} data-project-id={project}>
                <div>
                  <small>当前项目</small>
                  <b>{selectedProject?.name || "尚未选择项目"}</b>
                </div>
                <div>
                  <small>{completedBaselineSelected ? "当前角色建档" : "当前审查"}</small>
                  <span>{reportSelectionCurrent && runInfo ? reviewStatusLabel(runInfo.status) : projectLoading ? "正在读取" : "尚未核实"}</span>
                </div>
                <div className="meter">
                  <i style={{ width: `${reportSelectionCurrent ? progress : 0}%` }} />
                </div>
                <strong>
                  {reportSelectionCurrent ? `${progress}% · ${message}` : projectLoading ? "正在读取所选运行…" : "尚未选定可核实的运行"}
                </strong>
                <div className="runActions">
                  {completedBaselineSelected && <button onClick={() => navigateWorkspace("check")}>返回角色建档准备</button>}
                  {reportSelectionCurrent && runInfo?.status === "completed" && !completedBaselineSelected && <button onClick={() => navigateWorkspace("report")}>查看审查报告</button>}
                  {reportSelectionCurrent && busy && run && <button onClick={cancel}>取消</button>}
                  {reportSelectionCurrent && runInfo &&
                    ["failed", "cancelled"].includes(runInfo.status) && (
                      <button
                        disabled={!retryState(runInfo).allowed}
                        title={
                          retryState(runInfo).allowed
                            ? "使用该运行的冻结输入，而非当前文档"
                            : retryState(runInfo).label
                        }
                        onClick={retry}
                      >
                        {retryState(runInfo).label}{runInfo.review_batch?.character_review_enabled && retryState(runInfo).allowed ? "（沿用角色审查，将使用账户 API 额度）" : ""}
                      </button>
                    )}
                </div>
              </section>
              {(project || run) && <TechnicalDetails><p>项目编号：<code>{project || "未选择"}</code></p><p>审查编号：<code>{run || "未开始"}</code></p></TechnicalDetails>}
              {reportSelectionCurrent && runInfo && (
                <section
                  className={`runSnapshot ${runSnapshotDocuments(runInfo).length ? "available" : "unknown"}`}
                  aria-live="polite"
                >
                  <div className="sectionHead">
                    <div>
                      <h2>{selectedRunHasUnparsedInput ? "本次冻结文稿" : completedBaselineSelected ? "本次建档使用的资料" : "本次审查使用的文稿"}</h2>
                      <p>{completedBaselineSelected ? "保留建档开始时的正式资料版本，后续修改不会替换这里的依据。" : "保留审查开始时的版本，后续修改不会替换这里的依据。"}</p>
                    </div>
                    <div className="snapshotState">
                      <b>{runInputState(runInfo)}</b>
                      {runInfo.retried_from && <small>沿用上次审查的文稿版本</small>}
                      <RunModelExecutionNote
                        view={selectedRunModelExecution}
                        compact
                      />
                    </div>
                  </div>
                  {runSnapshotDocuments(runInfo).length ? (
                    <div className="snapshotCards">
                      {runSnapshotDocuments(runInfo).map((input) => {
                        const labels = snapshotDocumentLabels(input);
                        return (
                          <article
                            key={`${input.document_id}:${input.ordinal ?? 0}`}
                          >
                            <b>{labels.identity}</b>
                            <span>{labels.context}</span>
                            {unparsedJsonDirectiveItem(input) !== undefined &&
                              <span>未参与本次审查：JSON 指令数组第 {unparsedJsonDirectiveItem(input)} 项应是文本。请改正后用修订稿发起新审查。</span>}
                            <TechnicalDetails><p>内容校验值：<code>{input.content_sha256}</code></p><p>资料用途代码：<code>{input.document_role}</code></p><p>故事范围代码：<code>{input.story_scope}</code></p></TechnicalDetails>
                            {input.char_count !== undefined && (
                              <small>{input.char_count} 字符</small>
                            )}
                          </article>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="snapshotUnknown">
                      <b>输入未知 / 不可同输入重试</b>
                      <p>
                        此运行没有服务端冻结快照元数据。页面不会用当前项目文档冒充它当时的输入。
                      </p>
                    </div>
                  )}
                    {completedBaselineSelected &&
                      <SourceMaterialsExport context="baseline" projectId={project} runId={run} inputs={runSnapshotDocuments(runInfo)} />}
                </section>
              )}
              {reportSelectionCurrent && runInfo?.status === "completed" && (
                <section
                  className={`reviewCoverage ${modelStatus.coverage}`}
                  aria-live="polite"
                >
                  <strong>{modelStatus.label}</strong>
                  <span>{modelStatus.detail}</span>
                  {modelStatus.counts && <small>{modelStatus.counts}</small>}
                </section>
              )}
              {reportSelectionCurrent && <RunRelationsPanel key={runRelationScope} scope={runRelationScope}
                projectId={project} runId={run} onOpen={openCatalogRun} />}
              <section className="summary" aria-label="所选运行摘要">
                <div>
                  <small>项目当前活动文档（非本次冻结）</small>
                  <b>{docs.filter((row) => row.active).length}</b>
                </div>
                <div>
                  <small>抽取记录</small>
                  <b>{selectedRunResultsVerified ? records.length : "—"}</b>
                  {!selectedRunResultsVerified && <small>运行未完成，数量未核实</small>}
                </div>
                <div>
                  <small>正式一致性问题</small>
                  <b>{selectedRunResultsVerified ? issues.length : "—"}</b>
                  {!selectedRunResultsVerified && <small>运行未完成，数量未核实</small>}
                </div>
                <div>
                  <small>待澄清/开放问题</small>
                  <b>{selectedRunResultsVerified ? clarifications.length : "—"}</b>
                  {!selectedRunResultsVerified && <small>运行未完成，数量未核实</small>}
                </div>
                <div>
                  <small>已记录模型用量</small>
                  <b>{reportSelectionCurrent ? selectedRunUsage.tokens : "—"}</b>
                  <small>
                    {reportSelectionCurrent && selectedRunUsage.detail && (
                      <>
                        {selectedRunUsage.detail}
                        <br />
                      </>
                    )}
                    {reportSelectionCurrent ? selectedRunUsage.cost : "尚未核实"}
                  </small>
                  {reportSelectionCurrent && <RunModelExecutionNote
                    view={selectedRunModelExecution}
                    compact
                  />}
                </div>
              </section>
            </>}
            <section className="records">
              <details>
                <summary>查看系统实际抽取记录（{selectedRunResultsVerified ? `${records.length} 条` : "数量未核实"}）</summary>
                {selectedRunResultsVerified && records.length > 0 && (
                  <div className="recordReviewControls">
                    <div className="recordReviewFilters" role="group" aria-label="抽取记录查看范围">
                      <button
                        type="button"
                        aria-pressed={recordReviewFilter === "all"}
                        onClick={() => setRecordReviewFilters(current => {
                          if (!(runRelationScope in current)) return current;
                          const next = { ...current };
                          delete next[runRelationScope];
                          return next;
                        })}
                      >
                        全部记录
                        <small>{records.length} 条已返回</small>
                      </button>
                      <button
                        type="button"
                        aria-pressed={recordReviewFilter === "knowledge"}
                        onClick={() => setRecordReviewFilters(current =>
                          current[runRelationScope] === "knowledge"
                            ? current
                            : { ...current, [runRelationScope]: "knowledge" })}
                      >
                        角色知情
                        <small>{knowledgeRecords.length} 条已返回</small>
                      </button>
                    </div>
                    <p>
                      “角色知情”只筛选本次已返回的知识获得、知识声称和知情约束。知识获得不等于首次知道；角色自述不等于事实已证实；单一渠道结论不等于总体知情结论。
                    </p>
                  </div>
                )}
                {selectedRunResultsVerified && recordReviewFilter === "knowledge" && knowledgeRecords.length > 0 && (
                  <StoryKnowledgeQuery
                    key={runRelationScope}
                    entries={storyKnowledgeQueryEntries}
                    links={currentStoryTimeLinks}
                    unavailableCount={knowledgeRecords.length - storyKnowledgeQueryEntries.length}
                    renderSource={entry => knowledgeRecordSourceTrigger(entry.row)}
                    renderTimeEvidence={storyTimeEvidenceTrigger}
                  />
                )}
                {!selectedRunResultsVerified || records.length === 0 ? (
                  <div className="inlineEmpty">
                    {!reportSelectionCurrent ? "所选运行尚未核实，旧运行记录不会显示在这里。"
                      : selectedRunResultsVerified ? "本次已完成运行没有保存可展示的结构化记录。"
                        : "这次运行尚未完成，现有空列表不能证明没有抽取记录。完成或恢复后再核对。"}
                  </div>
                ) : visibleReviewRecords.length === 0 ? (
                  <div className="inlineEmpty">
                    已返回的记录中没有角色知情条目；这不代表角色不知情，也不代表全文没有相关内容。可切回“全部记录”继续核对。
                  </div>
                ) : (
                  <div className="recordGrid">
                    {visibleReviewRecords.map((row) => {
                      const wording = tentativeSourceWording(row, reportInputById.get(row.evidence.document_id));
                      return <div className="recordCard" key={row.id}>
                          <span>{recordKindName(row.kind)}</span>
                          <p>{summarizeRecord(row)}</p>
                          {wording && <p className="recordSourceWording"><strong>原文写法：</strong>{wording.text}（冻结 v{wording.documentVersion}；本条待核，未用于正式比较）</p>}
                          <small>
                            {row.evidence.document_name}:{row.evidence.line_start}
                            {row.evidence.line_end !== row.evidence.line_start
                              ? `–${row.evidence.line_end}`
                              : ""}
                          </small>
                          <blockquote>{row.evidence.text}</blockquote>
                          {knowledgeRecordSourceTrigger(row)}
                          <details className="developerFields">
                            <summary>查看开发者字段</summary>
                            {recordDeveloperFields(row).map(([key, value]) => (
                              <code key={key}>
                                {key} = {value}
                              </code>
                            ))}
                          </details>
                        </div>;
                    })}
                  </div>
                )}
                {reportSelectionCurrent && warnings.length > 0 && (
                  <div className="warnings">
                    <b>抽取提示</b>
                    {warnings.map((warning, index) => (
                      <p key={index}>{warning}</p>
                    ))}
                  </div>
                )}
              </details>
            </section>
            <section className="records">
              <details>
                <summary>分析诊断摘要</summary>
                {!selectedRunResultsVerified ? <div className="inlineEmpty">
                  {reportSelectionCurrent
                    ? "这次运行尚未完成，诊断数字可能只是中途状态，页面不会把缺失值显示为零。请先核对上方任务状态与失败信息。"
                    : "所选运行尚未核实，旧运行诊断不会显示在这里。"}
                </div> : <div className="recordGrid diagnosticGrid">
                  <div>
                    <span>普通正文抽取与角色审查覆盖</span>
                    <code>{modelStatus.label}</code>
                    <small>
                      {modelStatus.counts}
                      <br />
                      {modelStatus.detail}
                      <br />
                      按分块记录执行状态，不等于模型请求次数；不包含证据调查。
                    </small>
                  </div>
                  <div>
                    <span>角色审查主抽取</span>
                    <code>{characterStageStatus.label}</code>
                    <small>
                      {characterStageStatus.counts}
                      <br />
                      {characterStageStatus.detail}
                    </small>
                  </div>
                  <RepairDiagnostic status={repairStatus} />
                  <ReviewAgentDiagnostic status={reviewAgentStatus} />
                  {issueReviewDiagnostic && (
                    <IssueEvidenceReviewDiagnostic
                      status={issueReviewDiagnostic}
                    />
                  )}
                  <div>
                    <span>文档分块</span>
                    <code>
                      {diagnostics.chunking?.total_chunks || 0} 个分块
                    </code>
                    <small>
                      {diagnostics.chunking?.documents
                        ?.map(
                          (row) => `${row.document_name}: ${row.chunk_count}`,
                        )
                        .join(" · ") || "暂无诊断"}
                    </small>
                  </div>
                  <div>
                    <span>角色别名</span>
                    <code>
                      {diagnostics.aliases?.declaration_count || 0} 条声明 ·{" "}
                      {diagnostics.aliases?.trace_count || 0} 次归一化
                    </code>
                    <small>只接受显式又名/简称/化名/代号声明</small>
                  </div>
                  <div>
                    <span>候选证据检索</span>
                    <code>
                      {diagnostics.retrieval?.candidate_count || 0} 个候选 ·{" "}
                      {diagnostics.retrieval?.consumed_count || 0}{" "}
                      个被检查器消费
                    </code>
                    <small>
                      {diagnostics.retrieval?.boundary ||
                        "本地稳定哈希与实体图候选"}
                    </small>
                  </div>
                  <div>
                    <span>处理耗时</span>
                    <code>
                      总计 {diagnostics.timings?.total_ms?.toFixed(1) || "0.0"}{" "}
                      ms · 首事件{" "}
                      {diagnostics.timings?.first_progress_ms?.toFixed(1) ||
                        "0.0"}{" "}
                      ms
                    </code>
                    <small>
                      分块 {diagnostics.timings?.chunk_ms || 0} · 抽取{" "}
                      {diagnostics.timings?.extract_ms || 0} · 索引{" "}
                      {diagnostics.timings?.index_ms || 0} · 检查{" "}
                      {diagnostics.timings?.check_ms || 0} · 报告{" "}
                      {diagnostics.timings?.report_ms || 0}
                    </small>
                  </div>
                </div>}
              </details>
            </section>
            </div>
          )}
          {!routeProblem && activeView === "visual" && (
            <section className="visualization workspaceView">
              <header className="creativeVisualHeader">
                <div>
                  <p className="eyebrow">叙事轨迹</p>
                  <h1>关系与时间</h1>
                  <p>从一份已完成审查中核对物品去向、关系和时点。图与时间线是已保存记录的只读投影，不会补做审查。</p>
                </div>
                <div className={`creativeVisualRun ${visualRunReady ? "ready" : "unavailable"}`}>
                  <span>所选审查</span>
                  <b>{reportSelectionCurrent && runInfo ? reviewTimeLabel(runInfo.created_at) : "尚未选择可核实的审查"}</b>
                  <small>{reportSelectionCurrent && runInfo ? reviewStatusLabel(runInfo.status) : projectLoading ? "正在读取任务" : "关系和时点尚不可核对"}</small>
                  <button type="button" onClick={() => navigateWorkspace("audit")}>从历史任务选择审查</button>
                </div>
              </header>
              <nav className="visualTabs" aria-label="关系与时间视图">
                <button type="button" className={visualTab === "items" ? "active" : ""} aria-pressed={visualTab === "items"}
                  onClick={() => { const selection = journeyRoute(routeSearch); setVisualTab("items"); browserNavigate(`${workspacePath("visual", project || null, run || null)}${journeySearch(selection.item, selection.issue)}`); }}>物品去向</button>
                <button
                  type="button"
                  className={visualTab === "graph" ? "active" : ""}
                  aria-pressed={visualTab === "graph"}
                  disabled={!visualRunReady || visualLoading !== null}
                  onClick={() => void loadVisualization("graph")}
                >
                  {visualLoading === "graph" ? "正在加载关系图…" : currentGraph ? "查看关系图" : "加载关系图"}
                </button>
                <button
                  type="button"
                  className={visualTab === "timeline" ? "active" : ""}
                  aria-pressed={visualTab === "timeline"}
                  disabled={!visualRunReady || visualLoading !== null}
                  onClick={() => void loadVisualization("timeline")}
                >
                  {visualLoading === "timeline" ? "正在加载时间线…" : currentTimeline ? "查看时间线" : "加载时间线"}
                </button>
              </nav>
              <p className="creativeVisualBoundary">物品记录按原核对状态读取；关系图和时间线只有在你主动加载时才读取对应投影。位置、相邻与画布距离都不能单独证明剧情先后或关系强弱。</p>
              {visualTab === "items" ? <Suspense fallback={<p role="status">正在打开物品历程…</p>}>
                <ItemJourney key={`${project}:${run}`} projectId={project} runId={run} createdAt={runInfo?.created_at}
                  status={!projectLoading && runInfo?.id === run && runInfo.project_id === project ? runInfo.status : undefined}
                  search={routeSearch} refreshKey={docs} onChooseRun={() => navigateWorkspace("audit")}
                  onRouteChange={(search, replace) => browserNavigate(`${workspacePath("visual", project, run)}${search}`, { replace })} />
              </Suspense> : visualTab === "graph" && visualLoading === "graph" ? <div className="visualEmpty" role="status">正在读取这份审查的关系投影…</div>
                : visualTab === "timeline" && visualLoading === "timeline" ? <div className="visualEmpty" role="status">正在读取这份审查的时间投影…</div>
                : visualError?.kind === visualTab ? <div className="visualFailure" role="alert">
                  <p>{visualError.message}</p>
                  <button type="button" disabled={!visualRunReady || visualLoading !== null} onClick={() => void loadVisualization(visualTab)}>重新加载{visualTab === "graph" ? "关系图" : "时间线"}</button>
                </div>
                : visualTab === "graph" && currentGraph ? (
                <Suspense
                  fallback={
                    <div className="visualEmpty">正在加载关系图组件…</div>
                  }
                >
                  <RelationGraph data={currentGraph} focusedIssueId={focusedIssue} />
                </Suspense>
              ) : visualTab === "timeline" && currentTimeline ? (
                <NarrativeTimeline
                  data={currentTimeline}
                  focusedIssueId={focusedIssue}
                />
              ) : (
                <div className="visualEmpty">
                  {!visualRunReady
                    ? "请先选择一份已完成审查。失败、取消、进行中或尚未核实的任务不会在这里显示成空关系或空时间线。"
                    : visualTab === "graph"
                      ? "关系图尚未加载。需要时点击“加载关系图”；进入页面或切换主题不会自动请求。"
                      : "时间线尚未加载。需要时点击“加载时间线”；进入页面或切换主题不会自动请求。"}
                </div>
              )}
            </section>
          )}
          {!routeProblem && activeView === "characters" && (
            <Suspense
              fallback={
                <section className="characterWorkspace workspaceView" aria-busy="true">
                  <p>正在打开角色档案…</p>
                </section>
              }
            >
              <CharacterWorkspace
                projectId={project}
                onOpenActiveBaseline={activeBaseline ? () => browserNavigate(workspacePath("audit", project, activeBaseline.id)) : undefined}
                onOpenRun={(id) => browserNavigate(workspacePath("audit", project, id))}
                documentCount={activeDocuments.length}
                completedRunCount={runs.filter((row) => row.status === "completed").length}
                projectLoading={projectLoading}
                baselineContextReady={
                  guidedState.baseline.length > 0 &&
                  guidedState.unresolvedBaseline.length === 0
                }
                baselineContextDetail={
                  guidedState.baseline.length === 0
                    ? "当前没有可作为角色基线的世界观、角色档案或已发布历史章节。参考材料和草稿不会自动提升为正式依据。"
                    : `还有 ${guidedState.unresolvedBaseline.length} 份正式资料未人工确认。角色审查不会绕过这些上下文。`
                }
                routeSearch={routeSearch}
                onRouteChange={(search, replace) =>
                  browserNavigate(
                    `${workspacePath("characters", project)}${search}`,
                    { replace },
                  )
                }
                onNavigateWorkspace={navigateWorkspace}
                onOpenProjectCenter={() => browserNavigate("/app")}
              />
            </Suspense>
          )}
          {!routeProblem && activeView === "revision" && (
            <Suspense fallback={<section className="revisionReview workspaceView" aria-busy="true"><p>正在打开修订工作区…</p></section>}>
              <RevisionReview
                characterReview={providerConnection.characterReview}
                key={`${project}:${run}`}
                projectId={project}
                projectName={selectedProject?.name || ""}
                baselineRun={runInfo}
                recheckRun={revisionRecheckRun}
                documents={docs}
                baselineIssues={issues}
                routeSearch={routeSearch}
                onRouteChange={(search, replace) =>
                  browserNavigate(
                    `${workspacePath("revision", project, run)}${search}`,
                    { replace },
                  )
                }
                onDocumentsChanged={() => loadProject(project, false, run)}
                onContextSaved={applyNarrativeContext}
                onOpenProvider={() => navigateWorkspace("provider")}
              />
            </Suspense>
          )}
          {!routeProblem && activeView === "report" && (
            <>
              <div className="reportHelpHeading" id="report-coverage" tabIndex={-1}>
                <div className="creativeReportTitle">
                  <p className="eyebrow">本次冻结审查</p>
                  <h1>审查报告</h1>
                  <p>先确认审查用稿与覆盖边界，再逐条对照分析时原文。</p>
                </div>
                <div className="creativeReportHelpActions">
                  <button className="userGuideTrigger" type="button" onClick={(event) => openUserGuide("report", event.currentTarget)}>阅读报告帮助</button>
                  <button className="userGuideTrigger" type="button" onClick={(event) => openUserGuide("coverage", event.currentTarget)}>理解覆盖范围</button>
                  {sampleGuideAvailable && <button className="userGuideTrigger" type="button" onClick={() => navigateWorkspace("projects")}>查看样例步骤与修订稿</button>}
                </div>
              </div>
              <div className="storyReportSummary" aria-label="本次报告摘要">
                <span><small>任务状态</small><b>{reportSelectionCurrent && runInfo ? reviewStatusLabel(runInfo.status) : projectLoading ? "正在读取" : "尚未核实"}</b></span>
                <span><small>正式问题</small><b>{reportIssueCountLabel}</b></span>
                <span><small>待复核线索</small><b>{pendingClueCountLabel}</b></span>
                <span className="reportUsageStat"><small>模型用量</small><b>{reportSelectionCurrent ? selectedRunUsage.tokens : "—"}</b><small>{reportSelectionCurrent ? selectedRunUsage.cost : "尚未核实"}</small></span>
                <div className="reportRecordsAction">
                  <button type="button" onClick={() => navigateWorkspace("audit")}>查看任务与记录</button>
                  {selectedRunResultsVerified && (
                    <small>在任务页展开“查看系统实际抽取记录”，可筛选角色知情。</small>
                  )}
                </div>
              </div>
              {reportSelectionCurrent && runInfo && (
                <section
                  className={`reviewCoverage ${runInfo.review_batch?.no_formal_context_expected ? "limited" : modelStatus.coverage}${runInfo.status === "failed" ? " failed" : ""}`}
                  aria-label="本次审查范围"
                >
                  <strong>{runInfo.review_batch?.mode === "draft_review"
                    ? runInfo.review_batch.no_formal_context_expected ? "仅新稿自检" : "新稿审查"
                    : "本次审查范围"}</strong>
                  {selectedRunHasUnparsedInput && <div className="reviewCoverageCharacterGroup reportModelExecution" data-coverage="partial">
                    <b>{runInfo.status === "failed" ? "未能审查目标文稿" : "范围不完整：有冻结文稿未参与"}</b>
                    <span>下方标出的文稿仍保留当次冻结版本。请把对应 JSON 指令项改成文本，再用修订稿发起新审查。</span>
                  </div>}
                  {runInfo.status === "completed" && <div className="reviewCoverageCharacterGroup reportModelExecution" data-coverage={reportModelExecution.coverage}>
                    <b>{reportModelExecution.label}</b>
                    <span>{reportModelExecution.detail}</span>
                    <span>这里仅说明普通正文抽取，不包含证据调查或角色审查。</span>
                    {!selectedRunHasUnparsedInput && reportExtractionScope && <span>{reportExtractionScope}</span>}
                  </div>}
                  <div className="reportFrozenInputs">
                    {reportFrozenInputsVerified ? <details open={reportFrozenInputs.length <= 3 || selectedRunHasUnparsedInput}>
                      <summary>本次冻结用稿（{reportFrozenInputs.length} 份）</summary>
                      <ul>
                        {reportFrozenInputs.map((input, index) => <li key={`${input.document_id}:${input.ordinal ?? index}`}>
                          <span>{input.batch_role === "target" ? "待审稿" : input.batch_role === "background" ? "正式背景" : "本次冻结资料"}</span>
                          <b>{input.document_name}</b>
                          <small>v{input.document_version}</small>
                          {unparsedJsonDirectiveItem(input) !== undefined &&
                            <span className="reportFrozenInputWarning">未参与本次审查：JSON 指令数组第 {unparsedJsonDirectiveItem(input)} 项应是文本。</span>}
                        </li>)}
                      </ul>
                    </details> : <p>冻结用稿明细暂不可核对；页面不会用当前项目文稿补齐这份历史报告。</p>}
                  </div>
                  {runInfo.review_batch?.mode === "draft_review" && (
                    <span>
                      {Array.isArray(runInfo.review_batch.target_document_ids) && Array.isArray(runInfo.review_batch.background_document_ids)
                        ? `本次运行冻结 ${runInfo.review_batch.target_document_ids.length} 份目标章节、${runInfo.review_batch.background_document_ids.length} 份正式背景。`
                        : "缺少完整的冻结文档清单。"}
                      {runInfo.review_batch.no_formal_context_expected && " 没有正式背景时不能据零问题断言角色 OOC 已通过。"}
                    </span>
                  )}
                  <span>{modelStatus.choice}</span>
                  {runInfo.status === "completed" && <>
                    <div className="reviewCoverageCharacterGroup">
                      <b>角色设定判断</b>
                      <span>{modelStatus.assessment.detail}</span>
                      <span>
                        {characterStageStatus.label}。
                        {characterStageStatus.coverage === "partial" && runInfo.review_batch?.character_review_enabled !== false && characterStageStatus.detail}
                      </span>
                    </div>
                    {canOpenObservationSection && <div className="reviewCoverageCharacterGroup">
                      <b>角色行为记录</b>
                      <span>记录到行为或关联到设定，都不代表已判断一致或冲突。</span>
                      <button className="reviewCoverageObservationLink" type="button" aria-controls={OBSERVATION_SECTION_ID} onClick={() => {
                        const section = document.getElementById(OBSERVATION_SECTION_ID);
                        revealWorkbenchTarget(section);
                        section?.focus({ preventScroll: true });
                      }}>查看角色行为与原文</button>
                    </div>}
                  </>}
                </section>
              )}
              <nav className="creativeReportJumpLinks" aria-label="报告结果分层">
                <a href="#report-formal-issues"><span>需要处理</span><b>正式问题 {reportIssueCountLabel}</b></a>
                <a href="#report-pending"><span>需要复核</span><b>问题线索 {pendingClueCountLabel}</b></a>
                <a href="#report-questions"><span>需要补充</span><b>作者确认 {reportSelectionCurrent && runInfo?.status === "completed" ? clarifications.length : "—"}</b></a>
              </nav>
              {reportSelectionCurrent && <RunRelationsPanel key={runRelationScope} scope={runRelationScope}
                projectId={project} runId={run} onOpen={openCatalogRun} />}
              {reportChapters.length >= 2 ? <section className="reportChapterFilter" aria-label="按章节核对报告">
                <label>
                  <span>涉及章节</span>
                  <select value={chapterFilter} aria-label="涉及章节" onChange={event => {
                    const next = reportChapterFilter(event.target.value, chapterTargetIds);
                    setChapterSelection({ scope: chapterScope, filter: next });
                    setReadingClue(null);
                    setEvidenceReaderSelection(null);
                  }}>
                    <option value="all">全部章节</option>
                    {reportChapters.map((chapter, index) => <option key={chapter.id} value={`chapter:${chapter.id}`}>
                      {chapter.name} · v{chapter.version}{reportChapters.some(other => other.id !== chapter.id &&
                        other.name === chapter.name && other.version === chapter.version) ? `（第 ${index + 1} 份）` : ""}
                    </option>)}
                    <option value="unlocated">未能定位到章节</option>
                  </select>
                </label>
                <p>按本次冻结的章节及核实过的出处筛选。跨章结果可在各涉及章查看；“全部章节”也包含未能定位的条目。摘要、下载和辅助记录仍属于整份报告。</p>
                {chapterFilterActive && <p className="reportChapterStatus" role="status" aria-atomic="true">
                  当前显示 {visibleIssues.length} 项正式问题；{visiblePendingClueCount === null ? "待复核线索数量尚未确定。" : `已加载的待复核线索中有 ${visiblePendingClueCount} 条符合章节筛选。`}
                </p>}
              </section> : chapterFilterUnavailable && <p className="reportChapterUnavailable">
                这份报告没有可核对的多章冻结清单，仍可查看整份报告。不会改用当前文稿来推断章节。
              </p>}
              {!projectLoading && runInfo?.project_id === project && runInfo.id === run && <MaterialImpactPanel key={`${project}:${run}`} projectId={project} runId={run} refreshKey={docs} compactUnchanged />}
              <section className="issues storyReportIssues" id="report-formal-issues" tabIndex={-1}>
                {issues.length > 0 && !feedbackReadReady && <div className="feedbackReadNotice">
                  <p id="feedback-read-status" role="status">
                    {feedbackReadPhase === "unavailable" ? "反馈暂不可读。仍可核对本次原文；反馈状态筛选、备注与提交暂不可用。" :
                      feedbackReadPhase === "retrying" ? "正在重试读取反馈，仍可核对本次原文。" :
                      "反馈状态尚未核实；反馈筛选、备注与提交暂不可用。"}
                  </p>
                  {(feedbackReadPhase === "unavailable" || feedbackReadPhase === "retrying") &&
                    <button type="button" disabled={feedbackReadPhase === "retrying"} aria-describedby="feedback-read-status"
                      onClick={() => void retryFeedbackRead()}>重试读取反馈</button>}
                </div>}
                {runInfo?.status === "completed" && issues.length > 0 && feedbackReadReady && <DraftNotice
                  status={notesDraftStatus} restored={notesRestored} kind="备注"
                  hasDraft={Object.values(notes).some((text) => text.length > 0)}
                  onDiscard={discardNotes} enabled={identity.mode === "required"}
                />}
                <div className="sectionHead">
                  <div>
                    <p className="eyebrow">对照原文逐条核对</p>
                    <h2>
                      正式一致性问题 <em>{visibleIssueCountLabel}</em>
                    </h2>
                  </div>
                  <div className="reportFilters" aria-label="报告筛选">
                    {runInfo?.status === "completed" && (
                      <button
                        className="revisionEntry reportExportButton"
                        type="button"
                        aria-describedby="report-export-source-note"
                        disabled={exportPending}
                        onClick={exportMarkdownReport}
                      >
                        {exportPending ? "正在准备下载…" : "下载审查报告"}
                      </button>
                    )}
                    {runInfo?.status === "completed" && runSnapshotDocuments(runInfo).length > 0 && (
                      <a
                        className="revisionEntry"
                        href={`${workspacePath("revision", project, run)}${revisionSearch({
                          step: "review",
                          issueId: reportRevisionIssueId,
                          documentId: null,
                          recheckRunId: null,
                          outcome: "all",
                          generateGraph: false,
                          generateTimeline: false,
                          page: 1,
                        })}`}
                      >
                        修订并复检
                      </a>
                    )}
                    <label>
                      <span>问题类别</span>
                      <select
                        value={filter}
                        onChange={(event) =>
                          updateReportRoute(
                            { category: event.target.value, issueId: null },
                            true,
                          )
                        }
                      >
                        <option value="all">全部类别</option>
                        {Object.entries(categoryNames).map(([key, value]) => (
                          <option key={key} value={key}>{value}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      <span>反馈状态</span>
                      <select
                        value={issueStatusFilter}
                        disabled={!feedbackReadReady}
                        aria-describedby={issues.length > 0 && !feedbackReadReady ? "feedback-read-status" : undefined}
                        onChange={(event) =>
                          updateReportRoute(
                            {
                              status: event.target.value as IssueStatusFilter,
                              issueId: null,
                            },
                            true,
                          )
                        }
                      >
                        <option value="all">全部状态</option>
                        <option value="unreviewed">未反馈</option>
                        <option value="accepted">已接受</option>
                        <option value="false_positive">误报</option>
                        <option value="resolved">已解决</option>
                      </select>
                    </label>
                    {exportStatus && (
                      <span className="reportExportStatus" role="status">
                        {exportStatus}
                      </span>
                    )}
                  </div>
                </div>
                {runInfo?.status === "completed" && <p className="hint reportExportNote" id="report-export-source-note">
                  导出沿用这次审查引用的原文，逐条标注冻结版本、行号和来源核对情况；来源缺失或无法核实会另作提示，不会换成当前新版。
                  {runSnapshotDocuments(runInfo).length > 0 && "修改稿件后，可从“修订并复检”继续。"}
                </p>}
                {!projectLoading && runInfo?.status === "completed" && runInfo.id === run && runInfo.project_id === project && <>
                  <SourceMaterialsExport projectId={project} runId={run} inputs={runSnapshotDocuments(runInfo)} />
                  <RevisionPacketExport userId={identity.user.id} workspaceId={identity.workspace.id} projectId={project} runId={run}
                    issues={issues.map(issue => ({ id: issue.id, title: issue.title, categoryLabel: issueCategoryLabel(issue) }))}
                    inputs={runSnapshotDocuments(runInfo)} />
                </>}
                <p className="formalIssueIntro">
                  查看角色问题时，请对照既有设定和新稿原文。即使只发生一次，证据完整且明确违背设定的行为也可以列为正式问题。仍有歧义的线索单列在待复核区。
                </p>
                {chapterFilterActive && visibleIssues.length === 0 && !busy ? (
                  <div className="empty">当前章节筛选没有可展示的正式问题，不代表审查通过。可调整筛选；要单独核对章节正文，可在“导出本次资料”中勾选对应冻结版本。</div>
                ) : issues.length === 0 && !busy && (
                  <div className="empty">
                    {reportFormalIssueEmptyText || "选择项目运行，或从历史任务恢复报告。"}
                  </div>
                )}
                {!chapterFilterActive && issues.length > 0 && visibleIssues.length === 0 && (
                  <div className="empty">
                    {feedbackReadReady ? "当前类别与反馈状态下没有问题，请调整筛选条件。" : "当前类别没有可展示的问题；反馈状态筛选暂不可用。"}
                  </div>
                )}
                {visibleIssues.length > 1 && <label className="storyIssuePicker">当前问题
                  <select value={currentReportIssueId}
                    onChange={event => updateReportRoute({ issueId: event.target.value })}>
                    {visibleIssues.map((issue, index) => <option key={issue.id} value={issue.id}>{index + 1}. {issue.title}</option>)}
                  </select>
                </label>}
                {visibleIssues.map((issue, index) => {
                  const evidenceReview = describeIssueEvidenceReview(
                    issue.metadata,
                    documentNames,
                  );
                  return (
                    <article
                      id={`issue-${issue.id}`}
                      key={issue.id}
                      tabIndex={-1}
                      hidden={issue.id !== currentReportIssueId}
                      className={`storyCurrentIssue ${focusedIssue === issue.id ? "focusedIssue" : ""}`}
                    >
                      <div className="rank">
                        {String(index + 1).padStart(2, "0")}
                      </div>
                      <div className="storyIssueBrief">
                        <p className="tag">
                          {issueCategoryLabel(issue)} ·{" "}
                          {issueSeverityLabel(issue.severity)} ·{" "}
                          {(issue.confidence * 100).toFixed(0)}%
                        </p>
                        <h3>{issue.title}</h3>
                        {issue.category === "item_ownership" && <button type="button" onClick={() => browserNavigate(`${workspacePath("visual", project, run)}${journeySearch(null, issue.id)}`)}>查看相关物品去向</button>}
                        <button
                          className="issuePermalink"
                          type="button"
                          aria-pressed={focusedIssue === issue.id}
                          onClick={() => updateReportRoute({ issueId: issue.id })}
                        >
                          {focusedIssue === issue.id ? "已定位此问题" : "定位此问题"}
                        </button>
                        <a
                          className="issueRevisionLink"
                          href={`${workspacePath("revision", project, run)}${revisionSearch({
                            step: "review",
                            issueId: issue.id,
                            documentId: null,
                            recheckRunId: null,
                            outcome: "all",
                            generateGraph: false,
                            generateTimeline: false,
                            page: 1,
                          })}`}
                        >
                          修订此问题
                        </a>
                        <p>{issue.explanation}</p>
                        <div className="storyIssueSources" aria-label="问题引用出处">
                          {issue.evidence.map((evidence, index) => (
                            <div key={index}>
                              <b>
                                依据 {index + 1} · {evidence.document_name}
                              </b>
                              <span>第 {evidence.line_start}{evidence.line_end === evidence.line_start ? "" : `–${evidence.line_end}`} 行</span>
                              <button className="evidenceReaderTrigger" type="button" onClick={(event) => openEvidenceReader("issue", issue.id, index, evidence, event.currentTarget)}>
                                查看分析时原文
                              </button>
                            </div>
                          ))}
                        </div>
                        <details className="storyReportExcerpts">
                          <summary>展开报告保留的原文摘录（{issue.evidence.length} 处）</summary>
                          <div className="evidence">
                            {issue.evidence.map((evidence, index) => (
                              <blockquote key={index}>
                                <b>{evidence.document_name}:{evidence.line_start}</b>
                                {evidence.text}
                              </blockquote>
                            ))}
                          </div>
                        </details>
                        <p className="suggestion">建议：{issue.suggestion}</p>
                        {evidenceReview && (
                          <IssueEvidenceReview review={evidenceReview} />
                        )}
                      </div>
                      {visitedEvidenceIssues.includes(`${run}:${issue.id}`) && !projectLoading && runInfo?.id === run && runInfo.project_id === project && runInfo.status === "completed" && <EvidenceWorkspace
                        projectId={project} runId={run} kind="issue" itemId={issue.id} evidence={issue.evidence}
                        onOpen={(index, trigger) => openEvidenceReader("issue", issue.id, index, issue.evidence[index], trigger)} />}
                      <div className="storyIssueFeedback" aria-label={`问题反馈：${issue.title}`}>
                        <div className="feedbackState">
                          当前反馈：
                          {!feedbackReadReady ? "暂不可核实" : feedbacks[issue.id]
                            ? feedbackNames[feedbacks[issue.id]!.label] ||
                              feedbacks[issue.id]!.label
                            : "未反馈"}
                          {feedbackPending[issue.id] ? " · 提交中…" : ""}
                        </div>
                        <input
                          className="note"
                          aria-label={`问题备注：${issue.title}`}
                          value={notes[issue.id] || ""}
                          disabled={feedbackPending[issue.id] || !feedbackReadReady}
                          onClick={(event) => event.stopPropagation()}
                          onChange={(event) => editNote(issue.id, event.target.value)}
                          placeholder="可选备注（会进入审计历史）"
                        />
                        <div className="feedback">
                          {Object.entries(feedbackNames).map(
                            ([label, title]) => (
                              <button
                                key={label}
                                disabled={
                                  feedbackPending[issue.id] ||
                                  !feedbackReadReady ||
                                  (feedbacks[issue.id]?.label === label &&
                                    (feedbacks[issue.id]?.comment || "") ===
                                      (notes[issue.id] || ""))
                                }
                                onClick={(event) => {
                                  event.stopPropagation();
                                  void submitFeedback(issue.id, label);
                                }}
                              >
                                {title}
                              </button>
                            ),
                          )}
                        </div>
                      </div>
                    </article>
                  );
                })}
              </section>
              <section
                className="provisionalClues workspaceView" id="report-pending" tabIndex={-1}
                aria-labelledby="provisional-clues-title"
                aria-busy={
                  (provisionalClues.status === "loading" && provisionalClues.runId === run) ||
                  (reviewClues.status === "loading" && reviewClues.runId === run)
                }
              >
                <div className="sectionHead">
                  <div>
                    <p className="eyebrow">尚不能定为冲突</p>
                    <h2 id="provisional-clues-title">
                      待复核线索 <em>{chapterFilterActive ? visiblePendingClueCount ?? "—" : pendingClueCountLabel}</em>
                    </h2>
                  </div>
                </div>
                <p className="provisionalClueIntro">
                  这里收录尚不能定为冲突的角色审查线索，以及未通过完整校验的模型提案。请对照原文复核；两类都不计入正式问题数、反馈或导出。
                </p>
                {!chapterFilterActive && <p className="srOnly" role="status" aria-atomic="true">
                  {currentPendingClueCount !== null
                    ? currentPendingCluesTruncated
                      ? `待复核线索已展示 ${currentPendingClueCount} 条，实际更多：角色审查线索${reviewClues.truncated ? "至少" : ""}${currentReviewClueCount} 条，模型提案${provisionalClues.truncated ? "至少" : ""}${currentProvisionalClueCount} 条。`
                      : `待复核线索共 ${currentPendingClueCount} 条：角色审查线索 ${currentReviewClueCount} 条，模型提案 ${currentProvisionalClueCount} 条。`
                    : (reviewClues.status === "error" && reviewClues.runId === run) ||
                      (provisionalClues.status === "error" && provisionalClues.runId === run)
                      ? "部分待复核线索读取失败，请在对应分组重试。"
                      : runInfo?.status === "completed"
                        ? "正在读取待复核线索。"
                        : "分析完成后可读取待复核线索。"}
                </p>}
                <section className="pendingClueGroup" aria-labelledby="review-clue-group-title">
                  <h3 id="review-clue-group-title">角色审查线索 <em>{chapterFilterActive ? currentReviewClueCount === null ? "—" : visibleReviewClues.length : reviewClueCountLabel}</em></h3>
                  <p>已定位既有设定与当前新稿，但单次反向行为或判断依据不足，仍需结合上下文确认。</p>
                  {reviewClues.status === "loading" && reviewClues.runId === run ? (
                    <p className="provisionalClueNotice">正在读取角色审查线索…</p>
                  ) : reviewClues.status === "error" && reviewClues.runId === run ? (
                    <div className="provisionalClueError">
                      <p>角色审查线索读取失败，当前无法确认数量。正式一致性问题仍可查看。</p>
                      <button type="button" onClick={() => void loadReviewClues(run, viewEpochRef.current)}>重试读取角色审查线索</button>
                    </div>
                  ) : reviewClues.status === "ready" && reviewClues.runId === run ? (
                    <>
                      {reviewClues.unavailable_count > 0 && (
                        <p className="provisionalClueNotice" role="alert">
                          {reviewClues.unavailable_count} 条历史线索证据不足，无法展示；建议重新分析。它们未计入正式问题或上方可展示线索数量。
                        </p>
                      )}
                      {reviewClues.scan_limited && (
                        <p className="provisionalClueNotice" role="alert">
                          历史线索超过单页安全扫描上限，后续条目尚未核对；当前数量只是已核对部分，建议重新分析。
                        </p>
                      )}
                      {visibleReviewClues.length === 0 ? (
                        <p className="provisionalClueNotice">{chapterFilterActive ? "已加载的角色审查线索没有符合当前筛选的条目；这不代表审查通过。" : "本次没有可展示的角色审查线索；这不代表角色审查已完整通过。"}</p>
                      ) : (
                        <ol className="provisionalClueList reviewClueList">
                          {visibleReviewClues.map((clue) => (
                            <li key={clue.id}>
                              <div className="provisionalClueMeta">
                                <span>{reviewClueOutcomeLabel(clue.metadata)}</span>
                                <span>{clue.isSituationalPattern ? "情境行为待核对" : "角色设定 / 表现"}</span>
                              </div>
                              <h4>{clue.title}</h4>
                              <p>{clue.explanation}</p>
                              <div className="reviewClueEvidence">
                                {clue.evidence.map((evidence, evidenceIndex) => (
                                  <blockquote key={`${evidence.document_id}:${evidence.line_start}:${evidenceIndex}`}>
                                    <b>{evidenceIndex === 0 ? "既有设定" : evidenceIndex === 1 ? "当前新稿" : "补充证据"} · {evidence.document_name} · 第 {evidence.line_start}{evidence.line_end === evidence.line_start ? "" : `–${evidence.line_end}`} 行</b>
                                    <span>{evidence.text}</span>
                                    <button className="evidenceReaderTrigger" type="button" onClick={(event) => openEvidenceReader("review_clue", clue.id, evidenceIndex, evidence, event.currentTarget)}>
                                      查看分析时原文
                                    </button>
                                  </blockquote>
                                ))}
                              </div>
                              <button type="button" className="storyClueReaderToggle" aria-expanded={readingClue === `${run}:${clue.id}`}
                                onClick={() => setReadingClue(current => current === `${run}:${clue.id}` ? null : `${run}:${clue.id}`)}>
                                {readingClue === `${run}:${clue.id}` ? "收起原文工作区" : "在工作台对照原文"}
                              </button>
                              {readingClue === `${run}:${clue.id}` && !projectLoading && runInfo?.id === run && runInfo.project_id === project && runInfo.status === "completed" && <EvidenceWorkspace
                                key={`${run}:${clue.id}`} projectId={project} runId={run} kind="review_clue" itemId={clue.id} evidence={clue.evidence}
                                onOpen={(index, trigger) => openEvidenceReader("review_clue", clue.id, index, clue.evidence[index], trigger)} />}
                              {clue.material_review && <MaterialReviewDetails review={clue.material_review} evidence={clue.evidence}
                                onOpen={(kind, index, span, trigger) => openEvidenceReader(kind, clue.id, index, span, trigger)} />}
                            </li>
                          ))}
                        </ol>
                      )}
                      {reviewClues.truncated && (
                        <p className="provisionalClueNotice">{chapterFilterActive ? "报告仅加载了前 64 条角色审查线索；章节筛选不包含其余线索。" : "角色审查线索超过展示上限，本页仅显示前 64 条。"}</p>
                      )}
                    </>
                  ) : (
                    <p className="provisionalClueNotice">{runInfo?.status === "completed" ? "角色审查线索尚未加载。" : "完成一次分析后，可查看角色审查线索。"}</p>
                  )}
                </section>
                <section className="pendingClueGroup" aria-labelledby="model-proposal-group-title">
                  <h3 id="model-proposal-group-title">模型提案（未验证） <em>{chapterFilterActive ? currentProvisionalClueCount === null ? "—" : visibleProvisionalClues.length : provisionalClueCountLabel}</em></h3>
                  <p>模型输出未通过完整校验；这里仅提供一侧原文定位，尚未确认角色事实或冲突。</p>
                  {provisionalClues.status === "loading" && provisionalClues.runId === run ? (
                    <p className="provisionalClueNotice">正在读取模型提案…</p>
                  ) : provisionalClues.status === "error" && provisionalClues.runId === run ? (
                    <div className="provisionalClueError">
                      <p>模型提案读取失败，当前无法确认本次是否有提案。正式一致性问题仍可查看。</p>
                      <button type="button" onClick={() => void loadProvisionalClues(run, viewEpochRef.current)}>重试读取模型提案</button>
                    </div>
                  ) : provisionalClues.status === "ready" && provisionalClues.runId === run ? (
                    <>
                      {visibleProvisionalClues.length === 0 ? (
                        <p className="provisionalClueNotice">{chapterFilterActive ? "已加载的模型提案没有符合当前筛选的条目；这不代表审查通过。" : "本次没有可安全定位的模型提案；这不代表角色审查已完整通过。"}</p>
                      ) : (
                        <ol className="provisionalClueList">
                          {visibleProvisionalClues.map((clue) => (
                            <li key={clue.id}>
                              <div className="provisionalClueMeta">
                                <span>待人工核对</span>
                                <span>角色：{clue.character}</span>
                                <span>{provisionalClueDimensionLabel(clue.dimension)}</span>
                              </div>
                              <h4><small>模型提案（未验证）</small>{clue.proposed_statement}</h4>
                              <p>待复核原因：同批模型输出未通过完整校验。本条只保留原文定位与模型提案，尚未验证为角色事实或冲突。</p>
                              <blockquote>
                                <b>冻结原文 · {clue.document_name} v{clue.document_version} · 第 {clue.line_start}{clue.line_end === clue.line_start ? "" : `–${clue.line_end}`} 行</b>
                                <span>{clue.evidence}</span>
                                <button className="evidenceReaderTrigger" type="button" onClick={(event) => openEvidenceReader("provisional_clue", clue.id, 0, {
                                  document_id: clue.document_id, document_name: clue.document_name,
                                  line_start: clue.line_start, line_end: clue.line_end, text: clue.evidence,
                                }, event.currentTarget, clue.document_version)}>
                                  查看分析时原文
                                </button>
                              </blockquote>
                            </li>
                          ))}
                        </ol>
                      )}
                      {provisionalClues.truncated && (
                        <p className="provisionalClueNotice">{chapterFilterActive ? "报告仅加载了前 64 条模型提案；章节筛选不包含其余提案。" : "模型提案超过展示上限，本页仅显示前 64 条。"}</p>
                      )}
                    </>
                  ) : (
                    <p className="provisionalClueNotice">
                      {runInfo?.status === "completed"
                        ? "模型提案尚未加载。"
                        : runInfo && ["queued", "running"].includes(runInfo.status)
                          ? "本次运行尚未完成，模型提案暂不可用。"
                          : runInfo
                            ? "本次运行未成功完成，模型提案不可用。"
                          : "完成一次分析后，这里会显示模型提案。"}
                    </p>
                  )}
                </section>
              </section>
              <section className="clarifications workspaceView" id="report-questions" tabIndex={-1}>
                <div className="sectionHead">
                  <div>
                    <p className="eyebrow">REVIEW QUESTIONS</p>
                    <h2>
                      需要作者确认 <em>{clarifications.length}</em>
                    </h2>
                  </div>
                </div>
                {clarifications.length === 0 && !busy && (
                  <div className="empty">
                    {runInfo?.status === "completed"
                      ? "本次没有列出需要作者补充的疑问。"
                      : "完成或恢复一次分析后，这里会单独显示待澄清项。"}
                  </div>
                )}
                {clarifications.map((item, index) => (
                  <article key={item.id}>
                    <div className="rank">
                      {String(index + 1).padStart(2, "0")}
                    </div>
                    <div>
                      <p className="tag">
                        {clarificationKindName(item.kind)}
                        {item.category
                          ? ` · ${clarificationCategoryNames[item.category] || item.category}`
                          : ""}
                      </p>
                      <h3>{item.text}</h3>
                      <p>
                        {modalityNames[item.modality] || item.modality} ·{" "}
                        {sourceNames[item.source_scope] || item.source_scope} ·{" "}
                        {certaintyNames[item.certainty] || item.certainty}
                      </p>
                      <div className="evidence">
                        <blockquote>
                          <b>
                            {item.evidence.document_name}:
                            {item.evidence.line_start}
                            {item.evidence.line_end !== item.evidence.line_start
                              ? `–${item.evidence.line_end}`
                              : ""}
                          </b>
                          {item.evidence.text}
                          {clarificationSourceTrigger(item)}
                        </blockquote>
                      </div>
                    </div>
                  </article>
                ))}
              </section>
              {reviewClues.status === "ready" && reviewClues.runId === run && reviewClues.habit_scope_notes?.length ? (
                <section className="habitScopeNotes workspaceView" aria-labelledby="habit-scope-title">
                  <div className="sectionHead"><h2 id="habit-scope-title">习惯的适用情境</h2></div>
                  <p className="provisionalClueIntro">以下说明仅涉及所引段落，不计入正式问题或待复核线索。</p>
                  <ul className="provisionalClueList">
                    {reviewClues.habit_scope_notes.map(note => (
                      <li key={note.id}>
                        <h3>{note.character} · 这次动作不在习惯的适用情境内</h3>
                        <p>已确认的适用情境：{note.conditions.join("、")}。</p>
                        <p>新稿写的是“{note.action}”，其中“{note.purpose}”交代了这次动作的用途。</p>
                        <div className="reviewClueEvidence">
                          {note.evidence.map((span, index) => (
                            <blockquote key={index}>
                              <b>{index === 0 ? "已确认设定" : "本段新稿"} · {span.document_name} · 第 {span.line_start}{span.line_end !== span.line_start && `–${span.line_end}`} 行</b>
                              <span>{span.text}</span>
                              <button type="button" className="evidenceReaderTrigger" onClick={event => openEvidenceReader("habit_scope", note.id, index, span, event.currentTarget)}>查看分析时原文</button>
                            </blockquote>
                          ))}
                        </div>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              <CharacterObservationsPanel
                identity={identity}
                projectId={project}
                runId={run}
                runStatus={runInfo?.status || ""}
                enabled={reportSelectionCurrent}
              />
            </>
          )}
        </div>

        {activeView === "check" && (
          <ReviewPreparationRail
            projectId={project}
            runId={run}
            projectLoading={projectLoading}
            routeBlocked={Boolean(routeProblem)}
            run={runInfo}
            progress={progress}
            message={message}
            canRetry={Boolean(runInfo && retryState(runInfo).allowed)}
            retryLabel={runInfo ? retryState(runInfo).label : "缺少冻结输入，暂不能重新审查"}
            retryIncludesCharacterReview={Boolean(runInfo?.review_batch?.character_review_enabled)}
            onCancel={cancel}
            onRetry={retry}
            onOpenAudit={() => navigateWorkspace("audit")}
            onOpenReport={() => navigateWorkspace("report")}
          />
        )}
        {activeView !== "check" && activeView !== "characters" && activeView !== "projects" && activeView !== "revision" && activeView !== "diff" && activeView !== "audit" && activeView !== "visual" && (
        <aside className="resultRail" aria-label="运行与冲突报告">
          <div className="resultRailHead">
            <div>
              <p className="eyebrow">本次审查</p>
              <h2>冲突审查报告</h2>
            </div>
            <strong>{issues.length}</strong>
          </div>
          <p className={`railCoverage ${modelStatus.coverage}`}>
            <span>{modelStatus.label}</span>
            <small>
              {runInfo?.status === "completed"
                ? modelStatus.coverage === "full"
                  ? "结果可追溯 · 覆盖已核对"
                  : "结果可追溯 · 覆盖仍有限"
                : "等待完成一次分析"}
            </small>
          </p>
          <section
            className={`railLive ${busy ? "running" : ""}`}
            aria-live="polite"
          >
            <div className="railLiveTop">
              <span>
                <i aria-hidden="true" />
                {busy
                  ? "正在校验"
                  : runInfo
                    ? reviewStatusLabel(runInfo.status)
                    : "尚未开始"}
              </span>
              <b>{progress}%</b>
            </div>
            <div className="meter">
              <i style={{ width: `${progress}%` }} />
            </div>
            <p>{message}</p>
            <div className="railIds"><span>项目：{selectedProject?.name || "尚未选择"}</span><span>审查时间：{runInfo ? reviewTimeLabel(runInfo.created_at) : "尚未开始"}</span></div>
            {(project || run) && <TechnicalDetails><p>项目编号：<code>{project || "未选择"}</code></p><p>审查编号：<code>{run || "未开始"}</code></p></TechnicalDetails>}
            <div className="runActions">
              {busy && run && <button onClick={cancel}>取消任务</button>}
              {runInfo && ["failed", "cancelled"].includes(runInfo.status) && (
                <button
                  disabled={!retryState(runInfo).allowed}
                  title={
                    retryState(runInfo).allowed
                      ? "使用该运行的冻结输入，而非当前文档"
                      : retryState(runInfo).label
                  }
                  onClick={retry}
                >
                  {retryState(runInfo).label}{runInfo.review_batch?.character_review_enabled && retryState(runInfo).allowed ? "（沿用角色审查，将使用账户 API 额度）" : ""}
                </button>
              )}
              <button onClick={() => navigateWorkspace("audit")}>运行审计</button>
            </div>
          </section>
          <section className="railSummary" aria-label="运行摘要">
            <div>
              <small>正式一致性问题</small>
              <b>{issues.length}</b>
            </div>
            <div>
              <small>待澄清</small>
              <b>{clarifications.length}</b>
            </div>
            <div>
              <small>抽取记录</small>
              <b>{records.length}</b>
            </div>
            <div>
              <small>当前文档</small>
              <b>{docs.filter((row) => row.active).length}</b>
            </div>
            <div className="railToken">
              <small>模型用量</small>
              <b>{selectedRunUsage.tokens}</b>
              <span>{selectedRunUsage.cost}</span>
              {(runInfo !== null || acceptedModelExecution !== null) && (
                <RunModelExecutionNote
                  view={selectedRunModelExecution}
                  compact
                />
              )}
            </div>
          </section>
          <div className="railPreviewScroll">
            <section className="issuePreview">
              <div className="railSectionHead">
                <h3>正式问题预览</h3>
                <button onClick={() => navigateWorkspace("report")}>
                  全部 {issues.length}
                </button>
              </div>
              {visibleIssues.length === 0 ? (
                <div className="railEmpty">
                  {issues.length > 0
                    ? "当前筛选条件下没有正式问题，请到报告页调整筛选。"
                    : formalIssueEmptyText || "完成或恢复一次分析后，这里会显示报告问题。"}
                </div>
              ) : (
                visibleIssues.slice(0, 4).map((issue) => (
                  <button
                    className={`issuePreviewCard ${focusedIssue === issue.id ? "focused" : ""}`}
                    key={issue.id}
                    onClick={() => {
                      updateReportRoute({ issueId: issue.id });
                    }}
                  >
                    <span>
                      {issueCategoryLabel(issue)} ·{" "}
                      {issueSeverityLabel(issue.severity)} · {(issue.confidence * 100).toFixed(0)}%
                    </span>
                    <b>{issue.title}</b>
                    <p>{issue.explanation}</p>
                    <small>
                      {issue.evidence[0]
                        ? `${issue.evidence[0].document_name}:${issue.evidence[0].line_start}`
                        : "证据待核对"}
                    </small>
                  </button>
                ))
              )}
            </section>
            {clarifications.length > 0 && (
              <section className="questionPreview">
                <div className="railSectionHead">
                  <h3>需要作者确认</h3>
                  <span>{clarifications.length}</span>
                </div>
                {clarifications.slice(0, 2).map((item) => (
                  <button key={item.id} onClick={() => navigateWorkspace("report")}>
                    <span>{clarificationKindName(item.kind)}</span>
                    <b>{item.text}</b>
                  </button>
                ))}
              </section>
            )}
          </div>
          <button
            className="railReportButton"
            onClick={() => navigateWorkspace("report")}
          >
            查看完整报告
          </button>
        </aside>
        )}
      </main>
      {evidenceReaderSelection && evidenceReaderSelection.scope === evidenceReaderScope && !projectLoading && !routeProblem && (
        <div className={activeView === "report" || activeView === "revision" || activeView === "audit" ? "creativeWorkspace creativeEvidenceDialogScope" : undefined}>
          <EvidenceReader
            key={`${evidenceReaderSelection.selection.runId}:${evidenceReaderSelection.selection.kind}:${evidenceReaderSelection.selection.itemId}:${evidenceReaderSelection.selection.evidenceIndex}`}
            selection={evidenceReaderSelection.selection}
            trigger={evidenceReaderSelection.trigger}
            onClose={() => setEvidenceReaderSelection(null)}
          />
        </div>
      )}
      {userGuideSelection && userGuideSelection.scope === evidenceReaderScope && (
        <div className={creativeWorkspaceActive ? "creativeWorkspace creativeDialogScope" : undefined}>
          <UserGuide
            key={`${userGuideSelection.scope}:${userGuideSelection.topic}`}
            initialTopic={userGuideSelection.topic}
            trigger={userGuideSelection.trigger}
            onClose={() => setUserGuideSelection(null)}
          />
        </div>
      )}
      {metadataEditor && metadataEditor.projectId === project && <div className={activeView === "projects" ? "creativeWorkspace creativeDialogScope" : undefined}>
        <ProjectMetadataEditor key={`${identity.user.id}:${identity.workspace.id}:${metadataEditor.projectId}`} projectId={metadataEditor.projectId} trigger={metadataEditor.trigger} onClose={() => setMetadataEditor(null)} onSaved={metadataSaved} />
      </div>}
      <footer className={creativeWorkspaceActive ? "creativeWorkspace creativeWorkbenchFooter" : undefined}>
        原创演示文本 · 本地项目/版本/运行历史 · Provider 异常时安全降级
      </footer>
    </>
  );
}
