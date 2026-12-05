"""Synthetic signed HTTP review, real worker persistence, and frozen exports.

Each test migrates a disposable SQLite database. TestClient is in-process and
has no application lifespan; only dispatch and outbound transports are replaced.
No decoder, comparator, worker, report reader, or export implementation is mocked.
"""
from __future__ import annotations

import json
import socket
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import main, service
from app.auth import AuthContext, get_auth_context
from app.config import Settings
from app.db import (
    AnalysisDiagnosticRow, AnalysisRecordRow, AnalysisRunInputReviewFormatRow,
    AnalysisRunInputRow, AnalysisRunRow,
    IssueRow, RunEventRow, LOCAL_USER_ID, LOCAL_WORKSPACE_ID, enable_sqlite_foreign_keys,
)
from app.parser import STRUCTURED_INPUT_EXCLUSIONS_KEY
from app.provider import OpenAICompatibleProvider
from app.report_export import _quoted
from app.review_input_format import (
    REVIEW_FORMAT_COVERAGE_KEY, REVIEW_FORMAT_JSON_UNLOCATABLE, REVIEW_FORMAT_PROOF_UNAVAILABLE,
)
from app.review_input_plan import build_review_input_plan
from tests.test_project_import_foundation_migration import _config
from tests.test_review_batch import _document, _project


@pytest.fixture
def cross_format_api(tmp_path, monkeypatch):
    database = tmp_path.resolve() / "cross-format-platform.sqlite3"
    url = URL.create("sqlite+pysqlite", database=str(database))
    # Match the Local Pro opt-in contract without mutating the shared class.
    # Supporting a per-run choice does not enable character review.
    base_opt_in = Settings.character_review_requires_opt_in

    class PerRunChoiceSettings(Settings):
        character_review_requires_opt_in = True

    settings = PerRunChoiceSettings.model_construct(
        database_url=str(url), deployment_environment="local", auth_mode="anonymous",
        openai_api_key="", embedding_api_key="", use_celery=False,
        local_model_gateway_enabled=False, enable_model_extraction=False,
        enable_embeddings=False, enable_review_agent=False,
        enable_character_consistency=False,
        enable_evidence_investigator=False, enable_issue_evidence_review=False,
    )
    assert settings.character_review_requires_opt_in is True
    assert settings.enable_character_consistency is False
    assert Settings.character_review_requires_opt_in is base_opt_in
    attempts, dispatched = [], []

    def no_outbound(*_args, **_kwargs):
        attempts.append("outbound")
        raise AssertionError("the synthetic cross-format review must not send requests")

    for obj, attr in (
        (OpenAICompatibleProvider, "complete"),
        (OpenAICompatibleProvider, "complete_with_tools"),
        (httpx.HTTPTransport, "handle_request"),
        (httpx.AsyncHTTPTransport, "handle_async_request"),
        (socket.socket, "connect"), (socket.socket, "connect_ex"),
        (socket.socket, "sendto"), (socket, "getaddrinfo"),
    ):
        monkeypatch.setattr(obj, attr, no_outbound)

    command.upgrade(_config(str(url)), "head")
    engine = create_engine(url, connect_args={"check_same_thread": False})
    enable_sqlite_foreign_keys(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(service, "SessionLocal", sessions)
    monkeypatch.setattr(main, "settings", settings)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "dispatch_analysis", dispatched.append)
    identity = AuthContext(user_id=LOCAL_USER_ID, workspace_id=LOCAL_WORKSPACE_ID,
                           role="owner", anonymous=True)
    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, lambda: identity)
    main.write_limiter.events.clear()
    client = TestClient(main.app)  # No lifespan, service listener, or global init_db.
    try:
        yield SimpleNamespace(client=client, sessions=sessions, settings=settings,
                              attempts=attempts, dispatched=dispatched)
        assert not attempts
    finally:
        client.close()
        engine.dispose()
        main.write_limiter.events.clear()


def _materials(state):
    client = state.client
    project_id = _project(client)["id"]
    history_text = "# 旧馆物料登记\n\n@fact subject=刻纹尺 predicate=尺身材质 value=赤铜\n"
    history = _document(client, project_id, name="registry.md", role="chapter",
                        publication="published", content=history_text)
    old_json = _document(client, project_id, name="opening.md", role="chapter",
                         publication="draft", content="开馆稿尚未填写。")
    assertion = "@fact subject=刻纹尺 predicate=尺身材质 value=白银"
    json_text = '{\r\n  "directives": [\r\n    ' + json.dumps(assertion, ensure_ascii=True) + '\r\n  ]\r\n}\r\n'
    structured = _document(
        client, project_id, name="opening-import.json", role="chapter", publication="draft",
        content=json_text, replace_document_id=old_json["id"],
    )
    assert (structured["name"], structured["version"]) == ("opening.md", 2)

    old_bad = _document(client, project_id, name="appendix.md", role="chapter",
                        publication="draft", content="附录稿尚未填写。")
    bad_text = json.dumps({"directives": [assertion, {"note": "只用于验证未参与判定的内容。"}]},
                          ensure_ascii=True) + "\r\n"
    response = client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": ("appendix-import.json", bad_text.encode("utf-8"), "application/json")},
        data={"replace_document_id": old_bad["id"], "document_role": "chapter",
              "narrative_context": json.dumps({
                  "resolution_state": "confirmed", "publication_status": "draft",
                  "scope": {"timeline_key": "main"},
              })},
        headers={"Idempotency-Key": "synthetic-cross-format-appendix"},
    )
    assert response.status_code == 201, response.text
    bad = response.json()
    assert (bad["name"], bad["version"]) == ("appendix.md", 2)

    old_plain = _document(client, project_id, name="format-example.json", role="chapter",
                          publication="draft", content='{"directives":[]}')
    # A Markdown author may show a JSON-shaped tool example as literal text.
    # The incoming .md format, not the retained logical .json name, owns the
    # interpretation. Its object item must not become a structured exclusion.
    plain_text = json.dumps({"directives": ["这是一页工具格式说明。", {"note": "只演示数据形状。"}]},
                            ensure_ascii=True) + "\r\n"
    plain = _document(
        client, project_id, name="format-example-prose.md", role="chapter", publication="draft",
        content=plain_text, replace_document_id=old_plain["id"],
    )
    assert (plain["name"], plain["version"]) == ("format-example.json", 2)
    sources = {
        history["id"]: (history, history_text, "background"),
        structured["id"]: (structured, json_text, "target"),
        bad["id"]: (bad, bad_text, "target"),
        plain["id"]: (plain, plain_text, "target"),
    }
    intent = {"mode": "draft_review", "character_review_enabled": False,
              "target_document_ids": [structured["id"], bad["id"], plain["id"]]}
    return SimpleNamespace(project_id=project_id, history=history, structured=structured,
                           bad=bad, plain=plain, sources=sources, intent=intent,
                           launch=f"/api/v1/projects/{project_id}/analysis-runs")


def _preview(state, material):
    response = state.client.post(material.launch + "/input-plan", json=material.intent)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert len(plan["plan_signature"]) == 64
    assert {row["document_id"] for row in plan["targets"]} == set(material.intent["target_document_ids"])
    assert {row["document_id"] for row in plan["backgrounds"]} == {material.history["id"]}
    assert plan["structured_input_preflight"]["status"] == "checked"
    assert [(row["document_id"], row["invalid_item_index"])
            for row in plan["structured_input_preflight"]["items"]] == [(material.bad["id"], 2)]
    assert plan["structured_input_preflight"]["items"][0]["format_origin"] == "verified_json_revision"
    return plan


def _run_count(state):
    with state.sessions() as db:
        return db.scalar(select(func.count()).select_from(AnalysisRunRow))


