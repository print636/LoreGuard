"""Native, isolated history replacement/publish and frozen-reader regression."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import socket
from zipfile import ZipFile

import httpx
import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import main
from app.auth import AuthContext
from app.db import (
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    DocumentContextRow,
    DocumentRow,
    ProjectRow,
    UserRow,
    WorkspaceMemberRow,
    WorkspaceRow,
    enable_sqlite_foreign_keys,
)
from app.narrative_context import (
    NarrativeContextRevisionInput,
    NarrativeScopeV1,
    add_context_revision,
    latest_context_revisions,
)
from app.provider import OpenAICompatibleProvider
from app.service import capture_run_inputs


def test_published_history_fix_requires_manual_publish_and_keeps_old_frozen_inputs(
    tmp_path, monkeypatch, request,
):
    db_path = tmp_path.resolve() / "native-history-format-return.sqlite3"
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(db_path)))
    enable_sqlite_foreign_keys(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    assert engine.url.get_backend_name() == "sqlite" and engine.url.database == str(db_path)
    monkeypatch.setattr(main, "SessionLocal", session_factory)

    forbidden_attempts = []

    def forbidden(*_args, **_kwargs):
        forbidden_attempts.append(True)
        raise AssertionError("format return must not reach models, analysis dispatch or networking")

    for method in ("account_provider_runtime", "enforce_daily_model_budget",
                   "dispatch_analysis", "_dispatch_created_run"):
        monkeypatch.setattr(main, method, forbidden)
    monkeypatch.setattr(OpenAICompatibleProvider, "complete", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)

    def prevent_writes(_conn, _cursor, statement, _params, _context, _executemany):
        assert statement.lstrip().split(None, 1)[0].upper() in {"BEGIN", "SELECT"}

    @contextmanager
    def read_only_sql():
        event.listen(engine, "before_cursor_execute", prevent_writes)
        try:
            yield
        finally:
            event.remove(engine, "before_cursor_execute", prevent_writes)

    def seed_document(db, name, content, *, publication, role="chapter"):
        row = DocumentRow(
            project_id=project_id, name=name, content=content, version=1,
        )
        db.add(row)
        db.flush()
        db.add(DocumentContextRow(document_id=row.id, document_role=role, story_scope="global"))
        add_context_revision(
            db, project_id=project_id, document_id=row.id, document_role=role,
            resolution_state="confirmed", publication_status=publication,
            scope=NarrativeScopeV1(timeline_key="main"), origin="explicit",
            created_by_user_id=owner.user_id, expected_revision=0,
        )
        return row.id

    def request_intent():
        return main.AnalysisRunIntentIn(
            mode="draft_review", target_document_ids=[target_a, target_b],
        )

    def preview():
        response = Response()
        plan = main.preview_review_input_plan(project_id, request_intent(), response, context=owner)
        assert response.headers["cache-control"] == "private, no-store"
        assert {(d["document_id"], d["document_version"]) for d in plan["targets"]} == {
            (target_a, 1), (target_b, 1),
        }
        assert plan["structured_input_preflight"] == {
            "status": "checked", "items": [], "unchecked_count": 0,
        }
        return plan

    def reject_stale(signature):
        with pytest.raises(HTTPException) as failed:
            main.start_analysis(
                project_id, main.AnalysisRunIn(
                    **request_intent().model_dump(exclude_unset=True),
                    expected_review_plan_signature=signature,
                ),
                idempotency_key_header=None, context=owner,
            )
        assert failed.value.status_code == 409
        assert failed.value.detail["code"] == "review_input_plan_changed"

    def read_old_report_and_source():
        old_report = main.get_run(run_id, context=owner)
        assert old_report["status"] == "completed" and old_report["input_snapshot_available"]
        assert old_report["review_batch"]["background_document_ids"] == [history_v1]
        assert {(d["document_id"], d["document_version"], d["batch_role"])
                for d in old_report["input_documents"]} == {
            (history_v1, 1, "background"), (target_a, 1, "target"), (target_b, 1, "target"),
        }
        response = main.export_source_materials(run_id, [history_v1], context=owner)
        assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
        with ZipFile(BytesIO(response.body)) as archive:
            directory = archive.read("资料目录.md").decode("utf-8")
            bodies = [name for name in archive.namelist() if name != "资料目录.md"]
            assert len(bodies) == 1
            assert archive.read(bodies[0]) == old_history.encode("utf-8")
            assert r"文稿名称：quay\-history\.json" in directory
            assert "原版本：1" in directory and "原版本：2" not in directory
            assert "当次用途：背景资料" in directory and "发布状态：已发布" in directory
        return old_report, response.body

    history_name = "quay-history.json"
    near_name = "quay-history-notes.json"
    old_history = '{"directives":["@fact subject=quay-lantern predicate=glass value=grey",25]}\n'
    repaired_history = '{"directives":["@fact subject=quay-lantern predicate=glass value=sea-green"]}\n'
    near_body = '{"directives":["@fact subject=side-stairs predicate=material value=granite",12]}\n'
    clean = {"status": "checked", "items": [], "unchecked_count": 0}

    try:
        Base.metadata.create_all(engine)
        with session_factory.begin() as db:
            workspace = WorkspaceRow(name="scratch-published-history")
            user = UserRow(email="history-owner@example.invalid", display_name="fixture owner",
                           password_hash="not-a-login-hash")
            db.add_all([workspace, user])
            db.flush()
            db.add(WorkspaceMemberRow(user_id=user.id, workspace_id=workspace.id, role="owner"))
            owner = AuthContext(user_id=user.id, workspace_id=workspace.id, role="owner", anonymous=False)
            project = ProjectRow(workspace_id=workspace.id, name="Harbour register fixture")
            db.add(project)
            db.flush()
            project_id = project.id
            history_v1 = seed_document(db, history_name, old_history, publication="published")
            near_reference = seed_document(db, near_name, near_body, publication="published", role="reference")
            target_a = seed_document(db, "morning.md", "黎明时有人走下石阶。\n", publication="draft")
            target_b = seed_document(db, "evening.md", "落潮后灯塔才点第一盏灯。\n", publication="draft")

        with read_only_sql():
            before = preview()
            assert [(d["document_id"], d["document_version"]) for d in before["backgrounds"]] == [
                (history_v1, 1),
            ]
            assert before["structured_background_preflight"] == {
                "status": "checked", "items": [{
                    "document_id": history_v1, "document_name": history_name,
                    "document_version": 1, "invalid_item_index": 2,
                }], "unchecked_count": 0,
            }

        # Prebuild a synthetic old report via the existing capture routine.
        # This is not a worker run, and the bad history is not fabricated as a formal finding.
        with session_factory.begin() as db:
            docs, roles, coverage, native_plan = main._resolve_review_input_plan(
                db, project_id, request_intent(), expected_signature=before["plan_signature"],
            )
            assert native_plan["plan_signature"] == before["plan_signature"]
            old_run = AnalysisRunRow(
                project_id=project_id, requested_by_user_id=owner.user_id, status="completed",
                batch_mode="draft_review",
                batch_coverage={**coverage, "expected_review_plan_signature": before["plan_signature"]},
            )
            db.add(old_run)
            db.flush()
            run_id = old_run.id
            snapshots = capture_run_inputs(db, old_run, docs, batch_roles=roles)
            assert len(snapshots) == 3

        with read_only_sql():
            old_report, old_zip = read_old_report_and_source()

        # The incoming filename is deliberately the exact name of a different
        # active reference. Only the explicit original history ID controls replacement.
        created = main.create_text_document(
            project_id, main.TextDocumentIn(
                name=near_name, content=repaired_history, replace_document_id=history_v1,
            ), context=owner,
        )
        history_v2 = created["id"]
        assert history_v2 not in {history_v1, near_reference}
        assert created["name"] == history_name and created["version"] == 2 and created["active"]
        assert created["superseded_document_ids"] == [history_v1]
        assert created["narrative_context"]["resolution_state"] == "unresolved"

        with read_only_sql():
            unresolved = preview()
            assert unresolved["backgrounds"] == []
            assert unresolved["structured_background_preflight"] == clean
            reject_stale(before["plan_signature"])

        confirmed = main.create_document_narrative_context_revision(
            project_id, history_v2, NarrativeContextRevisionInput(
                expected_revision=created["narrative_context"]["context_revision"],
                require_active=True, resolution_state="confirmed", publication_status="draft",
                scope=NarrativeScopeV1(timeline_key="main"),
            ), context=owner,
        )
        assert confirmed["document_id"] == history_v2
        assert confirmed["resolution_state"] == "confirmed" and confirmed["publication_status"] == "draft"

        with read_only_sql():
            confirmed_draft = preview()
            assert confirmed_draft["backgrounds"] == []
            assert confirmed_draft["structured_background_preflight"] == clean
            assert confirmed_draft["targets"] == before["targets"]

        published = main.publish_chapter(
            project_id, history_v2, main.PublishChapterIn(
                expected_revision=confirmed["revision"], expected_document_version=2,
            ), context=owner,
        )
        assert published["document_id"] == history_v2 and published["document_version"] == 2
        assert published["publication_status"] == "published"
        assert published["revision"] == confirmed["revision"] + 1

        with read_only_sql():
            after = preview()
            assert after["targets"] == before["targets"]
            assert [(d["document_id"], d["document_version"], d["publication_status"])
                    for d in after["backgrounds"]] == [(history_v2, 2, "published")]
            assert after["structured_background_preflight"] == clean
            assert after["plan_signature"] not in {
                before["plan_signature"], confirmed_draft["plan_signature"],
            }
            reject_stale(before["plan_signature"])
            reject_stale(confirmed_draft["plan_signature"])
            assert read_old_report_and_source() == (old_report, old_zip)
            with pytest.raises(HTTPException) as not_frozen:
                main.export_source_materials(run_id, [history_v2], context=owner)
            assert not_frozen.value.status_code == 409
            assert not_frozen.value.detail["code"] == "source_materials_unavailable"
            with session_factory() as db:
                original = db.get(DocumentRow, history_v1)
                related = db.get(DocumentRow, near_reference)
                assert (original.active, original.version, original.content) == (False, 1, old_history)
                assert (related.active, related.version, related.content) == (True, 1, near_body)
                assert db.get(AnalysisRunRow, run_id).batch_coverage[
                    "expected_review_plan_signature"
                ] == before["plan_signature"]
                frozen = db.scalar(select(AnalysisRunInputRow).where(
                    AnalysisRunInputRow.run_id == run_id,
                    AnalysisRunInputRow.document_id == history_v1,
                ))
                assert frozen.content_sha256 == sha256(old_history.encode("utf-8")).hexdigest()
                assert latest_context_revisions(db, [history_v1])[history_v1].revision == 1
                assert db.scalar(select(func.count()).select_from(AnalysisRunRow)) == 1
                assert db.scalar(select(func.count()).select_from(AnalysisRunInputRow)) == 3
            assert not forbidden_attempts
    finally:
        engine.dispose()

    reporter = request.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("P35 native history: explicit v2 publish, A+B fixed, stale signatures refused, frozen v1 read unchanged")
