from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app import main
from app.auth import AuthContext, get_auth_context
from app.character_consistency_stage import (
    PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY,
    ProvisionalDraftClue,
    _provisional_clue_id,
    _reviewed_event_group_id,
)
from app.character_material_coverage import material_review_payload
from app.db import (
    AnalysisDiagnosticRow,
    AnalysisRecordRow,
    AnalysisRunCharacterTraitInputRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputNarrativeContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    CharacterTraitCandidateRow,
    CharacterTraitReviewRow,
    DocumentContextRow,
    DocumentRow,
    FeedbackRow,
    IssueRow,
    ProjectRow,
    WorkspaceRow,
)
from app.narrative_context import payload_sha256


def _hash(text):
    return sha256(text.encode("utf-8")).hexdigest()


def _span(source, start, end=None):
    end = start if end is None else end
    return {
        "document_id": source.document_id,
        "document_name": source.document_name,
        "line_start": start, "line_end": end,
        "text": "\n".join(source.content.splitlines()[start - 1:end]).strip(),
    }


def _issue(run, spans, *, report_class="formal", metadata=None):
    return IssueRow(
        id=str(uuid4()), run_id=run.id, report_class=report_class,
        category="character_drift", severity="medium", confidence=0.6,
        title="保存的报告条目", explanation="阅读来源绑定合同。", suggestion="核对原文。",
        evidence=spans,
        extra=metadata or {
            "final_outcome": "conflict" if report_class == "formal" else "needs_confirmation",
            "review_reason": "reading_contract_fixture",
        },
    )


def _forbidden_runtime_call(*_args, **_kwargs):
    raise AssertionError("Evidence reading must not call providers or dispatch analysis")


@pytest.fixture()
def evidence_api(tmp_path, monkeypatch):
    # Every endpoint query belongs to this fixture's temporary DB. No lifespan,
    # developer .env, real loreguard.db, evaluation cases or provider is used.
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'report-evidence-preview.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as db:
        workspace = WorkspaceRow(id=str(uuid4()), name="阅读工作区")
        foreign_workspace = WorkspaceRow(id=str(uuid4()), name="另一工作区")
        db.add_all([workspace, foreign_workspace])
        db.flush()
        project = ProjectRow(workspace_id=workspace.id, name="阅读项目")
        other_project = ProjectRow(workspace_id=workspace.id, name="同工作区另一项目")
        foreign_project = ProjectRow(workspace_id=foreign_workspace.id, name="另一工作区项目")
        db.add_all([project, other_project, foreign_project])
        db.flush()
        run = AnalysisRunRow(project_id=project.id, status="completed")
        old_run = AnalysisRunRow(project_id=project.id, status="completed")
        other_run = AnalysisRunRow(project_id=project.id, status="completed")
        other_project_run = AnalysisRunRow(project_id=other_project.id, status="completed")
        foreign_run = AnalysisRunRow(project_id=foreign_project.id, status="completed")
        db.add_all([run, old_run, other_run, other_project_run, foreign_run])
        db.flush()
        body_lines = [f"第{number}行。" for number in range(1, 146)]
        body_lines[13:16] = ["  第十四行 😀 [a.*]。  ", "", "第十六行，保留 Unicode。"]
        body = "\r\n".join(body_lines) + "\r\n"
        document = DocumentRow(project_id=project.id, name="draft.md", content=body, version=1)
        db.add(document)
        db.flush()
        db.add(DocumentContextRow(document_id=document.id, document_role="chapter", story_scope="main"))
        frozen = AnalysisRunInputRow(
            run_id=run.id, document_id=document.id, document_name=document.name,
            document_version=1, content=body, content_sha256=_hash(body), ordinal=0,
        )
        shared_id = str(uuid4())
        original = AnalysisRunInputRow(
            run_id=old_run.id, document_id=shared_id, document_name="baseline.md",
            document_version=1, content="旧版本前文。\n冻结基准证据。\n旧版本末行。",
            content_sha256=_hash("旧版本前文。\n冻结基准证据。\n旧版本末行。"), ordinal=0,
        )
        replacement = AnalysisRunInputRow(
            run_id=run.id, document_id=shared_id, document_name="baseline.md",
            document_version=2, content="新版本前文。\n冻结基准证据。\n新版本末行。",
            content_sha256=_hash("新版本前文。\n冻结基准证据。\n新版本末行。"), ordinal=1,
        )
        foreign = AnalysisRunInputRow(
            run_id=foreign_run.id, document_id=str(uuid4()), document_name="foreign.md",
            document_version=1, content="另一工作区正文。", content_sha256=_hash("另一工作区正文。"), ordinal=0,
        )
        other_project_source = AnalysisRunInputRow(
            run_id=other_project_run.id, document_id=str(uuid4()), document_name="other.md",
            document_version=1, content="另一项目正文。", content_sha256=_hash("另一项目正文。"), ordinal=0,
        )
        db.add_all([frozen, original, replacement, foreign, other_project_source])
        db.flush()
        db.add(AnalysisRunInputContextRow(input_id=frozen.id, document_role="chapter", story_scope="main"))
        formal = _issue(run, [_span(frozen, 14, 16)])
        review = _issue(run, [_span(frozen, 14), _span(frozen, 16)], report_class="review_clue")
        other_issue = _issue(other_run, [_span(frozen, 14)])
        foreign_issue = _issue(foreign_run, [_span(foreign, 1)])
        db.add_all([formal, review, other_issue, foreign_issue])

        evidence = [{
            **_span(original, 2), "input_id": original.id,
            "document_version": original.document_version,
            "content_sha256": original.content_sha256,
        }]
        candidate = CharacterTraitCandidateRow(
            project_id=project.id, source_run_id=old_run.id,
            character_key="阅读角色", character_display_name="阅读角色",
            trait_type="core_personality", trait_key="reading_fixture", value="冻结资料",
            polarity="unclear", stability="stable", contexts=[], origin="explicit_setting",
            authority_tier="formal_record", confidence=0.6,
            scope_payload={}, scope_sha256=payload_sha256({}),
            evidence=evidence, evidence_sha256=payload_sha256(evidence),
            support_binding_mode="legacy_v1", candidate_fingerprint="1" * 64,
            generator_version="reading_contract_v1", review_state="confirmed", lock_version=1,
        )
        db.add(candidate)
        db.flush()
        confirmation = CharacterTraitReviewRow(
            project_id=project.id, candidate_id=candidate.id, decision="confirm", expected_lock_version=0,
        )
        db.add(confirmation)
        db.flush()
        trait_payload = {
            "candidate_id": candidate.id, "confirmation_review_id": confirmation.id,
            "candidate_lock_version": 1, "evidence": evidence,
            "evidence_sha256": payload_sha256(evidence),
        }
        trait = AnalysisRunCharacterTraitInputRow(
            run_id=run.id, project_id=project.id, candidate_id=candidate.id,
            confirmation_review_id=confirmation.id, candidate_lock_version=1, ordinal=0,
            payload=trait_payload, payload_sha256=payload_sha256(trait_payload),
        )
        metadata = {
            "confirmed_candidate_id": candidate.id,
            "final_outcome": "needs_confirmation", "review_reason": "reading_contract_fixture",
            "evidence_binding": "server_evidence_pair_v1",
        }
        trait_review = _issue(
            run, [_span(original, 2), _span(frozen, 14)],
            report_class="review_clue", metadata=metadata,
        )
        trait_issue = _issue(run, [_span(original, 2), _span(frozen, 14)], metadata={
            **metadata, "final_outcome": "conflict",
        })
        db.add_all([trait, trait_review, trait_issue])

        provisional = ProvisionalDraftClue(
            id="pc_" + "0" * 32, input_id=frozen.id, content_sha256=frozen.content_sha256,
            document_id=frozen.document_id, document_version=1, document_name=frozen.document_name,
            line_start=14, line_end=14, evidence=_span(frozen, 14)["text"],
            character="阅读角色", dimension="core_personality",
            proposed_statement="待验证的模型提案。", reason="partial_model_package",
        )
        provisional = provisional.model_copy(update={"id": _provisional_clue_id(provisional)})
        diagnostic = AnalysisDiagnosticRow(run_id=run.id, payload={
            PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY: {
                "items": [provisional.model_dump(mode="json")], "truncated": False,
            },
        })
        db.add(diagnostic)
        db.commit()

    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, lambda: AuthContext(
        user_id=str(uuid4()), workspace_id=workspace.id, role="owner", anonymous=False,
    ))
    for name in (
        "OpenAICompatibleProvider", "account_provider_runtime", "dispatch_analysis",
        "infer_narrative_context", "_narrative_context_inference_provider", "execute_analysis",
    ):
        monkeypatch.setattr(main, name, _forbidden_runtime_call)
    state = SimpleNamespace(**locals(), statements=[], reading=False)

    @event.listens_for(engine, "before_cursor_execute")
    def only_select(_connection, _cursor, statement, _params, _context, _many):
        if state.reading:
            state.statements.append(statement)
            assert statement.lstrip().upper().startswith("SELECT"), statement

    state.client = TestClient(main.app)
    try:
        yield state
    finally:
        state.client.close()
        engine.dispose()


