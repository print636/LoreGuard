"""The related-run reader never writes or borrows current/foreign material."""
from __future__ import annotations

from datetime import datetime, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import main
from app.auth import AuthContext, get_auth_context
from app.db import (
    AnalysisRunComparisonRow, AnalysisRunExecutionRow, AnalysisRunInputContextRow,
    AnalysisRunInputRow, AnalysisRunRow, Base, DocumentRow, ProjectRow, WorkspaceRow,
)


_BASE_TIME = datetime(2026, 11, 29, 9, 30)


def _run(db, id, *, project="works", order=0, status="completed", targets=None):
    row = AnalysisRunRow(
        id=id, project_id=project, status=status, batch_mode="draft_review",
        created_at=_BASE_TIME + timedelta(minutes=order),
        batch_coverage={} if targets is None else {"target_document_ids": targets},
    )
    db.add(row)
    return row


def _retry(db, child, parent):
    db.add(AnalysisRunExecutionRow(run_id=child, retried_from_run_id=parent))


def _recheck(db, child, parent, *, project="works"):
    db.add(AnalysisRunComparisonRow(
        id=f"edge-{child}", project_id=project,
        target_run_id=child, baseline_run_id=parent, matcher_version="fixture",
        status="pending",
    ))


def _frozen(db, run_id, name, version, *, ordinal=0, role="target", doc_id=None):
    content = "这个正文不应被查询"
    row = AnalysisRunInputRow(
        id=f"{run_id}-input-{ordinal}", run_id=run_id,
        document_id=doc_id or f"{run_id}-doc-{ordinal}",
        document_name=name, document_version=version, ordinal=ordinal,
        content=content, content_sha256=sha256(content.encode("utf-8")).hexdigest(),
    )
    db.add(row)
    if role:
        db.add(AnalysisRunInputContextRow(
            input_id=row.id, document_role="chapter", story_scope="global", batch_role=role,
        ))


@pytest.fixture
def relations_api(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'relations.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add_all([WorkspaceRow(id="author", name="我的"), WorkspaceRow(id="else", name="别人的")])
        db.add_all([
            ProjectRow(id="works", workspace_id="author", name="作品"),
            ProjectRow(id="other-project", workspace_id="author", name="另一作品"),
            ProjectRow(id="foreign-project", workspace_id="else", name="别人的作品"),
        ])
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, lambda: AuthContext(
        user_id="reader", workspace_id="author", role="owner", anonymous=False,
    ))
    client = TestClient(main.app)
    try:
        yield client, sessions, engine
    finally:
        client.close()
        engine.dispose()


def _path(run_id):
    return f"/api/v1/analysis-runs/{run_id}/relations"


def _read(client, run_id):
    response = client.get(_path(run_id))
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    return response.json()


def test_direct_related_runs_use_only_original_frozen_version_and_live_run_status(relations_api):
    client, sessions, engine = relations_api
    with sessions.begin() as db:
        _run(db, "root", targets=["root-doc-0"])
        _run(db, "retry", order=1, status="failed")
        _run(db, "later-retry", order=3, status="queued")
        _run(db, "recheck", order=2)
        _run(db, "unrelated", order=4)
        _retry(db, "retry", "root")
        _retry(db, "later-retry", "retry")
        _recheck(db, "recheck", "root")
        _frozen(db, "root", "原稿.md", 1)
        _frozen(db, "retry", "原稿.md", 1)
        _frozen(db, "recheck", "原稿.md", 2)
        _frozen(db, "recheck", "不是目标的历史.md", 6, ordinal=1, role="background")
        db.add(DocumentRow(id="current", project_id="works", name="原稿.md",
                           content="现在的正文不能替代旧稿", version=3))

    statements = []

    def only_reads(_con, _cursor, sql, _inputs, _ctx, _many):
        assert sql.lstrip().upper().startswith("SELECT"), sql
        assert "analysis_run_inputs.content AS" not in sql
        statements.append(sql)

    event.listen(engine, "before_cursor_execute", only_reads)
    try:
        root = _read(client, "root")
        recheck = _read(client, "recheck")
        retry = _read(client, "retry")
        grandchild = _read(client, "later-retry")
        empty = _read(client, "unrelated")
    finally:
        event.remove(engine, "before_cursor_execute", only_reads)

    assert statements
    assert root["run_id"] == "root" and root["project_id"] == "works"
    assert root["parents"] == [] and not root["some_unavailable"] and not root["children_has_more"]
    assert [(edge["kind"], edge["run"]["id"], edge["run"]["status"]) for edge in root["children"]] == [
        ("recheck", "recheck", "completed"), ("retry", "retry", "failed"),
    ]
    assert root["children"][0]["run"] == {
        "id": "recheck", "project_id": "works", "status": "completed",
        "created_at": "2026-11-29T09:32:00+00:00",
        "frozen_targets": [{"document_name": "原稿.md", "document_version": 2}],
        "frozen_targets_has_more": False, "frozen_targets_unavailable": False,
    }
    assert recheck["parents"][0]["run"]["frozen_targets"] == [
        {"document_name": "原稿.md", "document_version": 1},
    ]
    assert recheck["parents"][0]["kind"] == "recheck" and recheck["children"] == []
    assert retry["parents"][0]["kind"] == "retry"
    assert retry["parents"][0]["run"]["id"] == "root"
    assert retry["children"][0]["run"]["id"] == "later-retry"
    assert retry["children"][0]["run"]["frozen_targets_unavailable"]
    assert grandchild["parents"][0]["run"]["id"] == "retry"
    assert empty["children"] == empty["parents"] == [] and not empty["some_unavailable"]
    with sessions() as db:
        assert db.get(AnalysisRunComparisonRow, "edge-recheck").status == "pending"


