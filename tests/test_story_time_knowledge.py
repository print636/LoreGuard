"""Offline normal records reader over frozen, source-bound knowledge clocks."""
from hashlib import sha256
from types import SimpleNamespace

import pytest

from app.config import NARRATIVE_TIME_SCOPE_POLICY_V1
from app.db import (
    AnalysisDiagnosticRow, AnalysisRecordRow, AnalysisRunInputContextRow,
    AnalysisRunInputNarrativeContextRow, AnalysisRunInputRow, AnalysisRunRow, DocumentRow,
)
from app.domain import EvidenceSpan, ParsedDirective
from app.narrative_context import add_context_revision, context_snapshot_payload, payload_sha256
from app.narrative_time_scope import NarrativeTimeScopeExtraction, TIME_SCOPE_REFS_KEY, bind_time_scope
from app.narrative_time_scope_storage import time_scope_storage_payload
from app.pipeline import DocumentInput
from tests.test_report_evidence_preview_api import _read_only, evidence_api


def _stored_pair(api, scenario):
    with api.sessions() as db:
        run = AnalysisRunRow(project_id=api.project.id, status="completed", batch_coverage={
            "narrative_time_scope_policy": NARRATIVE_TIME_SCOPE_POLICY_V1,
        })
        db.add(run)
        db.flush()
        scope_text = "温芷的两次值守都发生在同一天。"
        dates = ("1062-11-04 08:00", "1062-11-05 08:00" if scenario == "hidden_date" else "08:00" if scenario == "same" else "09:00")
        record_times = (dates[0], "08:00" if scenario == "hidden_date" else dates[1])
        lines = (f"{dates[0]}，温芷得知北侧气闸已经封闭。", f"{dates[1]}，温芷仍未得知北侧气闸已经封闭。")
        roles = (("background", "published"), ("target", "draft"))
        directives, wire, sources = [], [], {}
        for index, ((batch, status), line, time) in enumerate(zip(roles, lines, record_times), start=1):
            name, body = f"chapter-{index}.md", f"{scope_text}\n{line}" if index == 1 else line
            doc = DocumentRow(project_id=api.project.id, name=name, content=f"{body}\n目前稿有其它内容。", version=1)
            db.add(doc)
            db.flush()
            pinned_context = add_context_revision(db, project_id=api.project.id, document_id=doc.id,
                document_role="chapter", resolution_state="confirmed", publication_status=status,
                scope={"timeline_key":"main", **({"activity_key":"另一个活动"} if scenario=="foreign_scope" and index==2 else {})},
                origin="explicit", created_by_user_id=None)
            frozen = AnalysisRunInputRow(run_id=run.id, document_id=doc.id, document_name=name,
                document_version=1, content=body, content_sha256=sha256(body.encode()).hexdigest(), ordinal=index-1)
            db.add(frozen)
            db.flush()
            db.add(AnalysisRunInputContextRow(input_id=frozen.id, document_role="chapter", story_scope="main", batch_role=batch))
            payload = context_snapshot_payload(pinned_context, document_role="chapter", story_scope="main")
            db.add(AnalysisRunInputNarrativeContextRow(input_id=frozen.id, context_revision_id=pinned_context.id,
                schema_version=1, payload=payload, payload_sha256=payload_sha256(payload)))
            sources[f"d{index}"] = (DocumentInput(doc.id, name, body, "chapter", "main"), SimpleNamespace(
                global_line_start=1, global_line_end=len(body.splitlines())))
            n = len(body.splitlines())
            evidence = EvidenceSpan(document_id=doc.id,document_name=name,line_start=n,line_end=n,text=line)
            kind = "knows" if index==1 else "knowledge_constraint"
            extra = {} if index==1 else {"relation":"unknown_through", "basis":"explicit", "knowledge_scope":"whole_content"}
            directives.append(ParsedDirective(kind=kind, evidence=evidence, attrs={"character":"温芷", "fact":"北侧气闸已经封闭", "time":time,
                "modality":"asserted", "certainty":"certain", "source_scope":"narrator", "document_role":"chapter", "story_scope":"main", **extra}))
            wire.append(dict(doc_ref=f"d{index}",line_start=n,line_end=n,event_quote=line,
                time="09" if scenario=="short_anchor" and index==2 else dates[index-1],
                clock="08:15" if scenario=="forged_clock" and index==2 else dates[index-1][-5:],clock_relation="same"))
        source = sources["d1"][0]
        scope = bind_time_scope(NarrativeTimeScopeExtraction.model_validate(dict(kind="narrative_time_scope",
            source_line_start=1,source_line_end=1,modality="asserted",source_scope="narrator",certainty="certain",basis="explicit",
            relation="ordered" if scenario=="order_only" else "same_day",relation_quote=scope_text,members=wire,omitted_count=0)),
            ParsedDirective(kind="narrative_time_scope",attrs={"document_role":"chapter","story_scope":"main"},
                evidence=EvidenceSpan(document_id=source.id,document_name=source.name,line_start=1,line_end=1,text=scope_text)),sources)
        directives.append(scope)
        rows = [AnalysisRecordRow(id=f"clock-{i:03}",run_id=run.id,kind=d.kind,attrs=dict(d.attrs),evidence=d.evidence.model_dump()) for i,d in enumerate(directives)]
        envelope = time_scope_storage_payload(db,run=run,records=rows,directives=directives)
        if scenario=="damage":
            envelope["receipts"][0]["members"][1]["matched_record_ids"]=["missing-foreign-id"]
            envelope["payload_sha256"]=payload_sha256({k:v for k,v in envelope.items() if k!="payload_sha256"})
        if scenario=="legacy":
            envelope = None
        db.add_all(rows)
        db.add(AnalysisDiagnosticRow(run_id=run.id,payload={TIME_SCOPE_REFS_KEY:envelope}))
        db.commit()
        return run.id


@pytest.mark.parametrize(("scenario", "expected"), [
    ("same", 0), ("earlier", -1), ("legacy", None), ("damage", None),
    ("foreign_scope", None), ("forged_clock", None), ("short_anchor", None), ("hidden_date", None), ("order_only", None),
])
def test_saved_clock_groups_are_projected_without_changing_legacy_records(evidence_api, scenario, expected):
    run_id = _stored_pair(evidence_api, scenario)
    with _read_only(evidence_api):
        response = evidence_api.client.get(f"/api/v1/analysis-runs/{run_id}/records")
        denied = evidence_api.client.get(f"/api/v1/analysis-runs/{evidence_api.foreign_run.id}/records")
    assert response.status_code == 200
    assert denied.status_code == 404
    data = response.json()
    assert data["record_count"] == 3
    assert {row["id"] for row in data["records"]} == {"clock-000", "clock-001", "clock-002"}
    if expected is None:
        assert "story_time_links" not in data
    else:
        [link] = data["story_time_links"]
        pair = (link["left_id"], link["right_id"])
        assert pair in (("clock-000", "clock-001"), ("clock-001", "clock-000"))
        assert link["order"] == (expected if pair[0]=="clock-000" else -expected)
        assert link["relation_ids"] == ["clock-002"]
    assert TIME_SCOPE_REFS_KEY not in response.text
    assert "目前稿有其它内容" not in response.text