def test_signed_cross_format_review_persists_native_issue_and_exact_raw_exports(
    cross_format_api, capsys, monkeypatch,
):
    state = cross_format_api
    material = _materials(state)
    plan = _preview(state, material)
    assert _run_count(state) == 0 and not state.dispatched
    response = state.client.post(material.launch, json={
        **material.intent, "expected_review_plan_signature": plan["plan_signature"],
    })
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    unsigned = state.client.post(material.launch, json=material.intent)
    assert unsigned.status_code == 202, unsigned.text
    legacy_id = unsigned.json()["id"]
    assert state.dispatched == [run_id, legacy_id]

    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "queued" and REVIEW_FORMAT_COVERAGE_KEY in run.batch_coverage
        frozen = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert {row.document_id for row in frozen} == set(material.sources)
        formats = {
            row.document_id: db.get(AnalysisRunInputReviewFormatRow, row.id).interpretation_kind
            for row in frozen
        }
        assert formats == {material.history["id"]: "plain_text", material.structured["id"]: "json_directives",
                           material.bad["id"]: "json_directives", material.plain["id"]: "plain_text"}
        for row in frozen:
            document, text, _role = material.sources[row.document_id]
            assert (row.document_name, row.document_version, row.content, row.content_sha256) == (
                document["name"], document["version"], text, sha256(text.encode("utf-8")).hexdigest(),
            )
        legacy = db.get(AnalysisRunRow, legacy_id)
        assert REVIEW_FORMAT_COVERAGE_KEY not in legacy.batch_coverage
        assert db.scalar(select(func.count()).select_from(AnalysisRunInputReviewFormatRow)
                         .join(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == legacy_id)) == 0

    newer = _document(
        state.client, material.project_id, name="new-opening.md", role="chapter", publication="draft",
        content="# 后续新稿\n\n@fact subject=刻纹尺 predicate=尺身材质 value=赤铜\n",
        replace_document_id=material.structured["id"],
    )
    assert newer["version"] == 3 and newer["id"] != material.structured["id"]
    native_results = []
    original_pipeline_run = service.AnalysisPipeline.run

    def observe_native_result(pipeline, *args, **kwargs):
        result = original_pipeline_run(pipeline, *args, **kwargs)
        native_results.append(result)
        return result

    # Keep the actual result so we also see the warnings appended by the
    # worker after the native pipeline finishes, before event aggregation.
    with monkeypatch.context() as signed_observer:
        signed_observer.setattr(service.AnalysisPipeline, "run", observe_native_result)
        service.execute_analysis(run_id, raise_on_failure=True)
    (native_result,) = native_results
    signed_warnings = tuple(native_result.warnings)

    def publication_advisory(document):
        prefix = f"/api/v1/projects/{material.project_id}/documents/{document['id']}"
        response = state.client.get(prefix + "/publication-review-status", params={
            "document_version": document["version"],
            "context_revision": document["narrative_context"]["context_revision"],
        })
        assert response.status_code == 200, response.text
        return response.json()

    # With only the signed completed report, known bad JSON did not participate
    # and the actual Markdown replacement is not a structured exclusion.
    excluded = publication_advisory(material.bad)
    included = publication_advisory(material.plain)
    assert excluded["status"] == "not_found" and excluded["report"] is None
    assert included["status"] == "found" and included["report"]["run_id"] == run_id
    service.execute_analysis(legacy_id, raise_on_failure=True)
    run_url = f"/api/v1/analysis-runs/{run_id}"
    response = state.client.get(run_url)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "completed" and report["input_snapshot_available"]
    assert (report["prompt_tokens"], report["completion_tokens"]) == (0, 0)
    assert {(row["document_id"], row["document_version"], row["batch_role"])
            for row in report["input_documents"]} == {
        (key, document["version"], role) for key, (document, _body, role) in material.sources.items()
    }

    with state.sessions() as db:
        diagnostic = db.get(AnalysisDiagnosticRow, run_id).payload
        assert [(row["document_id"], row["item_index"])
                for row in diagnostic[STRUCTURED_INPUT_EXCLUSIONS_KEY]] == [(material.bad["id"], 2)]
        assert set(diagnostic["review_batch"]["target_document_ids"]) == {
            material.structured["id"], material.plain["id"],
        }
        warnings = list(db.scalars(select(RunEventRow.message).where(
            RunEventRow.run_id == run_id, RunEventRow.stage == "warning",
        )))
        def named_json_warnings(name):
            prefixes = tuple(f"{name}: {kind}" for kind in (
                "JSON 指令数组第 ", "JSON parse error:", "JSON 指令解析第 ",
            ))
            return tuple(warning for warning in signed_warnings if warning.startswith(prefixes))

        bad_warning = (
            f"{material.bad['name']}: JSON 指令数组第 2 项应是文本。"
            "原稿仍冻结，但该稿未参与本次审查；请改正后用修订稿重新发起。"
        )
        assert named_json_warnings(material.bad["name"]) == (bad_warning,)
        assert named_json_warnings(material.plain["name"]) == ()
        # Persisted events may group unrelated documents' warnings. Confirm
        # the known bad warning is published, not where other substrings land.
        assert any(message == bad_warning or message.startswith(bad_warning + "；") for message in warnings)
        records = list(db.scalars(select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)))
        assert material.bad["id"] not in {row.evidence["document_id"] for row in records}
        facts = [row for row in records if row.kind == "fact" and row.attrs.get("subject") == "刻纹尺"]
        assert {row.evidence["document_id"] for row in facts} == {material.history["id"], material.structured["id"]}
        stored, = list(db.scalars(select(IssueRow).where(IssueRow.run_id == run_id)))
        assert stored.report_class == "formal" and stored.category == "fact_conflict"
        assert stored.extra["subject"] == "刻纹尺" and stored.extra["predicate"] == "尺身材质"
        record_ids = {row.evidence["document_id"]: row.id for row in facts}
        saved_issue_id = stored.id
        legacy_payload = db.get(AnalysisDiagnosticRow, legacy_id).payload
        assert [(row["document_id"], row["item_index"])
                for row in legacy_payload[STRUCTURED_INPUT_EXCLUSIONS_KEY]] == [(material.plain["id"], 2)]
        assert db.get(AnalysisRunRow, legacy_id).status == "completed"
        assert db.scalar(select(func.count()).select_from(IssueRow).where(IssueRow.run_id == legacy_id)) == 0

    response = state.client.get(run_url + "/issues")
    assert response.status_code == 200, response.text
    issue, = response.json()
    assert issue["id"] == saved_issue_id and issue["report_class"] == "formal"
    assert len(issue["evidence"]) == 2
    assert {row["document_id"] for row in issue["evidence"]} == set(record_ids)
    for index, span in enumerate(issue["evidence"]):
        document, body, _role = material.sources[span["document_id"]]
        assert span["line_start"] == span["line_end"] == 3
        assert span["text"] == body.splitlines()[2]
        for kind, item_id, evidence_index in (("issue", issue["id"], index),
                                              ("record", record_ids[span["document_id"]], 0)):
            response = state.client.get(run_url + "/evidence-preview", params={
                "kind": kind, "item_id": item_id, "evidence_index": evidence_index,
            })
            assert response.status_code == 200, response.text
            reader = response.json()
            assert reader["run"] == {"id": run_id, "project_id": material.project_id}
            assert reader["source"]["availability"] == "full_context"
            assert reader["source"]["provenance"] == "run_input"
            assert reader["source"]["source_run_id"] == run_id
            assert reader["source"]["document_version"] == document["version"]
            assert reader["source"]["content_sha256"] == sha256(body.encode("utf-8")).hexdigest()
            assert reader["reference"]["text"] == body.splitlines()[2]
            assert reader["reference"]["line_start"] == reader["reference"]["line_end"] == 3
            assert [line["text"] for line in reader["lines"]] == body.splitlines()
            assert [line["line_number"] for line in reader["lines"] if line["is_evidence"]] == [3]

    response = state.client.get(run_url + "/export.md")
    assert response.status_code == 200, response.text
    markdown = response.text
    assert "一致性问题：1 条" in markdown and "白银" in markdown and "赤铜" in markdown
    assert "第 3 行，版本 2" in markdown and "第 3 行，版本 1" in markdown
    for key in record_ids:
        assert "\n".join(_quoted(material.sources[key][1].splitlines()[2])) in markdown
    response = state.client.post(run_url + "/revision-packet.zip", json={
        "issue_ids": [issue["id"]], "document_ids": list(record_ids),
    })
    assert response.status_code == 200, response.text
    with ZipFile(BytesIO(response.content)) as archive:
        task = archive.read("修订任务.md").decode("utf-8")
        assert "· v2，第 3 行" in task and "· v1，第 3 行" in task
        assert "原文未随包导出，或这处出处无法核对。" not in task.split("**原文位置**", 1)[1]
        bodies = [archive.read(name) for name in archive.namelist()
                  if name not in {"资料目录.md", "修订任务.md"}]
        assert sorted(bodies) == sorted(material.sources[key][1].encode("utf-8") for key in record_ids)

    impact = state.client.get(run_url + "/material-impact")
    assert impact.status_code == 200, impact.text
    assert impact.json()["recheck"]["can_prepare"] is False
    assert impact.json()["recheck"]["reason"] == "recheck_review_format_incompatible"
    assert impact.json()["recheck"]["inputs_changed"] is None
    assert impact.json()["recheck"]["input_signature"] is None
    assert impact.json()["summary"]["changed_sources"] == 0 and not impact.json()["sources"]["items"]
    recheck = state.client.post(run_url + "/rechecks", json={})
    assert recheck.status_code == 409, recheck.text
    assert recheck.json()["detail"]["code"] == "recheck_review_format_incompatible"
    assert _run_count(state) == 2 and state.dispatched == [run_id, legacy_id] and not state.attempts
    with capsys.disabled():
        print("P109A signed native format review: persisted issue, exact frozen reader and exports; unsigned unchanged")