@contextmanager
def _read_only(state):
    state.reading = True
    try:
        yield
    finally:
        state.reading = False


def _get(state, *, kind="issue", item=None, run=None, **parameters):
    item = state.formal if item is None else item
    run = state.run if run is None else run
    item_id = item.id if hasattr(item, "id") else item
    run_id = run.id if hasattr(run, "id") else run
    with _read_only(state):
        return state.client.get(
            f"/api/v1/analysis-runs/{run_id}/evidence-preview",
            params={"kind": kind, "item_id": item_id, **parameters},
        )


def test_question_and_clarification_previews_only_accept_unique_frozen_line_excerpts(evidence_api):
    state = evidence_api
    excerpt = "第三铃到底有没有故障？😀"
    source_line = f"换班前。{excerpt}回执已经打湿。"
    with state.sessions() as db:
        source = db.get(AnalysisRunInputRow, state.frozen.id)
        lines = source.content.splitlines()
        lines[:3] = ["前文不动。", source_line, "甲甲甲。后文不动。"]
        source.content = "\r\n".join(lines) + "\r\n"
        source.content_sha256 = frozen_sha = _hash(source.content)
        live = db.get(DocumentRow, state.document.id)
        live.version, live.content = 2, "这是与冻结正文不同的当前稿。"

        full_span = _span(source, 2)
        short_span = {**full_span, "text": excerpt}
        question = AnalysisRecordRow(run_id=state.run.id, kind="open_question", attrs={}, evidence=short_span)
        clarification = AnalysisRecordRow(run_id=state.run.id, kind="clarification", attrs={}, evidence=short_span)
        full = AnalysisRecordRow(run_id=state.run.id, kind="open_question", attrs={}, evidence=full_span)
        overlap = AnalysisRecordRow(run_id=state.run.id, kind="open_question", attrs={},
                                    evidence={**_span(source, 3), "text": "甲甲"})
        wrong_line = AnalysisRecordRow(run_id=state.run.id, kind="open_question", attrs={},
                                       evidence={**_span(source, 1), "text": excerpt})
        cross_line = AnalysisRecordRow(run_id=state.run.id, kind="clarification", attrs={},
                                        evidence={**_span(source, 2, 3), "text": "打湿。\n甲甲"})
        ordinary = AnalysisRecordRow(run_id=state.run.id, kind="item", attrs={}, evidence=short_span)
        issue = _issue(state.run, [short_span])
        db.add_all([question, clarification, full, overlap, wrong_line, cross_line, ordinary, issue])
        db.commit()

    for item, text in ((question, excerpt), (clarification, excerpt), (full, source_line)):
        response = _get(state, kind="record", item=item, offset=0, limit=3)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        payload = response.json()
        assert payload["reference"]["text"] == text
        assert payload["source"]["document_version"] == 1
        assert payload["source"]["content_sha256"] == frozen_sha
        assert [line["text"] for line in payload["lines"]] == lines[:3]
        assert [line["line_number"] for line in payload["lines"] if line["is_evidence"]] == [2]

    for item in (overlap, wrong_line, cross_line, ordinary):
        assert _get(state, kind="record", item=item).status_code == 409
    assert _get(state, item=issue).status_code == 409
    assert _get(state, kind="record", item=question, run=state.other_run).status_code == 404
    with state.sessions() as db:
        db.get(AnalysisRunInputRow, state.frozen.id).content_sha256 = "0" * 64
        db.commit()
    corrupt = _get(state, kind="record", item=question)
    assert corrupt.status_code == 409 and "lines" not in corrupt.json()


