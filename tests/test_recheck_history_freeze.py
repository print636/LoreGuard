"""Focused acceptance coverage for immutable revision-comparison history.

The launcher binds the process to one scratch SQLite file before import.  This
module creates that fresh schema and calls real route handlers/comparison
writers directly: no ASGI listener, provider transport, model, or developer
database.
"""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select

from app import main, run_comparison  # noqa: E402
from app.auth import AuthContext  # noqa: E402
from app.db import (  # noqa: E402
    AnalysisDiagnosticRow,
    AnalysisRunComparisonRow,
    AnalysisRunRow,
    Base,
    DocumentContextRow,
    DocumentNarrativeContextRevisionRow,
    DocumentRow,
    FeedbackRow,
    IssueComparisonItemRow,
    IssueRow,
    LOCAL_USER_ID,
    LOCAL_WORKSPACE_ID,
    ProjectRow,
    SessionLocal,
    engine,
)
from app.narrative_context import (  # noqa: E402
    derive_authority_tier,
    payload_sha256,
)
from app.run_comparison import (  # noqa: E402
    COMPARISON_STRATEGY_KEY,
    LEGACY_V2_MATCHER_VERSION,
    SIGNED_ORDINARY_COMPARISON_STRATEGY,
    materialize_run_comparison,
)
from app.service import (  # noqa: E402
    capture_run_inputs,
    copy_run_inputs,
    current_project_source_signature,
)
from app.time_utils import utc_now_naive  # noqa: E402


_CONTEXT = AuthContext(
    user_id=LOCAL_USER_ID,
    workspace_id=LOCAL_WORKSPACE_ID,
    role="owner",
    anonymous=True,
)


@pytest.fixture(scope="module", autouse=True)
def _fresh_schema():
    Base.metadata.create_all(engine)
    yield


def _runtime() -> dict:
    return {
        "capabilities": {
            "model_extraction": False,
            "character_consistency": False,
            "issue_evidence_review": False,
            "record_repair_agent": False,
            "evidence_investigator": False,
            "embeddings": False,
        },
        "chat_provider": {"model_alias": "p6-offline", "temperature": 0},
        "rag": {"strategy": "p6-offline"},
    }


def _diagnostic(run_id: str) -> AnalysisDiagnosticRow:
    return AnalysisDiagnosticRow(
        run_id=run_id,
        payload={
            "model": {"partial_fallback": False},
            "runtime_provenance": _runtime(),
        },
    )


def _add_document(
    db,
    *,
    project_id: str,
    name: str,
    content: str,
    version: int,
    role: str,
    publication: str,
) -> DocumentRow:
    row = DocumentRow(
        project_id=project_id,
        name=name,
        content=content,
        version=version,
        active=True,
    )
    db.add(row)
    db.flush()
    db.add(
        DocumentContextRow(
            document_id=row.id,
            document_role=role,
            story_scope="global",
        )
    )
    scope = {"schema_version": 1, "timeline_key": "main"}
    db.add(
        DocumentNarrativeContextRevisionRow(
            project_id=project_id,
            document_id=row.id,
            revision=1,
            resolution_state="confirmed",
            origin="explicit",
            authority_tier=derive_authority_tier(
                role, "confirmed", publication
            ),
            publication_status=publication,
            scope_payload=scope,
            scope_sha256=payload_sha256(scope),
            created_by_user_id=LOCAL_USER_ID,
        )
    )
    return row


def _new_baseline() -> dict[str, str]:
    with SessionLocal() as db:
        project = ProjectRow(
            workspace_id=LOCAL_WORKSPACE_ID,
            name=f"P6 历史冻结 {uuid4().hex}",
            description="",
        )
        db.add(project)
        db.flush()
        canon = _add_document(
            db,
            project_id=project.id,
            name="设定.md",
            content="北门在公开时段保持开放。",
            version=1,
            role="canon",
            publication="published",
        )
        draft = _add_document(
            db,
            project_id=project.id,
            name="章节.md",
            content="第一版里北门关闭。",
            version=1,
            role="chapter",
            publication="draft",
        )
        documents, roles, coverage = main._review_batch_selection(
            db,
            project_id=project.id,
            payload=main.AnalysisRunIntentIn(
                mode="draft_review",
                target_document_ids=[draft.id],
            ),
        )
        baseline = AnalysisRunRow(
            project_id=project.id,
            requested_by_user_id=LOCAL_USER_ID,
            batch_mode="draft_review",
            sensitivity="balanced",
            batch_coverage=coverage,
            status="completed",
            completed_at=utc_now_naive(),
        )
        db.add(baseline)
        db.flush()
        capture_run_inputs(db, baseline, documents, batch_roles=roles)
        db.add(_diagnostic(baseline.id))
        db.commit()
        return {
            "project_id": project.id,
            "baseline_id": baseline.id,
            "canon_id": canon.id,
            "draft_id": draft.id,
            "draft_name": draft.name,
        }