def _mixed_json_history(state, shape):
    client = state.client
    project_id = _project(client)["id"]
    fact = "@fact subject=测潮标 predicate=外框材质 value=铜"
    if shape == "singleton":
        body = '{"directives": [\n  \n    ' + json.dumps(fact, ensure_ascii=True) + '\n]}\n'
    elif shape == "compact":
        body = json.dumps({"directives": [fact]}, ensure_ascii=True)
    else:
        body = json.dumps({"directives": [fact, {"note": "示例说明"}]}, ensure_ascii=True)
    history = _document(
        client, project_id, name="tide-log.json", role="chapter", publication="published", content=body,
    )
    previous = _document(
        client, project_id, name="tide-draft.json", role="chapter", publication="draft",
        content='{"directives":[]}',
    )
    prose = "# 验潮\n\n@fact subject=测潮标 predicate=外框材质 value=银\n"
    target = _document(
        client, project_id, name="tide-draft-v2.md", role="chapter", publication="draft",
        content=prose, replace_document_id=previous["id"],
    )
    assert (target["name"], target["version"]) == ("tide-draft.json", 2)
    return SimpleNamespace(
        project_id=project_id, target=target, history=history,
        sources={target["id"]: prose, history["id"]: body},
        intent={"mode": "draft_review", "character_review_enabled": False,
                "target_document_ids": [target["id"]]},
        launch=f"/api/v1/projects/{project_id}/analysis-runs",
    )


@pytest.mark.parametrize("shape", ("singleton", "compact", "bad_item"))
def test_v2_same_format_json_history_never_exports_an_unreadable_formal_evidence(
    cross_format_api, monkeypatch, capsys, shape,
):
    state = cross_format_api
    material = _mixed_json_history(state, shape)
    response = state.client.post(material.launch + "/input-plan", json=material.intent)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert [row["document_id"] for row in plan["backgrounds"]] == [material.history["id"]]
    assert [row["document_id"] for row in plan["targets"]] == [material.target["id"]]
    preflight = plan["structured_background_preflight"]
    if shape == "bad_item":
        assert preflight["status"] == "checked"
        assert [(row["document_id"], row["invalid_item_index"]) for row in preflight["items"]] == [
            (material.history["id"], 2),
        ]
    else:
        assert preflight["items"] == []
        assert preflight["status"] == ("checked" if shape == "singleton" else "unavailable")
        assert preflight["unchecked_count"] == (0 if shape == "singleton" else 1)

    launched = state.client.post(material.launch, json={
        **material.intent, "expected_review_plan_signature": plan["plan_signature"],
    })
    assert launched.status_code == 202, launched.text
    run_id = launched.json()["id"]
    assert state.dispatched == [run_id]

    def forbidden_provider(*_args, **_kwargs):
        pytest.fail("unlocatable history must stop before provider resolution")

    with monkeypatch.context() as guard:
        if shape == "compact":
            guard.setattr(service, "runtime_for_analysis_run", forbidden_provider)
        service.execute_analysis(run_id, raise_on_failure=shape != "compact")
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert REVIEW_FORMAT_COVERAGE_KEY in run.batch_coverage
        assert (run.prompt_tokens, run.completion_tokens) == (0, 0)
        frozen = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert {row.document_id: row.content for row in frozen} == material.sources
        assert {row.document_id: db.get(AnalysisRunInputReviewFormatRow, row.id).interpretation_kind
                for row in frozen} == {
            material.history["id"]: "json_directives", material.target["id"]: "plain_text",
        }
        issues = list(db.scalars(select(IssueRow).where(IssueRow.run_id == run_id)))
        records = list(db.scalars(select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)))
        diagnostic = db.get(AnalysisDiagnosticRow, run_id)
        exclusions = diagnostic.payload.get(STRUCTURED_INPUT_EXCLUSIONS_KEY, []) if diagnostic else []
        if shape == "compact":
            assert run.status == "failed" and run.error == REVIEW_FORMAT_JSON_UNLOCATABLE
            assert not issues and not records and not exclusions
        elif shape == "bad_item":
            assert run.status == "completed" and not issues
            assert {row.evidence["document_id"] for row in records if row.kind == "fact"} == {
                material.target["id"],
            }
            assert [(item["document_id"], item["item_index"]) for item in exclusions] == [
                (material.history["id"], 2),
            ]
        else:
            assert run.status == "completed" and not exclusions
            issue, = issues
            assert issue.report_class == "formal" and issue.category == "fact_conflict"
            assert {row.evidence["document_id"] for row in records if row.kind == "fact"} == set(material.sources)

    if shape == "singleton":
        url = f"/api/v1/analysis-runs/{run_id}"
        response = state.client.get(url + "/issues")
        assert response.status_code == 200
        item, = response.json()
        assert {span["document_id"] for span in item["evidence"]} == set(material.sources)
        for index, span in enumerate(item["evidence"]):
            body = material.sources[span["document_id"]]
            expected_raw = body.splitlines()[2]
            assert span["line_start"] == span["line_end"] == 3 and span["text"] == expected_raw
            received = state.client.get(url + "/evidence-preview", params={
                "kind": "issue", "item_id": item["id"], "evidence_index": index,
            })
            assert received.status_code == 200, received.text
            reader = received.json()
            assert reader["source"]["availability"] == "full_context"
            assert reader["source"]["content_sha256"] == sha256(body.encode("utf-8")).hexdigest()
            assert reader["reference"]["text"] == expected_raw
            assert reader["reference"]["line_start"] == reader["reference"]["line_end"] == 3
        export = state.client.get(url + "/export.md")
        assert export.status_code == 200 and "一致性问题：1 条" in export.text
        assert all("\n".join(_quoted(body.splitlines()[2])) in export.text for body in material.sources.values())
    assert not state.attempts
    with capsys.disabled():
        print(f"P110_NATIVE_MIXED_JSON_HISTORY_{shape.upper()}")



