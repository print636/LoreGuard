"""Native worker regression for a mixed structured input and two valid sources."""
from __future__ import annotations

import json
import socket
from datetime import timedelta
from hashlib import sha256

import httpx
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import service
from app.config import Settings
from app.db import (
    AnalysisDiagnosticRow,
    AnalysisRecordRow,
    AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    DocumentContextRow,
    DocumentRow,
    IssueRow,
    ProjectRow,
    RunEventRow,
    WorkspaceRow,
    enable_sqlite_foreign_keys,
)
from app.narrative_context import (
    NarrativeScopeV1, add_context_revision, context_snapshot_payload,
    narrative_context_semantic_sha256, payload_sha256,
)
from app.parser import STRUCTURED_INPUT_EXCLUSIONS_KEY
from app.provider import OpenAICompatibleProvider
from app.publish_review_status import publication_review_status
from app.report_evidence_preview import build_report_evidence_preview


def test_native_worker_keeps_mixed_json_frozen_but_uses_only_valid_draft_and_history(
    tmp_path, monkeypatch, request
):
    db_path = tmp_path.resolve() / "p23-structured-review-test.sqlite3"
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(db_path)),
        connect_args={"check_same_thread": False},
    )
    enable_sqlite_foreign_keys(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    assert engine.url.get_backend_name() == "sqlite" and engine.url.database == str(db_path)
    settings = Settings.model_construct(
        database_url=str(engine.url),
        deployment_environment="local",
        auth_mode="anonymous",
        openai_api_key="",
        use_celery=False,
        local_model_gateway_enabled=False,
        enable_model_extraction=False,
        enable_embeddings=False,
        enable_review_agent=False,
        enable_character_consistency=False,
        enable_evidence_investigator=False,
        enable_issue_evidence_review=False,
    )
    monkeypatch.setattr(service, "SessionLocal", session_factory)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    outbound_attempts = []

    def no_outbound(*_args, **_kwargs):
        outbound_attempts.append(True)
        raise AssertionError("an ordinary deterministic worker test must not send anything")

    monkeypatch.setattr(OpenAICompatibleProvider, "complete", no_outbound)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_outbound)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_outbound)
    monkeypatch.setattr(socket.socket, "connect", no_outbound)
    monkeypatch.setattr(socket.socket, "connect_ex", no_outbound)
    monkeypatch.setattr(socket, "getaddrinfo", no_outbound)

    history_name = "arch-inventory.md"
    mixed_name = "misfiled-studio-notes.json"
    draft_name = "arch-opening.md"
    history_content = "@fact subject=浮拱台 predicate=面板材质 value=木板\n"
    mixed_content = json.dumps(
        {
            "directives": [
                "@fact subject=漆盒 predicate=材质 value=藤",
                {"note": "邻室告示：在纹样室内禁止使用虹纹滚筒。"},
                "@fact subject=漆盒 predicate=材质 value=桐木",
            ]
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ) + "\n"
    draft_content = (
        "# 开馆复核\n\n"
        "@fact subject=浮拱台 predicate=面板材质 value=陶片\n\n"
        "岑芮在纹样室内使用虹纹滚筒。\n"
    )
    sources = (
        (history_name, history_content, "background", "published"),
        (mixed_name, mixed_content, "target", "draft"),
        (draft_name, draft_content, "target", "draft"),
    )
    hashes = {
        name: sha256(content.encode("utf-8")).hexdigest()
        for name, content, _, _ in sources
    }
    try:
        Base.metadata.create_all(engine)
        with session_factory() as db:
            workspace = WorkspaceRow(name="P23 synthetic worker fixture")
            db.add(workspace)
            db.flush()
            project = ProjectRow(workspace_id=workspace.id, name="开馆复核合成测试")
            db.add(project)
            db.flush()
            documents = [
                DocumentRow(project_id=project.id, name=name, content=content, version=1)
                for name, content, _, _ in sources
            ]
            db.add_all(documents)
            db.flush()
            ids = {doc.name: doc.id for doc in documents}
            roles = {ids[name]: batch_role for name, _, batch_role, _ in sources}
            for document, (_, _, _, publication) in zip(documents, sources, strict=True):
                db.add(DocumentContextRow(
                    document_id=document.id, document_role="chapter", story_scope="global",
                ))
                add_context_revision(
                    db,
                    project_id=project.id,
                    document_id=document.id,
                    document_role="chapter",
                    resolution_state="confirmed",
                    publication_status=publication,
                    scope=NarrativeScopeV1(timeline_key="main"),
                    origin="explicit",
                    created_by_user_id=None,
                    expected_revision=0,
                )
            run = AnalysisRunRow(
                project_id=project.id,
                batch_mode="draft_review",
                batch_coverage={
                    "mode": "draft_review",
                    "target_document_ids": [ids[mixed_name], ids[draft_name]],
                    "background_document_ids": [ids[history_name]],
                    "character_review_enabled": False,
                },
            )
            db.add(run)
            db.flush()
            service.capture_run_inputs(db, run, documents, batch_roles=roles)
            workspace_id, project_id, run_id = workspace.id, project.id, run.id
            db.commit()

        service.execute_analysis(run_id, raise_on_failure=True)
        assert not outbound_attempts

        with session_factory() as reader_db:
            stored_run = reader_db.get(AnalysisRunRow, run_id)
            assert stored_run is not None and stored_run.status == "completed"
            assert (stored_run.prompt_tokens, stored_run.completion_tokens) == (0, 0)
            assert stored_run.batch_coverage["target_document_ids"] == [
                ids[mixed_name], ids[draft_name],
            ]

            original_inputs = list(reader_db.scalars(
                select(AnalysisRunInputRow)
                .where(AnalysisRunInputRow.run_id == run_id)
                .order_by(AnalysisRunInputRow.ordinal)
            ))
            assert [
                (row.document_id, row.document_name, row.document_version, row.content, row.content_sha256)
                for row in original_inputs
            ] == [
                (ids[name], name, 1, content, hashes[name])
                for name, content, _, _ in sources
            ]
            diagnostic = reader_db.get(AnalysisDiagnosticRow, run_id)
            assert diagnostic is not None
            payload = diagnostic.payload
            assert payload[STRUCTURED_INPUT_EXCLUSIONS_KEY] == [{
                "document_id": ids[mixed_name],
                "document_name": mixed_name,
                "document_version": 1,
                "batch_role": "target",
                "content_sha256": hashes[mixed_name],
                "item_index": 2,
            }]
            assert payload["input_snapshot"]["immutable"] is True
            assert [row["document_id"] for row in payload["input_snapshot"]["documents"]] == [
                ids[history_name], ids[mixed_name], ids[draft_name],
            ]
            assert payload["review_batch"]["target_document_ids"] == [ids[draft_name]]
            assert [row["document_id"] for row in payload["chunking"]["documents"]] == [
                ids[history_name], ids[draft_name],
            ]
            warnings = list(reader_db.scalars(select(RunEventRow.message).where(
                RunEventRow.run_id == run_id, RunEventRow.stage == "warning",
            )))
            assert any(
                mixed_name in message
                and "JSON 指令数组第 2 项应是文本" in message
                and "未参与本次审查" in message
                for message in warnings
            )
            assert all("邻室告示" not in message and "漆盒" not in message for message in warnings)

            records = list(reader_db.scalars(select(AnalysisRecordRow).where(
                AnalysisRecordRow.run_id == run_id,
            )))
            assert {row.evidence["document_id"] for row in records} == {
                ids[history_name], ids[draft_name],
            }
            assert any(
                row.kind == "world_assert"
                and row.evidence["document_id"] == ids[draft_name]
                and row.attrs["key"] == "scope_action:纹样室:虹纹滚筒"
                for row in records
            )
            assert all(row.kind != "world_rule" for row in records)
            (issue,) = list(reader_db.scalars(select(IssueRow).where(
                IssueRow.run_id == run_id, IssueRow.report_class == "formal",
            )))
            assert issue.category == "fact_conflict"
            assert issue.extra["subject"] == "浮拱台" and issue.extra["predicate"] == "面板材质"
            assert len(issue.evidence) == 2

            def unexpected_clue_projection(*_args, **_kwargs):
                raise AssertionError("formal evidence must not use a review-clue projection")

            expected = {
                ids[history_name]: (history_name, history_content, 1),
                ids[draft_name]: (draft_name, draft_content, 3),
            }
            actual = set()
            for index in range(len(issue.evidence)):
                page = build_report_evidence_preview(
                    reader_db, stored_run, workspace_id=workspace_id, kind="issue",
                    item_id=issue.id, evidence_index=index, offset=0, limit=120,
                    safe_review_clue_payload=unexpected_clue_projection,
                )
                assert page["run"] == {"id": run_id, "project_id": project_id}
                source = page["source"]
                reference = page["reference"]
                doc_id = reference["document_id"]
                name, original, line = expected[doc_id]
                actual.add(doc_id)
                assert source["availability"] == "full_context"
                assert source["provenance"] == "run_input" and source["source_run_id"] == run_id
                assert source["document_version"] == 1 and source["content_sha256"] == hashes[name]
                assert reference["document_name"] == name
                assert reference["line_start"] == reference["line_end"] == line
                assert reference["text"] == original.splitlines()[line - 1]
                assert page["lines"] == [
                    {"line_number": number, "text": text, "is_evidence": number == line}
                    for number, text in enumerate(original.splitlines(), start=1)
                ]
            assert actual == set(expected)

            def no_advisory_writes(_conn, _cursor, statement, _params, _context, _many):
                assert statement == "BEGIN" or statement.lstrip().upper().startswith("SELECT")

            def check_publication(name, status, *, report_run=None, coverage=None):
                event.listen(engine, "before_cursor_execute", no_advisory_writes)
                try:
                    advisory = publication_review_status(
                        reader_db, project_id=project_id, document_id=ids[name],
                        document_version=1, context_revision=1,
                    )
                finally:
                    event.remove(engine, "before_cursor_execute", no_advisory_writes)
                assert (
                    advisory["project_id"], advisory["document_id"],
                    advisory["document_version"], advisory["context_revision"],
                ) == (project_id, ids[name], 1, 1)
                assert advisory["status"] == status
                if report_run is None:
                    assert advisory["report"] is None
                else:
                    assert advisory["report"]["run_id"] == report_run
                    assert advisory["report"]["coverage"] == coverage

            check_publication(mixed_name, "not_found")
            check_publication(draft_name, "found", report_run=run_id, coverage="partial")
            exclusion, = payload[STRUCTURED_INPUT_EXCLUSIONS_KEY]
            missing = {key: value for key, value in payload.items() if key != STRUCTURED_INPUT_EXCLUSIONS_KEY}
            mismatched_scope = {
                **payload["input_snapshot"],
                "documents": [
                    {**row, "narrative_context_sha256": "0" * 64}
                    if row["document_id"] == exclusion["document_id"] else row
                    for row in payload["input_snapshot"]["documents"]
                ],
            }
            for corrupted in (
                {**payload, STRUCTURED_INPUT_EXCLUSIONS_KEY: [None]},
                {**payload, STRUCTURED_INPUT_EXCLUSIONS_KEY: [{**exclusion, "document_version": 2}]},
                {**payload, STRUCTURED_INPUT_EXCLUSIONS_KEY: [{**exclusion, "item_index": 1}]},
                {**payload, "input_snapshot": mismatched_scope},
                missing,
            ):
                savepoint = reader_db.begin_nested()
                try:
                    diagnostic.payload = corrupted
                    reader_db.flush()
                    check_publication(mixed_name, "unknown")
                    check_publication(draft_name, "unknown")
                finally:
                    savepoint.rollback()

            # A sibling without an author revision may have the exact default
            # context frozen by full review. It does not weaken the queried
            # chapter's own confirmed-context requirement.
            savepoint = reader_db.begin_nested()
            try:
                context = reader_db.get(AnalysisRunInputNarrativeContextRow, original_inputs[1].id)
                defaults = context_snapshot_payload(None, document_role="chapter", story_scope="global")
                context.context_revision_id = None
                context.payload = defaults
                context.payload_sha256 = payload_sha256(defaults)
                diagnostic.payload = {
                    **payload, "input_snapshot": {
                        **payload["input_snapshot"], "documents": [
                            {**row, "narrative_context": defaults,
                             "narrative_context_payload_sha256": payload_sha256(defaults),
                             "narrative_context_sha256": narrative_context_semantic_sha256(defaults)}
                            if row["document_id"] == exclusion["document_id"] else row
                            for row in payload["input_snapshot"]["documents"]
                        ],
                    }
                }
                reader_db.flush()
                check_publication(draft_name, "found", report_run=run_id, coverage="partial")
            finally:
                savepoint.rollback()

            # Archive control: keep the original bounded fallback ordering and
            # its behavior for older reports without an exclusion-aware payload.
            savepoint = reader_db.begin_nested()
            try:
                diagnostic.payload = missing
                prior = AnalysisRunRow(
                    project_id=project_id, status="completed", batch_mode="draft_review",
                    created_at=stored_run.created_at - timedelta(seconds=1),
                    batch_coverage={
                        "mode": "draft_review", "target_document_ids": [ids[draft_name]],
                        "background_document_ids": [ids[history_name]],
                        "character_review_enabled": False,
                    },
                )
                reader_db.add(prior)
                reader_db.flush()
                service.capture_run_inputs(
                    reader_db, prior, [
                        reader_db.get(DocumentRow, ids[history_name]), reader_db.get(DocumentRow, ids[draft_name]),
                    ], batch_roles={ids[history_name]: "background", ids[draft_name]: "target"},
                )
                reader_db.add(AnalysisDiagnosticRow(run_id=prior.id, payload={
                    "model": {"enabled": False, "used": False, "partial_fallback": False},
                }))
                reader_db.flush()
                check_publication(mixed_name, "unknown")
                check_publication(draft_name, "found", report_run=prior.id, coverage="rules_only")
            finally:
                savepoint.rollback()

            assert reader_db.get(AnalysisDiagnosticRow, run_id).payload == payload
            check_publication(mixed_name, "not_found")
            check_publication(draft_name, "found", report_run=run_id, coverage="partial")
            assert not outbound_attempts
    finally:
        engine.dispose()

    reporter = request.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(
            "P23 mixed worker: three frozen inputs retained, one exact exclusion and warning, "
            "no false world rule, one fact conflict with two v1 reader sides, zero outbound attempts"
        )
        reporter.write_line(
            "P24 publication advisory: excluded frozen v1 has no report; valid target is partial; "
            "corrupt, cross-version, cross-scope and missing evidence are unknown; legacy fallback and read-only checks pass."
        )
