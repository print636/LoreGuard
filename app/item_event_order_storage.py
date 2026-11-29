"""Read-only journey certificates for a narrow, already admitted direct order.

The two real events and the explicit relation are verified independently, in
one short frozen context. These certificates never enter the story checker or
upgrade old reports.
"""
from __future__ import annotations

import hashlib
import re

from sqlalchemy import select

from .config import item_event_order_policy_enabled
from .db import AnalysisRunInputContextRow, AnalysisRunInputRow
from .narrative_relations import _digest, _point_matches, compare_time_points, relation_is_certain
from .semantic_quality import (
    FOLLOWUP_USE_ACTION_VERB_PATTERN, _ACTION_NEGATION, _HYPOTHETICAL_MARKERS,
    _UNCERTAIN_MARKERS, _UNREALIZED_ACTION_FRAME,
    document_context_has_noncanonical_frame, eligible_for_deterministic_rules,
)
from .semantic_state import supported_semantic_state


ITEM_EVENT_ORDER_REFS_KEY = "item_event_order_refs_v1"
ITEM_EVENT_ORDER_SCHEMA = "item-event-order-refs-v1"
_MAX_RELATIONS = 128
_MAX_QUOTE_CHARS = 600  # The existing model relation_quote contract.
_MAX_SOURCE_LINES = 17
_MAX_CONTEXT_CHARS = 1800
_TRANSITION = re.compile(r"(?m)^\s*(?:#{1,6}(?:\s|$)|(?:-{3,}|\*{3,}|_{3,})\s*$|>|```|~~~)")
# Supplement the existing semantic admission with one explicit narration form.
# These delimit a complete independent statement; they never nominate events.
_EXPLICIT_ORDER = re.compile(r"先(?P<earlier>[^。！？；\n]+?)(?:随后|然后|接着|，再|之后再)(?P<later>[^。！？；\n]+)[。！？]$")
_RECEIVE = re.compile(r"接过|接下|接到|收到|领到")
_USE = re.compile(FOLLOWUP_USE_ACTION_VERB_PATTERN)
_OBJECT_SWITCH = re.compile(r"另(?:一|外|有|拿|换)|别的|其他|其余|换(?:了|成)")
_OBJECT_LIST = re.compile(r"以及|和|与|或|、")
_DEICTIC_LABEL = re.compile(r"^(?:这|那|该|此|某|另|其|它|一)")


def _record_exact(run, record, directive):
    return (
        bool(record.id) and record.run_id == run.id and record.kind == directive.kind
        and record.attrs == directive.attrs and record.evidence == directive.evidence.model_dump()
    )


def _record_sha(record):
    return _digest({"kind": record.kind, "attrs": record.attrs, "evidence": record.evidence})


def _point_key(point):
    return point["document_id"], point["line_start"], point["line_end"], point["time"]


def _row_key(row):
    span = row.evidence
    return span.document_id, span.line_start, span.line_end, row.attrs.get("time")


def _event_kind(row):
    if row.kind == "uses":
        return "use"
    if row.kind == "item" and row.attrs.get("state_kind") == "transfer":
        return "transfer"
    return None


def _sourced_frozen(row, source, context, lines):
    span = row.evidence
    if (
        span.document_id != source.document_id or span.document_name != source.document_name
        or not 1 <= span.line_start <= span.line_end <= len(lines)
        or row.attrs.get("document_role") != context.document_role
        or row.attrs.get("story_scope") != context.story_scope
    ):
        return False
    text = "\n".join(lines[span.line_start - 1:span.line_end])
    return span.text in (text, text.strip()) and not document_context_has_noncanonical_frame(
        source.content, span.line_start, span.line_end,
    )


def _attested_object_labels(name, left, right):
    labels = {name} if not _DEICTIC_LABEL.search(name) else set()
    for row in (left, right):
        ref = row.semantic_state["refs"]["item"]
        alias = row.evidence.text[ref["start"]:ref["end"]].strip()
        if 2 <= len(alias) <= 40 and not (_DEICTIC_LABEL.search(alias) or re.search(r"[\s，,。！？；;]", alias)):
            labels.add(alias)
    return labels