def test_cross_format_signed_submission_and_worker_reject_model_policy_drift(cross_format_api, monkeypatch, capsys):
    state = cross_format_api
    material = _materials(state)
    plan = _preview(state, material)
    provider_resolutions = []

    def forbidden_provider(*_args, **_kwargs):
        provider_resolutions.append(True)
        raise AssertionError("an incompatible format policy must stop before resolving a provider")

    payload = {**material.intent, "expected_review_plan_signature": plan["plan_signature"]}
    with monkeypatch.context() as drift:
        drift.setattr(main, "settings", state.settings.model_copy(update={"enable_model_extraction": True}))
        drift.setattr(main, "account_provider_runtime", forbidden_provider)
        denied = state.client.post(material.launch, json=payload)
    assert denied.status_code == 409, denied.text
    assert denied.json()["detail"]["code"] == "review_format_policy_incompatible"
    assert _run_count(state) == 0 and not state.dispatched and not provider_resolutions

    accepted = state.client.post(material.launch, json=payload)
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]
    assert state.dispatched == [run_id]
    with monkeypatch.context() as drift:
        changed = state.settings.model_copy(update={"enable_review_agent": True})
        drift.setattr(service, "get_settings", lambda: changed)
        drift.setattr(service, "runtime_for_analysis_run", forbidden_provider)
        service.execute_analysis(run_id)
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "failed" and run.error
        assert (run.prompt_tokens, run.completion_tokens) == (0, 0)
        assert db.scalar(select(func.count()).select_from(AnalysisRunInputRow)
                         .where(AnalysisRunInputRow.run_id == run_id)) == len(material.sources)
        assert db.scalar(select(func.count()).select_from(IssueRow).where(IssueRow.run_id == run_id)) == 0
        assert db.scalar(select(func.count()).select_from(AnalysisRecordRow)
                         .where(AnalysisRecordRow.run_id == run_id)) == 0
    assert not provider_resolutions and not state.attempts
    with capsys.disabled():
        print("P110_NATIVE_CONFIGURATION_DRIFT_ZERO_PROVIDER")


def _one_affected_json(state, body):
    project_id = _project(state.client)["id"]
    history_text = "# 旧库登记\n\n@fact subject=测风环 predicate=边框材质 value=竹\n"
    history = _document(state.client, project_id, name="wind-registry.md", role="chapter",
                        publication="published", content=history_text)
    previous = _document(state.client, project_id, name="wind-opening.md", role="chapter",
                         publication="draft", content="开馆稿尚未填写。")
    target = _document(state.client, project_id, name="wind-import.json", role="chapter",
                       publication="draft", content=body, replace_document_id=previous["id"])
    assert (target["name"], target["version"]) == ("wind-opening.md", 2)
    return SimpleNamespace(
        project_id=project_id, target=target, history=history,
        sources={target["id"]: body, history["id"]: history_text},
        intent={"mode": "draft_review", "character_review_enabled": False,
                "target_document_ids": [target["id"]]},
        launch=f"/api/v1/projects/{project_id}/analysis-runs",
    )


@pytest.mark.parametrize("shape", ("two_strings_same_line", "invalid_item_two_only_target"))
def test_unsupported_or_only_excluded_typed_json_fails_without_inventing_a_result(
    cross_format_api, monkeypatch, capsys, shape,
):
    state = cross_format_api
    fact = "@fact subject=测风环 predicate=边框材质 value=银"
    second = fact if shape == "two_strings_same_line" else {"note": "对象项不是剧情事实。"}
    body = json.dumps({"directives": [fact, second]}, ensure_ascii=True, separators=(",", ":")) + "\r\n"
    material = _one_affected_json(state, body)
    response = state.client.post(material.launch + "/input-plan", json=material.intent)
    assert response.status_code == 200, response.text
    plan = response.json()
    notice = plan["structured_input_preflight"]
    if shape == "two_strings_same_line":
        assert notice["status"] in {"unavailable", "partial"}
        assert notice["unchecked_count"] == 1 and notice["items"] == []
        expected_error = REVIEW_FORMAT_JSON_UNLOCATABLE
    else:
        assert notice["status"] == "checked"
        assert [(row["document_id"], row["invalid_item_index"])
                for row in notice["items"]] == [(material.target["id"], 2)]
        expected_error = service.NO_REVIEWABLE_STRUCTURED_INPUT_ERROR
    started = state.client.post(material.launch, json={
        **material.intent, "expected_review_plan_signature": plan["plan_signature"],
    })
    assert started.status_code == 202, started.text
    run_id = started.json()["id"]
    assert state.dispatched == [run_id]
    provider_resolutions = []

    def forbidden_provider(*_args, **_kwargs):
        provider_resolutions.append(True)
        raise AssertionError("unreviewable JSON must fail before resolving a provider")

    with monkeypatch.context() as blocked:
        blocked.setattr(service, "runtime_for_analysis_run", forbidden_provider)
        service.execute_analysis(run_id)
    response = state.client.get(f"/api/v1/analysis-runs/{run_id}")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "failed" and report["error"] == expected_error
    assert (report["prompt_tokens"], report["completion_tokens"]) == (0, 0)
    with state.sessions() as db:
        inputs = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert {row.document_id: row.content for row in inputs} == material.sources
        assert all(row.content_sha256 == sha256(row.content.encode("utf-8")).hexdigest() for row in inputs)
        assert db.scalar(select(func.count()).select_from(IssueRow).where(IssueRow.run_id == run_id)) == 0
        assert db.scalar(select(func.count()).select_from(AnalysisRecordRow)
                         .where(AnalysisRecordRow.run_id == run_id)) == 0
        diagnostic = db.get(AnalysisDiagnosticRow, run_id)
        payload = diagnostic.payload if diagnostic else {}
        assert "provenance" not in payload
        if shape == "two_strings_same_line":
            assert not payload.get(STRUCTURED_INPUT_EXCLUSIONS_KEY)
        else:
            assert [(row["document_id"], row["item_index"])
                    for row in payload[STRUCTURED_INPUT_EXCLUSIONS_KEY]] == [(material.target["id"], 2)]
        terminal = list(db.scalars(select(RunEventRow).where(
            RunEventRow.run_id == run_id, RunEventRow.stage.in_(("completed", "failed", "cancelled")),
        )))
        assert len(terminal) == 1 and terminal[0].stage == "failed"
        assert terminal[0].message == expected_error
    assert not provider_resolutions and not state.attempts
    with capsys.disabled():
        print(f"P110_NATIVE_TYPED_TERMINAL_{shape.upper()}")


