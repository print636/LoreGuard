"""Native ordinary-rule and frozen-reader proof for one isolated JSON fact.

The interpretation stamp and projection below are local to this test. Upload,
plan-signature creation, worker orchestration, and production policy are not
changed or asserted by this regression.
"""
from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from app.config import SEMANTIC_STATE_POLICY_V1, Settings
from app.db import (
    AnalysisRecordRow,
    AnalysisRunInputContextRow,
    AnalysisRunInputRow,
    AnalysisRunRow,
    Base,
    DocumentContextRow,
    DocumentRow,
    IssueRow,
    ProjectRow,
    WorkspaceRow,
    enable_sqlite_foreign_keys,
)
from app.domain import IssueCategory
from app.narrative_context import NarrativeScopeV1, add_context_revision
from app.parser import _directive_array, _unparsed_directive_array, parse_document
from app.pipeline import AnalysisPipeline, DocumentInput, build_result_provenance
from app.provider import OpenAICompatibleProvider
from app.report_evidence_preview import (
    EvidencePreviewUnavailable,
    build_report_evidence_preview,
    export_issue_evidence_sources,
)
from app.report_export import _quoted, render_markdown_report
from app.revision_packet_export import RevisionPacketIn, build_revision_packet_zip
from app.semantic_quality import eligible_for_deterministic_rules
from app.service import _load_verified_snapshot, capture_run_inputs


def _digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


class _Unproven(ValueError):
    pass


def _require(ok, reason="unproven fact source"):
    if not ok:
        raise _Unproven(reason)


@dataclass(frozen=True)
class _Stamp:
    workspace_id: str
    project_id: str
    run_id: str
    input_id: str
    document_id: str
    name: str
    revision: int
    sha: str
    role: str
    scope: str


@dataclass(frozen=True)
class _Anchor:
    source: _Stamp
    line: int
    begin_byte: int
    end_byte: int
    raw_line: str
    directive: str


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


# A test adapter for one plain explicit fact only. The real parser and
# RuleChecker, not this shape restriction, decide semantics and contradictions.
_SIMPLE_FACT = re.compile(r"@fact subject=([^\s|=]+) predicate=([^\s|=]+) value=([^\s|=]+)")


def _locate(stamp, source, scope, role, *, workspace_id, project_id, run_id):
    _require(stamp == _Stamp(workspace_id, project_id, run_id, source.id, source.document_id,
                             source.document_name, source.document_version,
                             source.content_sha256, role, scope)
             and source.run_id == run_id and stamp.role == "target"
             and type(stamp.revision) is int and stamp.revision > 0
             and _digest(source.content) == stamp.sha, "wrong frozen source")
    body = source.content
    _require(len(body.encode("utf-8")) <= 64_000)
    try:
        payload = json.loads(body, object_pairs_hook=_unique_pairs)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise _Unproven("not a supported JSON structure") from exc
    entries = _directive_array(payload)
    _require(entries is not None, "no directives")
    bad = _unparsed_directive_array(entries)
    _require(bad is None, f"invalid JSON item {bad.item_index}" if bad is not None else "")
    _require(set(payload) == {"directives"} and len(entries) == 1, "not an isolated single entry")
    value = entries[0]
    form = _SIMPLE_FACT.fullmatch(value)
    _require(value.splitlines() == [value] and form is not None
             and form[2] not in {"mobility_permission", "mobility_limit", "rule_exception"},
             "not a plain explicit fact")

    def skip(index):
        while index < len(body) and body[index] in " \t\r\n":
            index += 1
        return index

    def consume(index, char):
        index = skip(index)
        _require(body[index:index + 1] == char)
        return index + 1

    decoder = json.JSONDecoder()
    key, p = decoder.raw_decode(body, skip(consume(0, "{")))
    _require(key == "directives")
    first = skip(consume(consume(p, ":"), "["))
    token, end = decoder.raw_decode(body, first)
    _require(token == value and body[first:first + 1] == '"' and body[end - 1:end] == '"'
             and skip(consume(consume(end, "]"), "}")) == len(body))
    # Match the production reader's splitlines coordinates, including CRLF
    # and Unicode line boundaries, not decoded logical instruction numbers.
    line_start = 0
    for number, line in enumerate(body.splitlines(keepends=True), 1):
        next_start = line_start + len(line)
        if line_start <= first < next_start:
            _require(end <= next_start, "token crosses physical lines")
            raw_line = body.splitlines()[number - 1]
            _require(0 < len(raw_line.strip()) <= 20_000)
            start_byte = len(body[:first].encode("utf-8"))
            end_byte = len(body[:end].encode("utf-8"))
            _require(json.loads(body.encode("utf-8")[start_byte:end_byte]) == value)
            return _Anchor(stamp, number, start_byte, end_byte, raw_line, value)
        line_start = next_start
    raise _Unproven("no physical line")


