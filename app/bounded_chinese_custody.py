"""Source-bound Chinese dates for one explicit bounded custody comparison."""
from __future__ import annotations

import re
from collections.abc import Mapping

from .domain import ParsedDirective
from .narrative_relations import SourceBoundTimePoint


_RANGE = re.compile(r"从[ \t]*(.+?)[ \t]*(?:至|到)[ \t]*(.+)")
_SENTENCE_END = re.compile(r"[。！？!?；;｡]")
_NEXT_CLAUSE = re.compile(r"[，,、。！？!?；;｡]")
_ADDITIONAL_TIME = re.compile(r"(?<![0-9])[0-9]{1,2}:[0-9]{2}|[零一二两三四五六七八九十0-9]+(?:点钟|时[零一二两三四五六七八九十0-9]+分)")
_TIME_FRAME = re.compile(r"届时|若是|若有|才会|计划|拟于|将于|会在|打算|预定|承诺|随后|后来|次日|翌日|隔天|此前|之后|以后|以前")
# A named actor can precede an inline condition ("某人如果使用...").
# The shared semantic marker intentionally expects a punctuation boundary;
# this stricter check applies only when adding the new calendar proof.
_INLINE_CONDITIONAL = re.compile(r"如果|假如|倘若|若|假设|设想|要是|就会|则会|才会")
_ACTION_OBLIGATION = re.compile(r"必须|不得|禁止|一律|只能")
_CUSTODY_PREDICATE = re.compile(r"(?:封闭保管|保管|看管|持有)(?!员|室|区|处|权|人)")
_CUSTODY_ASSERTED_LINK = re.compile(r"[ \t]*(?:(?:始终|持续|一直|全程|仍然|仍|继续|亲自|单独|确实|妥善)[ \t]*)*")
_CUSTODY_PASSIVE_PREFIX = re.compile(
    r"(?P<subject>.+?)[ \t]*(?:始终|持续|一直|全程)[ \t]*(?:由|被)[ \t]*"
)
_CUSTODY_NOUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9·_-]{2,64}")
_CUSTODY_SHORT_NOUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]{3,8}")
_SAME_ITEM_USE_CONTINUATION = re.compile(r"[ \t]*(?:并)?用它(?!们|的)")
_CUSTODY_RECORD_HEADER = re.compile(r"(?:同一份)?(?:登记簿|值守簿|交接簿)(?:另|又|还)?(?:注明|载明|记载|确认|显示)[：:]")
_RETAINED_CUSTODY_CONTINUATION = re.compile(
    r"(?:在此期间|期间|这段时间内)[ \t]*(?:没有|未曾|从未|未)"
    r"(?:(?:交给|转交给|移交给)(?:任何人|其他人|他人)|(?:办理)?(?:交接|转交|移交))"
)
_QUOTE_PAIRS = {"“": "”", "‘": "’", "「": "」", "『": "』", "＂": "＂", '"': '"', "'": "'", "`": "`"}
_QUOTE_CLOSE = frozenset(_QUOTE_PAIRS.values())


def _chinese_point(text):
    # Reuse the strict existing Chinese calendar/date grammar, not its ISO
    # alternative. Admission below, not the calendar parser, binds the point.
    from .rules import _CHINESE_ABSOLUTE_TIME, _event_precise_timestamp

    return _event_precise_timestamp(text) if _CHINESE_ABSOLUTE_TIME.fullmatch(text) else None


def _narrative_lines(content: str) -> tuple[str | None, ...]:
    """Find unquoted physical lines once; never reconstruct or strip quotes."""
    quote_stack: list[str] = []
    uncertain = False
    fenced = False
    result = []
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            fenced = not fenced
            result.append(None)
            continue
        if fenced or stripped.startswith(">"):
            result.append(None)
            continue
        safe_entry = not uncertain and not quote_stack
        for char in line:
            if char not in _QUOTE_PAIRS and char not in _QUOTE_CLOSE:
                continue
            if quote_stack and quote_stack[-1] == char:
                quote_stack.pop()
            elif char in _QUOTE_PAIRS:
                quote_stack.append(_QUOTE_PAIRS[char])
            else:
                uncertain = True  # unmatched closing quote: do not guess context
        result.append(stripped if safe_entry and not uncertain and not quote_stack else None)
    return tuple(result)


def _quote_ranges(line: str):
    stack: list[tuple[int, str]] = []
    for index, char in enumerate(line):
        if stack and stack[-1][1] == char:
            start, _ = stack.pop()
            yield start, index + 1
        elif char in _QUOTE_PAIRS:
            stack.append((index, _QUOTE_PAIRS[char]))


def _custody_noun(text: str) -> str | None:
    if len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
        text = text[1:-1]
    return text if _CUSTODY_NOUN.fullmatch(text) else None


def _closed_custody_tail(line, head_end, action_end, item) -> bool:
    """After the verb, allow only its exact bound object, if not preposed."""
    if item["end"] <= head_end:
        return not line[head_end:action_end].strip()
    if not head_end <= item["start"] < item["end"] <= action_end:
        return False
    before = line[head_end:item["start"]].strip()
    after = line[item["end"]:action_end].strip()
    if before or after:
        # The binding may point inside a complete object-label quotation.
        if _QUOTE_PAIRS.get(before) != after:
            return False
    return _custody_noun(line[item["start"]:item["end"]]) is not None