def _replace_draft(source: dict[str, str], *, version: int, content: str) -> str:
    with SessionLocal() as db:
        current = db.scalar(
            select(DocumentRow).where(
                DocumentRow.project_id == source["project_id"],
                DocumentRow.name == source["draft_name"],
                DocumentRow.active.is_(True),
            )
        )
        assert current is not None
        current.active = False
        db.flush()
        replacement = _add_document(
            db,
            project_id=source["project_id"],
            name=source["draft_name"],
            content=content,
            version=version,
            role="chapter",
            publication="draft",
        )
        db.commit()
        return replacement.id


def _current_recheck_signature(baseline_id: str) -> str:
    with SessionLocal() as db:
        baseline = db.get(AnalysisRunRow, baseline_id)
        assert baseline is not None
        _, documents, roles, _ = main._recheck_material_selection(
            db, baseline, {}
        )
        source_signature = current_project_source_signature(
            db,
            baseline.project_id,
            documents,
            batch_roles=roles,
        )
        return main._recheck_input_signature(
            baseline, documents, source_signature
        )


@contextmanager
def _offline_recheck_dependencies():
    runtime = SimpleNamespace(available=False, config_id=None)
    with (
        patch.object(main, "account_provider_runtime", return_value=runtime),
        patch.object(main, "enforce_daily_model_budget"),
        patch.object(main, "bind_account_provider_to_run"),
        patch.object(main, "_dispatch_created_run") as dispatch,
    ):
        yield dispatch


def _start_signed_recheck(
    baseline_id: str,
    signature: str,
    *,
    key: str,
) -> dict:
    with _offline_recheck_dependencies():
        return main.start_recheck(
            baseline_id,
            payload=main.RecheckIn(expected_input_signature=signature),
            idempotency_key_header=key,
            context=_CONTEXT,
        )


def _issue(
    run_id: str,
    document_id: str,
    *,
    subject: str = "北门",
    line: int = 1,
) -> IssueRow:
    return IssueRow(
        run_id=run_id,
        report_class="formal",
        category="fact_conflict",
        severity="high",
        confidence=0.96,
        title=f"{subject}状态冲突",
        explanation="同一事实存在冲突",
        evidence=[
            {
                "document_id": document_id,
                "document_name": "章节.md",
                "line_start": line,
                "line_end": line,
                "text": f"{subject}的状态前后不一致",
            }
        ],
        suggestion="请核对设定",
        extra={"subject": subject, "predicate": "状态"},
    )


def _comparison_snapshot(target_run_id: str) -> dict:
    with SessionLocal() as db:
        comparison = db.scalar(
            select(AnalysisRunComparisonRow).where(
                AnalysisRunComparisonRow.target_run_id == target_run_id
            )
        )
        assert comparison is not None
        items = list(
            db.scalars(
                select(IssueComparisonItemRow)
                .where(IssueComparisonItemRow.comparison_id == comparison.id)
                .order_by(IssueComparisonItemRow.id)
            ).all()
        )
        return {
            "id": comparison.id,
            "status": comparison.status,
            "matcher_version": comparison.matcher_version,
            "summary": copy.deepcopy(comparison.summary),
            "provenance": copy.deepcopy(comparison.provenance),
            "completed_at": (
                comparison.completed_at.isoformat()
                if comparison.completed_at is not None
                else None
            ),
            "items": [
                {
                    "id": item.id,
                    "outcome": item.outcome,
                    "baseline_issue_id": item.baseline_issue_id,
                    "target_issue_id": item.target_issue_id,
                    "match_method": item.match_method,
                    "match_score": item.match_score,
                    "provenance": copy.deepcopy(item.provenance),
                }
                for item in items
            ],
        }