def _chapter_fixture(state):
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, state.run.id)
        history = AnalysisRunInputRow(run_id=run.id, document_id=str(uuid4()), document_name="history.md",
            document_version=1, content="已发布旧章。", content_sha256=_hash("已发布旧章。"), ordinal=2)
        db.add(history)
        db.flush()
        db.add_all([
            AnalysisRunInputContextRow(input_id=state.replacement.id, batch_role="target", document_role="chapter", story_scope="main"),
            AnalysisRunInputContextRow(input_id=history.id, batch_role="background", document_role="chapter", story_scope="main"),
        ])
        coverage = {"target_document_ids": [state.frozen.document_id, state.replacement.document_id],
                    "background_document_ids": [history.document_id]}
        run.batch_mode = "draft_review"
        run.batch_coverage = coverage
        run_url = f"/api/v1/analysis-runs/{run.id}"
        db.commit()
        return history, coverage, run_url


def _chapter_clue(source, line, statement):
    clue = ProvisionalDraftClue(id="pc_" + "0" * 32, input_id=source.id, content_sha256=source.content_sha256,
        document_id=source.document_id, document_version=source.document_version, document_name=source.document_name,
        line_start=line, line_end=line, evidence=_span(source, line)["text"], character="阅读角色",
        dimension="core_personality", proposed_statement=statement, reason="partial_model_package")
    return clue.model_copy(update={"id": _provisional_clue_id(clue)})


def test_chapter_membership_requires_exact_frozen_evidence_across_all_three_read_lists(evidence_api):
    state = evidence_api
    history, coverage, url = _chapter_fixture(state)
    with state.sessions() as db:
        both = [_span(state.replacement, 3), _span(state.frozen, 16)]
        cross = _issue(state.run, [*both, _span(state.frozen, 17)])
        cross_review = _issue(state.run, both, report_class="review_clue")
        background = _issue(state.run, [_span(history, 1)])
        corrupt = _issue(state.run, [{**_span(state.replacement, 2), "text": "不是分析时原文。"}])
        # No reliable C for this issue: only a historical confirmed B with
        # the same ID and exact excerpt as a newer frozen target version.
        historical_only = _issue(state.run, [_span(state.original, 2)], metadata={
            "confirmed_candidate_id": state.candidate.id,
            "evidence_binding": "review_citations_v1", "review_citation_refs": [
                {"handle": "B01", "role": "B", "evidence_index": 0, "response_index": 0},
                {"handle": "C01", "role": "C", "evidence_index": 1, "response_index": 1},
            ],
        })
        # Keep the historical receipt structurally valid, but its C is a background input.
        historical_only.evidence = [*historical_only.evidence, _span(history, 1)]
        db.add_all([cross, cross_review, background, corrupt, historical_only])
        history_clue = _chapter_clue(history, 1, "只与背景相关的原有记录。")
        diagnostic = db.get(AnalysisDiagnosticRow, state.run.id)
        diagnostic.payload = {PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY: {
            "items": [state.provisional.model_dump(mode="json"), history_clue.model_dump(mode="json")],
            "truncated": False,
        }}
        db.commit()

    key = "chapter_target_document_ids"
    with _read_only(state):
        formal_response = state.client.get(url + "/issues")
        review_response = state.client.get(url + "/review-clues")
        provisional_response = state.client.get(url + "/provisional-clues")
    assert formal_response.status_code == review_response.status_code == provisional_response.status_code == 200
    formal = {row["id"]: row for row in formal_response.json()}
    assert formal[cross.id][key] == coverage["target_document_ids"]
    assert formal[state.trait_issue.id][key] == [state.frozen.document_id]
    assert all(formal[item.id][key] == [] for item in (background, corrupt, historical_only))
    assert formal[historical_only.id]["evidence"][0]["document_id"] == state.replacement.document_id
    old_source = _get(state, item=state.trait_issue, evidence_index=0).json()["source"]
    assert (old_source["source_run_id"], old_source["document_version"]) == (state.old_run.id, 1)
    review = {row["id"]: row for row in review_response.json()["items"]}
    assert review[cross_review.id][key] == coverage["target_document_ids"]
    assert review[state.trait_review.id][key] == [state.frozen.document_id]
    assert [row[key] for row in provisional_response.json()["items"]] == [[state.frozen.document_id], []]