@pytest.mark.parametrize("affected", (False, True))
def test_v1_compatibility_requires_unchanged_interpretation_and_v2_never_downgrades(cross_format_api, capsys, affected):
    state = cross_format_api
    assertion = "@fact subject=测风环 predicate=边框材质 value=银"
    body = '{\r\n  "directives": [\r\n    ' + json.dumps(assertion, ensure_ascii=True) + '\r\n  ]\r\n}\r\n'
    if affected:
        material = _one_affected_json(state, body)
    else:
        project_id = _project(state.client)["id"]
        history_text = "# 旧库登记\n\n@fact subject=测风环 predicate=边框材质 value=竹\n"
        history = _document(state.client, project_id, name="wind-registry.md", role="chapter",
                            publication="published", content=history_text)
        target_text = "# 开馆章\n\n" + assertion + "\n"
        target = _document(state.client, project_id, name="wind-opening.md", role="chapter",
                           publication="draft", content=target_text)
        material = SimpleNamespace(
            project_id=project_id, target=target, history=history,
            sources={target["id"]: target_text, history["id"]: history_text},
            intent={"mode": "draft_review", "character_review_enabled": False,
                    "target_document_ids": [target["id"]]},
            launch=f"/api/v1/projects/{project_id}/analysis-runs",
        )
    request = main.AnalysisRunIntentIn(**material.intent)
    # Recreate an actual pre-change preview from the unchanged public v1
    # builder and current authorized selector. There is no receipt/run yet.
    with state.sessions() as db:
        contexts = {}
        documents, roles, coverage = main._review_batch_selection(
            db, project_id=material.project_id, payload=request, selected_contexts_out=contexts,
        )
        legacy_plan = build_review_input_plan(
            db, project_id=material.project_id, documents=documents, batch_roles=roles,
            coverage=coverage, narrative_contexts=contexts,
        )
    fresh = state.client.post(material.launch + "/input-plan", json=material.intent)
    assert fresh.status_code == 200, fresh.text
    fresh_signature = fresh.json()["plan_signature"]
    assert (legacy_plan["plan_signature"] != fresh_signature) is affected
    assert _run_count(state) == 0 and not state.dispatched
    response = state.client.post(material.launch, json={
        **material.intent, "expected_review_plan_signature": legacy_plan["plan_signature"],
    })
    if affected:
        # A public digest cannot distinguish a pre-change preview from an
        # intentional downgrade. Changed interpretation requires a fresh v2
        # confirmation and must not silently run the old parser.
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "review_input_plan_changed"
        assert _run_count(state) == 0 and not state.dispatched
        response = state.client.post(material.launch, json={
            **material.intent, "expected_review_plan_signature": fresh_signature,
        })
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    assert state.dispatched == [run_id]
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.batch_coverage["expected_review_plan_signature"] == fresh_signature
        assert (REVIEW_FORMAT_COVERAGE_KEY in run.batch_coverage) is affected
        assert db.scalar(select(func.count()).select_from(AnalysisRunInputReviewFormatRow)
                         .join(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)) == (
            len(material.sources) if affected else 0
        )
    service.execute_analysis(run_id, raise_on_failure=True)
    with state.sessions() as db:
        assert db.get(AnalysisRunRow, run_id).status == "completed"
        assert db.scalar(select(func.count()).select_from(IssueRow).where(IssueRow.run_id == run_id)) == 1
        inputs = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert {row.document_id: row.content for row in inputs} == material.sources
    assert not state.attempts
    with capsys.disabled():
        print("P110_NATIVE_SIGNATURE_CHANGED_RECHECK" if affected else "P110_NATIVE_LEGACY_FIRST_ACCEPTED")


def test_cross_format_publish_invariant_detects_a_changed_frozen_proof_after_comparison(
    cross_format_api, monkeypatch, capsys,
):
    state = cross_format_api
    material = _materials(state)
    plan = _preview(state, material)
    response = state.client.post(material.launch, json={
        **material.intent, "expected_review_plan_signature": plan["plan_signature"],
    })
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    real_run = service.AnalysisPipeline.run
    compared = []

    def damage_after_comparison(pipeline, *args, **kwargs):
        result = real_run(pipeline, *args, **kwargs)
        assert any(issue.category.value == "fact_conflict" for issue in result.issues)
        compared.append(True)
        with state.sessions.begin() as writer:
            source = writer.scalar(select(AnalysisRunInputRow.id).where(
                AnalysisRunInputRow.run_id == run_id,
                AnalysisRunInputRow.document_id == material.structured["id"],
            ))
            proof = writer.get(AnalysisRunInputReviewFormatRow, source)
            assert proof is not None
            proof.binding_sha256 = "0" * 64
        return result

    monkeypatch.setattr(service.AnalysisPipeline, "run", damage_after_comparison)
    service.execute_analysis(run_id)
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "failed" and run.error == REVIEW_FORMAT_PROOF_UNAVAILABLE
        assert db.scalar(select(func.count()).select_from(IssueRow).where(IssueRow.run_id == run_id)) == 0
        assert db.scalar(select(func.count()).select_from(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)) == 0
    assert compared == [True] and not state.attempts
    with capsys.disabled():
        print("P110_NATIVE_PROOF_DRIFT_NO_RESULT")


