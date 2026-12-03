"""Detector-version characterization for the native comparison materializer."""

import copy
from hashlib import sha256

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config import (
    EXPLICIT_RULE_EXCEPTION_POLICY_KEY,
    EXPLICIT_RULE_EXCEPTION_POLICY_V1,
    Settings,
    freeze_explicit_rule_exception_policy,
    frozen_explicit_rule_exception_policy,
)
from app.db import (
    AnalysisDiagnosticRow,
    AnalysisRunComparisonRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    FeedbackRow,
    IssueComparisonItemRow,
    IssueRow,
    ProjectRow,
    WorkspaceRow,
    enable_sqlite_foreign_keys,
)
from app.narrative_context import context_snapshot_payload, payload_sha256
from app.pipeline import DocumentInput, RuleChecker
from app.run_comparison import (
    COMPARISON_STRATEGY_KEY,
    LEGACY_V2_MATCHER_VERSION,
    SIGNED_ORDINARY_COMPARISON_STRATEGY,
    materialize_run_comparison,
)
from tests.test_explicit_rule_exception_policy import _records


_RULE = "在鹿绒档案室内，禁止使用取纹尺。"
_ACTION = "闻蔓在鹿绒档案室内使用了取纹尺。"
_DRAFT = (
    "@fact subject=闻蔓 predicate=rule_exception value=pending "
    "key=scope_action:鹿绒档案室:取纹尺 status=active current=true | 闻蔓的许可仍在登记。\n"
    + _ACTION
)
_UNRELATED = "\n值班人把湿斗篷挂上木钩。"


def test_frozen_exception_policy_rejects_whitespace_recheck_baseline():
    coverage = {
        EXPLICIT_RULE_EXCEPTION_POLICY_KEY: EXPLICIT_RULE_EXCEPTION_POLICY_V1,
        "target_document_ids": ["synthetic-draft"],
        "recheck_expected_input_signature": "a" * 64,
    }
    for baseline_id in (" ", "\t\u3000\n"):
        assert frozen_explicit_rule_exception_policy(
            "draft_review", {**coverage, "recheck_baseline_run_id": baseline_id}
        ) is None
    assert frozen_explicit_rule_exception_policy(
        "draft_review", {**coverage, "recheck_baseline_run_id": "synthetic-baseline"}
    ) == EXPLICIT_RULE_EXCEPTION_POLICY_V1


