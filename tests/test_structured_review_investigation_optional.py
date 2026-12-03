"""Synthetic mixed structured batch through the real optional investigator."""
from __future__ import annotations

import json
import socket
from hashlib import sha256

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import evidence_investigator_runtime, service
from app.config import Settings
from app.db import (
    AnalysisDiagnosticRow,
    AnalysisRecordRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    DocumentContextRow,
    DocumentRow,
    EvidenceChunkRow,
    EvidenceEmbeddingRow,
    IssueRow,
    ProjectRow,
    WorkspaceRow,
    enable_sqlite_foreign_keys,
)
from app.embeddings import (
    EmbeddingCallTelemetry,
    EmbeddingResult,
    EmbeddingUsage,
    OpenAICompatibleEmbeddingProvider,
)
from app.narrative_context import NarrativeScopeV1, add_context_revision
from app.parser import STRUCTURED_INPUT_EXCLUSIONS_KEY
from app.provider import OpenAICompatibleProvider, ProviderToolCall, ToolCallResult
from app.report_evidence_preview import build_report_evidence_preview


class _FixedInvestigationDecisions:
    evidence_investigator_configured = True

    def __init__(self, *, indexed_term, excluded_term):
        self.calls = []
        self.read_evidence = None
        self.excluded_term = excluded_term
        self.search_text = f"{indexed_term} {excluded_term}"

    def complete_with_tools(self, _system, user, **_kwargs):
        state = json.loads(user)
        assert self.excluded_term not in user
        seed = state["current_seed"]["seed_ref"]
        phase = state["current_phase"]
        observations = state["observations"]
        if not self.calls:
            assert phase == "search"
            name = "SEARCH_EVIDENCE"
            # One lexical query has an exact term on either side of the
            # exclusion boundary. Only the valid chunk may be returned.
            args = {"seed_ref": seed, "query": self.search_text, "entity_terms": []}
        elif self.calls == ["SEARCH_EVIDENCE"]:
            assert phase == "read"
            (result,) = [row for row in observations if row["kind"] == "search_result"]
            assert result["line_start"] <= 2 <= result["line_end"]
            name = "READ_SPAN"
            args = {
                "seed_ref": seed, "result_ref": result["result_ref"],
                "line_start": 2, "line_end": 2,
            }
        else:
            assert self.calls == ["SEARCH_EVIDENCE", "READ_SPAN"] and phase == "verdict"
            (span,) = [row for row in observations if row["kind"] == "read_span"]
            assert span["span_ref"]
            self.read_evidence = span["absolute_lines"]
            name = "ABSTAIN"
            # The read line is only a register label, not a new factual record.
            args = {"seed_ref": seed, "reason": "insufficient_evidence"}
        self.calls.append(name)
        return ToolCallResult(
            tool_calls=(ProviderToolCall(id=f"fixture-{len(self.calls)}", name=name, arguments=args),),
            prompt_tokens=8,
            completion_tokens=2,
        )