def test_corrupt_and_cross_project_edges_do_not_disclose_ids(relations_api):
    client, sessions, _ = relations_api
    with sessions.begin() as db:
        for run_id in ("invalid-parent", "root", "dual", "good", "self", "loop-a", "loop-b",
                       "forged-project-child", "missing-parent"):
            _run(db, run_id)
        _run(db, "other-secret", project="other-project")
        _run(db, "foreign-secret", project="foreign-project")
        _retry(db, "invalid-parent", "other-secret")
        _retry(db, "dual", "root")
        _recheck(db, "dual", "root")
        _retry(db, "good", "root")
        _retry(db, "self", "self")
        _retry(db, "loop-a", "loop-b")
        _recheck(db, "loop-b", "loop-a")
        _recheck(db, "foreign-secret", "root")
        _recheck(db, "forged-project-child", "root", project="other-project")
        _retry(db, "missing-parent", "gone-id")
        _frozen(db, "foreign-secret", "不能泄漏的其他账户文件.md", 1)
        _frozen(db, "other-secret", "不能泄漏的同账号其他作品.md", 2)
    for run_id in ("invalid-parent", "self", "dual", "loop-a", "loop-b",
                   "forged-project-child", "missing-parent"):
        result = _read(client, run_id)
        assert result["some_unavailable"], run_id
        assert not result["parents"] and not result["children"], run_id
    response = client.get(_path("root"))
    assert response.status_code == 200
    assert all(value not in response.text for value in (
        "foreign-secret", "other-secret", "forged-project-child", "不能泄漏", '"id":"dual"',
    ))
    result = response.json()
    assert [edge["run"]["id"] for edge in result["children"]] == ["good"]
    assert result["some_unavailable"]
    denied = client.get(_path("foreign-secret"))
    missing = client.get(_path("no-such-run"))
    assert denied.status_code == missing.status_code == 404 and denied.json() == missing.json()


def test_subgroup_caps_and_partial_frozen_metadata_do_not_guess_role_or_live_version(relations_api):
    client, sessions, _ = relations_api
    with sessions.begin() as db:
        _run(db, "root")
        for order in range(1, 9):
            _run(db, f"retry{order}", order=order)
            _retry(db, f"retry{order}", "root")
        for order in range(1, 8):
            _run(db, f"recheck{order}", order=order)
            _recheck(db, f"recheck{order}", "root")
        for i in range(7):
            _frozen(db, "retry8", f"冻结文稿{i}.md", 1 + i, ordinal=i)
        db.add(DocumentRow(id="foreign-document", project_id="foreign-project",
                           name="外项目文稿.md", content="不应读取"))
        _frozen(db, "retry8", "冻结异常不应泄漏.md", 1, ordinal=7, doc_id="foreign-document")
        _frozen(db, "retry8", "角色不可核.md", 1, ordinal=8, role=None)
        _frozen(db, "recheck7", "缺失冻结身份.md", 3, role=None)
        # An explicit mismatch is never resolved from the file's name.
        row = db.get(AnalysisRunRow, "recheck6")
        row.batch_coverage = {"target_document_ids": ["another"]}
        _frozen(db, "recheck6", "范围丢失.md", 1)
        _frozen(db, "recheck5", "已确认背景.md", 7, role="background")

    result = _read(client, "root")
    assert result["children_has_more"] and not result["some_unavailable"]
    assert len(result["children"]) == 12
    by_id = {edge["run"]["id"]: edge["run"] for edge in result["children"]}
    assert set(by_id) == {*(f"retry{i}" for i in range(3, 9)), *(f"recheck{i}" for i in range(2, 8))}
    first = by_id["retry8"]
    assert first["frozen_targets"] == [
        {"document_name": f"冻结文稿{i}.md", "document_version": i + 1} for i in range(5)
    ]
    assert first["frozen_targets_unavailable"] and first["frozen_targets_has_more"]
    for key in ("recheck7", "recheck6", "recheck5"):
        assert by_id[key]["frozen_targets"] == []
        assert by_id[key]["frozen_targets_unavailable"] and not by_id[key]["frozen_targets_has_more"]
