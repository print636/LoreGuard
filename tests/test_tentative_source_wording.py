import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import SEMANTIC_STATE_POLICY_V1
from app.db import AnalysisDiagnosticRow, AnalysisRecordRow, AnalysisRunInputContextRow, SessionLocal
from app.domain import EvidenceSpan, ParsedDirective
from app.main import app
from app.provider import OpenAICompatibleProvider
from app.semantic_state import SEMANTIC_STATE_REFS_KEY, SemanticRelation, bind_semantic_state, digest
from app.semantic_state_storage import semantic_state_storage_payload
from app.service import execute_analysis
from app.tentative_source_wording import (
    TENTATIVE_SOURCE_WORDING_REFS_KEY, project_tentative_source_wording, tentative_source_wording_storage_payload,
)
from tests.test_account_provider import provider_test_settings, register, save_provider
from tests.test_character_observations import db, seed


SUBJECT, VALUE = "回纹分音尺", "与雾纹验片同时使用"
TOPIC = SUBJECT + "是黄铜做的薄尺，两端可以分别压住发声片和底板。"
PROPOSITION = "它用来调整铃声结束后还会响多久，不需要" + VALUE + "。"
CANON = TOPIC + PROPOSITION + "值铃人在场时可以把尺交给同班的人操作，记清谁拿过即可。"


def _wire(proposition=PROPOSITION, *, predicate_quote="不需要", value_quote=VALUE, line=1):
    return {
        "kind": "fact", "subject": SUBJECT, "predicate": "需要", "value": value_quote,
        "source_line_start": line, "source_line_end": line,
        "modality": "negated", "source_scope": "narrator", "certainty": "certain",
        "semantic_relation": {
            "quote": proposition, "relation": "supported", "actuality": "negated", "basis": "explicit",
            "roles": {
                "subject": {"quote": SUBJECT, "relation": "same"},
                "predicate": {"quote": predicate_quote, "relation": "equivalent"},
                "value": {"quote": value_quote, "relation": "same"},
            },
        },
    }


def test_new_author_run_shows_frozen_wording_but_does_not_promote_tentative_fact():
    sent = []

    def respond(request):
        body = json.loads(request.content)
        _, user = (message["content"] for message in body["messages"])
        sent.append(1)
        _, _, data = user.partition("\n")
        batch = json.loads(data) if data.strip().startswith("{") else {}
        result = {"records": [_wire()]}
        if "documents" in batch:
            result = {"documents": [{"doc_ref": doc["doc_ref"], "records": [_wire()]} for doc in batch["documents"]]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}],
                                         "usage": {"prompt_tokens": 12, "completion_tokens": 8}})

    original = OpenAICompatibleProvider.__init__

    def mock_provider(self, config=None, **kwargs):
        original(self, config, **{**kwargs, "transport": httpx.MockTransport(respond)})

    with provider_test_settings(), TestClient(app) as client:
        _, csrf = register(client)
        client.headers["X-CSRF-Token"] = csrf
        assert save_provider(client, csrf, expected_revision=0, api_key="synthetic-only", model="offline-words").status_code == 200
        project = client.post("/api/v1/projects", json={"name": "只核对否定原词"}).json()
        base = f"/api/v1/projects/{project['id']}"
        doc = client.post(f"{base}/documents/text", json={"name": "物件设定.md", "content": CANON,
                                                        "document_role": "canon"})
        assert doc.status_code == 201
        with patch("app.main.dispatch_analysis"):
            run_id = client.post(f"{base}/analysis-runs", json={}).json()["id"]
        with patch.object(OpenAICompatibleProvider, "__init__", mock_provider):
            execute_analysis(run_id, raise_on_failure=True)
        assert sent == [1]
        report = f"/api/v1/analysis-runs/{run_id}"
        response = client.get(f"{report}/records")
        assert response.status_code == 200
        rows = response.json()["records"]
        row, = [row for row in rows if "source_wording" in row]
        assert row["source_wording"] == {"text": "不需要", "document_version": 1}
        assert row["kind"] == "tentative_fact" and row["attrs"]["modality"] == "uncertain"
        assert row["attrs"]["predicate"] == "需要" and row["evidence"]["text"] == CANON
        assert "source_wording" not in row["attrs"]
        assert client.get(f"{report}/issues").json() == []
        for route in ("records", "diagnostics", "export.md"):
            public = client.get(f"{report}/{route}")
            assert public.status_code == 200 and TENTATIVE_SOURCE_WORDING_REFS_KEY not in public.text
            assert "semantic_receipt_sha256" not in public.text
        with TestClient(app) as other:
            register(other)
            assert other.get(f"{report}/records").status_code == 404


