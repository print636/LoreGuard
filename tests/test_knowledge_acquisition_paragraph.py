"""Offline replay of adjacent prose, frozen scope, and a sourced time comparison."""
from __future__ import annotations

import pytest

from app.chunking import chunk_document
from app.config import KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1, KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2
from app.knowledge_acquisition import bind_knowledge_acquisition, valid_knowledge_acquisition
from app.model_extractor import ModelEnhancedExtractor, RECORD_ADAPTER
from app.pipeline import DocumentInput
from app.semantic_quality import assess_directive
from tests.test_knowledge_acquisition import _pipeline

TIME = "1083-01-07 06:20"
FACT = "东仓停止发放干粮"
PERSON = "祝岚"
DISCLOSURE = f"{TIME}，档案员陈鹄当面告诉{PERSON}{FACT}。"
RECEIPT = f"{PERSON}听清了这条消息。"
TAIL = "她将登记簿收进木抽屉。"
LABELS = {"modality": "asserted", "source_scope": "narrator", "certainty": "certain"}


def _candidate(before=DISCLOSURE, after=RECEIPT, *, start=1, end=3, **attrs):
    return {
        **LABELS, "kind": "knows", "character": PERSON, "fact": FACT, "time": TIME,
        "source_line_start": start, "source_line_end": end,
        **attrs,
        "acquisition_proof": {"disclosure_quote": before, "receipt_quote": after},
    }


def _source(text, candidate, *, max_chars=2048):
    document = DocumentInput("p", "章稿.md", text, "chapter", "main")
    chunks = chunk_document(document, max_chars=max_chars)
    core = RECORD_ADAPTER.validate_python({k: v for k, v in candidate.items() if k != "acquisition_proof"})
    return ModelEnhancedExtractor._to_directive(document, chunks[0], core)


@pytest.mark.parametrize(("newline", "blank_line"), [("\n", True), ("\r\n", True), ("\n", False)])
def test_same_evidence_preserves_line_window_and_v1_only_accepts_single_line(newline, blank_line):
    lines = [DISCLOSURE, *([""] if blank_line else []), RECEIPT + TAIL]
    candidate = _candidate(end=len(lines))
    original = _source(newline.join(lines), candidate)
    old = bind_knowledge_acquisition(original, candidate["acquisition_proof"], policy=KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1)
    old_row, old_reason = assess_directive(old)
    assert old_row.kind == "tentative_fact" and old_reason == "unbound_knowledge_relation"

    rebound = bind_knowledge_acquisition(original, candidate["acquisition_proof"], policy=KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2)
    row, reason = assess_directive(rebound)
    assert reason is None and row.kind == "knows" and valid_knowledge_acquisition(row)
    assert row.evidence.text == "\n".join(lines) and row.evidence.line_end == len(lines)
    proof = row.knowledge_acquisition
    assert proof["schema_version"] == KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2
    assert row.evidence.text[slice(*proof["disclosure"])] == DISCLOSURE
    assert row.evidence.text[slice(*proof["receipt"])] == RECEIPT
    assert "knowledge_acquisition" not in row.model_dump(mode="json")
    changed = row.model_copy(update={"evidence": row.evidence.model_copy(update={"line_end": len(lines) + 1})})
    assert not valid_knowledge_acquisition(changed)


