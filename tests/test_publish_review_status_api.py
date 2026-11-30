"""Current publication advisory over an isolated normal authenticated API."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app import main
from app.db import (
    AnalysisDiagnosticRow, AnalysisRunInputContextRow, AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow, AnalysisRunRow, DocumentContextRow, DocumentRow, ProjectRow,
    SessionLocal, engine,
)
from app.narrative_context import add_context_revision, context_snapshot_payload, payload_sha256
from tests.test_review_batch import _register, _required_auth


_TIME = datetime(2090, 1, 1)
_PARTIAL = {"model": {"enabled": True, "used": True, "partial_fallback": True, "succeeded_chunks": 1,
                     "failed_chunks": 1, "private_debug": "must not return"}}


@pytest.fixture
def publisher(monkeypatch):
    def forbid(*_a, **_kw):
        raise AssertionError("the advisory may not dispatch or resolve a model")
    for name in ("dispatch_analysis", "execute_analysis", "account_provider_runtime", "OpenAICompatibleProvider"):
        monkeypatch.setattr(main, name, forbid)
    with _required_auth(), TestClient(main.app) as client:
        client.headers.update(_register(client, "publication-review-author"))
        workspace = client.get("/api/v1/auth/me").json()["workspace"]["id"]
        with SessionLocal() as db:
            project = ProjectRow(workspace_id=workspace, name="辰湾信标发布试验")
            db.add(project)
            db.flush()
            previous, active = (_document(db, project.id, 1, active=False), _document(db, project.id, 2, active=True))
            seed = (client, project.id, active.id, previous.id)
            db.commit()
        yield seed


def _amend(db, document, scope=None):
    revision = add_context_revision(db, project_id=document.project_id, document_id=document.id, document_role="chapter",
        resolution_state="confirmed", publication_status="draft", scope=scope or {"timeline_key":"main", "activity_key":"东湾"},
        origin="explicit", created_by_user_id=None)
    db.flush()
    return revision


def _document(db, project, version, active):
    doc = DocumentRow(project_id=project, name="辰湾信标.md", version=version, active=active,
                      content=f"辰湾第{version}稿。\n守夜人查看了信标。")
    db.add(doc)
    db.flush()
    db.add(DocumentContextRow(document_id=doc.id, document_role="chapter", story_scope="main"))
    _amend(db, doc)
    return doc


def _record(db, project, doc_id, *, mode="draft_review", status="completed", batch_role="target",
            diagnostic=None, damage=None, delta=0, target_proof=True, frozen_scope=None, character_enabled=False):
    doc = db.get(DocumentRow, doc_id)
    coverage = {"character_review_enabled":character_enabled,
                "no_formal_context_expected":mode == "draft_review" and not character_enabled}
    if target_proof:
        coverage["target_document_ids"] = [doc_id] if batch_role == "target" else ["other-chapter"]
    run = AnalysisRunRow(project_id=project, batch_mode=mode, status=status, batch_coverage=coverage,
                         created_at=_TIME+timedelta(seconds=delta))
    db.add(run)
    db.flush()
    frozen = AnalysisRunInputRow(run_id=run.id, document_id=doc_id, document_name=doc.name,
        document_version=doc.version, content=doc.content if damage != "body" else "错误替换的冻结内容。",
        content_sha256=sha256(doc.content.encode()).hexdigest(), ordinal=0)
    db.add(frozen)
    db.flush()
    db.add(AnalysisRunInputContextRow(input_id=frozen.id, batch_role=batch_role, document_role="chapter", story_scope="main"))
    from app.narrative_context import latest_context_revisions
    revision = latest_context_revisions(db, [doc_id])[doc_id]
    payload = context_snapshot_payload(revision, document_role="chapter", story_scope="main")
    if frozen_scope is not None:
        scope = {**payload["scope"], **frozen_scope}
        payload.update(scope=scope, scope_sha256=payload_sha256(scope))
    if damage != "missing_context":
        db.add(AnalysisRunInputNarrativeContextRow(input_id=frozen.id, context_revision_id=revision.id,
            payload=payload, payload_sha256="0"*64 if damage=="payload" else payload_sha256(payload)))
    if diagnostic is not None:
        db.add(AnalysisDiagnosticRow(run_id=run.id, payload=diagnostic))
    return run.id


def _path(fixture, doc_id=None):
    _, project, target, _ = fixture
    return f"/api/v1/projects/{project}/documents/{doc_id or target}/publication-review-status"


def _read(fixture, *, version=2, revision=1, code=200, capture=None):
    client, project, document, _ = fixture
    path = _path(fixture)
    query = {"document_version":version, "context_revision":revision}
    def no_changes(_connection,_cursor,statement,_parameters,_context,_many):
        assert statement == "BEGIN" or statement.lstrip().upper().startswith("SELECT"), statement
    event.listen(engine, "before_cursor_execute", no_changes)
    try:
        response = client.get(path, params=query)
    finally:
        event.remove(engine, "before_cursor_execute", no_changes)
    assert response.status_code == code, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    result = response.json()
    if code == 200:
        assert set(result) == {"project_id","document_id","document_version","context_revision","status","report"}
        assert (result["project_id"],result["document_id"],result["document_version"],result["context_revision"]) == (project, document, version, revision)
    if capture and os.environ.get("LOREGUARD_CAPTURE_PUBLICATION_REVIEW_STATUS") == "1":
        folder = Path(__file__).resolve().parents[1] / "artifacts/publish-review-status/backend-observed"
        folder.mkdir(parents=True,exist_ok=True)
        (folder/(capture+".json")).write_text(json.dumps({"method":"GET", "path":path, "query":query,
            "status":code, "public_response":result, "response_sha256":sha256(response.content).hexdigest()},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result


def test_old_version_background_build_and_failures_never_count_or_block_publish(publisher):
    client, project, doc, previous = publisher
    with SessionLocal() as db:
        _record(db, project, previous, diagnostic=_PARTIAL)
        _record(db, project, doc, batch_role="background", diagnostic=_PARTIAL)
        _record(db, project, doc, mode="baseline_build", diagnostic=_PARTIAL)
        _record(db, project, doc, status="failed", diagnostic=_PARTIAL)
        db.commit()
    result = _read(publisher, capture="no-report")
    assert result["status"] == "not_found" and result["report"] is None
    assert _read(publisher, version=1, code=409)["detail"]["code"] == "publication_review_status_changed"
    assert client.get(_path(publisher, previous), params={"document_version":1,"context_revision":1}).status_code == 409
    with TestClient(main.app) as other:
        assert other.get(_path(publisher), params={"document_version":2,"context_revision":1}).status_code == 401
        other.headers.update(_register(other, "publication-review-outsider"))
        assert other.get(_path(publisher), params={"document_version":2,"context_revision":1}).status_code == 404
    # Existing author decision stays independent of the optional advisory.
    response = client.post(f"/api/v1/projects/{project}/documents/{doc}/publish",
        json={"expected_revision":1,"expected_document_version":2})
    assert response.status_code == 201, response.text


def test_semantic_resave_can_keep_valid_report_but_activity_change_cannot(publisher):
    _, project, doc, _ = publisher
    with SessionLocal() as db:
        expected = _record(db, project, doc, diagnostic=_PARTIAL)
        _record(db, project, doc, diagnostic=_PARTIAL, delta=1, damage="body")
        current = db.get(DocumentRow, doc)
        _amend(db, current)  # Same context semantics, newer author-save revision.
        db.commit()
    result = _read(publisher, revision=2,capture="partial")
    assert result["report"] == {"run_id":expected,"coverage":"partial","character_review_enabled":False,
                                "no_formal_context_expected":True}
    assert "must not return" not in json.dumps(result)
    with SessionLocal() as db:
        _amend(db, db.get(DocumentRow, doc), {"timeline_key":"main","activity_key":"西湾"})
        db.commit()
    assert _read(publisher, revision=2, code=409)["detail"]["code"] == "publication_review_status_changed"
    assert _read(publisher, revision=3)["status"] == "not_found"


@pytest.mark.parametrize(("mode", "diagnostic", "coverage"), [
    ("full_review", {"model":{"enabled":False,"used":False,"partial_fallback":False}}, "rules_only"),
    ("draft_review", {"model":{"enabled":True,"used":True,"partial_fallback":False,"succeeded_chunks":2}}, "model_report"),
    ("draft_review", {"model":{"enabled":True,"failed_chunks":1}}, "partial"),
    ("draft_review", {"model":{"enabled":True,"used":True,"partial_fallback":False,"failed_chunks":1}}, "unknown"),
    ("draft_review", None, "unknown"),
])
def test_coverage_is_a_bounded_report_qualification(publisher, mode, diagnostic, coverage):
    _, project, doc, _ = publisher
    with SessionLocal() as db:
        expected = _record(db, project, doc, mode=mode, diagnostic=diagnostic)
        db.commit()
    result = _read(publisher)
    assert result["status"] == "found"
    assert (result["report"]["run_id"],result["report"]["coverage"]) == (expected, coverage)


def test_publication_advisory_only_qualifies_requested_character_review(publisher):
    _, project, doc, _ = publisher
    model = {"enabled":True,"used":True,"partial_fallback":False,"succeeded_chunks":2}
    partial = {"enabled":True,"snapshot_bound":True,"outcome":"completed",
               "material_coverage":"partial","explanation_coverage":"complete"}
    with SessionLocal() as db:
        tested = _record(db, project, doc, diagnostic={"model":model})
        db.commit()
    for checked, stage, expected in (
        (False, partial, "model_report"),
        (True, partial, "partial"),
        (True, {**partial, "outcome":"degraded", "material_coverage":"unknown"}, "partial"),
        (True, None, "unknown"),
        (True, {**partial, "material_coverage":"complete"}, "model_report"),
    ):
        with SessionLocal() as db:
            run = db.get(AnalysisRunRow,tested)
            run.batch_coverage = {**run.batch_coverage,"character_review_enabled":checked,"no_formal_context_expected":False}
            db.get(AnalysisDiagnosticRow,tested).payload = {"model":model,"character_consistency":stage}
            db.commit()
        result = _read(publisher)
        assert result["status"] == "found" and result["report"]["coverage"] == expected
        assert result["report"]["character_review_enabled"] is checked


@pytest.mark.parametrize("mode", ("payload", "missing_context", "older_full_review", "bounded_history"))
def test_uncertain_proofs_and_unchecked_history_stay_unknown(publisher, mode):
    _, project, doc, _ = publisher
    with SessionLocal() as db:
        if mode == "bounded_history":
            _record(db, project, doc, diagnostic=_PARTIAL)
            db.add_all(AnalysisRunRow(project_id=project, status="completed", batch_mode="baseline_build",
                       created_at=_TIME+timedelta(seconds=delta)) for delta in range(1, 33))
        elif mode == "older_full_review":
            _record(db, project, doc, mode="full_review", target_proof=False, diagnostic=_PARTIAL)
        else:
            _record(db, project, doc, damage=mode, diagnostic=_PARTIAL)
        db.commit()
    result = _read(publisher, capture="unknown" if mode=="missing_context" else None)
    assert result["status"] == "unknown" and result["report"] is None
