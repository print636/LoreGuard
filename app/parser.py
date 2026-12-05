from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field

from .domain import EvidenceSpan, ParsedDirective
from .natural import extract_natural_line


STRUCTURED_INPUT_EXCLUSIONS_KEY = "unparsed_structured_inputs_v1"


SUPPORTED_DIRECTIVES = {
    "entity",
    "fact",
    "event",
    "knows",
    "claims_knows",
    "item",
    "uses",
    "world_rule",
    "world_assert",
    "open_question",
    "tentative_fact",
    "character_claim",
    "negative_statement",
    "clarification",
}


@dataclass(slots=True)
class ModelExecution:
    """Extraction facts, independent of human-readable warning wording.

    Attempts count logical provider calls (including their internal retries).
    A succeeded chunk may still contain rejected records; these are counted
    separately and prevent the run from being classified as complete.
    """

    enabled: bool = False
    configured: bool = False
    total_chunks: int = 0
    attempted_chunks: int = 0
    succeeded_chunks: int = 0
    failed_chunks: int = 0
    skipped_chunks: int = 0
    invalid_records: int = 0
    empty_response_chunks: int = 0
    reason_codes: list[str] = field(default_factory=list)

    def note(self, reason: str) -> None:
        if reason not in self.reason_codes:
            self.reason_codes.append(reason)


@dataclass(slots=True)
class ParsedDocument:
    document_id: str
    document_name: str
    directives: list[ParsedDirective] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model_used: bool = False
    model_execution: ModelExecution = field(default_factory=ModelExecution)


