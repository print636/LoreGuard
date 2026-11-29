"""Only the opt-in directory adds source/proof classification."""
import hashlib

from sqlalchemy import event

from app import item_journey
from app.config import SEMANTIC_STATE_POLICY_V1
from app.db import AnalysisDiagnosticRow, AnalysisRecordRow, AnalysisRunInputContextRow, AnalysisRunInputRow, AnalysisRunRow, IssueRow
from app.semantic_state import SEMANTIC_STATE_REFS_KEY
from app.semantic_state_storage import semantic_state_storage_payload
from tests.test_report_evidence_preview_api import evidence_api, _read_only
from tests.test_semantic_state import record, state_fixture


LONG = "供月牙桥夜班留档的第七码铜制验印轮"
GHOST = "供月牙桥夜班留档的第七码铜制验印轮在册上压印"
FORMAL = "旧钥"
BROKEN = "断源票"
WRONG_SCOPE = "范围牌"
TAMPERED = "损坏证明的校准尺"


def _seed(api):
    with api.sessions() as db:
        run = AnalysisRunRow(project_id=api.project.id, status="completed", batch_coverage={"semantic_state_policy":SEMANTIC_STATE_POLICY_V1})
        db.add(run)
        db.flush()
        ordinary = f"2176-04-17 16:36，许舟用{LONG}在册上压印。\n核对用具仍放在柜内。"
        tampered_text = f"2176-04-17 16:40，许舟用{TAMPERED}校准底板。"
        packet = [("valid",ordinary),("formal","陈云在17:00使用旧钥。"),("broken","张迟用断源票。"),
                  ("scope","陈云用范围牌。"),("tampered",tampered_text)]
        sources = {}
        for i, (name, text) in enumerate(packet):
            digest = "0"*64 if name == "broken" else hashlib.sha256(text.encode()).hexdigest()
            source = AnalysisRunInputRow(run_id=run.id, document_id=name, document_name=name+".md",document_version=2,
                content=text,content_sha256=digest,ordinal=i)
            db.add(source)
            db.flush()
            db.add(AnalysisRunInputContextRow(input_id=source.id, document_role="chapter",story_scope="main"))
            sources[name] = source
        db.flush()

        def legacy(id_, src, name, *, line=1, scope="main"):
            source = sources[src]
            return AnalysisRecordRow(id=id_,run_id=run.id,kind="uses",attrs={"item":name,"user":"许舟",
                "time":"","document_role":"chapter","story_scope":scope},evidence=dict(document_id=src,
                document_name=source.document_name,line_start=line,line_end=line,text=source.content.splitlines()[line-1]))

        exact = state_fixture(ordinary,record("uses",ordinary.splitlines()[0],dict(item=LONG,user="许舟"),
                                           time="2176-04-17 16:36"),document_id="valid")
        tamper = state_fixture(tampered_text,record("uses",tampered_text,dict(item=TAMPERED,user="许舟"),
                                           time="2176-04-17 16:40"),document_id="tampered")
        def from_state(id_, row):
            return AnalysisRecordRow(id=id_,run_id=run.id,kind=row.kind,attrs=row.attrs,evidence=row.evidence.model_dump())

        native = from_state("native",exact)
        damaged = from_state("tampered",tamper)
        old_link = legacy("formal", "formal", FORMAL)
        bad_link = legacy("broken", "broken", BROKEN)
        bad_scope = legacy("scope", "scope", WRONG_SCOPE, scope="other")
        pending_same_group = legacy("mixed", "valid", LONG, line=2)
        ghost = legacy("ghost", "valid", GHOST)
        state = semantic_state_storage_payload(db,run=run,records=[native,damaged],directives=[exact,tamper])
        # Damage the saved record, not the source. This invalidates the exact
        # semantic receipt but the ordinary evidence remains readable.
        damaged.attrs = {**damaged.attrs,"user":"陈云"}
        db.add_all([native,damaged,old_link,bad_link,bad_scope,pending_same_group,ghost])
        db.add(AnalysisDiagnosticRow(run_id=run.id,payload={SEMANTIC_STATE_REFS_KEY:state}))

        def issue(id_, name, pointer, *, kind="formal", owner=run.id):
            return IssueRow(id=id_,run_id=owner,report_class=kind,category="item_ownership",severity="high",confidence=.9,
                            title="物品历程引用",explanation="原文依据",suggestion="核对",
                            evidence=[pointer],extra={"item":name})
        db.add_all([issue("a-good",FORMAL,old_link.evidence),issue("z-broken",BROKEN,bad_link.evidence),
                    issue("m-scope",WRONG_SCOPE,bad_scope.evidence),
                    issue("bad-name-match",GHOST,old_link.evidence),
                    issue("nonformal",GHOST,ghost.evidence,kind="review_clue"),
                    issue("different-report",GHOST,ghost.evidence,owner=api.other_run.id)])
        db.commit()
    return run, native.id