@pytest.mark.parametrize(("before", "separator", "after"), [
    (DISCLOSURE, "\n后来镜头转到下一场。\n", RECEIPT),
    (DISCLOSURE, "\n---\n", RECEIPT),
    (DISCLOSURE, "\n\n\n", RECEIPT),
    (DISCLOSURE, "\n\n", "过了一会儿祝岚才听清这条消息。"),
    (DISCLOSURE, "\n\n", "次日。祝岚听清了这条消息。"),
    (DISCLOSURE, "\n\n", "祝岚收到这条消息。"),  # not necessarily the earlier moment
    (DISCLOSURE, "\n\n", "祝岚没有听清这条消息。"),
    (DISCLOSURE, "\n\n", "陆昕听清了这条消息。"),
    (DISCLOSURE, "\n\n", "祝岚听清了开船的钟声。"),
    (DISCLOSURE, "\n\n", "祝岚声称听清了这条消息。"),
    (DISCLOSURE, "\n\n", "06:40，祝岚听清了这条消息。"),
    (DISCLOSURE.replace("当面", "正计划"), "\n\n", RECEIPT),
    (DISCLOSURE.replace("当面", "转述别人"), "\n\n", RECEIPT),
    (DISCLOSURE.replace("。", ""), "\n\n", RECEIPT),
])
def test_missing_immediacy_or_identity_cannot_borrow_a_nearby_paragraph(before, separator, after):
    body = before + separator + after
    candidate = _candidate(before, after, end=len(body.splitlines()))
    # For this explicit wrong-receiver example keep the intended character's
    # lexical mention in the disclosure, as a real ambiguous candidate would.
    original = _source(body, candidate)
    result = bind_knowledge_acquisition(original, candidate["acquisition_proof"], policy=KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2)
    assert not valid_knowledge_acquisition(result)


def test_anchor_must_be_complete_edge_of_passage_without_competing_candidate():
    for text in (
        "档案员已另行告诉值守员别的通知。" + DISCLOSURE + "\n\n" + RECEIPT,
        DISCLOSURE + "后来镜头转到另一边。\n\n" + RECEIPT,
        DISCLOSURE + "\n\n另一条消息先被送到她面前。" + RECEIPT,
        "# 场景更替。" + DISCLOSURE + "\n\n" + RECEIPT,
        DISCLOSURE + "\n\n" + RECEIPT + RECEIPT,
    ):
        candidate = _candidate()
        row = _source(text, candidate)
        assert not valid_knowledge_acquisition(bind_knowledge_acquisition(
            row, candidate["acquisition_proof"], policy=KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2,
        ))


def test_ordinary_immediate_receipt_is_valid_but_does_not_search_outside_range_or_chunk():
    immediate = f"{PERSON}当场收到了这条消息。"
    candidate = _candidate(after=immediate)
    source = DISCLOSURE + "\n\n" + immediate
    bound = _source(source, candidate)
    assert valid_knowledge_acquisition(bind_knowledge_acquisition(
        bound, candidate["acquisition_proof"], policy=KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2,
    ))
    outside_declared = _source(source, _candidate(after=immediate, end=1))
    assert not valid_knowledge_acquisition(bind_knowledge_acquisition(
        outside_declared, candidate["acquisition_proof"], policy=KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2,
    ))
    with pytest.raises(ValueError, match="证据行号越界"):
        _source(source, candidate, max_chars=len(DISCLOSURE))


def test_batched_v1_and_v2_rule_results_distinguish_exact_frozen_first_evidence():
    lower_time = "1083-01-07 09:10"
    lower = f"{lower_time}，直到此刻，{PERSON}仍不知道{FACT}。"
    history = DocumentInput("history", "旧章.md", lower, "chapter", "main")
    draft_text = DISCLOSURE + "\n\n" + RECEIPT + TAIL
    draft = DocumentInput("p", "章稿.md", draft_text, "chapter", "main")
    lower_wire = {
        **LABELS, "kind": "knowledge_constraint", "character": PERSON, "fact": FACT,
        "time": lower_time, "source_line_start": 1, "source_line_end": 1,
        "relation": "unknown_through", "basis": "explicit", "knowledge_scope": "whole_content",
        "relation_quote": lower,
    }
    for policy, expected in ((KNOWLEDGE_ACQUISITION_PROOF_POLICY_V1, False),
                             (KNOWLEDGE_ACQUISITION_PROOF_POLICY_V2, True)):
        result = _pipeline([history, draft], [[lower_wire], [_candidate()]], policy=policy)
        problems = [item for item in result.issues if item.category.value == "knowledge_without_acquisition"]
        actual = [row for row in result.directives if row.kind == "knows"]
        assert bool(problems) is expected and bool(actual) is expected
        if expected:
            issue, = problems
            assert issue.metadata["claim_time"] == TIME
            assert [(item.line_start, item.line_end, item.text) for item in issue.evidence] == [
                (1, 1, lower), (1, 3, draft_text),
            ]
            assert valid_knowledge_acquisition(actual[0])