def _parse_attrs(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for token in shlex.split(raw, posix=True):
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        attrs[key.strip()] = value.strip()
    return attrs


@dataclass(frozen=True, slots=True)
class UnparsedDirectiveArray:
    """The actual JSON directive array cannot preserve logical coordinates."""

    item_index: int


def _directive_array(payload: object) -> list | None:
    if isinstance(payload, dict) and isinstance(payload.get("directives"), list):
        return payload["directives"]
    return None


def _unparsed_directive_array(directives: list) -> UnparsedDirectiveArray | None:
    return next(
        (UnparsedDirectiveArray(index) for index, item in enumerate(directives, 1)
         if not isinstance(item, str)),
        None,
    )


def review_input_is_json(document_name: str, interpretation_kind: str | None = None) -> bool:
    if interpretation_kind is None or interpretation_kind == "legacy_name":
        return document_name.lower().endswith(".json")
    if interpretation_kind not in {"plain_text", "json_directives"}:
        raise ValueError("unrecognized frozen document interpretation")
    return interpretation_kind == "json_directives"


def unparsed_structured_document(
    document_name: str, content: str, *, interpretation_kind: str | None = None,
) -> UnparsedDirectiveArray | None:
    """Only the previously identified explicit container, not arbitrary JSON."""
    if not review_input_is_json(document_name, interpretation_kind):
        return None
    try:
        directives = _directive_array(json.loads(content))
    except json.JSONDecodeError:
        return None
    return _unparsed_directive_array(directives) if directives is not None else None


def parse_document(
    document_id: str, document_name: str, content: str, *, interpretation_kind: str | None = None,
) -> ParsedDocument:
    parsed = ParsedDocument(document_id=document_id, document_name=document_name)
    unmatched_natural_lines: list[int] = []
    directive_line_label = "原文第 {line} 行"
    if review_input_is_json(document_name, interpretation_kind):
        try:
            payload = json.loads(content)
            directives = _directive_array(payload)
            if directives is not None:
                if unparsed := _unparsed_directive_array(directives):
                    # Do not renumber or reinterpret the wrapper as prose.
                    parsed.warnings.append(
                        f"JSON 指令数组第 {unparsed.item_index} 项不是文本；该数组未做确定性指令解析。请把该项改成文本。"
                    )
                    return parsed
                content = "\n".join(directives)
                directive_line_label = "JSON 指令解析第 {line} 行"
        except json.JSONDecodeError as exc:
            parsed.warnings.append(f"JSON parse error: {exc}")

    for line_no, source_line in enumerate(content.splitlines(), start=1):
        line = source_line.strip()
        if not line or line.startswith("#"):
            continue
        if not line.startswith("@"):
            evidence = EvidenceSpan(
                document_id=document_id,
                document_name=document_name,
                line_start=line_no,
                line_end=line_no,
                text=source_line.strip(),
            )
            extracted = extract_natural_line(evidence)
            parsed.directives.extend(extracted)
            if not extracted and len(line) >= 8:
                unmatched_natural_lines.append(line_no)
            continue
        head, _, evidence_text = line.partition("|")
        parts = head[1:].strip().split(maxsplit=1)
        if not parts:
            location = directive_line_label.format(line=line_no)
            parsed.warnings.append(f"{location}缺少 @ 后的指令名称；此行未作为确定性指令解析。")
            continue
        kind = parts[0].lower()
        if kind not in SUPPORTED_DIRECTIVES:
            parsed.warnings.append(f"Line {line_no}: unsupported directive @{kind}")
            continue
        try:
            attrs = _parse_attrs(parts[1] if len(parts) > 1 else "")
        except ValueError as exc:
            correction = {
                "No closing quotation": "指令参数的引号未闭合",
                "No escaped character": "指令参数末尾的转义符缺少后续字符",
            }.get(str(exc))
            if correction is None:
                raise
            location = directive_line_label.format(line=line_no)
            parsed.warnings.append(f"{location}{correction}；此行未作为确定性指令解析。")
            continue
        attrs.setdefault("input_form", "directive")
        # ``@directive`` is an explicit author contract rather than a model
        # inference from the short evidence label after ``|``. Give each kind
        # an explicit semantic classification here; provenance alone never
        # grants eligibility.
        semantic_defaults = {
            "entity": ("uncertain", "unknown", "unknown"),
            "fact": ("asserted", "narrator", "certain"),
            "event": ("asserted", "narrator", "certain"),
            "knows": ("asserted", "narrator", "certain"),
            "claims_knows": ("reported", "character_dialogue", "certain"),
            "item": ("asserted", "narrator", "certain"),
            "uses": ("asserted", "narrator", "certain"),
            "world_rule": ("asserted", "world_rule", "certain"),
            "world_assert": ("asserted", "narrator", "certain"),
            "open_question": ("interrogative", "unknown", "unknown"),
            "tentative_fact": ("uncertain", "unknown", "possible"),
            "character_claim": ("reported", "character_dialogue", "unknown"),
            "negative_statement": ("negated", "narrator", "certain"),
            "clarification": ("uncertain", "unknown", "unknown"),
        }
        modality, source_scope, certainty = semantic_defaults[kind]
        attrs.setdefault("modality", modality)
        attrs.setdefault("source_scope", source_scope)
        attrs.setdefault("certainty", certainty)
        evidence = EvidenceSpan(
            document_id=document_id,
            document_name=document_name,
            line_start=line_no,
            line_end=line_no,
            text=(evidence_text.strip() or source_line.strip()),
        )
        parsed.directives.append(ParsedDirective(kind=kind, attrs=attrs, evidence=evidence))
    from .semantic_quality import apply_semantic_quality_gate

    quality = apply_semantic_quality_gate(parsed.directives)
    parsed.directives = quality.directives
    if warning := quality.warning():
        parsed.warnings.append(warning)
    if unmatched_natural_lines:
        preview = "、".join(str(line) for line in unmatched_natural_lines[:5])
        remaining = len(unmatched_natural_lines) - 5
        suffix = f"，另有 {remaining} 行" if remaining > 0 else ""
        parsed.warnings.append(
            f"确定性基线有 {len(unmatched_natural_lines)} 行未做高置信抽取"
            f"（示例行号：{preview}{suffix}）；普通叙述仍保留，启用模型可增强语义覆盖"
        )
    return parsed