def test_real_docx_logical_name_survives_bad_json_and_corrected_frozen_review(cross_format_api, capsys):
    from xml.sax.saxutils import escape

    from app.db import DocumentRevisionReviewFormatRow, DocumentRow
    from tests.test_docx_import import make_docx

    state = cross_format_api
    client = state.client
    project_id = _project(client)["id"]
    upload_url = f"/api/v1/projects/{project_id}/documents"
    launch = f"/api/v1/projects/{project_id}/analysis-runs"
    history_text = "# 纸桥馆器物录\n\n@fact subject=巡馆牌 predicate=牌面材质 value=乌木\n"
    history = _document(client, project_id, name="card-registry.md", role="chapter",
                        publication="published", content=history_text)
    original_lines = [
        "纸桥馆开馆稿",
        "@fact subject=巡馆牌 predicate=牌面材质 value=乌木",
        # Literal JSON printed in Word is prose, not a JSON upload.
        '{"directives":["工具格式举例",{"note":"对象仅作排版展示"}]}',
    ]
    original_text = "\n".join(original_lines)
    original_bytes = make_docx("".join(
        f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in original_lines
    ))
    context = json.dumps({"resolution_state": "confirmed", "publication_status": "draft",
                          "scope": {"timeline_key": "main"}})

    def upload(filename, payload, media_type, *, replaces=None):
        fields = {"document_role": "chapter", "narrative_context": context}
        if replaces is not None:
            fields["replace_document_id"] = replaces
        response = client.post(upload_url, files={"file": (filename, payload, media_type)}, data=fields)
        assert response.status_code == 201, response.text
        return response.json()

    def intent(document):
        return {"mode": "draft_review", "character_review_enabled": False,
                "target_document_ids": [document["id"]]}

    def preview(document):
        response = client.post(launch + "/input-plan", json=intent(document))
        assert response.status_code == 200, response.text
        value = response.json()
        assert [(row["document_id"], row["document_version"]) for row in value["targets"]] == [
            (document["id"], document["version"]),
        ]
        assert {row["document_id"] for row in value["backgrounds"]} == {history["id"]}
        assert value["structured_input_preflight"]["status"] == "checked"
        assert value["structured_input_preflight"]["unchecked_count"] == 0
        return value

    def start(document, plan):
        response = client.post(launch, json={
            **intent(document), "expected_review_plan_signature": plan["plan_signature"],
        })
        assert response.status_code == 202, response.text
        return response.json()["id"]

    original = upload("opening.docx", original_bytes,
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert (original["name"], original["version"], original["uploaded_format"]) == ("opening.docx", 1, "docx")
    with state.sessions() as db:
        assert db.get(DocumentRow, original["id"]).content == original_text
        assert db.get(DocumentRevisionReviewFormatRow, original["id"]).interpretation_kind == "plain_text"
    original_plan = preview(original)
    assert original_plan["structured_input_preflight"]["items"] == []
    # The actual Word upload keeps the pre-existing ordinary plan bytes. No
    # worker is needed for this control; only corrected v3 is executed below.
    with state.sessions() as db:
        contexts = {}
        documents, roles, coverage = main._review_batch_selection(
            db, project_id=project_id, payload=main.AnalysisRunIntentIn(**intent(original)),
            selected_contexts_out=contexts,
        )
        legacy_plan = build_review_input_plan(
            db, project_id=project_id, documents=documents, batch_roles=roles,
            coverage=coverage, narrative_contexts=contexts,
        )
        assert original_plan["plan_signature"] == legacy_plan["plan_signature"]
    assert _run_count(state) == 0 and not state.dispatched

    assertion = "@fact subject=巡馆牌 predicate=牌面材质 value=白瓷"
    bad_text = json.dumps({"directives": [assertion, {"note": "第二项不是文本指令"}]}, ensure_ascii=True) + "\r\n"
    bad = upload("opening-data.json", bad_text.encode("utf-8"), "application/json", replaces=original["id"])
    assert (bad["name"], bad["version"], bad["uploaded_format"]) == ("opening.docx", 2, "json")
    assert (bad["replaces_document_id"], bad["replaces_document_version"]) == (original["id"], 1)
    bad_plan = preview(bad)
    notices = bad_plan["structured_input_preflight"]["items"]
    assert [(row["document_id"], row["document_version"], row["invalid_item_index"], row["format_origin"])
            for row in notices] == [(bad["id"], 2, 2, "verified_json_revision")]
    with state.sessions() as db:
        assert db.get(DocumentRow, bad["id"]).content == bad_text
        bad_format = db.get(DocumentRevisionReviewFormatRow, bad["id"])
        assert (bad_format.document_version, bad_format.content_sha256, bad_format.interpretation_kind) == (
            2, sha256(bad_text.encode("utf-8")).hexdigest(), "json_directives",
        )

    corrected_text = ('{\r\n  "directives": [\r\n    ' + json.dumps(assertion, ensure_ascii=True)
                      + '\r\n  ]\r\n}\r\n')
    corrected = upload("opening-fixed.json", corrected_text.encode("utf-8"), "application/json", replaces=bad["id"])
    assert (corrected["name"], corrected["version"], corrected["uploaded_format"]) == ("opening.docx", 3, "json")
    assert (corrected["replaces_document_id"], corrected["replaces_document_version"]) == (bad["id"], 2)
    corrected_plan = preview(corrected)
    assert corrected_plan["structured_input_preflight"]["items"] == []
    assert corrected_plan["plan_signature"] != bad_plan["plan_signature"]
    stale = client.post(launch, json={
        **intent(corrected), "expected_review_plan_signature": bad_plan["plan_signature"],
    })
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "review_input_plan_changed"
    assert _run_count(state) == 0 and state.dispatched == []
    run_id = start(corrected, corrected_plan)
    service.execute_analysis(run_id, raise_on_failure=True)
    expected_sources = {history["id"]: (1, history_text), corrected["id"]: (3, corrected_text)}
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "completed" and REVIEW_FORMAT_COVERAGE_KEY in run.batch_coverage
        assert (run.prompt_tokens, run.completion_tokens) == (0, 0)
        frozen = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert {row.document_id: (row.document_version, row.content) for row in frozen} == expected_sources
        assert all(row.content_sha256 == sha256(row.content.encode("utf-8")).hexdigest() for row in frozen)
        assert {row.document_id: db.get(AnalysisRunInputReviewFormatRow, row.id).interpretation_kind for row in frozen} == {
            history["id"]: "plain_text", corrected["id"]: "json_directives",
        }
        assert db.get(DocumentRow, original["id"]).content == original_text
        assert db.get(DocumentRow, bad["id"]).content == bad_text
        assert db.get(DocumentRow, corrected["id"]).content == corrected_text
        assert not db.get(DocumentRow, original["id"]).active and not db.get(DocumentRow, bad["id"]).active
        assert db.get(DocumentRow, corrected["id"]).active
        assert not db.get(AnalysisDiagnosticRow, run_id).payload.get(STRUCTURED_INPUT_EXCLUSIONS_KEY)
        stored, = list(db.scalars(select(IssueRow).where(IssueRow.run_id == run_id)))
        assert stored.report_class == "formal" and stored.category == "fact_conflict"
        assert stored.extra["subject"] == "巡馆牌" and stored.extra["predicate"] == "牌面材质"
        records = list(db.scalars(select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)))
        facts = [row for row in records if row.kind == "fact" and row.attrs.get("subject") == "巡馆牌"]
        record_ids = {row.evidence["document_id"]: row.id for row in facts}
        assert set(record_ids) == set(expected_sources) and len(facts) == 2
        issue_id = stored.id
    run_url = f"/api/v1/analysis-runs/{run_id}"
    response = client.get(run_url)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "completed" and report["input_snapshot_available"]
    assert {(row["document_id"], row["document_name"], row["document_version"], row["batch_role"])
            for row in report["input_documents"]} == {
        (history["id"], "card-registry.md", 1, "background"),
        (corrected["id"], "opening.docx", 3, "target"),
    }
    response = client.get(run_url + "/issues")
    assert response.status_code == 200, response.text
    issue, = response.json()
    assert issue["id"] == issue_id and issue["report_class"] == "formal"
    assert len(issue["evidence"]) == 2 and {span["document_id"] for span in issue["evidence"]} == set(expected_sources)
    for index, span in enumerate(issue["evidence"]):
        doc_id = span["document_id"]
        version, source_text = expected_sources[doc_id]
        assert span["line_start"] == span["line_end"] == 3
        assert span["text"] == source_text.splitlines()[2]
        for kind, item_id, evidence_index in (("issue", issue_id, index), ("record", record_ids[doc_id], 0)):
            response = client.get(run_url + "/evidence-preview", params={
                "kind": kind, "item_id": item_id, "evidence_index": evidence_index,
            })
            assert response.status_code == 200, response.text
            reader = response.json()
            assert reader["run"] == {"id": run_id, "project_id": project_id}
            assert reader["source"]["availability"] == "full_context" and reader["source"]["provenance"] == "run_input"
            assert reader["source"]["source_run_id"] == run_id and reader["source"]["document_version"] == version
            assert reader["source"]["content_sha256"] == sha256(source_text.encode("utf-8")).hexdigest()
            assert reader["reference"]["text"] == source_text.splitlines()[2]
            assert reader["reference"]["line_start"] == reader["reference"]["line_end"] == 3
            assert [line["text"] for line in reader["lines"]] == source_text.splitlines()
            assert [line["line_number"] for line in reader["lines"] if line["is_evidence"]] == [3]
    assert _run_count(state) == 1 and state.dispatched == [run_id]
    assert not state.attempts
    with capsys.disabled():
        print("P111_DOCX_LOGICAL_JSON_NATIVE_REVIEW_OK", flush=True)


def _long_markdown_filename(prefix, length):
    name = prefix.ljust(length - 3, "a") + ".md"
    assert len(name) == length
    return name


