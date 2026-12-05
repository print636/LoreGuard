"""The new format contract is opt-in here, not in any caller-facing path."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.db import (
    AnalysisRunInputContextRow, AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputReviewFormatRow, AnalysisRunInputRow, AnalysisRunRow, Base,
    DocumentContextRow, DocumentRevisionReviewFormatRow, DocumentRow, ProjectRow,
    WorkspaceRow, enable_sqlite_foreign_keys,
)
from app.narrative_context import (
    NarrativeScopeV1, add_context_revision, context_snapshot_payload, payload_sha256,
)
from app.review_input_format import (
    REVIEW_FORMAT_COVERAGE_KEY, REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED,
    REVIEW_FORMAT_PROOF_UNAVAILABLE, ReviewInputFormatUnavailable,
    add_document_review_format,
    has_unexecutable_review_format, read_frozen_review_format,
)
from app.review_input_plan import build_explicit_format_review_input_plan, build_review_input_plan
from app.service import capture_run_inputs, copy_run_inputs


def _frozen(db, run):
    inputs = list(db.scalars(select(AnalysisRunInputRow)
                            .where(AnalysisRunInputRow.run_id == run.id)
                            .order_by(AnalysisRunInputRow.ordinal)))
    contexts = {row.id: db.get(AnalysisRunInputContextRow, row.id) for row in inputs}
    narratives = {row.id: db.get(AnalysisRunInputNarrativeContextRow, row.id) for row in inputs}
    return inputs, contexts, narratives


def test_257_unchanged_revisions_keep_exact_v1_signature_but_no_bad_claim_can_hide(tmp_path, capsys):
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(tmp_path / "format-many.sqlite")))
    enable_sqlite_foreign_keys(engine)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db, db.begin():
            space = WorkspaceRow(name="Synthetic workspace")
            db.add(space)
            db.flush()
            project = ProjectRow(workspace_id=space.id, name="Synthetic many chapters")
            db.add(project)
            db.flush()
            documents = [
                DocumentRow(
                    project_id=project.id, name=f"chapter-{index:03}.md",
                    content=f"合成第 {index} 章。", version=1,
                )
                for index in range(257)
            ]
            db.add_all(documents)
            db.flush()
            for document in documents:
                add_document_review_format(db, document, uploaded_format="markdown")
            db.flush()

            target_id = documents[0].id
            roles = {document.id: "background" for document in documents}
            roles[target_id] = "target"
            contexts = {
                document.id: context_snapshot_payload(
                    None, document_role="chapter", story_scope="global",
                )
                for document in documents
            }
            coverage = {
                "mode": "draft_review", "sensitivity": "balanced",
                "character_review_enabled": False,
                "requested_target_document_ids": [target_id],
                "target_document_ids": [target_id],
                "background_document_ids": [document.id for document in documents[1:]],
                "excluded_documents": [], "target_selection_exclusions": [],
            }

            def plan(make):
                return make(
                    db, project_id=project.id, documents=documents,
                    batch_roles=roles, coverage=coverage, narrative_contexts=contexts,
                )

            legacy = plan(build_review_input_plan)
            unchanged, frozen = plan(build_explicit_format_review_input_plan)
            assert frozen is None
            assert unchanged == legacy
            assert unchanged["plan_signature"].encode("ascii") == legacy[
                "plan_signature"
            ].encode("ascii")

            # A real interpretation change over the stamped-input limit is
            # unavailable. The legacy builder still has its original digest.
            first = db.get(DocumentRevisionReviewFormatRow, target_id)
            first.interpretation_kind = "json_directives"
            db.flush()
            with pytest.raises(ReviewInputFormatUnavailable) as affected:
                plan(build_explicit_format_review_input_plan)
            assert str(affected.value) == REVIEW_FORMAT_MEMBER_LIMIT_EXCEEDED
            assert plan(build_review_input_plan)["plan_signature"] == legacy[
                "plan_signature"
            ]

            # A malformed claim at the far end must fail as bad proof before
            # the over-limit eligibility decision or any V1 fallback.
            last = db.get(DocumentRevisionReviewFormatRow, documents[-1].id)
            last.content_sha256 = "0" * 64
            db.flush()
            with pytest.raises(ReviewInputFormatUnavailable) as malformed:
                plan(build_explicit_format_review_input_plan)
            assert str(malformed.value) == REVIEW_FORMAT_PROOF_UNAVAILABLE
    finally:
        engine.dispose()
    with capsys.disabled():
        print("P110_NATIVE_LARGE_UNCHANGED_V1_AND_BAD_PROOF_GUARD")


def test_internal_format_plan_changes_only_affected_material_and_retry_uses_the_original_freeze(tmp_path):
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(tmp_path / "format.sqlite")))
    enable_sqlite_foreign_keys(engine)
    body = '{"directives":["@fact subject=浮拱台 predicate=面板材质 value=桐木"]}\r\n'
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db, db.begin():
            space = WorkspaceRow(name="Synthetic workspace")
            db.add(space)
            db.flush()
            project = ProjectRow(workspace_id=space.id, name="Synthetic drafts")
            outsider = ProjectRow(workspace_id=space.id, name="Synthetic other drafts")
            db.add_all([project, outsider])
            db.flush()
            project_id, other_project_id = project.id, outsider.id
            drafted = DocumentRow(project_id=project_id, name="opening.md", content=body, version=2)
            background = DocumentRow(project_id=project_id, name="history.md", content="台面用过竹板。", version=1)
            db.add_all([drafted, background])
            db.flush()
            drafted_id, background_id = drafted.id, background.id
            add_document_review_format(db, drafted, uploaded_format="markdown")
            docs = [background, drafted]
            roles = {background.id: "background", drafted.id: "target"}
            coverage = {
                "mode": "draft_review", "sensitivity": "balanced", "character_review_enabled": False,
                "requested_target_document_ids": [drafted.id], "target_document_ids": [drafted.id],
                "background_document_ids": [background.id],
                "excluded_documents": [], "target_selection_exclusions": [],
            }
            contexts = {}
            for row, publication in ((background, "published"), (drafted, "draft")):
                db.add(DocumentContextRow(document_id=row.id, document_role="chapter", story_scope="global"))
                revision = add_context_revision(
                    db, project_id=project_id, document_id=row.id, document_role="chapter",
                    resolution_state="confirmed", publication_status=publication,
                    scope=NarrativeScopeV1(timeline_key="main"), origin="explicit",
                    created_by_user_id=None, expected_revision=0,
                )
                contexts[row.id] = context_snapshot_payload(revision, document_role="chapter", story_scope="global")

            def plan(make):
                return make(db, project_id=project_id, documents=docs, batch_roles=roles,
                            coverage=coverage, narrative_contexts=contexts)

            original = plan(build_review_input_plan)
            still_old, no_witness = plan(build_explicit_format_review_input_plan)
            assert still_old == original and no_witness is None
            before_policy_run = AnalysisRunRow(project_id=project_id, status="cancelled", batch_mode="draft_review",
                                              batch_coverage={**coverage, "expected_review_plan_signature":
                                                              original["plan_signature"]})
            db.add(before_policy_run)
            db.flush()
            capture_run_inputs(db, before_policy_run, docs, batch_roles=roles)
            db.flush()
            old_id = before_policy_run.id
            sidecar = db.get(DocumentRevisionReviewFormatRow, drafted_id)
            assert sidecar.content_sha256 == sha256(body.encode()).hexdigest()

            # Keep body, ID and version fixed. Only the server interpretation
            # changes in this disposable negative fixture, not via a writer.
            sidecar.interpretation_kind = "json_directives"
            db.flush()
            affected, bound = plan(build_explicit_format_review_input_plan)
            assert bound is not None
            assert affected["plan_signature"] != original["plan_signature"]
            assert {k: v for k, v in affected.items() if k != "plan_signature"} == {
                k: v for k, v in original.items() if k != "plan_signature"
            }
            assert plan(build_review_input_plan) == original  # default remains dormant
            old_context = contexts[drafted_id]
            changed_scope = {"timeline_key": "aside"}
            contexts[drafted_id] = {**old_context, "scope": changed_scope, "scope_sha256": payload_sha256(changed_scope)}
            changed, _ = plan(build_explicit_format_review_input_plan)
            assert changed["plan_signature"] != affected["plan_signature"]
            contexts[drafted_id] = old_context
            assert plan(build_explicit_format_review_input_plan)[1] == bound

            # Stale/foreign inputs cannot be stamped or partially committed.
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                foreign = AnalysisRunRow(project_id=other_project_id, batch_mode="draft_review", batch_coverage={
                    **coverage, "expected_review_plan_signature": affected["plan_signature"],
                })
                db.add(foreign)
                db.flush()
                capture_run_inputs(db, foreign, docs, batch_roles=roles, review_format_plan=bound)
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                wrong_signature = AnalysisRunRow(project_id=project_id, batch_mode="draft_review", batch_coverage={
                    **coverage, "expected_review_plan_signature": original["plan_signature"],
                })
                db.add(wrong_signature)
                db.flush()
                capture_run_inputs(db, wrong_signature, docs, batch_roles=roles, review_format_plan=bound)

            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                forged = "c" * 64
                wrong = AnalysisRunRow(project_id=project_id, batch_mode="draft_review", batch_coverage={
                    **coverage, "expected_review_plan_signature": forged,
                })
                db.add(wrong)
                db.flush()
                capture_run_inputs(db, wrong, docs, batch_roles=roles,
                                   review_format_plan=replace(bound, signature=forged))
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                wrong = AnalysisRunRow(project_id=project_id, batch_mode="draft_review", sensitivity="exploratory",
                                       batch_coverage={**coverage, "sensitivity": "exploratory",
                                                       "expected_review_plan_signature": affected["plan_signature"]})
                db.add(wrong)
                db.flush()
                capture_run_inputs(db, wrong, docs, batch_roles=roles, review_format_plan=bound)

            run = AnalysisRunRow(project_id=project_id, status="cancelled", batch_mode="draft_review",
                                 batch_coverage={**coverage, "expected_review_plan_signature": affected["plan_signature"]})
            db.add(run)
            db.flush()
            capture_run_inputs(db, run, docs, batch_roles=roles, review_format_plan=bound)
            db.flush()
            source_id = run.id
            assert read_frozen_review_format(db, run, *_frozen(db, run)) == bound
            saved_marker = run.batch_coverage[REVIEW_FORMAT_COVERAGE_KEY]
            assert saved_marker["member_count"] == 2

        with Session(engine) as db, db.begin():
            marked = db.get(AnalysisRunRow, source_id)
            source, contexts, narratives = _frozen(db, marked)
            assert [row.document_id for row in source] == [background_id, drafted_id]
            draft = db.get(DocumentRow, drafted_id)
            draft.active = False
            db.flush()
            db.add(DocumentRow(project_id=project_id, name=draft.name, version=3, content="未选择的新版本"))
            live_proof = db.get(DocumentRevisionReviewFormatRow, drafted_id)
            db.delete(live_proof)
            db.flush()
            # New retries preserve the verified frozen mode even when the live
            # marked version is unavailable. The legacy freeze stays legacy.
            copied_runs = []
            for source_run in (db.get(AnalysisRunRow, old_id), marked):
                retry = AnalysisRunRow(project_id=project_id, batch_mode="draft_review",
                                       batch_coverage=deepcopy(source_run.batch_coverage))
                db.add(retry)
                db.flush()
                copy_run_inputs(db, source_run.id, retry)
                db.flush()
                copied_runs.append(retry)
            legacy_retry, new_retry = copied_runs
            assert read_frozen_review_format(db, legacy_retry, *_frozen(db, legacy_retry)) is None
            assert REVIEW_FORMAT_COVERAGE_KEY not in legacy_retry.batch_coverage
            assert not has_unexecutable_review_format(db, legacy_retry)
            assert has_unexecutable_review_format(db, new_retry)
            assert read_frozen_review_format(db, new_retry, *_frozen(db, new_retry)) == bound
            assert new_retry.batch_coverage[REVIEW_FORMAT_COVERAGE_KEY] == saved_marker
            old_part = db.get(AnalysisRunInputReviewFormatRow, source[1].id)
            copies, _, _ = _frozen(db, new_retry)
            new_part = db.get(AnalysisRunInputReviewFormatRow, copies[1].id)
            assert copies[1].id != source[1].id and new_part.binding_sha256 != old_part.binding_sha256
            assert copies[1].content == source[1].content == body

            with pytest.raises(ReviewInputFormatUnavailable):
                read_frozen_review_format(db, marked, source[::-1], contexts, narratives)
            with pytest.raises(ReviewInputFormatUnavailable):
                read_frozen_review_format(db, marked, source[:1], contexts, narratives)
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                db.delete(old_part)
                db.flush()
                read_frozen_review_format(db, marked, source, contexts, narratives)
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                marked.batch_coverage = {k: v for k, v in marked.batch_coverage.items()
                                         if k != REVIEW_FORMAT_COVERAGE_KEY}
                assert has_unexecutable_review_format(db, marked)
                read_frozen_review_format(db, marked, source, contexts, narratives)
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                changed = dict(contexts)
                contexts[source[1].id].story_scope = "elsewhere"
                read_frozen_review_format(db, marked, source, changed, narratives)
            with pytest.raises(ReviewInputFormatUnavailable), db.begin_nested():
                swapped = AnalysisRunRow(project_id=other_project_id, batch_mode="draft_review",
                                         batch_coverage=deepcopy(marked.batch_coverage))
                db.add(swapped)
                db.flush()
                copy_run_inputs(db, source_id, swapped)
            assert read_frozen_review_format(db, new_retry, *_frozen(db, new_retry)) == bound
    finally:
        engine.dispose()