@contextmanager
def _record_sql():
    statements: list[str] = []

    def observe(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.strip())

    event.listen(engine, "before_cursor_execute", observe)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", observe)


def _assert_select_only(statements: list[str]) -> None:
    assert statements
    assert all(
        statement.upper().startswith("SELECT") for statement in statements
    ), statements


def _get_comparison(target_run_id: str) -> dict:
    return main.get_run_comparison(
        target_run_id,
        outcome=None,
        limit=100,
        offset=0,
        context=_CONTEXT,
    )


def _count_project_runs(project_id: str) -> int:
    with SessionLocal() as db:
        return int(
            db.scalar(
                select(func.count())
                .select_from(AnalysisRunRow)
                .where(AnalysisRunRow.project_id == project_id)
            )
            or 0
        )


def test_signed_ordinary_history_survives_feedback_drift_and_duplicate_writers():
    source = _new_baseline()
    draft_v2 = _replace_draft(
        source, version=2, content="第二版里北门重新开放。"
    )
    signature = _current_recheck_signature(source["baseline_id"])
    key = f"p6-signed-{uuid4().hex}"
    created = _start_signed_recheck(source["baseline_id"], signature, key=key)
    target_id = created["id"]

    with SessionLocal() as db:
        comparison = db.scalar(
            select(AnalysisRunComparisonRow).where(
                AnalysisRunComparisonRow.target_run_id == target_id
            )
        )
        assert comparison is not None
        assert comparison.status == "pending"
        assert comparison.matcher_version == LEGACY_V2_MATCHER_VERSION
        assert comparison.provenance[COMPARISON_STRATEGY_KEY] == (
            SIGNED_ORDINARY_COMPARISON_STRATEGY
        )
        target = db.get(AnalysisRunRow, target_id)
        assert target is not None
        target.status = "completed"
        target.completed_at = utc_now_naive()
        baseline_issue = _issue(
            source["baseline_id"], source["draft_id"], line=1
        )
        target_issue = _issue(target_id, draft_v2, line=2)
        db.add_all([_diagnostic(target_id), baseline_issue, target_issue])
        db.flush()
        db.add(
            FeedbackRow(
                issue_id=baseline_issue.id,
                created_by_user_id=LOCAL_USER_ID,
                label="resolved",
                comment="比较前反馈",
            )
        )
        db.commit()

    # A server default bump must not change the writer selected at creation.
    with patch.object(run_comparison, "MATCHER_VERSION", "issue-match-v99"):
        with SessionLocal() as db:
            durable = materialize_run_comparison(db, target_id)
            assert durable is not None and durable.status == "ready"
            db.commit()

    first = _get_comparison(target_id)
    assert first["matcher"]["version"] == LEGACY_V2_MATCHER_VERSION
    assert first["summary"]["persisting"] == 1
    assert len(first["items"]) == 1
    assert first["items"][0]["match_method"] == "rule_identity"
    assert first["items"][0]["baseline_latest_feedback"]["label"] == "resolved"
    frozen = _comparison_snapshot(target_id)

    with SessionLocal() as db:
        baseline_issue_id = frozen["items"][0]["baseline_issue_id"]
        db.add(
            FeedbackRow(
                issue_id=baseline_issue_id,
                created_by_user_id=LOCAL_USER_ID,
                label="false_positive",
                comment="比较完成后追加",
            )
        )
        db.commit()

    # Ready reads are SELECT-only.  Concurrent readers and an explicit writer
    # retry all see the same frozen item and feedback snapshot.
    with patch.object(run_comparison, "MATCHER_VERSION", "issue-match-v100"):
        with _record_sql() as statements:
            later = _get_comparison(target_id)
        _assert_select_only(statements)
        with ThreadPoolExecutor(max_workers=2) as pool:
            readers = list(pool.map(lambda _index: _get_comparison(target_id), range(2)))
        with SessionLocal() as db, _record_sql() as writer_statements:
            duplicate = materialize_run_comparison(db, target_id)
            assert duplicate is not None and duplicate.status == "ready"
            db.commit()
        _assert_select_only(writer_statements)

    assert later["summary"] == first["summary"]
    assert later["items"] == first["items"]
    assert all(payload["items"] == first["items"] for payload in readers)
    assert _comparison_snapshot(target_id) == frozen

    # A later document version cannot retarget the original signed operation.
    draft_v3 = _replace_draft(source, version=3, content="第三版改变了北门时间。")
    newer_signature = _current_recheck_signature(source["baseline_id"])
    assert newer_signature != signature
    run_count = _count_project_runs(source["project_id"])
    replay = _start_signed_recheck(source["baseline_id"], signature, key=key)
    assert replay["id"] == target_id and replay["deduplicated"] is True
    with pytest.raises(HTTPException) as changed_intent:
        _start_signed_recheck(
            source["baseline_id"], newer_signature, key=key
        )
    assert changed_intent.value.status_code == 409
    assert changed_intent.value.detail["code"] == "idempotency_key_conflict"
    with (
        patch.object(
            main,
            "account_provider_runtime",
            side_effect=AssertionError("stale signature must fail before provider"),
        ),
        pytest.raises(HTTPException) as stale,
    ):
        main.start_recheck(
            source["baseline_id"],
            payload=main.RecheckIn(expected_input_signature=signature),
            idempotency_key_header=f"p6-stale-{uuid4().hex}",
            context=_CONTEXT,
        )
    assert stale.value.status_code == 409
    assert stale.value.detail["code"] == "recheck_inputs_changed"
    assert _count_project_runs(source["project_id"]) == run_count
    assert _comparison_snapshot(target_id) == frozen

    # An unexpected error after a write inside the delayed compare savepoint
    # rolls back that write; the real fallback uses this new run's own stamp.
    fallback = _start_signed_recheck(
        source["baseline_id"], newer_signature, key=f"p6-error-{uuid4().hex}"
    )
    fallback_id = fallback["id"]
    with SessionLocal() as db:
        target = db.get(AnalysisRunRow, fallback_id)
        target.status = "completed"
        target.completed_at = utc_now_naive()
        db.add_all([_diagnostic(fallback_id), _issue(fallback_id, draft_v3, line=2)])
        db.commit()

    def fail_inside_savepoint(db, run_id):
        row = db.scalar(select(AnalysisRunComparisonRow).where(
            AnalysisRunComparisonRow.target_run_id == run_id
        ))
        row.provenance = {"transient_write": True}
        db.flush()
        raise RuntimeError("controlled matcher failure")

    with patch.object(main, "materialize_run_comparison", side_effect=fail_inside_savepoint) as attempted:
        result = _get_comparison(fallback_id)
    attempted.assert_called_once()
    assert result["summary"]["unverifiable"] == 2
    assert result["summary"]["persisting"] == 0
    assert result["provenance"]["compatibility"]["reasons"] == ["comparison_internal_error"]
    assert result["provenance"][COMPARISON_STRATEGY_KEY] == SIGNED_ORDINARY_COMPARISON_STRATEGY
    assert "transient_write" not in result["provenance"]
    assert _comparison_snapshot(target_id) == frozen


