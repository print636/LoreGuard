"""Bounded transfer of knowledge without treating it as earliest knowledge."""
from __future__ import annotations

import json

import httpx
import pytest

from app.config import KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1, NARRATIVE_TIME_KNOWLEDGE_POLICY_V1
from app.db import AnalysisRunRow
from app.domain import EvidenceSpan, ParsedDirective
from app.knowledge_acquisition import (
    KNOWLEDGE_ACQUISITION_PROOF_INSTRUCTIONS,
    KNOWLEDGE_ACQUISITION_PROOF_INSTRUCTIONS_V2,
    knowledge_acquisition_instructions,
    bind_knowledge_acquisition,
    valid_knowledge_acquisition,
)
from app.model_extractor import ModelEnhancedExtractor
from app.pipeline import AnalysisPipeline, DocumentInput
from app.provider import OpenAICompatibleProvider, RetryPolicy
from app.semantic_quality import assess_directive, eligible_for_deterministic_rules
from app.service import _narrative_settings_for_run
from tests.test_model_extractor import completion, settings


TIME = "1026-06-17 09:45"
FACT = "渡船改在北码头停靠"
DISPATCH = f"{TIME}，摆渡人当面告诉周蔚{FACT}。"
RECEIPT = "周蔚听清了这个安排。"
LABELS = {"modality": "asserted", "source_scope": "narrator", "certainty": "certain"}


def core(*, character="周蔚", fact=FACT, time=TIME, line=1):
    return {
        **LABELS, "kind": "knows", "character": character, "fact": fact, "time": time,
        "source_line_start": line, "source_line_end": line,
    }


def _candidate_with_quotes(before, after, **overrides):
    return {
        **core(**overrides),
        "acquisition_proof": {"disclosure_quote": before, "receipt_quote": after},
    }


def _directive(text, **attributes):
    return ParsedDirective(
        kind="knows", attrs={**LABELS, "character": "周蔚", "fact": FACT, "time": TIME, **attributes},
        evidence=EvidenceSpan(document_id="draft", document_name="draft.md", line_start=1,
                              line_end=1, text=text),
        provenance_sources=frozenset({"model"}),
    )


def _pipeline(documents, records, *, policy=True):
    frozen_policy = KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1 if policy is True else policy
    run = AnalysisRunRow(batch_coverage={
        "narrative_time_knowledge_policy": NARRATIVE_TIME_KNOWLEDGE_POLICY_V1,
        **({"knowledge_acquisition_proof_policy": frozen_policy} if frozen_policy else {}),
    })
    config = _narrative_settings_for_run(settings(provider_max_attempts=1, enable_review_agent=False), run)
    calls = []

    def handler(request):
        payload = json.loads(request.content)
        calls.append(payload["messages"][0]["content"])
        wire = (
            {"records": records[0]} if len(documents) == 1 else
            {"documents": [{"doc_ref": f"d{i}", "records": rows} for i, rows in enumerate(records, 1)]}
        )
        return completion(json.dumps(wire, ensure_ascii=False))

    provider = OpenAICompatibleProvider(
        config, transport=httpx.MockTransport(handler),
        retry_policy=RetryPolicy(max_attempts=1, base_delay_seconds=0), sleep=lambda _: None,
    )
    result = AnalysisPipeline(extractor=ModelEnhancedExtractor(provider), settings=config).run(documents)
    assert len(calls) == 1
    if frozen_policy:
        assert calls[0].endswith(knowledge_acquisition_instructions(frozen_policy))
    else:
        assert not calls[0].endswith((
            KNOWLEDGE_ACQUISITION_PROOF_INSTRUCTIONS, KNOWLEDGE_ACQUISITION_PROOF_INSTRUCTIONS_V2,
        ))
    return result


def test_two_source_quotes_enable_actual_knows_without_changing_original_legacy_fallback():
    body = DISPATCH + RECEIPT
    base = _directive(body)
    old, old_reason = assess_directive(base)
    assert old.kind == "tentative_fact" and old_reason == "unbound_knowledge_relation"
    row = bind_knowledge_acquisition(base, {"disclosure_quote": DISPATCH, "receipt_quote": RECEIPT})
    assessed, reason = assess_directive(row)
    assert reason is None and assessed.kind == "knows"
    assert valid_knowledge_acquisition(assessed) and eligible_for_deterministic_rules(assessed)
    assert assessed.evidence.text == body
    assert "knowledge_acquisition" not in assessed.model_dump(mode="json")
    tampered = assessed.model_copy(update={"attrs": {**assessed.attrs, "time": "1026-06-17 09:44"}})
    assert not valid_knowledge_acquisition(tampered) and not eligible_for_deterministic_rules(tampered)