@pytest.mark.parametrize("published_background", [False, True], ids=("bad-target", "published-bad-background"))
def test_investigator_searches_only_valid_frozen_chunks_and_reads_one(
    tmp_path, monkeypatch, capsys, published_background,
):
    db_path = tmp_path.resolve() / "synthetic-optional-investigator.sqlite3"
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(db_path)),
        connect_args={"check_same_thread": False},
    )
    enable_sqlite_foreign_keys(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    assert engine.url.get_backend_name() == "sqlite" and engine.url.database == str(db_path)
    settings = Settings.model_construct(
        database_url=str(engine.url),
        deployment_environment="local",
        auth_mode="anonymous",
        openai_api_key="",
        use_celery=False,
        local_model_gateway_enabled=False,
        enable_model_extraction=False,
        enable_review_agent=False,
        enable_character_consistency=False,
        enable_issue_evidence_review=False,
        enable_evidence_investigator=True,
        enable_embeddings=True,
        embedding_api_key="",
        embedding_base_url="https://synthetic-embeddings.invalid/v1",
        embedding_model="flat-test-vector",
        embedding_model_revision="fixture-r1",
        embedding_deployment_fingerprint="fixture-optionals-v1",
        embedding_dimensions=2,
        evidence_investigator_require_hybrid=False,
        evidence_investigator_max_completion_tokens=64,
        evidence_investigator_token_budget=12_000,
        per_run_token_budget=20_000,
    )
    monkeypatch.setattr(service, "SessionLocal", sessions)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    outbound = []

    def reject_outbound(*_args, **_kwargs):
        outbound.append(True)
        raise AssertionError("this synthetic worker must not attempt a real transport")

    monkeypatch.setattr(OpenAICompatibleProvider, "complete", reject_outbound)
    monkeypatch.setattr(OpenAICompatibleProvider, "complete_with_tools", reject_outbound)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reject_outbound)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_outbound)
    monkeypatch.setattr(socket.socket, "connect", reject_outbound)
    monkeypatch.setattr(socket.socket, "connect_ex", reject_outbound)
    monkeypatch.setattr(socket.socket, "sendto", reject_outbound)
    monkeypatch.setattr(socket, "getaddrinfo", reject_outbound)

    embedding_inputs = []

    def fixed_embedding(provider, texts):
        batch = tuple(texts)
        embedding_inputs.extend(batch)
        return EmbeddingResult(
            profile=provider.profile,
            vectors=tuple((1.0, 0.0) for _ in batch),
            usage=EmbeddingUsage(prompt_tokens=len(batch), total_tokens=len(batch)),
            telemetry=EmbeddingCallTelemetry(
                profile_id=provider.profile.profile_id, input_count=len(batch),
                input_chars=sum(map(len, batch)), elapsed_ms=1, outcome="success",
            ),
        )

    monkeypatch.setattr(OpenAICompatibleEmbeddingProvider, "embed", fixed_embedding)

    if published_background:
        history_name = "ferry-lamp-historical-register.md"
        excluded_name = "ferry-lamp-malformed-history.json"
        target_name = "ferry-lamp-next-chapter.md"
        subject, predicate = "苇桥望灯", "灯罩材料"
        history_value, target_value, excluded_value = "竹纸", "云母", "榆皮"
        indexed_term, excluded_term = "reedferryledger", "cinderfixturetoken"
        bad_role, bad_publication = "background", "published"
    else:
        history_name = "awning-register.md"
        excluded_name = "misfiled-pattern-notes.json"
        target_name = "awning-reopening.md"
        subject, predicate = "银叶棚", "主梁图案"
        history_value, target_value, excluded_value = "折波纹", "环云纹", "针叶纹"
        indexed_term, excluded_term = "bluefinregister", "ghostcoralmarker"
        bad_role, bad_publication = "target", "draft"
    scripted = _FixedInvestigationDecisions(indexed_term=indexed_term, excluded_term=excluded_term)
    monkeypatch.setattr(evidence_investigator_runtime, "OpenAICompatibleProvider", lambda _settings: scripted)
    fact = f"@fact subject={subject} predicate={predicate} value="
    history = f"{fact}{history_value}\n"
    excluded = json.dumps({
        "directives": [f"{fact}{excluded_value}", {"register": excluded_term}],
    }, separators=(",", ":"), ensure_ascii=False) + "\n"
    target = f"{fact}{target_value}\n{indexed_term}。\n"
    inputs = (
        (history_name, history, "background", "published"),
        (excluded_name, excluded, bad_role, bad_publication),
        (target_name, target, "target", "draft"),
    )
    hashes = {name: sha256(content.encode("utf-8")).hexdigest() for name, content, _, _ in inputs}
    activity_key = "reed-lamp-inspection" if published_background else None
    bundle_observations = []
    if published_background:
        build_bundle = service.build_frozen_investigation_bundle

        def observe_real_bundle(**kwargs):
            result = build_bundle(**kwargs)
            bundle_observations.append((
                {row["document_id"] for row in kwargs["metadata"]},
                kwargs["excluded_document_ids"],
                {row.snapshot.document_id for row in result.evidence_documents},
                {row.snapshot.document_id for row in result.scoped_documents},
                {row.document_id for row in result.trusted_contexts},
            ))
            return result

        monkeypatch.setattr(service, "build_frozen_investigation_bundle", observe_real_bundle)
    try:
        Base.metadata.create_all(engine)
        with sessions() as db:
            ws = WorkspaceRow(name="Synthetic awning archive")
            db.add(ws)
            db.flush()
            project = ProjectRow(workspace_id=ws.id, name="Synthetic beam inspection")
            db.add(project)
            db.flush()
            documents = [
                DocumentRow(project_id=project.id, name=name, content=content, version=1)
                for name, content, _, _ in inputs
            ]
            db.add_all(documents)
            db.flush()
            ids = {document.name: document.id for document in documents}
            for document, (_, _, _, publication) in zip(documents, inputs, strict=True):
                db.add(DocumentContextRow(
                    document_id=document.id, document_role="chapter", story_scope="global",
                ))
                add_context_revision(
                    db, project_id=project.id, document_id=document.id, document_role="chapter",
                    resolution_state="confirmed", publication_status=publication,
                    scope=NarrativeScopeV1(timeline_key="main", activity_key=activity_key), origin="explicit",
                    created_by_user_id=None, expected_revision=0,
                )
            expected_roles = {ids[name]: role for name, _, role, _ in inputs}
            if published_background:
                # The launch selector, not fixture-supplied roles, determines
                # applicability. _resolve_review_input_plan selects and signs
                # current inputs without running structured format preflight.
                from app import main as web

                monkeypatch.setattr(web, "settings", settings)
                db.flush()
                intent = web.AnalysisRunIntentIn(
                    mode="draft_review", target_document_ids=[ids[target_name]],
                )
                selected, roles, coverage, plan = web._resolve_review_input_plan(db, project.id, intent)
                assert roles == expected_roles
                assert {row.id for row in selected} == set(expected_roles)
                assert coverage["target_document_ids"] == [ids[target_name]]
                assert set(coverage["background_document_ids"]) == {ids[history_name], ids[excluded_name]}
                assert plan["excluded_documents_total"] == 0
                assert [row["document_id"] for row in plan["targets"]] == [ids[target_name]]
                backgrounds = {row["document_id"]: row for row in plan["backgrounds"]}
                assert set(backgrounds) == {ids[history_name], ids[excluded_name]}
                assert all(
                    row["publication_status"] == "published" and row["resolution_state"] == "confirmed"
                    and row["document_role"] == "chapter" and row["document_version"] == 1
                    and row["narrative_scope"]["timeline_key"] == "main"
                    and row["narrative_scope"]["activity_key"] == activity_key
                    for row in backgrounds.values()
                )
                assert plan["targets"][0]["narrative_scope"]["activity_key"] == activity_key
            else:
                selected, roles = documents, expected_roles
                coverage = {
                    "mode": "draft_review", "character_review_enabled": False,
                    "target_document_ids": [ids[excluded_name], ids[target_name]],
                    "background_document_ids": [ids[history_name]],
                }
            run = AnalysisRunRow(project_id=project.id, batch_mode="draft_review", batch_coverage=coverage)
            db.add(run)
            db.flush()
            service.capture_run_inputs(db, run, selected, batch_roles=roles)
            expected_frozen_names = [row.name for row in selected]
            ws_id, project_id, run_id = ws.id, project.id, run.id
            db.commit()

        service.execute_analysis(run_id, raise_on_failure=True)
        assert outbound == []
        assert scripted.calls == ["SEARCH_EVIDENCE", "READ_SPAN", "ABSTAIN"]
        assert scripted.read_evidence == [{"line_number": 2, "text": target.splitlines()[1]}]

        with sessions() as reader:
            completed = reader.get(AnalysisRunRow, run_id)
            assert completed.status == "completed"
            frozen = list(reader.scalars(select(AnalysisRunInputRow).where(
                AnalysisRunInputRow.run_id == run_id,
            ).order_by(AnalysisRunInputRow.ordinal)))
            content_by_name = {name: content for name, content, _, _ in inputs}
            assert [(row.document_id, row.document_version, row.content, row.content_sha256) for row in frozen] == [
                (ids[name], 1, content_by_name[name], hashes[name]) for name in expected_frozen_names
            ]
            if published_background:
                assert {
                    row.document_id: reader.get(AnalysisRunInputContextRow, row.id).batch_role
                    for row in frozen
                } == expected_roles
            kept = {ids[history_name], ids[target_name]}
            if published_background:
                assert bundle_observations == [(
                    set(expected_roles), frozenset({ids[excluded_name]}), kept, kept, kept,
                )]
            payload = reader.get(AnalysisDiagnosticRow, run_id).payload
            assert payload[STRUCTURED_INPUT_EXCLUSIONS_KEY] == [{
                "document_id": ids[excluded_name], "document_name": excluded_name,
                "document_version": 1, "batch_role": bad_role,
                "content_sha256": hashes[excluded_name], "item_index": 2,
            }]
            assert payload["review_batch"]["target_document_ids"] == [ids[target_name]]
            assert payload["review_batch"]["background_document_ids"] == [ids[history_name]]
            assert {row["document_id"] for row in payload["chunking"]["documents"]} == kept

            stage = payload["evidence_investigator"]
            assert stage["outcome"] == "completed"
            assert stage["seed_count"] == 1
            assert stage["promotion"]["accepted_candidates"] == stage["promotion"]["added_issues"] == 0
            assert stage["rag"]["index"]["outcome"] == "complete"
            assert stage["rag"]["index"]["document_count"] == len(kept)
            (retrieval,) = stage["rag"]["retrievals"]
            assert retrieval["mode"] == "lexical_only" and retrieval["keyword_hits"] == 1
            assert retrieval["reason"] == "vector_search_unavailable"
            assert retrieval["vector_hits"] == 0 and retrieval["result_count"] == 1
            trace = stage["loop"]["decision_trace"]
            assert trace["complete"] is True
            assert [row["action"] for row in trace["actions"]] == scripted.calls
            assert trace["actions"][0]["result_count"] == 1
            assert trace["actions"][1]["line_start"] == trace["actions"][1]["line_end"] == 2

            chunks = list(reader.scalars(select(EvidenceChunkRow).where(EvidenceChunkRow.project_id == project_id)))
            assert {row.document_id for row in chunks} == kept
            assert all(row.document_version == 1 and excluded_term not in row.text for row in chunks)
            assert {row.chunk_id for row in reader.scalars(select(EvidenceEmbeddingRow))} == {row.id for row in chunks}
            # The fixed embedder receives real accepted chunk text plus the
            # explicit query. The negative canary occurs only in that query.
            assert scripted.search_text in embedding_inputs
            indexed_inputs = [value for value in embedding_inputs if value != scripted.search_text]
            assert indexed_inputs and set(indexed_inputs) == {row.text for row in chunks}
            assert all(excluded_term not in value for value in indexed_inputs)

            records = list(reader.scalars(select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)))
            assert {row.evidence["document_id"] for row in records} == kept
            (issue,) = list(reader.scalars(select(IssueRow).where(IssueRow.run_id == run_id)))
            assert issue.report_class == "formal" and issue.category == "fact_conflict"
            assert {ref["document_id"] for ref in issue.evidence} == kept

            def unexpected_clue_projection(*_args, **_kwargs):
                raise AssertionError("the retained issue is not a review clue")

            for i, ref in enumerate(issue.evidence):
                page = build_report_evidence_preview(
                    reader, completed, workspace_id=ws_id, kind="issue", item_id=issue.id,
                    evidence_index=i, offset=0, limit=120,
                    safe_review_clue_payload=unexpected_clue_projection,
                )
                assert page["source"]["availability"] == "full_context"
                assert page["source"]["provenance"] == "run_input"
                assert page["source"]["document_version"] == 1
                assert page["source"]["content_sha256"] == hashes[ref["document_name"]]
        assert outbound == []
    finally:
        engine.dispose()

    with capsys.disabled():
        if published_background:
            print("P61 investigation published background fixture: native selection and frozen isolation assertions passed")
        else:
            print("P59 investigation mixed fixture: search/read and frozen isolation assertions passed")