def _statement_binds_pair(handover, use, names, actor, giver):
    receive = _RECEIVE.search(handover)
    if receive is None or handover[:receive.start()].strip(" ，,") not in {"", actor, "他", "她"}:
        return False
    held = handover[receive.end():].strip(" ，,").removeprefix("了")
    held = re.sub(rf"^{re.escape(giver)}(?:交来|递来|交给|转交给)(?:{re.escape(actor)}|他|她)?的", "", held)
    held = re.sub(r"^(?:这|那|该)(?:枚|把|张|件|个|块)", "", held)
    if held not in names:
        return False
    qualified_use = _USE.search(use)
    if qualified_use is None or use[:qualified_use.start()].strip(" ，,") not in {"", actor, "他", "她"}:
        return False
    affected = use[qualified_use.end():].strip().removeprefix("了")
    # A singular pronoun may refer to this sole adjacent object, not to a list or another tool.
    return any(affected.startswith(label) and not affected[len(label):].startswith("的") for label in names) or (
        affected.startswith("它") and not affected.startswith("它们") and not _OBJECT_LIST.search(handover)
    )


def _has_explicit_local_statement(scene, lines, left, right, order, *, first, last, names, actor, giver):
    """The bound local relation must agree with other statements in this window."""
    transfer_first = -1 if _event_kind(left) == "transfer" else 1
    statements = set()
    bound = False
    for i in range(first, last + 1):
        if any(row.evidence.line_start <= i <= row.evidence.line_end for row in (left, right)):
            continue
        for sentence in re.findall(r"[^。！？；\n]*[。！？；]", lines[i - 1]):
            match = _EXPLICIT_ORDER.search(sentence)
            if not match or sentence[:match.start()].strip() != actor or _OBJECT_SWITCH.search(sentence):
                continue
            earlier = match["earlier"]
            later = match["later"]
            for candidate, handover, use in ((transfer_first, earlier, later), (-transfer_first, later, earlier)):
                if _statement_binds_pair(handover, use, names, actor, giver):
                    statements.add(candidate)
                    if scene.line_start <= i <= scene.line_end and candidate == order:
                        bound = True
    return bound and statements == {order}

