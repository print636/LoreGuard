"""Serverless coverage of the real input-plan, revision and stale-submit handlers."""
from __future__ import annotations

import json
import re
import socket

import httpx
import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import main, review_input_plan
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
)
from app.provider import OpenAICompatibleProvider


def test_structured_preflight_separates_targets_and_backgrounds_and_preserves_revision_guards(
    tmp_path, monkeypatch, request,
):
    db_path = tmp_path.resolve() / "structured-input-plan.sqlite3"
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(db_path)))
    enable_sqlite_foreign_keys(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    assert engine.url.get_backend_name() == "sqlite" and engine.url.database == str(db_path)
    monkeypatch.setattr(main, "SessionLocal", session_factory)

    side_effect_attempts = []

    def forbidden(*_args, **_kwargs):
        side_effect_attempts.append(True)
        raise AssertionError("preview or stale submission reached a model, dispatch or network")

    monkeypatch.setattr(main, "account_provider_runtime", forbidden)
    monkeypatch.setattr(main, "enforce_daily_model_budget", forbidden)
    monkeypatch.setattr(main, "dispatch_analysis", forbidden)
    monkeypatch.setattr(OpenAICompatibleProvider, "complete", forbidden)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)

    def prevent_writes(_conn, _cursor, statement, _params, _context, _executemany):
        assert statement.lstrip().split(None, 1)[0].upper() in {"BEGIN", "SELECT"}

    def document(db, project_id, name, content, *, published=False, role="chapter", timeline="main"):
        row = DocumentRow(
            project_id=project_id, name=name, content=content, version=1,
        )
        db.add(row)
        db.flush()
        db.add(DocumentContextRow(
            document_id=row.id, document_role=role, story_scope="global",
        ))
        add_context_revision(
            db, project_id=project_id, document_id=row.id, document_role=role,
            resolution_state="confirmed",
            publication_status="published" if published else "draft",
            scope=NarrativeScopeV1(timeline_key=timeline), origin="explicit",
            created_by_user_id=None, expected_revision=0,
        )
        return row.id

    def intent(*target_ids):
        return main.AnalysisRunIntentIn(
            mode="draft_review", target_document_ids=list(target_ids),
        )

    def preview(*target_ids, context=None):
        response = Response()
        plan = main.preview_review_input_plan(
            project_id, intent(*target_ids), response, context=context or owner,
        )
        assert response.headers["cache-control"] == "private, no-store"
        assert re.fullmatch(r"[a-f0-9]{64}", plan["plan_signature"])
        return plan

    def notices(plan):
        return plan["structured_input_preflight"]

    def background_notices(plan):
        return plan["structured_background_preflight"]

    def source_ids(plan, group):
        return {(row["document_id"], row["document_version"]) for row in plan[group]}

    def reject_stale(*target_ids):
        with pytest.raises(HTTPException) as failed:
            main.start_analysis(
                project_id, main.AnalysisRunIn(
                    # Preserve the ordinary HTTP request's omitted option
                    # fields; explicit character flags have a separate gate.
                    **intent(*target_ids).model_dump(exclude_unset=True),
                    expected_review_plan_signature=mixed["plan_signature"],
                ),
                idempotency_key_header=None, context=owner,
            )
        assert failed.value.status_code == 409
        assert failed.value.detail["code"] == "review_input_plan_changed"

    try:
        Base.metadata.create_all(engine)
        with session_factory.begin() as db:
            workspace = WorkspaceRow(name="preflight-isolated")
            other_workspace = WorkspaceRow(name="preflight-other")
            db.add_all([workspace, other_workspace])
            db.flush()
            project = ProjectRow(workspace_id=workspace.id, name="glass-mill")
            other_project = ProjectRow(workspace_id=other_workspace.id, name="other-mill")
            db.add_all([project, other_project])
            db.flush()
            project_id = project.id
            owner = AuthContext(
                user_id="30000000-0000-4000-8000-000000000001",
                workspace_id=workspace.id, role="owner", anonymous=False,
            )
            outsider = AuthContext(
                user_id="30000000-0000-4000-8000-000000000002",
                workspace_id=other_workspace.id, role="owner", anonymous=False,
            )
            db.add_all([
                UserRow(id=owner.user_id, email="owner@example.invalid",
                        display_name="fixture owner", password_hash="not-a-login-hash"),
                UserRow(id=outsider.user_id, email="other@example.invalid",
                        display_name="fixture outside owner", password_hash="not-a-login-hash"),
            ])
            db.flush()
            db.add_all([
                WorkspaceMemberRow(user_id=owner.user_id, workspace_id=owner.workspace_id, role="owner"),
                WorkspaceMemberRow(user_id=outsider.user_id, workspace_id=outsider.workspace_id, role="owner"),
            ])
            invalid_json = '{"directives":["@fact subject=hidden-source-text",42]}'
            invalid_history = '{"directives":["@fact subject=history","@scene id=store",{"private":"hidden-history-text"}]}'
            valid_json = '{"directives":["@fact subject=cabinet predicate=material value=oak"]}'
            history = document(
                db, project_id, "inventory.json", invalid_history, published=True,
            )
            clean_history = document(db, project_id, "archive.json", valid_json, published=True)
            wrong_timeline = document(
                db, project_id, "other-timeline.json", invalid_json, published=True, timeline="side",
            )
            no_authority = document(
                db, project_id, "not-history.json", invalid_json, published=True, role="reference",
            )
            bad = document(db, project_id, "opening.json", invalid_json)
            good = document(db, project_id, "closing.json", valid_json)
            large = document(db, project_id, "longer.json", valid_json + " " * 2048)
            document(db, project_id, "unselected.json", invalid_json)
            foreign = document(db, other_project.id, "foreign-target.json", invalid_json)

        event.listen(engine, "before_cursor_execute", prevent_writes)
        try:
            mixed = preview(bad, good)
            assert source_ids(mixed, "targets") == {(bad, 1), (good, 1)}
            assert source_ids(mixed, "backgrounds") == {(history, 1), (clean_history, 1)}
            assert {wrong_timeline, no_authority}.isdisjoint(
                row["document_id"] for row in mixed["backgrounds"]
            )
            bad_item = {
                "document_id": bad, "document_name": "opening.json",
                "document_version": 1, "invalid_item_index": 2,
            }
            assert notices(mixed) == {
                "status": "checked", "items": [bad_item], "unchecked_count": 0,
            }
            history_item = {
                "document_id": history, "document_name": "inventory.json",
                "document_version": 1, "invalid_item_index": 3,
            }
            assert background_notices(mixed) == {
                "status": "checked", "items": [history_item], "unchecked_count": 0,
            }
            assert "hidden-source-text" not in json.dumps(mixed)
            assert "hidden-history-text" not in json.dumps(mixed)
            clean_target_plan = preview(good)
            assert notices(clean_target_plan) == {
                "status": "checked", "items": [], "unchecked_count": 0,
            }
            assert background_notices(clean_target_plan) == background_notices(mixed)

            # The incoming AuthContext is supplied here; the handler's real
            # workspace and target authorization run, not the HTTP CSRF layer.
            for ids, context in [((bad,), outsider), ((foreign,), owner)]:
                with pytest.raises(HTTPException) as denied:
                    preview(*ids, context=context)
                assert denied.value.status_code == 404
                assert "foreign-target.json" not in str(denied.value.detail)
                assert "opening.json" not in str(denied.value.detail)

            before_cap = preview(bad, large)
            assert notices(before_cap) == {
                "status": "checked", "items": [bad_item], "unchecked_count": 0,
            }
            with monkeypatch.context() as cap:
                cap.setattr(review_input_plan, "_STRUCTURED_PREFLIGHT_DOCUMENT_CHAR_LIMIT", 512)
                limited = preview(bad, large)
                assert notices(limited) == {
                    "status": "partial", "items": [bad_item], "unchecked_count": 1,
                }
                assert limited["plan_signature"] == before_cap["plan_signature"]
                assert limited["targets"] == before_cap["targets"]
                assert background_notices(limited) == background_notices(mixed)
                assert notices(preview(large)) == {
                    "status": "unavailable", "items": [], "unchecked_count": 1,
                }
            # Both limits are global between the two groups; the two targets
            # are checked first even when their history was created earlier.
            for limit_name, limit in (
                ("_STRUCTURED_PREFLIGHT_DOCUMENT_LIMIT", 2),
                ("_STRUCTURED_PREFLIGHT_TOTAL_CHAR_LIMIT", len(invalid_json) + len(valid_json)),
            ):
                with monkeypatch.context() as cap:
                    cap.setattr(review_input_plan, limit_name, limit)
                    limited = preview(bad, good)
                    assert notices(limited) == notices(mixed)
                    assert background_notices(limited) == {
                        "status": "unavailable", "items": [], "unchecked_count": 2,
                    }
                    assert limited["plan_signature"] == mixed["plan_signature"]
                    assert limited["backgrounds"] == mixed["backgrounds"]
        finally:
            event.remove(engine, "before_cursor_execute", prevent_writes)

        # An explicit synthetic replacement and later separate confirmation
        # use the existing production handlers. Neither is done by preview.
        revision = main.create_text_document(
            project_id,
            main.TextDocumentIn(name="opening.json", content=valid_json, replace_document_id=bad),
            context=owner,
        )
        replacement = revision["id"]
        assert replacement != bad and revision["version"] == 2 and revision["active"]
        assert revision["superseded_document_ids"] == [bad]
        assert revision["narrative_context"]["resolution_state"] == "unresolved"
        assert revision["narrative_context"]["publication_status"] == "unknown"
        event.listen(engine, "before_cursor_execute", prevent_writes)
        try:
            with pytest.raises(HTTPException) as not_ready:
                preview(replacement, good)
            assert not_ready.value.status_code == 409
            assert not_ready.value.detail["code"] == "invalid_draft_review_targets"
            assert not_ready.value.detail["blocking_documents"][0]["reason"] == "narrative_context_unconfirmed"
            with pytest.raises(HTTPException) as inactive:
                main.create_document_narrative_context_revision(
                    project_id, bad, NarrativeContextRevisionInput(
                        expected_revision=1, require_active=True, resolution_state="confirmed",
                        publication_status="draft", scope=NarrativeScopeV1(timeline_key="main"),
                    ),
                    context=owner,
                )
            assert inactive.value.status_code == 409
            assert inactive.value.detail["code"] == "document_revision_inactive"
        finally:
            event.remove(engine, "before_cursor_execute", prevent_writes)
        confirmed = main.create_document_narrative_context_revision(
            project_id, replacement, NarrativeContextRevisionInput(
                expected_revision=revision["narrative_context"]["context_revision"],
                require_active=True, resolution_state="confirmed", publication_status="draft",
                scope=NarrativeScopeV1(timeline_key="main"),
            ),
            context=owner,
        )
        assert confirmed["document_id"] == replacement
        assert confirmed["resolution_state"] == "confirmed" and confirmed["publication_status"] == "draft"

        event.listen(engine, "before_cursor_execute", prevent_writes)
        try:
            after = preview(replacement, good)
            assert notices(after) == {
                "status": "checked", "items": [], "unchecked_count": 0,
            }
            assert source_ids(after, "targets") == {(replacement, 2), (good, 1)}
            assert source_ids(after, "backgrounds") == source_ids(mixed, "backgrounds")
            assert background_notices(after) == background_notices(mixed)
            assert after["plan_signature"] != mixed["plan_signature"]
            reject_stale(bad, good)  # Previous inactive target IDs.
            reject_stale(replacement, good)  # Current IDs with the old plan signature.
            with session_factory() as db:
                assert db.scalar(select(func.count()).select_from(AnalysisRunRow)) == 0
                assert db.scalar(select(func.count()).select_from(AnalysisRunInputRow)) == 0
            assert not side_effect_attempts
        finally:
            event.remove(engine, "before_cursor_execute", prevent_writes)
    finally:
        engine.dispose()

    reporter = request.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("P32/P33 native preview: separate sources, shared limits, explicit A v2 + B v1 and stale signature verified")