def test_unknown_or_single_chapter_scope_omits_the_projection_and_existing_list_limits_stay(evidence_api):
    state = evidence_api
    _history, coverage, url = _chapter_fixture(state)
    with state.sessions() as db:
        # Genuine constructed persisted records exceed the old review surface
        # limit; the chapter projection must never replace its qualifiers.
        db.add_all([_issue(state.run, [_span(state.frozen, 14), _span(state.replacement, 3)], report_class="review_clue")
                    for _ in range(65)])
        diagnostic = db.get(AnalysisDiagnosticRow, state.run.id)
        diagnostic.payload = {PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY: {
            "items": [_chapter_clue(state.frozen, 14, f"待核提案 {i}。").model_dump(mode="json") for i in range(64)],
            "truncated": True,
        }}
        db.commit()
    key = "chapter_target_document_ids"
    with _read_only(state):
        review = state.client.get(url + "/review-clues").json()
        provisional = state.client.get(url + "/provisional-clues").json()
    assert len(review["items"]) == len(provisional["items"]) == 64
    assert review["truncated"] is provisional["truncated"] is True
    assert review["unavailable_count"] == 0 and review["scan_limited"] is False
    assert all(key in item for item in review["items"] + provisional["items"])

    invalid = (
        {},
        {**coverage, "target_document_ids": [state.frozen.document_id]},
        {**coverage, "target_document_ids": [state.frozen.document_id, str(uuid4())]},
        {**coverage, "background_document_ids": [state.frozen.document_id]},
        {"target_document_ids": coverage["target_document_ids"]},
        {**coverage, "background_document_ids": []},
        coverage,  # install it with a missing explicit target role
    )
    for index, batch in enumerate(invalid):
        with state.sessions() as db:
            run = db.get(AnalysisRunRow, state.run.id)
            run.batch_coverage = batch
            if index == len(invalid) - 1:
                db.delete(db.get(AnalysisRunInputContextRow, state.replacement.id))
            db.commit()
        with _read_only(state):
            formal = state.client.get(url + "/issues").json()
            review = state.client.get(url + "/review-clues").json()
            provisional = state.client.get(url + "/provisional-clues").json()
        assert formal and len(review["items"]) == len(provisional["items"]) == 64
        assert all(key not in item for item in formal + review["items"] + provisional["items"])
        assert review["truncated"] is provisional["truncated"] is True


def test_preview_reads_old_run_body_after_live_document_and_context_update(evidence_api):
    state = evidence_api
    before = _get(state)
    assert before.status_code == 200, before.text
    with state.sessions() as db:
        document = db.get(DocumentRow, state.document.id)
        document.content, document.version, document.active = "修改后的当前正文。", 2, False
        context = db.get(DocumentContextRow, state.document.id)
        context.document_role, context.story_scope = "setting", "changed_scope"
        db.commit()
    after = _get(state)
    assert after.json() == before.json()
    assert after.headers["Cache-Control"] == "no-store"
    payload = after.json()
    assert set(payload) == {"run", "reference", "source", "lines", "page", "message"}
    assert payload["source"] == {
        "availability": "full_context", "provenance": "run_input", "source_run_id": state.run.id,
        "document_version": 1, "content_sha256": state.frozen.content_sha256,
        "char_count": len(state.frozen.content), "line_count": 145,
    }
    assert payload["reference"] == {
        "kind": "issue", "item_id": state.formal.id, "evidence_index": 0,
        **state.formal.evidence[0],
    }
    assert payload["page"] == {"offset": 1, "limit": 120, "total": 145, "has_more": True}
    assert [row["line_number"] for row in payload["lines"] if row["is_evidence"]] == [14, 15, 16]
    assert payload["lines"][12]["text"] == "  第十四行 😀 [a.*]。  "
    assert payload["lines"][13]["text"] == ""
    assert payload["message"] is None
    assert state.statements
    assert not any("FROM documents" in query for query in state.statements)


@pytest.mark.parametrize("offset,limit,numbers,more", [
    (13, 3, [14, 15, 16], True), (144, 200, [145], False),
    (145, 120, [], False), (1000, 120, [], False),
])
def test_preview_preserves_source_line_numbers_and_page_bounds(evidence_api, offset, limit, numbers, more):
    response = _get(evidence_api, offset=offset, limit=limit)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [row["line_number"] for row in payload["lines"]] == numbers
    assert payload["page"] == {"offset": offset, "limit": limit, "total": 145, "has_more": more}


def test_report_categories_keep_their_existing_status_and_feedback_boundary(evidence_api):
    state = evidence_api
    with _read_only(state):
        issues = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/issues").json()
        clues = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/review-clues").json()["items"]
        provisional = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/provisional-clues").json()["items"]
    issue_before = next(item for item in issues if item["id"] == state.formal.id)
    clue_before = next(item for item in clues if item["id"] == state.review.id)
    assert issue_before["report_class"] == "formal"
    assert clue_before["report_class"] == "review_clue"
    for kind, item in [("issue", state.formal), ("review_clue", state.review), ("provisional_clue", state.provisional)]:
        response = _get(state, kind=kind, item=item)
        assert response.status_code == 200, response.text
        assert response.json()["reference"]["kind"] == kind
    assert _get(state, kind="provisional_clue", item=state.provisional).json()["reference"]["text"] == provisional[0]["evidence"]
    with state.sessions() as db:
        assert main._serialize_issue(db.get(IssueRow, state.formal.id)) == issue_before
        assert main._serialize_issue(db.get(IssueRow, state.review.id)) == clue_before
        assert db.scalars(select(FeedbackRow)).all() == []
        assert db.get(CharacterTraitCandidateRow, state.candidate.id).review_state == "confirmed"
        assert db.get(AnalysisRunRow, state.run.id).status == "completed"