def _add_completed_run(db, project_id, body, revision, *, signed_start=False, baseline=None):
    """Freeze real parsed evidence, with controlled matching run diagnostics.

    Metadata is synthetic fixture input, not a claim that the HTTP route
    verified these signing tokens or produced these reports with a worker.
    """
    target = "synthetic-draft"
    coverage = {"target_document_ids": [target]}
    signature = payload_sha256({"owned_synthetic_text": body, "revision": revision})
    if signed_start:
        coverage["expected_review_plan_signature"] = signature
    if baseline is not None:
        coverage["recheck_baseline_run_id"] = baseline.id
        coverage["recheck_expected_input_signature"] = signature
    profile = Settings.model_construct(
        enable_character_consistency=False, enable_review_agent=False,
        enable_evidence_investigator=False, enable_issue_evidence_review=False,
    )
    freeze_explicit_rule_exception_policy("draft_review", coverage, profile)

    run = AnalysisRunRow(project_id=project_id, batch_mode="draft_review", status="completed", batch_coverage=coverage)
    db.add(run)
    db.flush()
    documents = [
        DocumentInput("synthetic-history", "鹿绒档案室规章.md", _RULE, role="canon", scope="global"),
        DocumentInput(target, "鹿绒档案室晚班.md", body, role="chapter", scope="global"),
    ]
    for ordinal, doc in enumerate(documents):
        row = AnalysisRunInputRow(
            run_id=run.id, document_id=doc.id, document_name=doc.name,
            document_version=1 if ordinal == 0 else revision,
            content=doc.content, content_sha256=sha256(doc.content.encode()).hexdigest(), ordinal=ordinal,
        )
        db.add(row)
        db.flush()
        db.add(AnalysisRunInputContextRow(
            input_id=row.id, document_role=doc.role, story_scope=doc.scope,
            batch_role="background" if ordinal == 0 else "target",
        ))
        payload = context_snapshot_payload(None, document_role=doc.role, story_scope=doc.scope)
        db.add(AnalysisRunInputNarrativeContextRow(
            input_id=row.id, schema_version=1, payload=payload, payload_sha256=payload_sha256(payload),
        ))

    rows = _records(documents)
    assert any(row.kind == "world_assert" and row.attrs.get("actor") == "闻蔓"
               and row.evidence.line_start == 2 and row.evidence.text == _ACTION for row in rows)
    policy = frozen_explicit_rule_exception_policy(run.batch_mode, coverage)
    checker = RuleChecker(target_document_ids=frozenset({target}),
                          explicit_rule_exception_policy=policy == EXPLICIT_RULE_EXCEPTION_POLICY_V1)
    for issue in checker.check(rows):
        value = issue.model_dump(mode="json")
        db.add(IssueRow(
            run_id=run.id, report_class="formal", category=value["category"], severity=value["severity"],
            confidence=value["confidence"], title=value["title"], explanation=value["explanation"],
            evidence=value["evidence"], suggestion=value["suggestion"], extra=value["metadata"],
        ))
    db.add(AnalysisDiagnosticRow(run_id=run.id, payload={
        "model": {"partial_fallback": False},
        "runtime_provenance": {
            "capabilities": {"character_consistency": False, "evidence_investigator": False},
            "chat_provider": None, "character_consistency_limits": None, "rag": None,
        },
    }))
    db.flush()
    return run


def _pair(db, baseline, target):
    provenance = {"matcher_version": LEGACY_V2_MATCHER_VERSION}
    if "recheck_expected_input_signature" in target.batch_coverage:
        provenance[COMPARISON_STRATEGY_KEY] = SIGNED_ORDINARY_COMPARISON_STRATEGY
    row = AnalysisRunComparisonRow(
        project_id=baseline.project_id, baseline_run_id=baseline.id, target_run_id=target.id,
        matcher_version=LEGACY_V2_MATCHER_VERSION, status="pending", summary={}, provenance=provenance,
    )
    db.add(row)
    db.flush()
    assert materialize_run_comparison(db, target.id).status == "ready"
    assert row.provenance["compatibility"]["status"] == "comparable"
    return row


def _items(db, row):
    return db.scalars(select(IssueComparisonItemRow)
                      .where(IssueComparisonItemRow.comparison_id == row.id)
                      .order_by(IssueComparisonItemRow.id)).all()


def _verify_present_issue(db, issue_id, run, revision):
    issue = db.get(IssueRow, issue_id)
    assert issue.run_id == run.id and issue.report_class == "formal" and issue.category == "world_rule_conflict"
    background, action = issue.evidence
    assert (background["text"], background["line_start"], background["line_end"]) == (_RULE, 1, 1)
    assert (action["text"], action["line_start"], action["line_end"]) == (_ACTION, 2, 2)
    assert action["document_id"] in run.batch_coverage["target_document_ids"]
    for evidence, version in ((background, 1), (action, revision)):
        frozen = db.scalar(select(AnalysisRunInputRow).where(
            AnalysisRunInputRow.run_id == run.id,
            AnalysisRunInputRow.document_id == evidence["document_id"],
        ))
        assert frozen is not None and frozen.document_version == version
        assert frozen.content.splitlines()[evidence["line_start"] - 1] == evidence["text"]


def _ready_snapshot(db, row):
    return copy.deepcopy((row.status, row.summary, row.provenance,
        [(i.id, i.outcome, i.baseline_issue_id, i.target_issue_id, i.provenance) for i in _items(db, row)]))


