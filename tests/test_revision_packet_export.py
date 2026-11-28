"""Revision packet uses ordinary account authorization and immutable report sources."""
from collections import defaultdict, deque
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import auth as auth_module, main
from app.auth import AuthContext, CSRF_COOKIE, _digest_token, get_auth_context, get_settings
from app.db import AnalysisRunInputRow, AnalysisRunRow, DocumentRow, FeedbackRow, IssueRow
from tests.test_report_evidence_preview_api import _issue, _read_only, _span, evidence_api


@pytest.fixture
def packet_api(evidence_api, monkeypatch):
    state = evidence_api
    csrf = "fixture-csrf-token"
    auth_settings = get_settings().model_copy(update={"auth_secret_key": "test-only-csrf-" * 3})
    monkeypatch.setattr(main.write_limiter, "events", defaultdict(deque))
    monkeypatch.setattr(auth_module, "get_settings", lambda: auth_settings)
    auth = AuthContext(
        user_id="fixture-user", workspace_id=state.workspace.id, role="owner", anonymous=False,
        csrf_hash=_digest_token(csrf, auth_settings),
    )
    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, lambda: auth)
    state.client.cookies.set(CSRF_COOKIE, csrf)
    state.csrf = {"X-CSRF-Token": csrf}
    return state


def _download(state, *, issue_ids=None, document_ids=None, run_id=None, headers=None):
    with _read_only(state):
        return state.client.post(
            f"/api/v1/analysis-runs/{run_id or state.run.id}/revision-packet.zip",
            json={
                "issue_ids": [state.trait_issue.id] if issue_ids is None else issue_ids,
                "document_ids": [state.frozen.document_id] if document_ids is None else document_ids,
            },
            headers=state.csrf if headers is None else headers,
        )


def _files(response):
    assert response.status_code == 200, response.text
    assert response.headers["Content-Type"] == "application/zip"
    assert 'filename="LoreGuard-revision-packet.zip"' in response.headers["Content-Disposition"]
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    with ZipFile(BytesIO(response.content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _reject(response, status, code=None):
    assert response.status_code == status, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    assert not response.content.startswith(b"PK")
    if code:
        assert response.json()["detail"]["code"] == code


def test_only_selected_problem_and_exact_frozen_sources_are_exported(packet_api):
    state = packet_api
    with state.sessions() as db:
        row = db.get(IssueRow, state.trait_issue.id)
        row.title, row.explanation, row.suggestion = "登船习惯冲突", "核对 <线索> 是否成立。", "独有改写稿"
        # The older confirmed source and the selected input share a document id,
        # display name and excerpt but are two distinct immutable inputs.
        db.get(IssueRow, state.formal.id).title = "未选的正式问题"
        replacement_issue = _issue(state.run, [_span(state.replacement, 2)])
        replacement_issue.title = "另一个可核对的问题"
        db.add(replacement_issue)
        db.add(FeedbackRow(issue_id=row.id, label="accepted", comment="未随包的私人备注"))
        current = db.get(DocumentRow, state.document.id)
        current.content, current.version = "只存在于当前新版", 9
        db.commit()
    import app.report_evidence_preview as preview

    with patch.object(preview, "_confirmed_input", side_effect=AssertionError("unselected historical body read")):
        files = _files(_download(state))
    assert set(files) == {"资料目录.md", "修订任务.md", "001-draft.md"}
    assert files["001-draft.md"] == state.frozen.content.encode("utf-8")
    task = files["修订任务.md"].decode()
    directory = files["资料目录.md"].decode()
    assert "登船习惯冲突" in task and "核对 &lt;线索&gt; 是否成立。" in task
    assert "证据 2：draft\\.md · v1，第 14 行（包内文件：001\\-draft\\.md）" in task
    assert task.count("原文未随包导出，或这处出处无法核对。") == 1
    assert "另一个可核对的问题" not in task
    for excluded in ("未选的正式问题", "待验证的模型提案", "独有改写稿", "未随包的私人备注",
                     "只存在于当前新版", "baseline", "冻结基准证据", "第十四行",
                     state.run.id, state.trait_issue.id, state.frozen.id, state.frozen.content_sha256):
        assert excluded not in task and excluded not in directory
    assert not any("FROM documents" in query for query in state.statements)

    with patch.object(preview, "_confirmed_input", side_effect=AssertionError("unselected historical body read")):
        both = _files(_download(state, issue_ids=[state.trait_issue.id, replacement_issue.id],
                                document_ids=[state.replacement.document_id, state.frozen.document_id]))
    task = both["修订任务.md"].decode()
    assert "证据 1：原文未随包导出，或这处出处无法核对。" in task
    assert "证据 1：baseline\\.md · v2，第 2 行（包内文件：002\\-baseline\\.md）" in task
    assert "baseline\\.md · v1" not in task
    assert both["002-baseline.md"] == state.replacement.content.encode()
    with state.sessions() as db:
        assert set(db.scalars(select(AnalysisRunRow.id).where(AnalysisRunRow.project_id == state.project.id))) == {
            state.run.id, state.old_run.id, state.other_run.id,
        }


@pytest.mark.parametrize("issue", ["review", "other_issue", "foreign_issue"])
def test_invalid_issue_rejects_whole_packet_without_disclosing_reason(packet_api, issue):
    state = packet_api
    response = _download(state, issue_ids=[state.formal.id, getattr(state, issue).id])
    _reject(response, 409, "revision_packet_issues_unavailable")
    assert getattr(state, issue).id not in response.text


def test_authorization_csrf_and_input_cardinality(packet_api, monkeypatch):
    state = packet_api
    _reject(_download(state, headers={}), 403)
    _reject(_download(state, run_id=state.foreign_run.id), 404, "run_not_found")
    _reject(_download(state, document_ids=[state.frozen.document_id, state.foreign.document_id]),
            409, "source_materials_unavailable")
    _reject(_download(state, issue_ids=[state.formal.id] * 2), 422, "invalid_selection")
    _reject(_download(state, document_ids=[]), 422)
    _reject(_download(state, issue_ids=[" "]), 422)

    def expired():
        raise HTTPException(status_code=401, detail="登录状态已失效")

    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, expired)
    _reject(_download(state), 401)


def test_archives_fail_atomically_on_corruption_or_task_budget(packet_api, monkeypatch):
    state = packet_api
    with monkeypatch.context() as changed:
        changed.setattr("app.revision_packet_export.MAX_REVISION_TASK_BYTES", 64)
        _reject(_download(state), 413, "revision_packet_too_large")
        changed.setattr("app.source_materials_export.MAX_SOURCE_MATERIAL_BYTES", 1)
        _reject(_download(state), 413, "source_materials_too_large")
    with state.sessions() as db:
        db.get(AnalysisRunInputRow, state.frozen.id).content += "与已存摘要不符"
        db.commit()
    _reject(_download(state), 409, "source_materials_unavailable")
    with state.sessions() as db:
        db.get(AnalysisRunRow, state.run.id).status = "running"
        db.commit()
    _reject(_download(state), 409, "run_not_completed")