def _upload_long_name_fixture(state, project_id, name, publication, body, *, replaces=None):
    form = {"document_role": "chapter", "narrative_context": json.dumps({
        "resolution_state": "confirmed", "publication_status": publication,
        "scope": {"timeline_key": "main"},
    })}
    if replaces is not None:
        form["replace_document_id"] = replaces
    response = state.client.post(
        f"/api/v1/projects/{project_id}/documents",
        files={"file": (name, body.encode("utf-8"), "application/json" if name.endswith(".json") else "text/markdown")},
        data=form,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _long_name_v1_plan(state, project_id, target_ids):
    intent = {"mode": "draft_review", "character_review_enabled": False, "target_document_ids": target_ids}
    request = main.AnalysisRunIntentIn(**intent)
    with state.sessions() as db:
        contexts = {}
        documents, roles, coverage = main._review_batch_selection(
            db, project_id=project_id, payload=request, selected_contexts_out=contexts,
        )
        v1 = build_review_input_plan(
            db, project_id=project_id, documents=documents, batch_roles=roles,
            coverage=coverage, narrative_contexts=contexts,
        )
    return f"/api/v1/projects/{project_id}/analysis-runs", intent, v1


def _assert_long_name_proof_rejected(state, launch, intent, v1):
    preview = state.client.post(launch + "/input-plan", json=intent)
    submitted = state.client.post(launch, json={**intent, "expected_review_plan_signature": v1["plan_signature"]})
    for response in (preview, submitted):
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "review_format_proof_unavailable"
    assert _run_count(state) == 0 and not state.dispatched and not state.attempts


def test_native_long_name_unchanged_review_preserves_v1_preview_and_first_launch(cross_format_api, capsys):
    from app.db import DocumentRevisionReviewFormatRow, DocumentRow

    state = cross_format_api
    project_id = _project(state.client)["id"]
    expected = {}
    targets, legacy_ids = [], []
    for proof, width, publication in (
        ("legacy", 255, "draft"), ("legacy", 256, "published"),
        ("typed", 255, "published"), ("typed", 256, "draft"),
    ):
        name = _long_markdown_filename(proof, width)
        body = f"# 合成{proof}正文 {width}\r\n窗台铺着银灰石。\r\n"
        doc = _upload_long_name_fixture(state, project_id, name, publication, body)
        assert (doc["name"], doc["version"], doc["uploaded_format"]) == (name, 1, "markdown")
        expected[doc["id"]] = (name, 1, body)
        if publication == "draft":
            targets.append(doc["id"])
        if proof == "legacy":
            legacy_ids.append(doc["id"])

    # SQLite accepted these names on upload. Emulate untouched pre-0027 rows
    # by removing both new fields only; do not modify old name/content/context.
    with state.sessions.begin() as db:
        for doc_id, (_name, version, body) in expected.items():
            row = db.get(DocumentRow, doc_id)
            proof = db.get(DocumentRevisionReviewFormatRow, doc_id)
            assert row.review_format_version == 1
            assert (proof.interpretation_kind, proof.document_version, proof.content_sha256) == (
                "plain_text", version, sha256(body.encode("utf-8")).hexdigest(),
            )
            if doc_id in legacy_ids:
                row.review_format_version = None
                db.delete(proof)

    launch, intent, v1 = _long_name_v1_plan(state, project_id, targets)
    preview = state.client.post(launch + "/input-plan", json=intent)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["plan_signature"] == v1["plan_signature"]
    assert {row["document_id"] for row in plan["targets"]} == set(targets)
    assert {row["document_id"] for row in plan["backgrounds"]} == set(expected) - set(targets)
    assert {row["document_id"]: (row["document_name"], row["document_version"])
            for row in plan["targets"] + plan["backgrounds"]} == {
        doc_id: (name, version) for doc_id, (name, version, _body) in expected.items()
    }
    assert _run_count(state) == 0 and not state.dispatched
    accepted = state.client.post(launch, json={**intent, "expected_review_plan_signature": v1["plan_signature"]})
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "queued" and run.batch_coverage["expected_review_plan_signature"] == v1["plan_signature"]
        assert REVIEW_FORMAT_COVERAGE_KEY not in run.batch_coverage
        assert db.scalar(select(func.count()).select_from(AnalysisRunInputReviewFormatRow)) == 0
        frozen = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert len(frozen) == len(expected)
        assert {row.document_id: (row.document_name, row.document_version, row.content) for row in frozen} == expected
        assert all(row.content_sha256 == sha256(row.content.encode("utf-8")).hexdigest() for row in frozen)
    assert _run_count(state) == 1 and state.dispatched == [run_id] and not state.attempts
    with capsys.disabled():
        print("P119_NATIVE_LONG_NAMES_V1_FIRST_ACCEPTED")


@pytest.mark.parametrize("long_member", ("affected_target", "inherited_background"))
def test_native_long_names_cannot_downgrade_affected_v2_review(cross_format_api, capsys, long_member):
    from app.db import DocumentRevisionReviewFormatRow, DocumentRow

    state = cross_format_api
    project_id = _project(state.client)["id"]
    target_name = _long_markdown_filename("draft", 256) if long_member == "affected_target" else "draft.md"
    history_name = _long_markdown_filename("history", 256) if long_member == "inherited_background" else "history.md"
    old = _upload_long_name_fixture(state, project_id, target_name, "draft", "旧稿：轮架是铜。")
    history = _upload_long_name_fixture(state, project_id, history_name, "published", "旧章：轮架是竹。")
    body = '{\r\n  "directives": [\r\n    ' + json.dumps("@fact subject=测风环 predicate=轮架材质 value=银") + '\r\n  ]\r\n}\r\n'
    doc = _upload_long_name_fixture(state, project_id, "repair.json", "draft", body, replaces=old["id"])
    assert (doc["name"], doc["version"], doc["uploaded_format"], doc["replaces_document_id"]) == (
        target_name, 2, "json", old["id"],
    )
    with state.sessions.begin() as db:
        proof = db.get(DocumentRevisionReviewFormatRow, doc["id"])
        assert (proof.interpretation_kind, proof.document_version, proof.content_sha256) == (
            "json_directives", 2, sha256(body.encode("utf-8")).hexdigest(),
        )
        if long_member == "inherited_background":
            # A different legacy member, not the short format-changing target,
            # exceeds the bound on members of this would-be V2 plan.
            db.get(DocumentRow, history["id"]).review_format_version = None
            db.delete(db.get(DocumentRevisionReviewFormatRow, history["id"]))

    launch, intent, v1 = _long_name_v1_plan(state, project_id, [doc["id"]])
    assert [row["document_id"] for row in v1["targets"]] == [doc["id"]]
    assert [row["document_id"] for row in v1["backgrounds"]] == [history["id"]]
    _assert_long_name_proof_rejected(state, launch, intent, v1)
    with capsys.disabled():
        print(f"P119_NATIVE_LONG_NAMES_AFFECTED_V2_REJECTED_{long_member.upper()}")


@pytest.mark.parametrize("bad_proof", ("orphan", "wrong_hash"))
def test_native_long_name_checks_bad_proof_before_v1_fallback(cross_format_api, capsys, bad_proof):
    from app.db import DocumentRevisionReviewFormatRow, DocumentRow

    state = cross_format_api
    project_id = _project(state.client)["id"]
    doc = _upload_long_name_fixture(
        state, project_id, _long_markdown_filename("marked", 256), "draft", "草稿：木窗朝东。",
    )
    _upload_long_name_fixture(state, project_id, "history.md", "published", "旧章：石窗朝东。")
    with state.sessions.begin() as db:
        if bad_proof == "orphan":
            db.get(DocumentRow, doc["id"]).review_format_version = None
        else:
            db.get(DocumentRevisionReviewFormatRow, doc["id"]).content_sha256 = "0" * 64
    launch, intent, v1 = _long_name_v1_plan(state, project_id, [doc["id"]])
    _assert_long_name_proof_rejected(state, launch, intent, v1)
    with capsys.disabled():
        print(f"P119_NATIVE_LONG_NAMES_BAD_PROOF_REJECTED_{bad_proof.upper()}")


def test_local_pro_settings_repair_only_preview_preserves_hard_start_boundary(
    cross_format_api, monkeypatch, capsys,
):
    from app import auth
    from app.db import (
        AnalysisRunExecutionRow, DocumentNarrativeContextRevisionRow,
        DocumentRevisionReviewFormatRow, DocumentRow, DocumentUploadReceiptRow,
    )

    state = cross_format_api
    client = state.client
    material = _materials(state)
    near = _document(client, material.project_id, name="appendix-near.md", role="chapter", publication="draft")
    foreign_project = _project(client)["id"]
    foreign = _document(client, foreign_project, name="appendix.md", role="chapter", publication="draft")
    from tests.test_docx_import import make_docx

    text = make_docx("<w:p><w:r><w:t>Night-log original source.</w:t></w:r></w:p>")
    upload = client.post(f"/api/v1/projects/{material.project_id}/documents",
                         files={"file": ("night-log.docx", text,
                                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
                         data={"document_role": "chapter", "narrative_context": json.dumps({
                             "resolution_state": "confirmed", "publication_status": "draft",
                             "scope": {"timeline_key": "main"},
                         })})
    assert upload.status_code == 201, upload.text
    prior_history = upload.json()
    bad_body = '{"directives":["@fact subject=seal predicate=material value=iron",{"note":"synthetic"}]}'
    historical = _document(
        client, material.project_id, name="night-log-import.json", role="chapter", publication="draft",
        replace_document_id=prior_history["id"], content=bad_body,
    )
    assert (historical["name"], historical["version"]) == ("night-log.docx", 2)
    release = client.post(f"/api/v1/projects/{material.project_id}/documents/{historical['id']}/publish", json={
        "expected_document_version": historical["version"],
        "expected_revision": historical["narrative_context"]["context_revision"],
    })
    assert release.status_code == 201 and release.json()["publication_status"] == "published"
    assert release.json()["revision"] == historical["narrative_context"]["context_revision"] + 1
    eligible = client.post(material.launch + "/input-plan", json=material.intent)
    assert eligible.status_code == 200 and "repair_only" not in eligible.json()
    assert eligible.json()["structured_background_preflight"]["items"] == [{
        "document_id": historical["id"], "document_name": historical["name"], "document_version": 2,
        "format_origin": "verified_json_revision", "invalid_item_index": 2,
    }]
    old_signature = eligible.json()["plan_signature"]
    assert len(old_signature) == 64

    def snapshot():
        with state.sessions() as db:
            return tuple(tuple(db.execute(select(model.__table__).order_by(*model.__table__.primary_key.columns)))
                         for model in (DocumentRow, DocumentNarrativeContextRevisionRow,
                                       DocumentRevisionReviewFormatRow, DocumentUploadReceiptRow,
                                       AnalysisRunRow, AnalysisRunInputRow, AnalysisRunInputReviewFormatRow,
                                       AnalysisRunExecutionRow, AnalysisDiagnosticRow, AnalysisRecordRow,
                                       IssueRow, RunEventRow))

    def verify_no_runtime(*_args, **_kwargs):
        pytest.fail("repair-only must not resolve a provider or enforce a task budget")

    locked = state.settings.model_copy(update={
        "enable_model_extraction": True, "enable_character_consistency": True,
        "auth_secret_key": "test-auth-secret-for-repair-preview-only",
    })
    monkeypatch.setattr(main, "settings", locked)
    monkeypatch.setattr(auth, "get_settings", lambda: locked)
    monkeypatch.setattr(main, "account_provider_runtime", verify_no_runtime)
    monkeypatch.setattr(main, "enforce_daily_model_budget", verify_no_runtime)
    token = "test-csrf-token-for-repair-preview-only"
    client.cookies.set(auth.CSRF_COOKIE, token)
    csrf = {"X-CSRF-Token": token}
    actor = AuthContext(user_id=LOCAL_USER_ID, workspace_id=LOCAL_WORKSPACE_ID, role="owner",
                        anonymous=False, session_id="test-repair-preview", csrf_hash=auth._digest_token(token, locked))
    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, lambda: actor)
    initial = snapshot()

    def preview(intent=material.intent):
        return client.post(material.launch + "/input-plan", json=intent, headers=csrf)

    def generic(response, status, code=None):
        assert response.status_code == status, response.text
        detail = response.json()["detail"]
        if code:
            assert detail["code"] == code
        assert "repair_only" not in detail and "plan_signature" not in response.text

    missing_csrf = client.post(material.launch + "/input-plan", json=material.intent)
    generic(missing_csrf, 403)
    denied = preview()
    assert denied.status_code == 409 and denied.headers["cache-control"] == "private, no-store"
    outer = denied.json()
    assert set(outer) == {"detail"} and set(outer["detail"]) == {"code", "message", "repair_only"}
    assert outer["detail"]["code"] == "review_format_policy_incompatible"

    def scope_receipt(doc, group=None):
        metadata = release.json() if group == "background" else doc["narrative_context"]
        revision = metadata.get("context_revision") or metadata["revision"]
        return {"context_revision": revision, "scope_sha256": metadata["scope_sha256"]}

    assert outer["detail"]["repair_only"] == {
        "kind": "verified_json_item_repairs_v1", "project_id": material.project_id,
        "sensitivity": "balanced", "no_formal_context_expected": False,
        "selected_versions": [
            {"document_id": doc["id"], "document_version": doc["version"], **scope_receipt(doc)}
            for doc in sorted([material.structured, material.bad, material.plain], key=lambda row: row["id"])
        ],
        "items": [
            {"document_id": doc["id"], "document_name": doc["name"], "document_version": 2,
             "format_origin": "verified_json_revision", "invalid_item_index": 2, "group": group, **scope_receipt(doc, group)}
            for doc, group in ((material.bad, "target"), (historical, "background"))
        ],
    }
    assert all(value not in denied.text for value in (old_signature, "plan_signature", "synthetic", near["id"], foreign["id"]))
    generic(client.post(material.launch, headers=csrf, json={
        **material.intent, "expected_review_plan_signature": old_signature,
    }), 409, "review_format_policy_incompatible")
    generic(preview({**material.intent, "target_document_ids": [foreign["id"]]}), 404)
    generic(preview({**material.intent, "mode": "full_review", "target_document_ids": None}), 422)
    # The conservative attachment is for the default primary-extraction mismatch,
    # not an authenticated view of otherwise ineligible extra-stage requests.
    with monkeypatch.context() as extra:
        extra.setattr(main, "settings", locked.model_copy(update={"enable_review_agent": True}))
        generic(preview(), 409, "review_format_policy_incompatible")
    with monkeypatch.context() as role:
        role.setitem(main.app.dependency_overrides, get_auth_context, lambda: AuthContext(
            user_id=actor.user_id, workspace_id=actor.workspace_id, role="editor", anonymous=False,
            session_id=actor.session_id, csrf_hash=actor.csrf_hash,
        ))
        generic(preview(), 409, "review_format_policy_incompatible")
    with monkeypatch.context() as wrong_workspace:
        wrong_workspace.setitem(main.app.dependency_overrides, get_auth_context, lambda: AuthContext(
            user_id=actor.user_id, workspace_id="other-synthetic-workspace", role="owner", anonymous=False,
            session_id=actor.session_id, csrf_hash=actor.csrf_hash,
        ))
        generic(preview(), 404)
    assert snapshot() == initial and _run_count(state) == 0

    # Bad proof is never converted into a warning. Restore the exact file proof
    # before the synthetic author explicitly supplies a new revision.
    with state.sessions.begin() as db:
        proof = db.get(DocumentRevisionReviewFormatRow, material.bad["id"])
        saved_hash, proof.content_sha256 = proof.content_sha256, "0" * 64
    damaged = snapshot()
    generic(preview(), 409, "review_format_proof_unavailable")
    assert snapshot() == damaged
    with state.sessions.begin() as db:
        db.get(DocumentRevisionReviewFormatRow, material.bad["id"]).content_sha256 = saved_hash

    def author_revision(doc, upload_name, publication):
        response = client.post(f"/api/v1/projects/{material.project_id}/documents/text", headers=csrf, json={
            "name": upload_name,
            "content": "{\n  \"directives\": [\n    \"@fact subject=seal predicate=material value=iron\"\n  ]\n}\n",
            "document_role": "chapter", "replace_document_id": doc["id"],
            "narrative_context": {"resolution_state": "confirmed", "publication_status": publication,
                                  "scope": {"timeline_key": "main"}},
        })
        assert response.status_code == 201, response.text
        updated = response.json()
        assert (updated["name"], updated["version"], updated["id"] != doc["id"]) == (doc["name"], 3, True)
        return updated

    # History returns as draft (no inherited publication). Only these explicit
    # test revisions write; the preview/failed submit do not.
    author_revision(historical, "night-log-repair.json", "draft")
    repaired = author_revision(material.bad, "appendix-repair.json", "draft")
    after_author_edit = snapshot()
    generic(preview(), 404)  # retired v2 ID
    next_intent = {**material.intent, "target_document_ids": [material.structured["id"], repaired["id"], material.plain["id"]]}
    generic(preview(next_intent), 409, "review_format_policy_incompatible")
    assert snapshot() == after_author_edit and _run_count(state) == 0
    assert not state.attempts and not state.dispatched
    with capsys.disabled():
        print("P122_NATIVE_LOCAL_PRO_409_REPAIR_ONLY_NO_START")
