"""Worker-level regression for excluded structured input in legacy role review."""
from __future__ import annotations

import json
import socket
from collections import Counter
from hashlib import sha256

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import service
from app.character_trait_extraction import CHARACTER_SIGNAL_SYSTEM_PROMPT
from app.config import Settings
from app.db import (
    AnalysisDiagnosticRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    CharacterTraitCandidateRow,
    DocumentContextRow,
    DocumentRow,
    ProjectRow,
    RunEventRow,
    WorkspaceRow,
    enable_sqlite_foreign_keys,
)
from app.narrative_context import NarrativeScopeV1, add_context_revision
from app.parser import STRUCTURED_INPUT_EXCLUSIONS_KEY
from app.provider import OpenAICompatibleProvider


def test_native_worker_excludes_malformed_structured_profile_from_legacy_role_review(
    tmp_path, monkeypatch, capsys,
):
    profile_name = "teahouse-character-notes.md"
    profile_line = "桑鹭长期喜欢芝麻饼。"
    draft_name = "teahouse-tasting-draft.md"
    draft_line = "桑鹭一直喜欢芝麻饼。"
    malformed_name = "misfiled-teahouse-character-notes.json"
    excluded_canary = "CHARACTER-ONLY-UNREAD-PAPER-KITE"
    malformed = json.dumps(
        {
            "directives": [
                "@fact subject=茶盘 predicate=材质 value=竹",
                {"text": "孟芮长期讨厌荞麦茶。" + excluded_canary},
            ]
        },
        ensure_ascii=False,
    ) + "\n"
    sources = (
        (profile_name, profile_line + "\n", "character_profile", "published", "background"),
        (malformed_name, malformed, "character_profile", "published", "background"),
        (draft_name, draft_line + "\n", "chapter", "draft", "target"),
    )
    hashes = {
        name: sha256(content.encode("utf-8")).hexdigest()
        for name, content, _, _, _ in sources
    }
    db_path = tmp_path.resolve() / "p59-character-optional.sqlite3"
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
        openai_base_url="https://role-fixture.invalid/v1",
        openai_model="synthetic-role-fixture",
        openai_api_key="not-a-real-credential",
        local_model_gateway_enabled=False,
        use_celery=False,
        enable_model_extraction=False,
        enable_embeddings=False,
        enable_review_agent=False,
        enable_issue_evidence_review=False,
        enable_evidence_investigator=False,
        enable_character_consistency=True,
        character_signal_full_line_prompt_v2=False,
        character_signal_support_id_v4=False,
        character_signal_semantic_scope_v5=False,
        character_signal_scope_review_v1=False,
        character_signal_core_scope_prompt_v3=False,
        character_draft_actor_review_v1=False,
        character_target_bound_draft_review_v2=False,
        character_target_bound_draft_review_v3=False,
        character_history_semantic_review_v1=False,
        character_signal_max_attempts=1,
        character_signal_package_max_attempts=1,
        provider_max_attempts=1,
    )
    assert settings.character_review_requires_opt_in is False
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "SessionLocal", session_factory)

    blocked_attempts = []
    calls = []

    def no_network(*_args, **_kwargs):
        blocked_attempts.append(True)
        raise AssertionError("real transport is not available in this fixture")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_network)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    monkeypatch.setattr(socket.socket, "sendto", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)

    expected_prompts = {
        profile_name: ("formal_character_profile", profile_line, "explicit_declaration"),
        draft_name: ("draft", draft_line, "preference_expression"),
    }

    def mock_chat(request):
        assert request.method == "POST"
        assert request.url == httpx.URL("https://role-fixture.invalid/v1/chat/completions")
        body = json.loads(request.content)
        assert body["model"] == "synthetic-role-fixture"
        payload = json.dumps(body, ensure_ascii=False)
        assert all(value not in payload for value in (malformed_name, excluded_canary, "孟芮", "荞麦茶", "茶盘"))
        system, user = body["messages"]
        assert system == {"role": "system", "content": CHARACTER_SIGNAL_SYSTEM_PROMPT}
        assert user["role"] == "user"
        text = user["content"]
        (name,) = [name for name in expected_prompts if f"文档名：{name}\n" in text]
        source_kind, line, observation_kind = expected_prompts[name]
        assert f"服务端来源类型：{source_kind}\n" in text
        assert text.endswith(f"原文如下：\n1: {line}")
        other_name = draft_name if name == profile_name else profile_name
        assert other_name not in text and expected_prompts[other_name][1] not in text
        calls.append(name)
        record = {
            "character": "桑鹭",
            "dimension": "preference",
            "trait_key": "sesame_pastry_preference",
            "statement": line.rstrip("。"),
            "polarity": "positive",
            "stability": "stable",
            "observation_kind": observation_kind,
            "context": "",
            "key_object": "芝麻饼",
            "source_line_start": 1,
            "source_line_end": 1,
            "evidence": line,
        }
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps({"records": [record]}, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 13, "completion_tokens": 7},
        })

    transport = httpx.MockTransport(mock_chat)
    original_init = OpenAICompatibleProvider.__init__

    def init_with_mock_transport(self, config=None, **options):
        assert options.get("transport") in (None, transport)
        options["transport"] = transport
        original_init(self, config, **options)

    monkeypatch.setattr(OpenAICompatibleProvider, "__init__", init_with_mock_transport)
    try:
        Base.metadata.create_all(engine)
        with session_factory() as db:
            workspace = WorkspaceRow(name="P59 role synthetic worker fixture")
            db.add(workspace)
            db.flush()
            project = ProjectRow(workspace_id=workspace.id, name="茶席试章")
            db.add(project)
            db.flush()
            documents = [
                DocumentRow(project_id=project.id, name=name, content=content, version=1)
                for name, content, _, _, _ in sources
            ]
            db.add_all(documents)
            db.flush()
            ids = {doc.name: doc.id for doc in documents}
            roles = {}
            for doc, (_, _, role, publication, batch_role) in zip(documents, sources, strict=True):
                roles[doc.id] = batch_role
                db.add(DocumentContextRow(document_id=doc.id, document_role=role, story_scope="global"))
                add_context_revision(
                    db,
                    project_id=project.id,
                    document_id=doc.id,
                    document_role=role,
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
                    "target_document_ids": [ids[draft_name]],
                    "background_document_ids": [ids[profile_name], ids[malformed_name]],
                    # A per-run consent flag is not a legacy runtime contract.
                },
            )
            db.add(run)
            db.flush()
            service.capture_run_inputs(db, run, documents, batch_roles=roles)
            run_id = run.id
            db.commit()

        service.execute_analysis(run_id, raise_on_failure=True)
        assert not blocked_attempts
        assert Counter(calls) == Counter({profile_name: 1, draft_name: 1})
        with session_factory() as db:
            stored_run = db.get(AnalysisRunRow, run_id)
            assert stored_run is not None and stored_run.status == "completed", getattr(stored_run, "error", None)
            assert (stored_run.prompt_tokens, stored_run.completion_tokens) == (26, 14)
            frozen = list(db.scalars(
                select(AnalysisRunInputRow)
                .where(AnalysisRunInputRow.run_id == run_id)
                .order_by(AnalysisRunInputRow.ordinal)
            ))
            assert [
                (row.document_id, row.document_name, row.document_version, row.content, row.content_sha256)
                for row in frozen
            ] == [
                (ids[name], name, 1, content, hashes[name]) for name, content, _, _, _ in sources
            ]
            diagnostic = db.get(AnalysisDiagnosticRow, run_id)
            assert diagnostic is not None
            payload = diagnostic.payload
            assert payload[STRUCTURED_INPUT_EXCLUSIONS_KEY] == [{
                "document_id": ids[malformed_name],
                "document_name": malformed_name,
                "document_version": 1,
                "batch_role": "background",
                "content_sha256": hashes[malformed_name],
                "item_index": 2,
            }]
            assert payload["input_snapshot"]["immutable"] is True
            assert [row["document_id"] for row in payload["chunking"]["documents"]] == [
                ids[profile_name], ids[draft_name],
            ]
            warnings = list(db.scalars(select(RunEventRow.message).where(
                RunEventRow.run_id == run_id, RunEventRow.stage == "warning",
            )))
            assert any(malformed_name in text and "JSON 指令数组第 2 项应是文本" in text
                       and "未参与本次审查" in text for text in warnings)
            assert all(excluded_canary not in text for text in warnings)

            stage = payload["character_consistency"]
            assert stage["enabled"] and stage["snapshot_bound"]
            assert (stage["outcome"], stage["material_coverage"]) == ("partial", "partial")
            assert stage["reason_counts"]["source_structured_input_excluded"] == 1
            counts = stage["counts"]
            assert {key: counts[key] for key in (
                "source_total", "source_eligible", "planned_chunks", "model_completed_chunks",
                "signal_count", "draft_observation_count", "persisted_created", "persisted_failed",
            )} == {
                "source_total": 2, "source_eligible": 2, "planned_chunks": 2, "model_completed_chunks": 2,
                "signal_count": 2, "draft_observation_count": 1, "persisted_created": 1, "persisted_failed": 0,
            }
            assert stage["accepted_draft_observation_total"] == 1
            assert stage["accepted_draft_observation_refs"] == [{
                "character_key": "桑鹭", "dimension": "preference", "polarity": "positive",
                "observation_kind": "preference_expression", "document_name": draft_name,
                "line_start": 1, "line_end": 1,
            }]
            (candidate,) = list(db.scalars(select(CharacterTraitCandidateRow).where(
                CharacterTraitCandidateRow.source_run_id == run_id,
            )))
            assert (candidate.review_state, candidate.origin, candidate.trait_type, candidate.support_binding_mode) == (
                "pending", "explicit_setting", "preference", "legacy_v1",
            )
            assert candidate.character_display_name == "桑鹭"
            assert candidate.evidence == [{
                "input_id": frozen[0].id, "document_id": ids[profile_name], "document_name": profile_name,
                "document_version": 1, "content_sha256": hashes[profile_name], "line_start": 1, "line_end": 1,
                "text": profile_line,
            }]
    finally:
        engine.dispose()

    with capsys.disabled():
        print("P59 role mixed fixture: legacy worker and frozen-source assertions passed")