def test_old_pending_comparison_uses_its_implicit_v2_policy_in_get_fallback():
    source = _new_baseline()
    with SessionLocal() as db:
        baseline = db.get(AnalysisRunRow, source["baseline_id"])
        assert baseline is not None
        target = AnalysisRunRow(
            project_id=baseline.project_id,
            requested_by_user_id=LOCAL_USER_ID,
            batch_mode=baseline.batch_mode,
            sensitivity=baseline.sensitivity,
            batch_coverage=copy.deepcopy(baseline.batch_coverage),
            status="completed",
            completed_at=utc_now_naive(),
        )
        db.add(target)
        db.flush()
        copy_run_inputs(db, baseline.id, target)
        db.add_all(
            [
                _diagnostic(target.id),
                _issue(baseline.id, source["draft_id"], subject="旧门"),
                _issue(target.id, source["draft_id"], subject="旧门"),
                AnalysisRunComparisonRow(
                    project_id=baseline.project_id,
                    baseline_run_id=baseline.id,
                    target_run_id=target.id,
                    matcher_version=LEGACY_V2_MATCHER_VERSION,
                    status="pending",
                    summary={},
                    provenance={
                        "matcher_version": LEGACY_V2_MATCHER_VERSION,
                        "semantic_equivalence_guaranteed": False,
                    },
                ),
            ]
        )
        db.commit()
        target_id = target.id

    # Force two independently authenticated handler calls to observe
    # completed+pending before either can start the SQLite write transaction.
    before_lock = Barrier(2, timeout=10)
    take_lock = main._begin_project_write_transaction

    def begin_after_both_read(db):
        before_lock.wait()
        take_lock(db)

    with (
        patch.object(run_comparison, "MATCHER_VERSION", "issue-match-v99"),
        patch.object(main, "_begin_project_write_transaction", side_effect=begin_after_both_read),
        _record_sql() as statements,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        result, again = list(pool.map(lambda _index: _get_comparison(target_id), range(2)))
    assert result == again
    assert sum(stmt.upper().startswith("DELETE FROM ISSUE_COMPARISON_ITEMS") for stmt in statements) == 1
    payload = result
    assert payload["status"] == "ready"
    assert payload["matcher"]["version"] == LEGACY_V2_MATCHER_VERSION
    assert payload["summary"]["persisting"] == 1
    assert payload["items"][0]["match_method"] == "rule_identity"
    assert payload["items"][0]["provenance"]["matcher_version"] == (
        LEGACY_V2_MATCHER_VERSION
    )
    assert COMPARISON_STRATEGY_KEY not in payload["provenance"]


@pytest.mark.parametrize(
    ("bad_strategy", "reason"),
    [
        ("future-unregistered-strategy", "unsupported_comparison_strategy"),
        ({"name": "not-a-strategy"}, "unsupported_comparison_strategy"),
        (SIGNED_ORDINARY_COMPARISON_STRATEGY, "invalid_comparison_strategy_scope"),
    ],
    ids=["unsupported", "malformed", "out-of-scope"],
)
def test_bad_pending_strategy_becomes_terminal_unavailable_once(bad_strategy, reason):
    source = _new_baseline()
    with SessionLocal() as db:
        baseline = db.get(AnalysisRunRow, source["baseline_id"])
        assert baseline is not None
        target = AnalysisRunRow(
            project_id=baseline.project_id,
            requested_by_user_id=LOCAL_USER_ID,
            batch_mode="draft_review",
            sensitivity="balanced",
            batch_coverage={},
            status="completed",
            completed_at=utc_now_naive(),
        )
        db.add(target)
        db.flush()
        db.add(
            AnalysisRunComparisonRow(
                project_id=baseline.project_id,
                baseline_run_id=baseline.id,
                target_run_id=target.id,
                matcher_version=LEGACY_V2_MATCHER_VERSION,
                status="pending",
                summary={},
                provenance={
                    "matcher_version": LEGACY_V2_MATCHER_VERSION,
                    COMPARISON_STRATEGY_KEY: bad_strategy,
                },
            )
        )
        db.commit()
        target_id = target.id
    run_count = _count_project_runs(source["project_id"])

    with pytest.raises(HTTPException) as first:
        _get_comparison(target_id)
    assert first.value.status_code == 409
    assert first.value.detail["code"] == "comparison_unavailable"
    terminal = _comparison_snapshot(target_id)
    assert terminal["status"] == "unverifiable"
    assert terminal["summary"] == {}
    assert terminal["items"] == []
    assert terminal["matcher_version"] == LEGACY_V2_MATCHER_VERSION
    assert terminal["provenance"]["unavailable_reason"] == reason

    with _record_sql() as statements, pytest.raises(HTTPException) as second:
        _get_comparison(target_id)
    assert second.value.status_code == 409
    assert second.value.detail["code"] == "comparison_unavailable"
    _assert_select_only(statements)
    assert _comparison_snapshot(target_id) == terminal
    assert _count_project_runs(source["project_id"]) == run_count


@pytest.mark.parametrize(
    ("matcher_version", "readable"),
    [("issue-match-v1", True), ("issue-match-v999", False)],
)
def test_ready_rows_are_read_only_for_supported_v1_and_unknown_versions(
    matcher_version: str, readable: bool
):
    with SessionLocal() as db:
        project = ProjectRow(
            workspace_id=LOCAL_WORKSPACE_ID,
            name=f"P6 ready {uuid4().hex}",
            description="",
        )
        db.add(project)
        db.flush()
        baseline = AnalysisRunRow(project_id=project.id, status="completed")
        target = AnalysisRunRow(project_id=project.id, status="completed")
        db.add_all([baseline, target])
        db.flush()
        db.add(
            AnalysisRunComparisonRow(
                project_id=project.id,
                baseline_run_id=baseline.id,
                target_run_id=target.id,
                matcher_version=matcher_version,
                status="ready",
                summary={
                    "no_longer_detected": 0,
                    "persisting": 0,
                    "new": 0,
                    "unverifiable": 0,
                    "actionable_no_longer_detected": 0,
                    "baseline_false_positive": 0,
                    "total_baseline": 0,
                    "total_target": 0,
                },
                provenance={
                    "matcher_version": matcher_version,
                    "semantic_equivalence_guaranteed": False,
                },
                completed_at=utc_now_naive(),
            )
        )
        db.commit()
        target_id = target.id
    frozen = _comparison_snapshot(target_id)

    with patch.object(run_comparison, "MATCHER_VERSION", "issue-match-v100"):
        with _record_sql() as statements:
            if readable:
                payload = _get_comparison(target_id)
                assert payload["matcher"]["version"] == "issue-match-v1"
                assert payload["items"] == []
            else:
                with pytest.raises(HTTPException) as unavailable:
                    _get_comparison(target_id)
                assert unavailable.value.status_code == 409
                assert unavailable.value.detail["code"] == "comparison_unavailable"
        _assert_select_only(statements)
        with SessionLocal() as db, _record_sql() as writer_statements:
            duplicate = materialize_run_comparison(db, target_id)
            assert duplicate is not None and duplicate.status == "ready"
            db.commit()
        _assert_select_only(writer_statements)

    assert _comparison_snapshot(target_id) == frozen


def test_malformed_ready_feedback_snapshot_fails_closed_without_rewriting_v1():
    with SessionLocal() as db:
        project = ProjectRow(
            workspace_id=LOCAL_WORKSPACE_ID,
            name=f"P6 corrupt ready {uuid4().hex}",
            description="",
        )
        db.add(project)
        db.flush()
        baseline = AnalysisRunRow(project_id=project.id, status="completed")
        target = AnalysisRunRow(project_id=project.id, status="completed")
        db.add_all([baseline, target])
        db.flush()
        baseline_issue = _issue(baseline.id, "frozen-document")
        db.add(baseline_issue)
        db.flush()
        comparison = AnalysisRunComparisonRow(
            project_id=project.id,
            baseline_run_id=baseline.id,
            target_run_id=target.id,
            matcher_version="issue-match-v1",
            status="ready",
            summary={
                "no_longer_detected": 1,
                "persisting": 0,
                "new": 0,
                "unverifiable": 0,
                "actionable_no_longer_detected": 1,
                "baseline_false_positive": 0,
                "total_baseline": 1,
                "total_target": 0,
            },
            provenance={
                "matcher_version": "issue-match-v1",
                "semantic_equivalence_guaranteed": False,
            },
            completed_at=utc_now_naive(),
        )
        db.add(comparison)
        db.flush()
        db.add(
            IssueComparisonItemRow(
                comparison_id=comparison.id,
                outcome="no_longer_detected",
                baseline_issue_id=baseline_issue.id,
                target_issue_id=None,
                provenance={
                    "matcher_version": "issue-match-v1",
                    "baseline_feedback_snapshot": {
                        "id": "frozen-feedback",
                        "label": [],
                        "comment": "",
                        "created_at": "2026-01-01T00:00:00",
                    },
                },
            )
        )
        db.commit()
        target_id = target.id
    frozen = _comparison_snapshot(target_id)

    with _record_sql() as statements, pytest.raises(HTTPException) as unavailable:
        _get_comparison(target_id)
    assert unavailable.value.status_code == 409
    assert unavailable.value.detail["code"] == "comparison_unavailable"
    _assert_select_only(statements)
    assert _comparison_snapshot(target_id) == frozen
