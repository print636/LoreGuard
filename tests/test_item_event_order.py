"""Existing in-memory direct order versus the independently frozen report read."""
from hashlib import sha256
from uuid import uuid4

import pytest

from app.chunking import chunk_document
from app.config import ITEM_EVENT_ORDER_POLICY_V1, NARRATIVE_TIME_KNOWLEDGE_POLICY_V1, NARRATIVE_TIME_SCOPE_POLICY_V1, SEMANTIC_STATE_POLICY_V1
from app.db import AnalysisDiagnosticRow, AnalysisRecordRow, AnalysisRunInputContextRow, AnalysisRunInputRow, AnalysisRunRow
from app.item_event_order_storage import ITEM_EVENT_ORDER_REFS_KEY, item_event_order_storage_payload
from app.item_journey import _key
from app.model_extractor import ModelEnhancedExtractor, RECORD_ADAPTER
from app.narrative_relations import _digest, bind_relation, compare_time_points, relation_is_certain
from app.narrative_time_scope import TIME_SCOPE_REFS_KEY, bind_time_scope
from app.narrative_time_scope_storage import time_scope_storage_payload
from app.pipeline import DocumentInput
from app.semantic_state import SEMANTIC_STATE_REFS_KEY
from app.semantic_state_storage import semantic_state_storage_payload
from tests.test_narrative_time_scope import member, scope_wire
from tests.test_report_evidence_preview_api import evidence_api, _read_only
from tests.test_semantic_state import record, state_fixture


ITEM = "渡账铜牌"
TRANSFER_TIME = "2176-04-17 16:32"
USE_TIME = "2176-04-17 16:36"
RESTATEMENT = "辛原先接过渡账铜牌，随后用它给对账册压印。"


def _rows(*, line=RESTATEMENT, whole=False, insert="", used_item=ITEM, used_actor="辛原",
          first_time=TRANSFER_TIME, late_time=USE_TIME, qualifier=None):
    transfer = f"{first_time}，韩岑把渡账铜牌递给辛原。"
    uses = f"{late_time}，{used_actor}用{used_item}给对账册压印。"
    context = "\n".join((transfer, insert, uses, "", line))
    doc = DocumentInput("d", "d.md", context, "chapter", "main")
    a = state_fixture(context, record("item", transfer, dict(item=ITEM, owner="辛原"),
        time=first_time, state="transfer", sender="韩岑", line=1))
    b = state_fixture(context, record("uses", uses, dict(item=used_item, user=used_actor), time=late_time, line=3))
    chunk, = chunk_document(doc, max_chars=6000)
    sources = {"d1": (doc, chunk)}
    raw = RECORD_ADAPTER.validate_python(dict(kind="narrative_time_relation", modality="asserted", certainty="certain",
        source_scope="narrator", basis="explicit", relation="before", relation_quote=context if whole else line,
        source_line_start=1 if whole else 5, source_line_end=5,
        left=dict(doc_ref="d1", line_start=1, line_end=1, time=first_time),
        right=dict(doc_ref="d1", line_start=3, line_end=3, time=late_time)))
    rel = bind_relation(raw, ModelEnhancedExtractor._to_directive(doc, chunk, raw, require_lexical_support=False), sources)
    rows = [a,b,rel]
    if qualifier:
        raw_scope = scope_wire(line, [member("d1", uses, late_time, "16:36", line=3),
                     member("d1", transfer, first_time, "16:32", line=1)],
                     relation="ordered", line=5, omitted=1 if qualifier=="unclear" else 0)
        typed = RECORD_ADAPTER.validate_python(raw_scope)
        evidence = ModelEnhancedExtractor._to_directive(doc, chunk, typed, require_lexical_support=False)
        rows.append(bind_time_scope(typed, evidence, sources))
    return rows, doc


def _save(api, rows, doc, *, policy=True, damage=False):
    with api.sessions() as db:
        mode = {"semantic_state_policy": SEMANTIC_STATE_POLICY_V1,
                "narrative_time_scope_policy": NARRATIVE_TIME_SCOPE_POLICY_V1,
                "narrative_time_knowledge_policy": NARRATIVE_TIME_KNOWLEDGE_POLICY_V1}
        if policy:
            mode["item_event_order_policy"] = ITEM_EVENT_ORDER_POLICY_V1
        run = AnalysisRunRow(project_id=api.project.id, status="completed", batch_coverage=mode)
        db.add(run)
        db.flush()
        source = AnalysisRunInputRow(run_id=run.id, document_id=doc.id, document_name=doc.name, document_version=2,
            content=doc.content, content_sha256=sha256(doc.content.encode()).hexdigest(), ordinal=0)
        db.add(source)
        db.flush()
        db.add(AnalysisRunInputContextRow(input_id=source.id, document_role=doc.role, story_scope=doc.scope))
        db.flush()
        saved = [AnalysisRecordRow(id=str(uuid4()), run_id=run.id, kind=row.kind, attrs=row.attrs,
                                  evidence=row.evidence.model_dump()) for row in rows]
        state = semantic_state_storage_payload(db, run=run, records=saved, directives=rows)
        ordered = item_event_order_storage_payload(db, run=run, records=saved, directives=rows)
        scopes = time_scope_storage_payload(db, run=run, records=saved, directives=rows)
        if damage:
            ordered["receipts"][0]["endpoints"][1]["semantic_sha256"] = "0" * 64
            ordered["payload_sha256"] = _digest({k:v for k,v in ordered.items() if k != "payload_sha256"})
        db.add_all(saved)
        db.add(AnalysisDiagnosticRow(run_id=run.id, payload={SEMANTIC_STATE_REFS_KEY:state, TIME_SCOPE_REFS_KEY:scopes,
                  ITEM_EVENT_ORDER_REFS_KEY:ordered, "model":{"partial_fallback":False}}))
        db.commit()
        return run.id, [row.id for row in saved], ordered