def _attach_material_review(state):
    with state.sessions() as db:
        row = db.get(IssueRow, state.trait_review.id)
        row.evidence = [_span(state.original, 2), _span(state.frozen, 16)]
        refs = []
        for index, (role, source) in enumerate((("B", state.replacement), ("C", state.frozen))):
            span = row.evidence[index]
            refs.append({
                "handle": role + "01", "role": role, "evidence_index": index, "response_index": index,
                "source_input_id_sha256": _hash(source.id), "document_name": source.document_name,
                "document_version": source.document_version, "content_sha256": source.content_sha256,
                "line_start": span["line_start"], "line_end": span["line_end"], "text_sha256": _hash(span["text"]),
                **({"observation_id_sha256": "a" * 64} if role == "C" else {}),
            })
        receipt = {
            "schema_version": "character-reviewed-events-v1", "assessment_policy": "single-clear-event-v3",
            "review_schema_version": "character-single-event-review-v1",
            "confirmed_candidate_id_sha256": _hash(state.candidate.id), "comparison_key": "reading_fixture",
            "evidence_refs": refs, "events": [{
                "event_group_id": _reviewed_event_group_id(_hash(state.candidate.id), "reading_fixture", [refs[1]]),
                "current_citations": ["C01"], "verdict": "contradicts", "actor_match": "same",
                "trait_match": "same", "actuality": "actual", "object_match": "not_applicable",
                "situation_match": "not_applicable",
            }],
        }
        gap = {
            "phase": "primary_extraction", "reason": "statement_unverified", "count": 2,
            "location": "located", "relation": "elsewhere", "source_input_id": state.frozen.id,
            "source_document_id": state.frozen.document_id, "source_content_sha256": state.frozen.content_sha256,
            "line_start": 14, "line_end": 14, "text_sha256": _hash(state.frozen.content.splitlines()[13]),
        }
        ledger = material_review_payload(
            case_id="cdc_" + "b" * 32, candidate_id=state.candidate.id, reviewed_events=receipt,
            gaps=[gap, {"phase": "case_coverage", "reason": "processing_incomplete",
                        "location": "unknown", "relation": "unknown", "count": 1}],
            omitted_count=2,
        )
        row.extra = {
            **row.extra, "evidence_binding": "review_citations_v1", "review_reason": "material_coverage_incomplete",
            "reviewed_events": receipt, "review_citation_refs": [
                {key: ref[key] for key in ("handle", "role", "evidence_index", "response_index")} for ref in refs
            ], "material_review_v1": ledger,
        }
        db.commit()
        return row.extra, gap


def test_material_review_keeps_opinion_and_unresolved_sources_in_one_read_only_clue(evidence_api):
    state = evidence_api
    _attach_material_review(state)
    with _read_only(state):
        response = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/review-clues")
    assert response.status_code == 200
    item = next(row for row in response.json()["items"] if row["id"] == state.trait_review.id)
    assert item["report_class"] == "review_clue" and item["metadata"]["final_outcome"] == "needs_confirmation"
    assert "material_review_v1" not in item["metadata"]
    review = item["material_review"]
    assert review["comparisons"] == [{"evidence_indices": [1], "opinion": "contradicts"}]
    assert review["total_count"] == 5 and review["omitted_count"] == 2
    located, unknown = review["gaps"]
    assert located["count"] == 2 and located["relation"] == "elsewhere"
    assert located["evidence"]["text"] == state.frozen.content.splitlines()[13]
    assert unknown == {"index": 1, "count": 1, "reason": "processing_incomplete", "location": "unknown", "relation": "unknown"}
    preview = _get(state, kind="material_gap", item=state.trait_review, evidence_index=0)
    assert preview.status_code == 200 and preview.json()["reference"]["text"] == located["evidence"]["text"]
    assert preview.headers["Cache-Control"] == "no-store"
    assert _get(state, kind="material_gap", item=state.trait_review, evidence_index=1).status_code == 404
    assert _get(state, kind="material_gap", item=state.trait_review, run=state.foreign_run).status_code == 404
    assert _get(state, kind="material_gap", item=state.formal).status_code == 404