def item_event_order_receipt(*, run, record, relation, endpoints, source, context):
    """Validate one original two-point relation and build its exact pair receipt.

    The same calculation is repeated on the read path with physical item
    records whose independent semantic source proofs have already reverified.
    Bad or incomplete evidence is not a failure of ordinary extraction.
    """
    if not item_event_order_policy_enabled(run.batch_coverage):
        return None
    try:
        (left_record, left), (right_record, right) = endpoints
        if (
            context is None or context.input_id != source.id or source.run_id != run.id
            or context.document_role != "chapter" or not context.story_scope
            or relation.kind != "narrative_time_relation" or relation.attrs.get("relation") not in {"before", "after"}
            or relation.attrs.get("basis") != "explicit" or not relation_is_certain(relation)
            or not _record_exact(run, record, relation)
            or len({record.id, left_record.id, right_record.id}) != 3
            or {_event_kind(left), _event_kind(right)} != {"transfer", "use"}
        ):
            return None
        scene = relation.evidence
        proof = relation.narrative_relation
        if (
            scene.line_end - scene.line_start + 1 > _MAX_SOURCE_LINES
            or not 1 <= len(scene.text) <= _MAX_QUOTE_CHARS
            or proof["quote_sha256"] != _digest(scene.text)
        ):
            return None
        if hashlib.sha256(source.content.encode("utf-8")).hexdigest() != source.content_sha256:
            return None
        lines = source.content.splitlines()
        if not _sourced_frozen(relation, source, context, lines):
            return None
        lpoint, rpoint = proof["points"]
        for stored, row, point in ((left_record, left, lpoint), (right_record, right, rpoint)):
            if (
                not _record_exact(run, stored, row) or not _sourced_frozen(row, source, context, lines)
                or point["story_scope"] != context.story_scope or not _point_matches(point, row)
                or not supported_semantic_state(row) or not eligible_for_deterministic_rules(row)
            ):
                return None
        if not (left.evidence.line_end < right.evidence.line_start or right.evidence.line_end < left.evidence.line_start):
            return None
        # The relation can be a separate line. Keep the entire original span
        # through both events, so that selecting a shorter exact relation
        # quotation cannot remove a conditional, negation, or scene change.
        first = min(scene.line_start, left.evidence.line_start, right.evidence.line_start)
        last = max(scene.line_end, left.evidence.line_end, right.evidence.line_end)
        between = lines[first - 1:last]
        text = "\n".join(between)
        if (
            len(between) > _MAX_SOURCE_LINES or len(text) > _MAX_CONTEXT_CHARS or _TRANSITION.search(text)
            or document_context_has_noncanonical_frame(source.content, first, last)
            or any(marker.search(line) for line in between for marker in (
                _ACTION_NEGATION, _UNREALIZED_ACTION_FRAME, _HYPOTHETICAL_MARKERS, _UNCERTAIN_MARKERS,
            ))
        ):
            return None
        transfer, use = (left, right) if _event_kind(left) == "transfer" else (right, left)
        name = transfer.attrs.get("item")
        actor = transfer.attrs.get("owner")
        giver = transfer.attrs.get("transfer_from")
        if not all(isinstance(value, str) and value.strip() for value in (name, actor, giver)) or (
            name != use.attrs.get("item") or actor != use.attrs.get("user") or giver == actor
        ):
            return None
        # A direct relation must agree with both unambiguous quoted clocks. A
        # clock on its own is not a certificate and cannot release a barrier.
        absolute, _ = compare_time_points(left, right, [])
        order, refs = compare_time_points(left, right, [relation])
        if absolute not in {-1, 1} or order != absolute or refs != [scene] or not _has_explicit_local_statement(
            scene, lines, left, right, order, first=first, last=last,
            names=_attested_object_labels(name, left, right), actor=actor, giver=giver,
        ):
            return None
        return {
            "record_id": record.id, "record_sha256": _record_sha(record), "binding": proof,
            "source_input_id": source.id, "source_content_sha256": source.content_sha256,
            "endpoints": [
                {"record_id": stored.id, "record_sha256": _record_sha(stored),
                 "semantic_sha256": row.semantic_state["payload_sha256"]}
                for stored, row in endpoints
            ],
        }
    except (AttributeError, ValueError, TypeError, KeyError, IndexError):
        return None


def item_event_order_storage_payload(db, *, run, records, directives):
    if not item_event_order_policy_enabled(run.batch_coverage) or len(records) != len(directives):
        return None
    by_point = {}
    candidates = []
    for stored, row in zip(records, directives):
        if _event_kind(row) is not None and row.semantic_state is not None:
            by_point.setdefault(_row_key(row), []).append((stored, row))
        elif row.kind == "narrative_time_relation" and row.narrative_relation is not None:
            candidates.append((stored, row))
    if not candidates:
        return None
    sources = {row.document_id: row for row in db.scalars(select(AnalysisRunInputRow).where(
        AnalysisRunInputRow.run_id == run.id,
    )).all()}
    contexts = {}
    receipts = []
    for stored, row in candidates[:_MAX_RELATIONS]:
        try:
            source = sources[row.evidence.document_id]
            points = [by_point.get(_point_key(point), ()) for point in row.narrative_relation["points"]]
            if len(points) != 2 or any(len(point) != 1 for point in points):
                continue  # Never guess amongst different operations at the same source/time.
            if source.id not in contexts:
                contexts[source.id] = db.get(AnalysisRunInputContextRow, source.id)
            receipt = item_event_order_receipt(
                run=run, record=stored, relation=row, endpoints=[point[0] for point in points],
                source=source, context=contexts[source.id],
            )
            if receipt is not None:
                receipts.append(receipt)
        except (AttributeError, TypeError, KeyError, ValueError, IndexError):
            continue
    if not receipts:
        return None
    payload = {"schema_version": ITEM_EVENT_ORDER_SCHEMA, "receipts": receipts}
    return {**payload, "payload_sha256": _digest(payload)}