def _span_key(span):
    return span.document_id, span.document_name, span.line_start, span.line_end, span.text


def _project_comparison(result, expected, verified, documents):
    _require(expected == verified, "fake anchor")
    stamp = verified.source
    _require(len(result.directives) == 2)
    json_facts = [d for d in result.directives if d.evidence.document_id == stamp.document_id]
    _require(len(json_facts) == 1)
    fact = json_facts[0]
    other = next(d for d in result.directives if d is not fact)
    for record in (fact, other):
        _require(record.kind == "fact" and record.attrs.get("input_form") == "directive"
                 and record.provenance_sources == frozenset({"baseline"})
                 and eligible_for_deterministic_rules(record) and not record.noncanonical_frame
                 and record.attrs.get("polarity") != "negative"
                 and not any(getattr(record, field, None) is not None for field in
                             ("semantic_state", "narrative_time_scope",
                              "knowledge_acquisition", "narrative_relation")))
    key = _span_key(fact.evidence)
    _require(key == (stamp.document_id, stamp.name, verified.line, verified.line, verified.directive))
    form = _SIMPLE_FACT.fullmatch(verified.directive)
    _require(form is not None and tuple(fact.attrs.get(k) for k in ("subject", "predicate", "value"))
             == form.groups(), "different semantics")
    expected_other = next(doc for doc in documents if doc.id == other.evidence.document_id)
    line = other.evidence.line_start
    _require(1 <= line <= len(expected_other.content.splitlines())
             and _span_key(other.evidence) == (expected_other.id, expected_other.name, line, line,
                                               expected_other.content.splitlines()[line - 1])
             and all(d.attrs.get("story_scope") == stamp.scope for d in (fact, other)))
    raw = fact.evidence.model_copy(update={"text": verified.raw_line})
    records = [d.model_copy(update={"evidence": raw}) if d is fact else d for d in result.directives]
    issues = []
    for issue in result.issues:
        _require(issue.category == IssueCategory.fact_conflict
                 and issue.metadata == {k: fact.attrs[k] for k in ("subject", "predicate")}
                 and len(issue.evidence) == 2
                 and {_span_key(e) for e in issue.evidence} == {key, _span_key(other.evidence)}
                 and all(fact.attrs[k] == other.attrs[k] for k in ("subject", "predicate"))
                 and fact.attrs["value"] != other.attrs["value"])
        issues.append(issue.model_copy(update={
            "evidence": [raw if _span_key(e) == key else e for e in issue.evidence]
        }))
    return records, issues, build_result_provenance(records, issues, documents)


