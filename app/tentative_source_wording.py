"""Read-only wording for a narrow class of saved, still-tentative facts."""
from __future__ import annotations

import re

from sqlalchemy import func, select

from .db import AnalysisDiagnosticRow, AnalysisRunInputContextRow, AnalysisRunInputRow
from .domain import ParsedDirective, SourceScope
from .semantic_quality import (
    _HYPOTHETICAL_MARKERS, _QUESTION_MARKERS, _RHETORICAL_MARKERS, _UNCERTAIN_MARKERS,
    _source_scope, document_context_has_noncanonical_frame,
)
from .semantic_state import SEMANTIC_STATE_REFS_KEY, SEMANTIC_STATE_SCHEMA, digest
from .semantic_state_storage import _build_semantic_state_receipt


TENTATIVE_SOURCE_WORDING_REFS_KEY = "tentative_source_wording_refs_v1"
_SCHEMA = "tentative-source-wording-v1"
_LIMIT = 24
_MAX_SOURCE_CHARS = 100_000
_WORDING = "不需要"
_SENTENCE_END = re.compile(r"[。！？!?；;]")
_CONTINUATION = re.compile(r"它(?:用来|用于)[^，,。！？!?；;：:]{1,120}[，,]\s*")
_TOPIC_CONTINUATION = re.compile(r"(?:其|两端)[^，,。！？!?；;：:]{1,100}")
_QUOTE_PAIR = {"“": "”", "‘": "’", "「": "」", "『": "』", '"': '"'}
_QUOTES = re.compile(r"[“”‘’\"「」『』]")
_SCOPE_VETO = re.compile(
    r"(?:除非|只要|一旦|前提是|在[^，。；]{0,32}(?:条件下|时才))|"
    r"声称|宣称|说过|说道|写道|口述|转述|据说|据称|传说|提到|告诉"
)


def _envelope(rows: list[dict], schema: str) -> dict:
    payload = {"schema_version": schema, "receipts": rows}
    return {**payload, "payload_sha256": digest(payload)}


def _receipt_index(envelope: object, schema: str, *, limit: int) -> dict:
    if (not isinstance(envelope, dict) or set(envelope) != {"schema_version", "receipts", "payload_sha256"}
            or envelope["schema_version"] != schema or not isinstance(rows := envelope["receipts"], list)
            or len(rows) > limit or any(not isinstance(row, dict) or not isinstance(row.get("record_id"), str)
                                       for row in rows) or _envelope(rows, schema) != envelope):
        return {}
    index = {row["record_id"]: row for row in rows}
    return index if len(index) == len(rows) else {}


def _uniquely_at(text: str, quote: str, offset: int) -> bool:
    return bool(quote and text.find(quote) == offset and text.find(quote, offset + 1) < 0)


def _quoted_line_starts(lines: list[str]) -> list[bool]:
    """Carry open dialogue delimiters through the exact frozen source."""
    stack, result = [], []
    for line in lines:
        result.append(bool(stack))
        for match in _QUOTES.finditer(line):
            token = match[0]
            if stack and stack[-1] == token:
                stack.pop()
            elif token in _QUOTE_PAIR:
                stack.append(_QUOTE_PAIR[token])
    return result


def _source_wording(candidate: ParsedDirective) -> str | None:
    """The bound wording is a quote, not proof that the proposition is true."""
    binding, evidence = candidate.semantic_state, candidate.evidence
    text = evidence.text
    if (candidate.kind != "tentative_fact" or candidate.attrs.get("document_role") != "canon"
            or candidate.attrs.get("modality") in {"hypothetical", "reported", "interrogative", "conditional_rule"}
            or evidence.line_start != evidence.line_end or len(text) > 1600 or _QUOTES.search(text)
            or binding["kind"] != "fact" or binding["relation"] != "supported"
            or binding["actuality"] != "negated" or binding["basis"] != "explicit"
            or binding["roles"].get("subject") != "same" or binding["roles"].get("value") != "same"
            or binding["roles"].get("predicate") not in {"same", "equivalent"}):
        return None
    refs = binding["refs"]
    pr, sr, vr, whole = (refs[key] for key in ("predicate", "subject", "value", "proposition"))
    p, pe, v, ve, s, se = pr["start"], pr["end"], vr["start"], vr["end"], sr["start"], sr["end"]
    wording, subject, value = text[p:pe], text[s:se], text[v:ve]
    if (wording != _WORDING or subject != candidate.attrs.get("subject") or value != candidate.attrs.get("value")
            or not whole["start"] <= p < pe <= v < ve <= whole["end"] or text[pe:v].strip()
            or not _uniquely_at(text, wording, p) or not _uniquely_at(text, subject, s)
            or not _uniquely_at(text, text[whole["start"]:whole["end"]], whole["start"])
            or re.search(r"[，,。！？!?；;：:不未无没非]", value)):
        return None

    # Verify the complete original sentence around the two roles, rather than
    # treating the model's substring as an independent assertion.
    prior = list(_SENTENCE_END.finditer(text, 0, p))
    start = prior[-1].end() if prior else 0
    stop = _SENTENCE_END.search(text, p)
    end = stop.start() if stop else len(text)
    if (stop is not None and stop.group() != "。") or end < ve or text[ve:end].strip():
        return None
    head = text[start:p].strip()
    supported_start = start
    if not (head == subject and start <= s < se <= p):
        # Limited same-line discourse continuation: an immediately preceding
        # topic definition, explicitly resumed by 它, with no topic shift.
        if not (prior and prior[-1].group() == "。" and _CONTINUATION.fullmatch(head)):
            return None
        supported_start = prior[-2].end() if len(prior) > 1 else 0
        premise = text[supported_start:start - 1].strip()
        pieces = re.split(r"[，,]", premise)
        if (not supported_start <= s < se < start or not pieces[0].startswith((subject + "是", subject + "为"))
                or len(pieces) > 2 or (len(pieces) == 2 and not _TOPIC_CONTINUATION.fullmatch(pieces[1].strip()))):
            return None
    scoped = text[supported_start:end + (stop is not None)]
    if (any(check.search(scoped) for check in (_SCOPE_VETO, _HYPOTHETICAL_MARKERS, _QUESTION_MARKERS,
                                               _RHETORICAL_MARKERS, _UNCERTAIN_MARKERS))
            or _source_scope(scoped, candidate) != SourceScope.narrator):
        return None
    return wording