def _asserted_custody_predicate(line, action_start, action_end, proposition, owner, item, item_name) -> bool:
    """Admit an affirmative subject shape; absence of a negator is not proof."""
    heads = [
        match
        for match in _CUSTODY_PREDICATE.finditer(
            line, max(action_start, proposition["start"]), min(action_end, proposition["end"])
        )
        if all(match.end() <= ref["start"] or ref["end"] <= match.start() for ref in (owner, item))
    ]
    if (len(heads) != 1 or heads[0].start() < owner["end"]
            or not _CUSTODY_ASSERTED_LINK.fullmatch(line[owner["end"]:heads[0].start()])
            or not _closed_custody_tail(line, heads[0].end(), action_end, item)):
        # Do not interpret an unrecognized link between the already bound
        # owner and custody verb, or an unrecognized verb tail, as affirmative.
        return False

    before_owner = line[action_start:owner["start"]]
    if not before_owner.strip():
        return True  # Active: the already bound owner starts this clause.

    passive = _CUSTODY_PASSIVE_PREFIX.fullmatch(before_owner)
    if passive is None:
        return False
    written = passive["subject"]
    subject = _custody_noun(written)
    actual_item = _custody_noun(line[item["start"]:item["end"]])
    if subject is None or actual_item is None or actual_item != item_name:
        return False
    if item["start"] < action_start:
        # Time anchoring only: the prior complete item has already been
        # bound. A short literal tail in this exact subject slot neither
        # changes that identity nor becomes a general alias.
        return subject == actual_item or (
            _CUSTODY_SHORT_NOUN.fullmatch(subject) is not None
            and len(subject) < len(actual_item) and actual_item.endswith(subject)
        )
    start, end = (action_start + index for index in passive.span("subject"))
    bounds = {(start, end)}
    if written != subject:
        bounds.add((start + 1, end - 1))
    return subject == actual_item and (item["start"], item["end"]) in bounds