def test_native_rule_fact_has_both_exact_frozen_sources_after_narrow_json_projection(tmp_path, monkeypatch, capsys):
    db_path = tmp_path.resolve() / "native-rule-frozen-projection.sqlite3"
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(db_path)))
    enable_sqlite_foreign_keys(engine)
    attempts = []

    def no_transport(*_args, **_kwargs):
        attempts.append(True)
        raise AssertionError("this deterministic regression cannot send requests")

    for obj, attr in (
        (OpenAICompatibleProvider, "complete"),
        (OpenAICompatibleProvider, "complete_with_tools"),
        (httpx.HTTPTransport, "handle_request"),
        (httpx.AsyncHTTPTransport, "handle_async_request"),
        (socket.socket, "connect"), (socket.socket, "connect_ex"),
        (socket.socket, "sendto"), (socket, "getaddrinfo"),
    ):
        monkeypatch.setattr(obj, attr, no_transport)

    settings = Settings.model_construct(
        database_url=str(engine.url), deployment_environment="local", auth_mode="anonymous",
        openai_api_key="", use_celery=False, local_model_gateway_enabled=False,
        enable_model_extraction=False, enable_embeddings=False, enable_review_agent=False,
        enable_character_consistency=False, enable_evidence_investigator=False,
        enable_issue_evidence_review=False,
    )
    settings._semantic_state_policy = SEMANTIC_STATE_POLICY_V1

    opening = "@fact subject=折光标尺 predicate=刻度材质 value=珐琅"
    inventory = "@fact subject=折光标尺 predicate=刻度材质 value=刻纹石"
    json_body = '{\r\n  "directives": [\r\n    ' + json.dumps(opening, ensure_ascii=True) + '\r\n  ]\r\n}\r\n'
    prose_body = "# 侧室器材盘点\n\n" + inventory + "\n"

    def read_only(_conn, _cursor, statement, _params, _context, _many):
        assert statement.lstrip().split(None, 1)[0].upper() in {"BEGIN", "SELECT"}

    def no_clue(*_args, **_kwargs):
        raise AssertionError("ordinary formal evidence must not use a role-clue resolver")

    def rule_run(documents, target):
        result = AnalysisPipeline(settings=settings, target_document_ids=frozenset({target})).run(documents)
        assert not result.model_used
        assert (result.prompt_tokens, result.completion_tokens) == (0, 0)
        return result

    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db, db.begin():
            space = WorkspaceRow(name="Synthetic archive")
            db.add(space)
            db.flush()
            project = ProjectRow(workspace_id=space.id, name="Synthetic scale")
            db.add(project)
            db.flush()
            first = DocumentRow(project_id=project.id, name="scale-opening.md", version=2, content=json_body)
            second = DocumentRow(project_id=project.id, name="scale-inventory.md", version=1, content=prose_body)
            db.add_all([first, second])
            db.flush()
            db.add_all([DocumentContextRow(document_id=d.id, document_role="chapter", story_scope="global")
                        for d in (first, second)])
            for document, publication in ((first, "draft"), (second, "published")):
                add_context_revision(
                    db, project_id=project.id, document_id=document.id, document_role="chapter",
                    resolution_state="confirmed", publication_status=publication,
                    scope=NarrativeScopeV1(timeline_key="main"), origin="explicit",
                    created_by_user_id=None, expected_revision=0,
                )
            run = AnalysisRunRow(project_id=project.id, status="queued", batch_mode="draft_review",
                                 batch_coverage={"mode": "draft_review", "character_review_enabled": False,
                                                 "target_document_ids": [first.id],
                                                 "background_document_ids": [second.id]})
            db.add(run)
            db.flush()
            f, s = capture_run_inputs(db, run, [first, second],
                                      batch_roles={first.id: "target", second.id: "background"})
            db.flush()
            workspace_id, project_id, run_id = space.id, project.id, run.id
            (original, other), meta = _load_verified_snapshot(db, run_id)
            context = db.get(AnalysisRunInputContextRow, f.id)
            assert context.batch_role == meta[0]["batch_role"] == "target"
            stamp = _Stamp(workspace_id, project_id, run_id, f.id, f.document_id, f.document_name,
                           f.document_version, f.content_sha256, context.batch_role, original.scope)

            def locate(src=f, *, fixed=stamp, workspace=workspace_id, project_key=project_id, run_key=run_id):
                return _locate(fixed, src, context.story_scope, context.batch_role,
                               workspace_id=workspace, project_id=project_key, run_id=run_key)

            anchor = locate()
            assert anchor.line == 3 and anchor.raw_line != opening
            # Verify equivalence against the actual legacy JSON decoding
            # implementation; the semantic view positions the decoded directive
            # at physical L3 without interpreting any enclosing text.
            decoded, = parse_document(first.id, "incoming-scale.json", json_body).directives
            semantic_doc = replace(original, content="\n" * (anchor.line - 1) + anchor.directive)
            unprojected = rule_run([original, other], first.id)
            assert not unprojected.issues
            pipeline_result = rule_run([semantic_doc, other], first.id)
            (real_issue,) = pipeline_result.issues
            sem_fact, = [d for d in pipeline_result.directives if d.evidence.document_id == first.id]
            assert decoded.evidence.text == sem_fact.evidence.text == opening
            assert all(decoded.attrs[k] == sem_fact.attrs[k] for k in ("subject", "predicate", "value"))
            assert sem_fact.evidence.line_start == sem_fact.evidence.line_end == 3
            assert "珐琅" in real_issue.explanation and "刻纹石" in real_issue.explanation
            records, issues, provenance = _project_comparison(pipeline_result, anchor, locate(), [original, other])
            (issue,) = issues
            assert issue.id == real_issue.id and issue.explanation == real_issue.explanation
            assert sem_fact.evidence.text == opening
            assert provenance["issues"][0]["evidence_sources"] == ["baseline"]
            assert {(term["path"], term["line"], tuple(term["sources"]))
                    for term in provenance["issues"][0]["evidence_source_details"]} == {
                (first.name, 3, ("baseline",)), (second.name, 3, ("baseline",)),
            }
            # Holds only comparator-derived fields; the result's DB ID is
            # generated by the production model, not the comparator UUID.
            persisted = IssueRow(run_id=run.id, report_class="formal", category=issue.category.value,
                                 severity=issue.severity.value, confidence=issue.confidence, title=issue.title,
                                 explanation=issue.explanation, evidence=[e.model_dump() for e in issue.evidence],
                                 suggestion=issue.suggestion, extra=dict(issue.metadata))
            by_document = {}
            for record in records:
                stored = AnalysisRecordRow(run_id=run.id, kind=record.kind, attrs=record.attrs,
                                           evidence=record.evidence.model_dump())
                db.add(stored)
                by_document[record.evidence.document_id] = stored
            db.add(persisted)
            run.status = "completed"
            db.flush()
            issue_id = persisted.id
            record_ids = {key: row.id for key, row in by_document.items()}
            expected = {f.document_id: (f.id, f.document_name, 2, json_body, f.content_sha256),
                        s.document_id: (s.id, s.document_name, 1, prose_body, s.content_sha256)}

            # Keep controls in the same fixture; none can make a formal result.
            same = rule_run([semantic_doc, replace(other, content=prose_body.replace(inventory, opening))], first.id)
            assert not same.issues and len(same.directives) == 2
            with pytest.raises(_Unproven, match="wrong frozen source"):
                locate(fixed=replace(stamp, revision=3))
            with pytest.raises(_Unproven, match="wrong frozen source"):
                locate(src=s)
            for identity in ({"run_key": "wrong-run"}, {"project_key": "wrong-project"},
                             {"workspace": "wrong-workspace"}):
                with pytest.raises(_Unproven, match="wrong frozen source"):
                    locate(**identity)
            with pytest.raises(_Unproven, match="fake anchor"):
                _project_comparison(pipeline_result, replace(anchor, begin_byte=anchor.begin_byte + 1),
                                    locate(), [original, other])
            damaged = sem_fact.model_copy(update={"attrs": sem_fact.attrs | {"value": "铁"}})
            mismatch = replace(pipeline_result, directives=[
                damaged if row is sem_fact else row for row in pipeline_result.directives
            ])
            with pytest.raises(_Unproven, match="different semantics"):
                _project_comparison(mismatch, anchor, locate(), [original, other])
            head = '{"directives": [' + json.dumps(opening, ensure_ascii=False)
            for raw, error in (
                (head + ', 2]}', "invalid JSON item 2"),
                (head + ', ' + json.dumps(opening, ensure_ascii=False) + ']}', "not an isolated single entry"),
                (head + '], "note": "据说标尺并非珐琅？"}', "not an isolated single entry"),
                (head + '], "directiv\\u0065s": []}', "duplicate JSON key"),
            ):
                candidate = AnalysisRunInputRow(id=f.id, run_id=f.run_id, document_id=f.document_id,
                                               document_name=f.document_name, document_version=f.document_version,
                                               content=raw, content_sha256=_digest(raw), ordinal=f.ordinal)
                with pytest.raises(_Unproven, match=error):
                    locate(src=candidate, fixed=replace(stamp, sha=_digest(raw)))
            # The live revision can change after the freeze; it is not read as v2.
            first.active = False
            db.flush()
            db.add(DocumentRow(project_id=project.id, name=first.name, version=3, content="仅用于辨别活动版"))
            wrong_run = AnalysisRunRow(project_id=project.id, status="completed", batch_mode="draft_review")
            db.add(wrong_run)
            db.flush()
            wrong_run_id = wrong_run.id

        event.listen(engine, "before_cursor_execute", read_only)
        with Session(engine) as db:
            run = db.scalar(select(AnalysisRunRow).join(ProjectRow, ProjectRow.id == AnalysisRunRow.project_id).where(
                AnalysisRunRow.id == run_id, AnalysisRunRow.project_id == project_id,
                ProjectRow.workspace_id == workspace_id))
            assert run is not None and run.status == "completed"
            (saved,) = tuple(db.scalars(select(IssueRow).where(IssueRow.run_id == run_id)))
            assert saved.id == issue_id and saved.report_class == "formal"
            assert saved.category == "fact_conflict" and saved.explanation == real_issue.explanation

            def page(kind, item_id, index, active_run=run):
                return build_report_evidence_preview(
                    db, active_run, workspace_id=workspace_id, kind=kind, item_id=item_id, evidence_index=index,
                    offset=0, limit=120, safe_review_clue_payload=no_clue,
                )

            def verify(res, span):
                doc_id = span["document_id"]
                input_id, name, revision, body, digest = expected[doc_id]
                source, ref = res["source"], res["reference"]
                assert res["run"] == {"id": run_id, "project_id": project_id}
                assert source["availability"] == "full_context" and source["provenance"] == "run_input"
                assert source["source_run_id"] == run_id and source["document_version"] == revision
                assert source["content_sha256"] == digest == _digest(body)
                assert ref["document_name"] == name and ref["line_start"] == ref["line_end"] == 3
                assert ref["text"] == span["text"] == body.splitlines()[2]
                assert [line["text"] for line in res["lines"]] == body.splitlines()
                assert [line["line_number"] for line in res["lines"] if line["is_evidence"]] == [3]
                assert db.get(AnalysisRunInputRow, input_id).content.encode("utf-8") == body.encode("utf-8")

            assert {span["document_id"] for span in saved.evidence} == set(expected)
            for index, span in enumerate(saved.evidence):
                verify(page("issue", issue_id, index), span)
                record = db.get(AnalysisRecordRow, record_ids[span["document_id"]])
                assert record.evidence == span
                verify(page("record", record.id, 0), span)
            with pytest.raises(EvidencePreviewUnavailable) as missing:
                page("issue", issue_id, 0, db.get(AnalysisRunRow, wrong_run_id))
            assert missing.value.status_code == 404

            public = {"id": issue_id, "category": saved.category, "title": saved.title, "severity": saved.severity,
                      "explanation": saved.explanation, "evidence": saved.evidence}
            checks = export_issue_evidence_sources(db, run, workspace_id=workspace_id, issues=[public],
                                                   safe_review_clue_payload=no_clue)
            assert checks[issue_id] == [{"document_version": expected[span["document_id"]][2], "status": "verified"}
                                        for span in saved.evidence]
            report = render_markdown_report(project_name="Synthetic scale", run_id=run_id, completed_at=None,
                                            input_documents=meta, issues=[public], latest_feedback={},
                                            clarifications=[], diagnostics=None, evidence_sources=checks)
            assert "一致性问题：1 条" in report and "珐琅" in report and "刻纹石" in report
            assert "第 3 行，版本 2" in report and "第 3 行，版本 1" in report
            for body in (json_body, prose_body):
                assert "\n".join(_quoted(body.splitlines()[2])) in report
            archive_bytes = build_revision_packet_zip(
                db, run, workspace_id=workspace_id, project_name="Synthetic scale",
                selection=RevisionPacketIn(issue_ids=[issue_id], document_ids=list(expected)),
                safe_review_clue_payload=no_clue,
            )
            with ZipFile(BytesIO(archive_bytes)) as archive:
                tasks = archive.read("修订任务.md").decode("utf-8")
                assert "· v2，第 3 行" in tasks and "· v1，第 3 行" in tasks
                assert "原文未随包导出，或这处出处无法核对。" not in tasks.split("**原文位置**", 1)[1]
                raw_entries = [archive.read(name) for name in archive.namelist()
                               if name not in {"资料目录.md", "修订任务.md"}]
                assert sorted(raw_entries) == sorted((json_body.encode("utf-8"), prose_body.encode("utf-8")))
    finally:
        engine.dispose()

    assert not attempts
    with capsys.disabled():
        print("P106 native JSON ordinary fact: frozen physical evidence and both export sources verified")