def _verify(db, run, pairs):
    """Bind only selected saved rows to this run's exact immutable inputs."""
    from .report_evidence_preview import EvidencePreviewUnavailable, _reference, _verified_lines

    source_ids = {state["source_input_id"] for _, state, _ in pairs
                  if isinstance(state.get("source_input_id"), str)}
    if not source_ids:
        return
    sources = {source.id: (source, context) for source, context in db.execute(
        select(AnalysisRunInputRow, AnalysisRunInputContextRow).join(
            AnalysisRunInputContextRow, AnalysisRunInputContextRow.input_id == AnalysisRunInputRow.id,
        ).where(AnalysisRunInputRow.run_id == run.id, AnalysisRunInputRow.id.in_(source_ids),
                AnalysisRunInputContextRow.document_role == "canon",
                func.length(AnalysisRunInputRow.content) <= _MAX_SOURCE_CHARS)
    )}
    cache, quote_starts = {}, {}
    for row, state, version in pairs:
        try:
            source, context = sources[state["source_input_id"]]
            if version is not None and source.document_version != version:
                continue
            reference = _reference(row.evidence)
            lines = _verified_lines(source, reference, cache=cache)
            line = reference["line_start"]
            if source.id not in quote_starts:
                quote_starts[source.id] = _quoted_line_starts(lines)
            if quote_starts[source.id][line - 1]:
                continue
            before = lines[max(0, line - 3):line - 1]
            # Keep nearby source headings, but do not borrow a negation from
            # a neighbouring line or expose any neighbouring line to the UI.
            if document_context_has_noncanonical_frame("\n".join([*before, reference["text"]]),
                                                        len(before) + 1, len(before) + 1):
                continue
            candidate = ParsedDirective(kind=row.kind, attrs=row.attrs, evidence=reference,
                                        semantic_state=state["binding"])
            if _build_semantic_state_receipt(run=run, record=row, directive=candidate, source=source,
                                             context=context, verified_source_lines=lines) != state:
                continue
            if wording := _source_wording(candidate):
                yield row.id, {"text": wording, "document_version": source.document_version}
        except (EvidencePreviewUnavailable, ValueError, TypeError, KeyError, AttributeError, IndexError):
            continue


def tentative_source_wording_storage_payload(db, *, run, records, state_refs):
    """Mark only eligible records on their original successful save path."""
    if not state_refs:
        return None
    states = {row["record_id"]: row for row in state_refs["receipts"]}
    pairs = []
    for row in records:
        if row.kind == "tentative_fact" and row.attrs.get("document_role") == "canon" and row.id in states:
            state = states[row.id]
            proof = state["binding"]
            if proof["kind"] != "fact" or proof["actuality"] != "negated":
                continue
            pairs.append((row, state, None))
            if len(pairs) == _LIMIT:
                break
    marks = [{"record_id": rid, "document_version": info["document_version"],
              "semantic_receipt_sha256": digest(states[rid])} for rid, info in _verify(db, run, pairs)]
    return _envelope(marks, _SCHEMA) if marks else None


def project_tentative_source_wording(db, run, records):
    """Project exact v+wording from new marked rows only; never backfill."""
    if run.status != "completed" or not any(row.kind == "tentative_fact" for row in records):
        return {}
    diagnostic = db.get(AnalysisDiagnosticRow, run.id)
    if diagnostic is None or not isinstance(diagnostic.payload, dict):
        return {}
    marks = _receipt_index(diagnostic.payload.get(TENTATIVE_SOURCE_WORDING_REFS_KEY), _SCHEMA, limit=_LIMIT)
    if not marks:
        return {}
    states = _receipt_index(diagnostic.payload.get(SEMANTIC_STATE_REFS_KEY), SEMANTIC_STATE_SCHEMA, limit=100_000)
    pairs = []
    for row in records:
        mark, state = marks.get(row.id), states.get(row.id)
        if (row.kind == "tentative_fact" and mark and state
                and set(mark) == {"record_id", "document_version", "semantic_receipt_sha256"}
                and type(mark["document_version"]) is int and mark["document_version"] >= 1
                and mark["semantic_receipt_sha256"] == digest(state)):
            pairs.append((row, state, mark["document_version"]))
    return dict(_verify(db, run, pairs))