def _read(api, run):
    with _read_only(api):
        response = api.client.get(f"/api/v1/analysis-runs/{run}/item-journeys/{_key(run, ITEM, 'main')}")
    assert response.status_code == 200, response.text
    return response.json()


def test_old_gap_and_proven_pair_with_three_exact_readers(evidence_api):
    api = evidence_api
    # A complete single-line paraphrase, not copies of the endpoint actions
    # and not a repeat of the original giver or the two dates.
    rows, doc = _rows()
    assert relation_is_certain(rows[2]) and compare_time_points(*rows[:2], rows[2:]) == (-1, [rows[2].evidence])
    old, _, no_receipt = _save(api,rows,doc,policy=False)
    old_view = _read(api,old)
    assert no_receipt is None and old_view["relations"] == []
    assert old_view["coverage"]["relation_proof_unavailable"] == 1
    new, ids, receipt = _save(api,rows,doc)
    view = _read(api,new)
    assert len(receipt["receipts"]) == 1
    rel, = view["relations"]
    assert (rel["left_record_id"],rel["right_record_id"],rel["order"]) == (ids[0],ids[1],"before")
    assert set(rel["evidence_record_ids"]) == set(ids)
    assert {r["record_id"] for r in view["relation_evidence"]} == set(ids)
    assert view["coverage"]["relation_proof_unavailable"] == 0
    for row in view["relation_evidence"]:
        with _read_only(api):
            frozen = api.client.get(f"/api/v1/analysis-runs/{new}/evidence-preview",params={"kind":"record","item_id":row["record_id"]})
        assert frozen.status_code == 200
        assert frozen.json()["source"]["document_version"] == 2
        assert frozen.json()["reference"]["text"] == row["evidence"]["text"]


@pytest.mark.parametrize("input_options", [
    {"line":"宋秋先接过渡账铜牌，随后他用它给簿压印。"},  # a different relation actor, the real endpoints remain
    {"line":"辛原先接过另一枚牌，随后用它给簿压印。"},
    {"line":"辛原先接过渡账铜牌和玉牌，随后用它给簿压印。"},
    {"line":"辛原先接过渡账铜牌，随后用石牌给簿压印。"},
    {"line":"辛原先接过韩岑转交的铜牌，随后用它给簿压印。"},  # a generic description is not an identity anchor
    {"line":"辛原先接过渡账铜牌，随后陆成用它给簿压印。"},
    {"line":"铜牌在两次操作时均出现在对账台旁。"},  # the exact two times alone do not release the barrier
    {"insert":"若是这样设想，他还没接到器物。"},
    {"insert":"他打算等到下个值班再使用。"},
    {"insert":"这个交接动作没有发生。"},
    {"insert":"## 新场景"},
    {"used_item":"回纹分音尺"},
    {"used_actor":"陆成"},
    {"first_time":"16:32","late_time":"16:36"},
])
def test_readers_never_attest_an_incomplete_or_misattributed_local_relation(evidence_api,input_options):
    rows, doc = _rows(**input_options)
    run, _, receipt = _save(evidence_api,rows,doc)
    assert receipt is None
    if "used_item" not in input_options:
        assert _read(evidence_api,run)["relations"] == []


@pytest.mark.parametrize("qualifier", ["conflict", "unclear", "damaged"])
def test_strict_direct_never_displaces_competing_scopes_and_uncertain_local_proofs(evidence_api,qualifier):
    rows, doc = _rows(qualifier=qualifier if qualifier != "damaged" else None)
    run, _, receipt = _save(evidence_api,rows,doc,damage=qualifier=="damaged")
    assert receipt is not None
    assert _read(evidence_api,run)["relations"] == []

@pytest.mark.parametrize("in_quote", [False, True])
def test_competing_local_statement_cannot_be_ignored(evidence_api, in_quote):
    # Both statements refer to the same supported actor and item; its dates
    # favor the first one, but the other complete statement disputes the order.
    reverse = "辛原先用渡账铜牌给对账册压印，随后接过渡账铜牌。"
    rows, doc = _rows(**({"line": RESTATEMENT + reverse} if in_quote else {"insert": reverse}))
    assert relation_is_certain(rows[2])
    run, _, receipt = _save(evidence_api, rows, doc)
    assert receipt is None
    assert _read(evidence_api, run)["relations"] == []