@pytest.mark.parametrize("case", ["same_line_quote", "open_from_previous_line", "wrong_subject", "other_fact",
                                  "wire_negated_only", "double_negative", "hypothetical", "duplicate",
                                  "legacy", "bad_marker", "wrong_frozen_version"])
def test_wording_source_checks_are_fail_closed(db, case):
    _, run, source = seed(db)
    run.status = "completed"
    run.batch_coverage = {"semantic_state_policy": SEMANTIC_STATE_POLICY_V1}
    line, content, proposition, predicate, value = 1, CANON, PROPOSITION, "不需要", VALUE
    if case == "same_line_quote":
        content = f"守卫说：“刚才的话没改。{CANON}末句。”"
    if case == "open_from_previous_line":
        content, line = f"守卫说：“关于轻尺，我先讲一段。\n{CANON}\n至此。”", 2
    if case == "wrong_subject":
        content = TOPIC + "夜值簿是纸册。" + PROPOSITION
    if case == "other_fact":
        proposition = "夜值簿不需要" + VALUE + "。"
        content = TOPIC + "它用来调整铃声。" + proposition
    if case == "wire_negated_only":
        predicate = "需要"
        proposition = SUBJECT + "需要" + VALUE + "。"
        content = proposition
    if case == "double_negative":
        proposition = SUBJECT + "并不是不需要" + VALUE + "。"
        content = proposition
    if case == "hypothetical":
        proposition = f"它用来调整铃声，如果换点位，不需要{VALUE}。"
        content = TOPIC + proposition
    if case == "duplicate":
        content = CANON + "另一件物品也不需要钢夹。"
    source.content = content
    source.content_sha256 = hashlib.sha256(content.encode()).hexdigest()
    db.add(AnalysisRunInputContextRow(input_id=source.id, document_role="canon", story_scope="global"))
    db.flush()
    candidate = ParsedDirective(kind="tentative_fact", attrs={"subject": SUBJECT, "predicate": "需要", "value": value,
                                "original_kind": "fact", "modality": "uncertain", "document_role": "canon", "story_scope": "global"},
                               evidence=EvidenceSpan(document_id=source.document_id, document_name=source.document_name,
                                                     line_start=line, line_end=line, text=content.splitlines()[line - 1]))
    proof = _wire(proposition, predicate_quote=predicate, value_quote=value, line=line)["semantic_relation"]
    candidate = bind_semantic_state(SimpleNamespace(kind="fact", semantic_relation=SemanticRelation.model_validate(proof)), candidate)
    record = AnalysisRecordRow(id="saved-words", run_id=run.id, kind=candidate.kind,
                               attrs=candidate.attrs, evidence=candidate.evidence.model_dump())
    states = semantic_state_storage_payload(db, run=run, records=[record], directives=[candidate])
    assert states
    marks = tentative_source_wording_storage_payload(db, run=run, records=[record], state_refs=states)
    payload = {SEMANTIC_STATE_REFS_KEY: states}
    if case in {"legacy", "bad_marker", "wrong_frozen_version"}:
        assert marks
        assert "不需要" not in json.dumps(marks, ensure_ascii=False)
        assert marks["receipts"][0]["document_version"] == 3
        if case == "bad_marker":
            changed = deepcopy(marks)
            changed["receipts"][0]["semantic_receipt_sha256"] = "a" * 64
            changed["payload_sha256"] = digest({k: v for k, v in changed.items() if k != "payload_sha256"})
            payload[TENTATIVE_SOURCE_WORDING_REFS_KEY] = changed
        if case == "wrong_frozen_version":
            payload[TENTATIVE_SOURCE_WORDING_REFS_KEY] = marks
            source.document_version += 1
    else:
        assert marks is None
    db.add(AnalysisDiagnosticRow(run_id=run.id, payload=payload))
    db.flush()
    assert project_tentative_source_wording(db, run, [record]) == {}