@pytest.mark.parametrize(("before", "after", "gap", "fields"), [
    (DISPATCH, "周蔚说自己听清了这个安排。", "", {}),
    (DISPATCH, "周蔚未能听清这个安排。", "", {}),
    (DISPATCH, "周蔚听清了钟声。", "", {}),
    (DISPATCH, "乔岚听清了这个安排。", "", {}),
    (DISPATCH, RECEIPT, "乔岚说起另一条消息。", {}),
    (DISPATCH, RECEIPT, "\n", {}),
    (DISPATCH, "过了一会儿周蔚听清了这个安排。", "", {}),
    (DISPATCH, "周蔚随后听清了这个安排。", "", {}),
    (DISPATCH, "09:50，周蔚听清了这个安排。", "", {}),
    (DISPATCH, "周蔚早已知道。", "", {}),
    (DISPATCH, RECEIPT, "", {"character": "周"}),
    (DISPATCH, RECEIPT, "", {"fact": "渡船改在北码头"}),
    (DISPATCH, RECEIPT, "", {"time": "1026-06-17 19:45"}),
    (DISPATCH.replace("摆渡人当面", "摆渡人假装"), RECEIPT, "", {}),
    (DISPATCH.replace("摆渡人当面", "摆渡人承诺将"), RECEIPT, "", {}),
    (DISPATCH.replace("摆渡人当面", "摆渡人让同事"), RECEIPT, "", {}),
    (DISPATCH.replace("摆渡人当面", "摆渡人打算"), RECEIPT, "", {}),
    (DISPATCH.replace("摆渡人当面", "传闻摆渡人当面"), RECEIPT, "", {}),
    (DISPATCH.replace(FACT, FACT + "并且药箱不用送"), RECEIPT, "", {
        "fact": FACT + "并且药箱不用送",
    }),
    (DISPATCH.replace("。", "？"), RECEIPT, "", {}),
])
def test_plans_wrong_people_wrong_content_and_ambiguous_receipts_lack_proof(before, after, gap, fields):
    evidence = before + gap + after
    row = bind_knowledge_acquisition(
        _directive(evidence, **fields),
        {"disclosure_quote": before, "receipt_quote": after},
    )
    assert row.knowledge_acquisition is None
    assessed, _ = assess_directive(row)
    assert assessed is None or assessed.kind != "knows"


def test_legacy_policy_does_not_inject_proof_and_bad_optional_metadata_keeps_direct_knows():
    old = DocumentInput("draft", "draft.md", DISPATCH + RECEIPT, "chapter", "main")
    outcome = _pipeline([old], [[core()]], policy=False)
    assert not any(row.kind == "knows" for row in outcome.directives)
    direct = DocumentInput("direct", "direct.md", f"{TIME}，周蔚得知{FACT}。", "chapter", "main")
    outcome = _pipeline([direct], [[{**core(), "acquisition_proof": {"receipt_quote": RECEIPT}}]])
    row, = [item for item in outcome.directives if item.kind == "knows"]
    assert row.knowledge_acquisition is None and eligible_for_deterministic_rules(row)


@pytest.mark.parametrize(("lower_time", "expected_issue"), [
    ("1026-06-17 09:40", False),
    ("1026-06-17 09:50", True),
])
def test_single_batched_call_compares_actual_acquisition_with_real_lower_bound(lower_time, expected_issue):
    bound = f"{lower_time}，直到此刻，周蔚都不知道{FACT}。"
    docs = [DocumentInput("history", "history.md", bound, "chapter", "main"),
            DocumentInput("draft", "draft.md", DISPATCH + RECEIPT, "chapter", "main")]
    lower = {
        **core(time=lower_time), "kind": "knowledge_constraint", "relation": "unknown_through",
        "basis": "explicit", "knowledge_scope": "whole_content", "relation_quote": bound,
    }
    result = _pipeline(docs, [[lower], [_candidate_with_quotes(DISPATCH, RECEIPT)]])
    row, = [item for item in result.directives if item.kind == "knows"]
    assert row.attrs["time"] == TIME and valid_knowledge_acquisition(row)
    result_issues = [item for item in result.issues if item.category.value == "knowledge_without_acquisition"]
    assert bool(result_issues) is expected_issue
    if expected_issue:
        issue, = result_issues
        assert issue.metadata["knowledge_basis"] == "constraint_v1"
        assert [item.text for item in issue.evidence] == [bound, DISPATCH + RECEIPT]