@pytest.mark.parametrize("variant", (
    "exception", "growth", "no_support", "unclear_event", "outside", "mismatched_judgement",
    "two_events", "two_supports", "shared_current", "shared_possible", "forged_source",
))
def test_report_labels_only_a_unique_verified_explanation_for_one_current_event(evidence_api, variant):
    state = evidence_api
    metadata, gap = _attach_material_review(state)
    receipt = metadata["reviewed_events"]
    refs = receipt["evidence_refs"]
    event = receipt["events"][0]
    event.update(verdict="explained", object_match="same")
    with state.sessions() as db:
        row = db.get(IssueRow, state.trait_review.id)
        evidence = list(row.evidence)

        def add_ref(role, handle, line=None, *, index=None):
            if index is None:
                index = len(evidence)
                evidence.append(_span(state.frozen, line))
            span = evidence[index]
            ref = {
                "handle": handle, "role": role, "evidence_index": index, "response_index": len(refs),
                "source_input_id_sha256": _hash(state.frozen.id), "document_name": span["document_name"],
                "document_version": state.frozen.document_version, "content_sha256": state.frozen.content_sha256,
                "line_start": span["line_start"], "line_end": span["line_end"], "text_sha256": _hash(span["text"]),
                **({"observation_id_sha256": "b" * 64} if role == "C" else {}),
            }
            refs.append(ref)
            return ref

        if variant == "growth":
            add_ref("G", "G01", 17)
        elif variant == "shared_current":
            add_ref("X", "X01", index=1)
        elif variant != "no_support":
            support = add_ref("X", "X01", 17)
            if variant == "shared_possible":
                add_ref("P", "P01", index=support["evidence_index"])
            elif variant == "two_supports":
                add_ref("X", "X02", 18)
            elif variant == "forged_source":
                support["content_sha256"] = "0" * 64
        if variant == "unclear_event":
            event["actor_match"] = "unclear"
        elif variant == "outside":
            event["situation_match"] = "different"
        elif variant == "two_events":
            other = add_ref("C", "C02", 18)
            receipt["events"].append({**event, "current_citations": ["C02"],
                "event_group_id": _reviewed_event_group_id(_hash(state.candidate.id), "reading_fixture", [other])})
        row.evidence = evidence
        row.extra = {
            **metadata, "judgement": "contradicts" if variant == "mismatched_judgement" else "explained",
            "reviewed_events": receipt, "review_citation_refs": [
                {key: ref[key] for key in ("handle", "role", "evidence_index", "response_index")} for ref in refs
            ], "material_review_v1": material_review_payload(case_id="cdc_" + "b" * 32,
                candidate_id=state.candidate.id, reviewed_events=receipt, gaps=[gap]),
        }
        db.commit()

    with _read_only(state):
        response = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/review-clues")
    assert response.status_code == 200, response.text
    item = next(row for row in response.json()["items"] if row["id"] == state.trait_review.id)
    assert item["metadata"]["final_outcome"] == "needs_confirmation"
    if variant == "forged_source":
        # The existing material-ledger check rejects corrupt source snapshots.
        assert "material_review" not in item
        return
    review = item["material_review"]
    assert review["gaps"][0]["count"] == gap["count"]
    expected = {"evidence_indices": [1], "opinion": "explained"}
    if variant in {"exception", "growth"}:
        expected["explanation_evidence_index"] = 2
        result = _get(state, kind="review_clue", item=state.trait_review, evidence_index=2)
        assert result.status_code == 200 and result.json()["reference"]["text"] == item["evidence"][2]["text"]
    assert review["comparisons"][0] == expected
    if variant == "two_events":
        assert review["comparisons"][1] == {"evidence_indices": [3], "opinion": "explained"}


def test_material_gap_corruption_never_creates_a_source_location_or_hides_the_clue(evidence_api):
    state = evidence_api
    metadata, gap = _attach_material_review(state)
    receipt = metadata["reviewed_events"]
    for replacement in (
        {**gap, "source_input_id": state.foreign.id, "source_document_id": state.foreign.document_id,
         "source_content_sha256": state.foreign.content_sha256},
        {**gap, "text_sha256": "0" * 64},
        {**gap, "source_document_id": []},
        {**gap, "line_start": 16, "line_end": 16},
    ):
        with state.sessions() as db:
            row = db.get(IssueRow, state.trait_review.id)
            row.extra = {**metadata, "material_review_v1": material_review_payload(
                case_id="cdc_" + "b" * 32, candidate_id=state.candidate.id, reviewed_events=receipt,
                gaps=[replacement],
            )}
            db.commit()
        response = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/review-clues")
        item = next(row for row in response.json()["items"] if row["id"] == state.trait_review.id)
        failed = item["material_review"]["gaps"][0]
        assert failed["location"] == "unknown" and "evidence" not in failed
        assert state.foreign.content not in response.text
        assert _get(state, kind="material_gap", item=state.trait_review).status_code == 404
    with state.sessions() as db:
        row = db.get(IssueRow, state.trait_review.id)
        row.extra = {**metadata, "material_review_v1": {**metadata["material_review_v1"], "payload_sha256": "0" * 64}}
        db.commit()
    response = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/review-clues")
    item = next(row for row in response.json()["items"] if row["id"] == state.trait_review.id)
    assert "material_review" not in item and item["report_class"] == "review_clue"


