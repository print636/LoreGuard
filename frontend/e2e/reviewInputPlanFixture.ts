import { createHash } from "node:crypto";

export type PlanRequestFixture = {
  mode: "draft_review";
  sensitivity: string;
  target_document_ids: string[];
  no_formal_context_expected?: boolean;
  character_review_enabled?: boolean;
  character_baseline_run_id?: string;
};

export type PlanDocumentFixture = {
  id: string;
  name: string;
  version: number;
  document_role: string;
  narrative_context: {
    publication_status: string;
    resolution_state: string;
    scope: object;
  };
};

/** Shape a recorded plan for UI routing fixtures, not a substitute for server selection. */
export function reviewInputPlanFixture(
  projectId: string,
  input: PlanRequestFixture,
  documents: PlanDocumentFixture[],
  backgroundIds: string[],
  reasons: (document: PlanDocumentFixture) => string,
) {
  const intent = {
    mode: input.mode,
    sensitivity: input.sensitivity,
    requested_target_document_ids: [...input.target_document_ids].sort(),
    no_formal_context_expected: input.no_formal_context_expected === true,
    character_review_enabled: input.character_review_enabled === true,
    ...(input.character_baseline_run_id ? { character_baseline_run_id: input.character_baseline_run_id } : {}),
  };
  const selected = (ids: string[]) => documents.filter(doc => ids.includes(doc.id)).map(doc => ({
    document_id: doc.id,
    document_name: doc.name,
    document_version: doc.version,
    document_role: doc.document_role,
    publication_status: doc.narrative_context.publication_status,
    resolution_state: doc.narrative_context.resolution_state,
    narrative_scope: doc.narrative_context.scope,
  }));
  const targets = selected(intent.requested_target_document_ids);
  const backgrounds = selected(backgroundIds);
  const excluded_documents = documents
    .filter(doc => !intent.requested_target_document_ids.includes(doc.id) && !backgroundIds.includes(doc.id))
    .map(doc => ({ document_name: doc.name, reason: reasons(doc) }));
  const plan_signature = createHash("sha256").update(JSON.stringify({ projectId, intent, targets, backgrounds })).digest("hex");
  return { project_id: projectId, intent, plan_signature, targets, backgrounds,
    excluded_documents, excluded_documents_total: excluded_documents.length };
}