class ChineseCustodySourceProof:
    """Decode only explicitly dated same-clause statements from frozen inputs."""

    def __init__(self, frozen_sources: Mapping[str, str]) -> None:
        self._sources = frozen_sources
        self._lines: dict[str, tuple[str | None, ...]] = {}
        self._intervals: dict[int, tuple[SourceBoundTimePoint, SourceBoundTimePoint] | None] = {}
        self._uses: dict[int, SourceBoundTimePoint | None] = {}

    def _line(self, row: ParsedDirective) -> str | None:
        span = row.evidence
        if row.noncanonical_frame or span.line_start != span.line_end or span.line_start < 1:
            return None
        if span.document_id not in self._lines:
            source = self._sources.get(span.document_id)
            self._lines[span.document_id] = _narrative_lines(source) if isinstance(source, str) else ()
        lines = self._lines[span.document_id]
        if span.line_start > len(lines) or lines[span.line_start - 1] != span.text:
            return None
        return span.text

    @staticmethod
    def _first_action_clause(row: ParsedDirective, line: str, *, state: bool) -> bool:
        from .semantic_quality import (
            _HYPOTHETICAL_MARKERS,
            _QUESTION_MARKERS,
            _UNCERTAIN_MARKERS,
            _source_scope,
            evidence_presents_unrealized_action,
        )

        if row.attrs.get("source_scope") != "narrator" or row.attrs.get("modality") != "asserted":
            return False

        refs = row.semantic_state["refs"]
        dateline = refs["time"]
        start, end = dateline["start"], dateline["end"]
        sentence_start = 0
        for match in _SENTENCE_END.finditer(line, 0, start):
            sentence_start = match.end()
        sentence_end_match = _SENTENCE_END.search(line, end)
        sentence_end = sentence_end_match.start() if sentence_end_match is not None else len(line)
        prefix = line[sentence_start:start].strip()
        if prefix not in ({""} if state else {"", "在", "于"}) and not (
            state and _CUSTODY_RECORD_HEADER.fullmatch(prefix)
        ):
            return False
        if any(pattern.search(line[sentence_start:sentence_end]) for pattern in (
            _HYPOTHETICAL_MARKERS, _INLINE_CONDITIONAL, _QUESTION_MARKERS, _UNCERTAIN_MARKERS,
        )):
            return False
        if _source_scope(line[sentence_start:sentence_end], row).value != "narrator":
            return False
        # A leading date delimits the first subject and object. A separately
        # named actor after a comma cannot borrow them or their date.
        separator = re.match(r"[ \t]*[，,：:][ \t]*", line[end:sentence_end])
        if separator is None:
            return False
        action_start = end + separator.end()
        next_clause = _NEXT_CLAUSE.search(line, action_start)
        action_end = next_clause.start() if next_clause is not None else len(line)
        proposition = refs["proposition"]
        actor = refs["owner" if state else "user"]
        item = refs["item"]

        def is_local(ref):
            return (action_start <= ref["start"] < ref["end"] <= action_end
                    and proposition["start"] <= ref["start"] < ref["end"] <= proposition["end"])

        if not is_local(actor):
            return False
        if not is_local(item):
            # Reuse the already admitted item's preceding-sentence anchor.
            # No new item/alias matching is done here. The preceding sentence
            # supplies neither the date nor the custodian.
            earlier_end = sentence_start - 1
            earlier_start = 0
            for match in _SENTENCE_END.finditer(line, 0, max(0, earlier_end)):
                earlier_start = match.end()
            if not (state and earlier_start <= item["start"] < item["end"] <= earlier_end):
                return False
        if state and not _asserted_custody_predicate(
            line, action_start, action_end, proposition, actor, item, row.attrs.get("item")
        ):
            return False
        permitted_end = action_end
        if (action_end < len(line) and line[action_end] in "，,"
                and proposition["end"] > action_end):
            if state:
                # A bounded "期间没有交给任何人" can complete the same
                # custody proposition; that is not a second dated event.
                next_clause = _NEXT_CLAUSE.search(line, action_end + 1, sentence_end)
                constraint_end = next_clause.start() if next_clause is not None else sentence_end
                if _RETAINED_CUSTODY_CONTINUATION.fullmatch(line[action_end + 1:constraint_end].strip()):
                    permitted_end = constraint_end
            else:
                # An explicitly subjectless continuation may finish this same
                # action, e.g. "...取出校准片，用它校准...". Never inherit the
                # date into a newly named person's or another item's action.
                continuation = _SAME_ITEM_USE_CONTINUATION.match(line, action_end + 1, sentence_end)
                if continuation is not None:
                    continuation_end = _NEXT_CLAUSE.search(line, continuation.end(), sentence_end)
                    permitted_end = continuation_end.start() if continuation_end is not None else sentence_end
        permitted_end += (
            1 if permitted_end < len(line) and _SENTENCE_END.fullmatch(line[permitted_end]) else 0
        )
        for quote_start, quote_end in _quote_ranges(line):
            overlaps_claim = quote_start < permitted_end and quote_end > sentence_start
            overlaps_item = quote_start < item["end"] and quote_end > item["start"]
            if (overlaps_claim or overlaps_item) and (item["start"], item["end"]) not in {
                (quote_start, quote_end), (quote_start + 1, quote_end - 1),
            }:
                return False
        return bool(
            sentence_start <= proposition["start"] < proposition["end"] <= permitted_end
            and not _ACTION_OBLIGATION.search(line[action_start:action_end])
            and (state or not evidence_presents_unrealized_action(row))
            and not _TIME_FRAME.search(line[sentence_start:permitted_end])
            and not _ADDITIONAL_TIME.search(line[dateline["end"]:sentence_end])
        )

    def _read_interval(self, row: ParsedDirective) -> tuple[SourceBoundTimePoint, SourceBoundTimePoint] | None:
        from .semantic_state import supported_semantic_state

        match = _RANGE.fullmatch(row.attrs.get("time", ""))
        if match is None or row.kind != "item" or row.attrs.get("state_kind") != "retained_custody" \
                or row.attrs.get("retention_scope") != "bounded" or not supported_semantic_state(row):
            return None
        start_text, through_text = (token.strip() for token in match.groups())
        start, through = _chinese_point(start_text), _chinese_point(through_text)
        if start is None or through is None or start > through or row.attrs.get("through_time") != through_text:
            return None
        line = self._line(row)
        refs = row.semantic_state["refs"]
        time_ref, end_ref = refs["time"], refs["through_time"]
        if (line is None or line[time_ref["start"]:time_ref["end"]] != row.attrs["time"]
                or line[end_ref["start"]:end_ref["end"]] != through_text
                or end_ref["end"] != time_ref["end"]
                or not self._first_action_clause(row, line, state=True)):
            return None
        token_start = time_ref["start"] + row.attrs["time"].index(start_text)
        return (
            SourceBoundTimePoint(start, row, token_start, token_start + len(start_text)),
            SourceBoundTimePoint(through, row, end_ref["start"], end_ref["end"]),
        )

    def _read_use(self, row: ParsedDirective) -> SourceBoundTimePoint | None:
        from .semantic_state import supported_semantic_state

        raw = row.attrs.get("time", "")
        point = _chinese_point(raw)
        if row.kind != "uses" or point is None or not supported_semantic_state(row):
            return None
        line = self._line(row)
        when = row.semantic_state["refs"]["time"]
        if (line is None or line[when["start"]:when["end"]] != raw
                or not self._first_action_clause(row, line, state=False)):
            return None
        return SourceBoundTimePoint(point, row, when["start"], when["end"])

    def pair(self, state: ParsedDirective, observation: ParsedDirective):
        if observation.kind != "uses":
            return None
        if id(state) not in self._intervals:
            self._intervals[id(state)] = self._read_interval(state)
        interval = self._intervals[id(state)]
        if interval is None:
            return None
        if id(observation) not in self._uses:
            self._uses[id(observation)] = self._read_use(observation)
        action = self._uses[id(observation)]
        if action is None:
            return None
        return (*interval, action)