def test_habit_scope_note_requires_both_owned_frozen_sources_and_bound_action(evidence_api):
    state = evidence_api
    report_url = f"/api/v1/analysis-runs/{state.run.id}/review-clues"
    assert "habit_scope_notes" not in state.client.get(report_url).json()
    action, purpose = "林澈用木柄抬起门栓", "抬起门栓"
    line = f"  🕯{action}。"
    conditions = ["登台演说前"]
    with state.sessions() as db:
        draft = db.get(AnalysisRunInputRow, state.frozen.id)
        draft.content += line
        draft.content_sha256 = _hash(draft.content)
        baseline = db.get(AnalysisRunInputRow, state.original.id)
        baseline.content = "林澈登台演说前总会手握木柄。"
        baseline.content_sha256 = _hash(baseline.content)
        evidence = [{
            **_span(baseline, 1), "input_id": baseline.id,
            "document_version": 1, "content_sha256": baseline.content_sha256,
        }]
        trait = db.get(AnalysisRunCharacterTraitInputRow, state.trait.id)
        trait.payload = {**trait.payload, "trait_type": "contextual_behavior", "character_display_name": "林澈",
                         "contexts": conditions, "evidence": evidence, "evidence_sha256": payload_sha256(evidence)}
        trait.payload_sha256 = payload_sha256(trait.payload)
        for row in (draft, state.replacement):
            context = {"resolution_state": "confirmed", "publication_status": "draft"}
            db.add(AnalysisRunInputNarrativeContextRow(
                input_id=row.id, payload=context, payload_sha256=payload_sha256(context),
            ))
        ref = {
            "baseline_input_id": trait.id, "candidate_id": trait.candidate_id,
            "baseline_payload_sha256": trait.payload_sha256, "baseline_evidence_index": 0,
            "draft_input_id": draft.id, "draft_document_id": draft.document_id,
            "draft_content_sha256": draft.content_sha256, "line": len(draft.content.splitlines()),
            "action_start": line.index(action), "action_end": line.index(action) + len(action),
            "purpose_start": line.index(purpose), "purpose_end": line.index(purpose) + len(purpose),
        }
        diagnostic = db.get(AnalysisDiagnosticRow, state.run.id)
        def publish_ref(ref):
            diagnostic.payload = {"character_consistency": {"habit_scope_refs_v1": [ref]}}
            db.commit()
        publish_ref({**ref, "ref_sha256": payload_sha256(ref)})
        with _read_only(state):
            report = state.client.get(report_url)
            assert report.headers["Cache-Control"] == "private, no-store"
            note, = report.json()["habit_scope_notes"]
            assert note["character"] == "林澈" and note["conditions"] == conditions
            assert (note["action"], note["purpose"]) == (action, purpose)
            assert [s["text"] for s in note["evidence"]] == [baseline.content, line]
            assert note["id"] not in {item["id"] for item in report.json()["items"]}
            public_diagnostics = state.client.get(f"/api/v1/analysis-runs/{state.run.id}/diagnostics")
            assert public_diagnostics.json() == {"character_consistency": {}}
        for i, source in enumerate((baseline, draft)):
            preview = _get(state, kind="habit_scope", item=note["id"], evidence_index=i)
            assert preview.json()["source"]["source_run_id"] == source.run_id
            assert preview.json()["reference"]["text"] == note["evidence"][i]["text"]
        assert _get(state, kind="habit_scope", item=note["id"], run=state.foreign_run).status_code == 404
        # An in-bounds change to the original quote range loses its binding.
        publish_ref({**ref, "action_start": 0, "ref_sha256": payload_sha256(ref)})
        assert "habit_scope_notes" not in state.client.get(report_url).json()
        # Even a hash-consistent reference must not follow a source into another workspace.
        foreign = state.foreign
        swapped = [{**_span(foreign, 1), "input_id": foreign.id, "document_version": 1,
                    "content_sha256": foreign.content_sha256}]
        trait.payload = {**trait.payload, "evidence": swapped, "evidence_sha256": payload_sha256(swapped)}
        trait.payload_sha256 = payload_sha256(trait.payload)
        rebound = {**ref, "baseline_payload_sha256": trait.payload_sha256}
        publish_ref({**rebound, "ref_sha256": payload_sha256(rebound)})
        response = state.client.get(report_url)
        assert "habit_scope_notes" not in response.json() and foreign.content not in response.text
        assert _get(state, kind="habit_scope", item="hs_" + payload_sha256(rebound)).status_code == 404


@pytest.mark.parametrize("kind,item_name,index", [
    ("issue", "trait_issue", 0), ("review_clue", "trait_review", 0),
])
def test_confirmed_trait_uses_original_input_even_when_current_version_has_same_excerpt(evidence_api, kind, item_name, index):
    state = evidence_api
    response = _get(state, kind=kind, item=getattr(state, item_name), evidence_index=index)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source"]["provenance"] == "confirmed_trait_source"
    assert payload["source"]["source_run_id"] == state.old_run.id
    assert payload["source"]["document_version"] == 1
    assert payload["source"]["content_sha256"] == state.original.content_sha256
    assert [row["text"] for row in payload["lines"]] == state.original.content.splitlines()
    assert "新版本前文" not in response.text
    current = _get(state, kind=kind, item=getattr(state, item_name), evidence_index=1)
    assert current.json()["source"]["provenance"] == "run_input"
    assert current.json()["source"]["source_run_id"] == state.run.id


@pytest.mark.parametrize("role_case", ["missing_candidate", "missing_exact_binding", "current_same_excerpt"])
def test_explicit_source_roles_cannot_borrow_a_different_frozen_body(evidence_api, role_case):
    state = evidence_api
    with state.sessions() as db:
        issue = db.get(IssueRow, state.trait_issue.id)
        if role_case == "missing_candidate":
            issue.extra = {**issue.extra, "confirmed_candidate_id": str(uuid4())}
        elif role_case == "missing_exact_binding":
            trait = db.get(AnalysisRunCharacterTraitInputRow, state.trait.id)
            evidence = [{**trait.payload["evidence"][0], "text": "不同冻结摘录。"}]
            trait.payload = {**trait.payload, "evidence": evidence, "evidence_sha256": payload_sha256(evidence)}
            trait.payload_sha256 = payload_sha256(trait.payload)
        else:
            # C has the same five-field excerpt as frozen B, but C must resolve
            # against the current run's input, including its current version.
            issue.evidence = [issue.evidence[1], _span(state.replacement, 2)]
        db.commit()
    response = _get(state, item=state.trait_issue, evidence_index=1 if role_case == "current_same_excerpt" else 0)
    if role_case == "current_same_excerpt":
        assert response.status_code == 200, response.text
        assert response.json()["source"]["provenance"] == "run_input"
        assert response.json()["source"]["document_version"] == 2
        assert response.json()["lines"][0]["text"] == "新版本前文。"
    else:
        assert response.status_code == 409, response.text
        assert response.json() == {"detail": "报告证据原文快照无法核验"}


