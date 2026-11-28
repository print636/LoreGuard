"""Source-bound admission for one narrated report and its actual reception."""
from __future__ import annotations

from datetime import datetime
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .domain import ParsedDirective
from .narrative_relations import _digest


class KnowledgeAcquisitionProofIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    disclosure_quote: str = Field(min_length=1, max_length=600)
    receipt_quote: str = Field(min_length=1, max_length=320)


KNOWLEDGE_ACQUISITION_PROOF_INSTRUCTIONS = """

【同一段的实际获知来源 knowledge-acquisition-proof-v1】
普通 knows 原字段不变。若同一物理行含相邻两句不带引号的直接叙述：
前句给唯一逐字绝对时刻、某人明确把完整信息告诉了目标人物，
后句同一人物明确听清、听明白或收到这同一内容，支持实际接收，可附
acquisition_proof: {disclosure_quote:前句完整逐字原文, receipt_quote:后句完整逐字原文}。
character 是实际接收者，fact 是前句完整逐字信息，time 是前句确切原时间。
后句可以用紧邻而无歧义的“这个安排”等承接前句，不必复写信息。
报一行完整来源；不改正文或补时间，不只取含关键词的半句话。仅告知、计划、声称、
引述、另一人物、接收其他信息、此前已知下的重复说明或指代不清，不加该证书。
这是一次有来源的知悉，不支持“第一次知道”。无足够依据省略该可选字段。
"""

_SENTENCE = re.compile(r"[^。；;！？!?]+(?:[。；;！？!?]|$)")
_ABSOLUTE_TIME = re.compile(r"(?<![0-9])\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?![0-9:])")
_CLOCK = re.compile(r"(?<![0-9])\d{1,2}:\d{2}(?::\d{2})?(?![0-9:])")
_UNSAFE_PUNCTUATION = re.compile(r'''["'“”‘’：！？?!（）()【】\[\]]''')
_UNSAFE_FRAME = re.compile(
    r"声称|自称|宣称|转述|据称|听说|传闻|重复|再次|早已|早就|原先|以前就|事先|早在|本来就"
)
_UNSAFE_MESSAGE = re.compile(r"[\r\n，,、]|以及|并且|除此之外|另一(?:件|条|项)|或者")
# The subject slot may hold a name or title, but cannot absorb another
# speech verb, future commitment, performance or an unverified intermediary.
_SENDER_FRAME = re.compile(
    r"拒绝|否认|阻止|企图|想要|希望|决定|准备|要求|建议|"
    r"假装|佯装|装作|梦见|设想|承诺|许诺|保证|发誓|"
    r"让|请求|委托|指派|派遣|派人|托人|叫人|告诉|告知|"
    r"一直|此前|本来|之后|随后|过了|(?:将|会|要)$"
)
# These are closed action roles, not an evidence-level keyword search. The
# message and recipient must fill different, whole grammatical slots.
_DISCLOSURE = r"(?:当面|亲口)?(?:告诉|告知)(?:了)?"
_RECEPTION = r"(?:当场)?(?:听清|听明白|收到)(?:了)?"
_ADJACENT_REFERENT = (
    r"(?:这个|这项|该)(?:安排|消息|信息|通知|内容)"
    r"|(?:这条|该条)(?:消息|信息|通知)|这件事|这番话|这段话|此事"
)
_SCHEMA = "knowledge-acquisition-proof-v1"


def _claim(row: ParsedDirective) -> dict:
    attrs = row.attrs
    return {
        "kind": row.kind,
        "attrs": {key: attrs.get(key) for key in (
            "character", "fact", "time", "document_role", "story_scope",
            "modality", "source_scope", "certainty",
        )},
        "evidence": row.evidence.model_dump(mode="json"),
    }


def _units(text: str) -> list[tuple[int, int, str]]:
    result = []
    for match in _SENTENCE.finditer(text):
        unit = match[0].strip()
        if not unit:
            continue
        start = match.start() + (len(match[0]) - len(match[0].lstrip()))
        result.append((start, start + len(unit), unit))
    return result


def _anchor_matches(anchor: str, unit: str) -> bool:
    # Including the actual terminal punctuation is preferred; the complete
    # unit, never an arbitrary substring, is still required without it.
    return anchor == unit or unit.endswith(("。", "；", ";")) and anchor == unit[:-1]


