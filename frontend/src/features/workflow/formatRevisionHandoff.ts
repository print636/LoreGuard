import type { ImportReceipt } from "../imports/importQueueModel";
import { isConfirmed, isDraftDocument, type ReviewSensitivity, type ScopedGuidedDocument } from "./guidedReview.ts";
import { hasFormatRevisionSource, type FormatRevisionTarget } from "./reviewInputPlan.ts";

export type FormatRevisionSelection = {
  kind: "target" | "history";
  target: FormatRevisionTarget;
  selectedIds: string[];
  sensitivity: ReviewSensitivity;
};

export type FormatRevisionReturn = FormatRevisionSelection & {
  newer: FormatRevisionTarget | null;
};

function exactActiveFormatSource(
  documents: ScopedGuidedDocument[], projectId: string, target: FormatRevisionTarget,
) {
  const rows = documents.filter(row => row.id === target.id);
  const row = rows.length === 1 ? rows[0] : null;
  return row && row.project_id === projectId && row.version === target.version &&
    row.name === target.name && hasFormatRevisionSource(row.name, target.formatOrigin) &&
    row.active === true && row.document_role === "chapter" && isConfirmed(row) ? row : null;
}

export function exactFormatDraft(documents: ScopedGuidedDocument[], projectId: string, target: FormatRevisionTarget) {
  if (target.group === "background") return null;
  const row = exactActiveFormatSource(documents, projectId, target);
  return row && isDraftDocument(row) ? row : null;
}

export function exactFormatHistory(documents: ScopedGuidedDocument[], projectId: string, target: FormatRevisionTarget) {
  if (target.group === "target") return null;
  const row = exactActiveFormatSource(documents, projectId, target);
  return row?.narrative_context?.publication_status === "published" ? row : null;
}

export function exactFormatReplacement(
  documents: ScopedGuidedDocument[], projectId: string, original: FormatRevisionTarget, receipt?: ImportReceipt,
) {
  if (!receipt || !hasFormatRevisionSource(original.name, original.formatOrigin) ||
    receipt.project_id !== projectId || receipt.replaces_document_id !== original.id ||
    receipt.replaces_document_version !== original.version || receipt.id === original.id ||
    receipt.name !== original.name || receipt.version !== original.version + 1 || receipt.uploaded_format !== "json") return null;
  const prior = documents.filter(row => row.id === original.id);
  const next = documents.filter(row => row.id === receipt.id);
  if (prior.length !== 1 || prior[0].project_id !== projectId || prior[0].active !== false ||
    prior[0].name !== original.name || prior[0].version !== original.version ||
    next.length !== 1 || next[0].project_id !== projectId || next[0].active !== true ||
    next[0].name !== receipt.name || next[0].version !== receipt.version) return null;
  // The new active version's format is known from the verified upload receipt,
  // not from the warning (which applied to the old version) or its logical name.
  return original.formatOrigin === "verified_json_revision"
    ? { ...next[0], group: original.group, formatOrigin: original.formatOrigin } : next[0];
}