@pytest.mark.parametrize("kind,item_name", [("issue", "trait_issue"), ("review_clue", "trait_review")])
def test_verified_trait_missing_full_source_returns_only_frozen_excerpt(evidence_api, kind, item_name):
    state = evidence_api
    with state.sessions() as db:
        db.delete(db.get(AnalysisRunInputRow, state.original.id))
        db.commit()
    response = _get(state, kind=kind, item=getattr(state, item_name))
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source"] == {
        "availability": "excerpt_only", "provenance": "confirmed_trait_source",
        "source_run_id": None, "document_version": 1,
        "content_sha256": state.original.content_sha256, "char_count": None, "line_count": None,
    }
    assert payload["reference"]["text"] == "冻结基准证据。"
    assert payload["lines"] == [] and payload["page"] is None
    assert payload["message"] == "完整原文快照已缺失，仅可查看已冻结的证据摘录。"
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("case", [
    "unknown_run", "foreign_run", "unknown_item", "other_run_item", "foreign_item",
    "wrong_kind", "wrong_review_kind", "unknown_index", "provisional_index",
])
def test_unknown_and_ownership_failures_have_same_private_not_found(evidence_api, case):
    state = evidence_api
    arguments = {
        "unknown_run": {"run": str(uuid4())},
        "foreign_run": {"run": state.foreign_run, "item": state.foreign_issue},
        "unknown_item": {"item": str(uuid4())},
        "other_run_item": {"item": state.other_issue},
        "foreign_item": {"item": state.foreign_issue},
        "wrong_kind": {"kind": "review_clue"},
        "wrong_review_kind": {"kind": "issue", "item": state.review},
        "unknown_index": {"evidence_index": 11},
        "provisional_index": {"kind": "provisional_clue", "item": state.provisional, "evidence_index": 1},
    }[case]
    response = _get(state, **arguments)
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "报告证据不存在"}
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("changes", [
    {"kind": "other"}, {"item": "x" * 201}, {"item": ""},
    {"evidence_index": -1}, {"evidence_index": 12}, {"evidence_index": "invalid"},
    {"offset": -1}, {"offset": "invalid"}, {"limit": 0}, {"limit": 201},
])
def test_invalid_parameters_are_rejected_before_snapshot_reading(evidence_api, changes):
    response = _get(evidence_api, **changes)
    assert response.status_code == 422, response.text
    assert evidence_api.statements == []


@pytest.mark.parametrize("mutation", ["missing", "body", "hash", "name", "range", "excerpt", "trait_hash", "old_body", "old_version"])
def test_missing_or_corrupt_source_never_exposes_guessed_context(evidence_api, mutation):
    state = evidence_api
    item = state.formal
    with state.sessions() as db:
        source = db.get(AnalysisRunInputRow, state.frozen.id)
        if mutation == "missing":
            db.delete(source)
        elif mutation == "body":
            source.content = "替换的原文。"
        elif mutation == "hash":
            source.content_sha256 = "0" * 64
        elif mutation == "name":
            source.document_name = "renamed.md"
        elif mutation in {"range", "excerpt"}:
            issue = db.get(IssueRow, state.formal.id)
            issue.evidence = [{
                **issue.evidence[0],
                **({"line_end": 1000} if mutation == "range" else {"text": "伪造摘录。"}),
            }]
        elif mutation == "trait_hash":
            db.get(AnalysisRunCharacterTraitInputRow, state.trait.id).payload_sha256 = "0" * 64
            item = state.trait_issue
        elif mutation == "old_body":
            db.get(AnalysisRunInputRow, state.original.id).content = "损坏的旧原文。"
            item = state.trait_issue
        elif mutation == "old_version":
            db.get(AnalysisRunInputRow, state.original.id).document_version = 2
            item = state.trait_issue
        db.commit()
    response = _get(state, item=item)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] in {"报告证据原文快照缺失", "报告证据原文快照无法核验"}
    assert response.headers["Cache-Control"] == "no-store"
    assert "替换的原文" not in response.text and "损坏的旧原文" not in response.text


@pytest.mark.parametrize("source_name", ["foreign", "other_project_source"])
def test_trait_binding_cannot_follow_input_into_another_project_or_workspace(evidence_api, source_name):
    state = evidence_api
    source = getattr(state, source_name)
    with state.sessions() as db:
        trait = db.get(AnalysisRunCharacterTraitInputRow, state.trait.id)
        evidence = [{
            **_span(source, 1), "input_id": source.id,
            "document_version": source.document_version, "content_sha256": source.content_sha256,
        }]
        trait.payload = {**trait.payload, "evidence": evidence, "evidence_sha256": payload_sha256(evidence)}
        trait.payload_sha256 = payload_sha256(trait.payload)
        issue = db.get(IssueRow, state.trait_issue.id)
        issue.evidence = [_span(source, 1), issue.evidence[1]]
        db.commit()
    response = _get(state, item=state.trait_issue)
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "报告证据不存在"}
    assert response.headers["Cache-Control"] == "no-store"
    assert "另一工作区正文" not in response.text and "另一项目正文" not in response.text


def test_arbitrary_document_and_text_parameters_cannot_replace_saved_reference(evidence_api):
    state = evidence_api
    response = _get(
        state, document_id=state.foreign.document_id, text="伪造原文。", line_start=1, line_end=1,
    )
    assert response.status_code == 200, response.text
    assert response.json()["reference"]["document_id"] == state.frozen.document_id
    assert response.json()["reference"]["text"] == state.formal.evidence[0]["text"]
    assert "伪造原文" not in response.text


def test_hidden_review_clue_and_provisional_tampering_do_not_gain_read_access(evidence_api):
    state = evidence_api
    with state.sessions() as db:
        review = db.get(IssueRow, state.review.id)
        review.extra = {**review.extra, "final_outcome": "conflict"}
        diagnostic = db.get(AnalysisDiagnosticRow, state.run.id)
        private = diagnostic.payload[PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY]
        diagnostic.payload = {PROVISIONAL_DRAFT_CLUES_PAYLOAD_KEY: {
            **private, "items": [{**private["items"][0], "input_id": state.foreign.id}],
        }}
        db.commit()
    assert _get(state, kind="review_clue", item=state.review).status_code == 404
    response = _get(state, kind="provisional_clue", item=state.provisional)
    assert response.status_code == 409, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert "另一工作区正文" not in response.text