def test_native_materialization_characterizes_policy_only_new_and_preserves_old_feedback(capsys):
    assert _DRAFT.splitlines() == (_DRAFT + _UNRELATED).splitlines()[:-1]
    memory = create_engine("sqlite:///:memory:")
    enable_sqlite_foreign_keys(memory)
    try:
        Base.metadata.create_all(memory)
        with Session(memory) as db:
            workspace = WorkspaceRow(name="合成复检")
            db.add(workspace)
            db.flush()
            project = ProjectRow(name="鹿绒档案室·合成复检", workspace_id=workspace.id)
            db.add(project)
            db.flush()
            ordinary_control = "石砖上一角有旧蜡痕。\n" + _ACTION
            legacy_report = _add_completed_run(db, project.id, ordinary_control, 1)
            legacy_review = _add_completed_run(db, project.id, ordinary_control + _UNRELATED, 2)
            issue = db.scalar(select(IssueRow).where(IssueRow.run_id == legacy_report.id))
            _verify_present_issue(db, issue.id, legacy_report, 1)
            feedback = FeedbackRow(issue_id=issue.id, label="accepted", comment="合成基准反馈")
            db.add(feedback)
            db.flush()
            historical = _pair(db, legacy_report, legacy_review)
            frozen_old = _ready_snapshot(db, historical)
            old_item, = _items(db, historical)
            assert old_item.provenance["baseline_feedback_snapshot"]["id"] == feedback.id
            old_pair_id, old_run_id, feedback_id, project_id = historical.id, legacy_review.id, feedback.id, project.id
            db.commit()

        with Session(memory) as db:
            old_no_issue = _add_completed_run(db, project_id, _DRAFT, 1)
            strict_recheck = _add_completed_run(db, project_id, _DRAFT + _UNRELATED, 2, baseline=old_no_issue)
            assert EXPLICIT_RULE_EXCEPTION_POLICY_KEY not in old_no_issue.batch_coverage
            assert strict_recheck.batch_coverage[EXPLICIT_RULE_EXCEPTION_POLICY_KEY] == EXPLICIT_RULE_EXCEPTION_POLICY_V1
            mixed = _pair(db, old_no_issue, strict_recheck)
            appeared, = _items(db, mixed)
            assert mixed.summary["total_baseline"] == 0 and mixed.summary["total_target"] == 1
            assert appeared.outcome == "new" and appeared.baseline_issue_id is None
            _verify_present_issue(db, appeared.target_issue_id, strict_recheck, 2)

            strict_before = _add_completed_run(db, project_id, _DRAFT, 1, signed_start=True)
            strict_after = _add_completed_run(db, project_id, _DRAFT + _UNRELATED, 2, baseline=strict_before)
            assert strict_before.batch_coverage[EXPLICIT_RULE_EXCEPTION_POLICY_KEY] == EXPLICIT_RULE_EXCEPTION_POLICY_V1
            assert strict_after.batch_coverage[EXPLICIT_RULE_EXCEPTION_POLICY_KEY] == EXPLICIT_RULE_EXCEPTION_POLICY_V1
            stable = _pair(db, strict_before, strict_after)
            present, = _items(db, stable)
            assert present.outcome == "persisting"
            _verify_present_issue(db, present.baseline_issue_id, strict_before, 1)
            _verify_present_issue(db, present.target_issue_id, strict_after, 2)
            db.commit()

        with Session(memory) as db:
            legacy = materialize_run_comparison(db, old_run_id)
            assert legacy.id == old_pair_id and _ready_snapshot(db, legacy) == frozen_old
            assert db.get(FeedbackRow, feedback_id).comment == "合成基准反馈"
            assert not db.new and not db.dirty
    finally:
        memory.dispose()

    with capsys.disabled():
        print("P75 native compatibility characterization: policy-only new, same-version pair, old ready feedback intact")