def _call(api, run, **params):
    with _read_only(api):
        return api.client.get(f"/api/v1/analysis-runs/{run.id}/item-journeys",params=params)


def test_catalog_separates_proofs_formal_links_and_unchecked_source(evidence_api):
    api=evidence_api
    run, native = _seed(api)
    legacy = _call(api,run).json()
    assert "view" not in legacy and all("verification" not in item for item in legacy["items"])
    response=_call(api,run,view="all")
    assert response.status_code==200 and response.headers["Cache-Control"]=="no-store"
    full=response.json()
    assert full["classification_counts"]==dict(verified=2,pending=4,unassessed=0)
    items={row["name"]:row for row in full["items"]}
    mixed = items[LONG]["verification"]
    assert (mixed["status"],mixed["semantic_verified_records"],mixed["pending_records"])==("verified",1,1)
    assert mixed["source_verified_records"]==2
    assert items[FORMAL]["verification"]["semantic_verified_records"]==0
    assert items[FORMAL]["verification"]["formal_issue_count"]==1
    assert items[BROKEN]["verification"]["source_unavailable_records"]==1
    assert items[BROKEN]["verification"]["formal_link_count"]==1 and items[BROKEN]["verification"]["formal_issue_count"]==0
    assert items[WRONG_SCOPE]["verification"]["source_verified_records"]==1
    assert items[WRONG_SCOPE]["verification"]["formal_issue_count"]==0
    assert items[TAMPERED]["verification"]["source_verified_records"]==1
    assert items[TAMPERED]["verification"]["semantic_verified_records"]==0
    assert items[GHOST]["issue_ids"]==[] and items[GHOST]["verification"]["status"]=="pending"
    assert {row["name"] for row in _call(api,run,view="verified").json()["items"]}=={LONG,FORMAL}
    pending = _call(api,run,view="pending",limit=1)
    assert pending.json()["classification_counts"]==full["classification_counts"] and pending.json()["page"]["has_more"]
    assert [x["name"] for x in _call(api,run,view="all",q=GHOST).json()["items"]]==[GHOST]
    assert _call(api,run,view="all",issue_id="nonformal").status_code==404
    assert _call(api,run,view="all",issue_id="different-report").status_code==404
    with _read_only(api):
        direct = api.client.get(f"/api/v1/analysis-runs/{run.id}/item-journeys/{items[GHOST]['key']}")
        preview = api.client.get(f"/api/v1/analysis-runs/{run.id}/evidence-preview",params={"kind":"record","item_id":native})
    assert direct.status_code==preview.status_code==200 and "verification" not in direct.json()
    assert preview.json()["source"]["document_version"]==2


def test_explicit_formal_link_is_not_filtered_by_catalog_formal_cap(evidence_api, monkeypatch):
    run, _ = _seed(evidence_api)
    monkeypatch.setattr(item_journey,"MAX_CATALOG_FORMAL_ISSUES",1)
    derived = _call(evidence_api,run,view="all").json()
    assert derived["coverage"]["formal_issues_truncated"] and derived["coverage"]["truncated"]
    result = _call(evidence_api,run,view="all",issue_id="z-broken").json()
    item, = result["items"]
    assert item["issue_ids"]==["z-broken"] and item["name"]==BROKEN
    assert not result["coverage"]["formal_issues_truncated"]
    assert item["verification"]["formal_link_count"]==1 and item["verification"]["formal_issue_count"]==0


def test_source_budget_marks_unchecked_and_bulk_reads_do_not_query_each_record(evidence_api, monkeypatch):
    api=evidence_api
    run, _ = _seed(api)
    engine=api.sessions.kw["bind"]
    reads=[]

    def capture(conn,cursor,statement,parameters,context,executemany):
        if statement.lstrip().lower().startswith("select"):
            reads.append(statement)

    event.listen(engine,"before_cursor_execute",capture)
    try:
        result = _call(api,run,view="all").json()
    finally:
        event.remove(engine,"before_cursor_execute",capture)
    assert len([q for q in reads if "FROM analysis_run_inputs" in q])==2  # size and selected bodies/context join
    assert not [q for q in reads if "FROM analysis_run_input_context" in q]  # no per-record context fetch
    assert not result["coverage"]["truncated"]
    monkeypatch.setattr(item_journey,"MAX_CATALOG_CHECKED_RECORDS",2)
    monkeypatch.setattr(item_journey,"MAX_CATALOG_SOURCE_BYTES",1)
    verified=_call(api,run,view="verified").json()
    pending=_call(api,run,view="pending").json()
    assert not verified["items"] and verified["page"]["total"]==0 and verified["coverage"]["truncated"]
    assert verified["classification_counts"]==pending["classification_counts"]==dict(verified=0,pending=0,unassessed=6)
    assert all(row["verification"]["status"]=="unassessed" and row["verification"]["unchecked_records"]>0
               and row["verification"]["source_unavailable_records"]==0 for row in pending["items"])