def _bind(row: ParsedDirective, raw_proof: object) -> dict | None:
    from .semantic_quality import (
        _ACTION_NEGATION, _HYPOTHETICAL_MARKERS, _QUESTION_MARKERS,
        _UNCERTAIN_MARKERS, _UNREALIZED_ACTION_FRAME, _source_scope,
        has_unrealized_heading_frame,
    )

    try:
        candidate = KnowledgeAcquisitionProofIn.model_validate(raw_proof)
    except ValidationError:
        return None
    attributes = row.attrs
    source = row.evidence
    text = source.text
    if (
        row.kind != "knows" or row.noncanonical_frame or len(text) > 960
        or source.line_start != source.line_end or len(text.splitlines()) != 1
        or attributes.get("modality") != "asserted"
        or attributes.get("source_scope") != "narrator"
        or attributes.get("certainty") != "certain"
        or _source_scope(text, row).value != "narrator"
        or _UNSAFE_PUNCTUATION.search(text)
        or _UNSAFE_FRAME.search(text)
        or has_unrealized_heading_frame(text)
        or any(pattern.search(text) for pattern in (
            _HYPOTHETICAL_MARKERS, _QUESTION_MARKERS, _UNCERTAIN_MARKERS,
        ))
    ):
        return None
    person = attributes.get("character", "")
    fact = attributes.get("fact", "")
    time = attributes.get("time", "")
    if (
        not re.fullmatch(r"\w{1,32}", person)
        or not 2 <= len(fact) <= 160 or fact != fact.strip()
        or _UNSAFE_MESSAGE.search(fact)
        or not _ABSOLUTE_TIME.fullmatch(time)
        or _ABSOLUTE_TIME.findall(text) != [time]
        or len(_CLOCK.findall(text)) != 1
    ):
        return None
    try:
        datetime.fromisoformat(time)
    except ValueError:
        return None

    units = _units(text)
    pairs = [
        (before, after) for before, after in zip(units, units[1:])
        if _anchor_matches(candidate.disclosure_quote, before[2])
        and _anchor_matches(candidate.receipt_quote, after[2])
    ]
    if len(pairs) != 1:
        return None
    disclosure, receipt = pairs[0]
    if text.count(candidate.disclosure_quote) != 1 or text.count(candidate.receipt_quote) != 1:
        return None
    if not disclosure[2].endswith(("。", "；", ";")):
        return None
    if re.search(r"[^ \t]", text[disclosure[1]:receipt[0]]):
        return None

    declaration = re.fullmatch(
        rf"{re.escape(time)}\s*[,，]\s*(?P<sender>[^\W\d_]{{1,24}}?)"
        rf"(?P<action>{_DISCLOSURE}){re.escape(person)}{re.escape(fact)}",
        disclosure[2][:-1],
    )
    intake = re.fullmatch(
        rf"{re.escape(person)}(?P<action>{_RECEPTION})"
        rf"(?:{re.escape(fact)}|{_ADJACENT_REFERENT})",
        receipt[2].rstrip("。；;"),
    )
    if (
        declaration is None or intake is None
        or person in declaration["sender"]
        or any(pattern.search(declaration["sender"]) for pattern in (
            _ACTION_NEGATION, _UNREALIZED_ACTION_FRAME,
        ))
        or _SENDER_FRAME.search(declaration["sender"])
    ):
        return None
    # Different senders or topics inside these two clauses are not interchangeable:
    # matching the entire local statement rejects name/content prefixes.
    return {
        "schema_version": _SCHEMA,
        "claim_sha256": _digest(_claim(row)),
        "disclosure": [disclosure[0], disclosure[1]],
        "receipt": [receipt[0], receipt[1]],
    }


def bind_knowledge_acquisition(row: ParsedDirective, raw_proof: object) -> ParsedDirective:
    """Attach an in-memory proof; invalid optional metadata cannot replace old checks."""
    proof = _bind(row, raw_proof)
    if proof is None:
        return row
    return row.model_copy(update={"knowledge_acquisition": {**proof, "proof_sha256": _digest(proof)}})


def valid_knowledge_acquisition(row: ParsedDirective) -> bool:
    proof = row.knowledge_acquisition
    if not isinstance(proof, dict) or proof.get("schema_version") != _SCHEMA:
        return False
    if row.kind != "knows" or proof.get("claim_sha256") != _digest(_claim(row)):
        return False
    return proof.get("proof_sha256") == _digest({k: v for k, v in proof.items() if k != "proof_sha256"})
