"""Narrow decoded-to-physical evidence bridge for a frozen JSON fact input."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from hashlib import sha256
from unicodedata import category

from .domain import EvidenceSpan, IssueCategory, ParsedDirective
from .parser import parse_document
from .pipeline import DocumentInput, PipelineResult, build_result_provenance
from .semantic_quality import eligible_for_deterministic_rules

_MAX_SOURCE_CHARS = 256_000
_MAX_PHYSICAL_LINE_CHARS = 20_000
_MAX_INPUTS = 256
# These are retained logical names after the caller has verified JSON format.
# A .docx name is not format authority: the original Word upload stays text.
_JSON_FACT_LOGICAL_SUFFIXES = (".md", ".txt", ".json", ".docx")
_JSON_WHITESPACE = " \t\r\n"
_JSON_DECODER = json.JSONDecoder()
_SHA256 = re.compile(r"[0-9a-f]{64}")
_FIELD_NAMES = ("subject", "predicate", "value")
# These are different rule families in rules.detect_issues, not ordinary facts.
_SPECIAL_RULE_PREDICATES = frozenset({"mobility_permission", "mobility_limit", "rule_exception"})
_FACT_TOKEN = re.compile(r"""(subject|predicate|value)=([^\s\x00-\x1f\x7f|=\\'"]+)""")


class UnsupportedJsonFact(ValueError):
    """This input or result cannot be projected as a verified ordinary fact.

    The malformed directives-array exclusion is a separate worker contract.
    Never present this exception as a known bad array item.
    """


@dataclass(frozen=True, slots=True)
class JsonFactAnchor:
    input_id: str
    run_id: str
    project_id: str
    document_id: str
    document_name: str
    document_version: int
    content_sha256: str
    role: str | None
    scope: str | None
    physical_line: int
    byte_start: int
    byte_end: int
    raw_line: str
    semantic_line: str
    fact_fields: tuple[str, str, str]


def _bad_source() -> UnsupportedJsonFact:
    # Do not log or publish the frozen text, payload, IDs, or parse exception.
    return UnsupportedJsonFact("the frozen JSON fact source cannot be verified")


def _bad_result() -> UnsupportedJsonFact:
    return UnsupportedJsonFact("the JSON fact review output cannot be verified")


def _skip_whitespace(source: str, offset: int) -> int:
    while offset < len(source) and source[offset] in _JSON_WHITESPACE:
        offset += 1
    return offset


def _take(source: str, offset: int, token: str) -> int:
    offset = _skip_whitespace(source, offset)
    if source[offset:offset + 1] != token:
        raise _bad_source()
    return _skip_whitespace(source, offset + 1)


def _singleton_string(source: str) -> tuple[str, int, int]:
    # Track the string token in the actual JSON grammar, not by searching for
    # decoded text. Closing immediately rejects duplicate keys, extra members,
    # extra elements, and text after the container.
    key_start = _take(source, 0, "{")
    if source[key_start:key_start + 1] != '"':
        raise _bad_source()
    try:
        key, key_end = _JSON_DECODER.raw_decode(source, key_start)
        if key != "directives":
            raise _bad_source()
        start = _take(source, _take(source, key_end, ":"), "[")
        if source[start:start + 1] != '"':
            raise _bad_source()
        directive, end = _JSON_DECODER.raw_decode(source, start)
    except json.JSONDecodeError:
        raise _bad_source() from None
    if type(directive) is not str or _take(source, _take(source, end, "]"), "}") != len(source):
        raise _bad_source()
    return directive, start, end


def _physical_source_line(source: str, start: int, end: int) -> tuple[int, str]:
    offset = 0
    for number, line in enumerate(source.splitlines(keepends=True), 1):
        raw_line = line.rstrip("\r\n")
        limit = offset + len(raw_line)
        if offset <= start < end <= limit:
            if (
                len(raw_line) > _MAX_PHYSICAL_LINE_CHARS
                or source[offset:start].strip(" \t")
                or source[end:limit].strip(" \t")
            ):
                raise _bad_source()
            return number, raw_line
        offset += len(line)
    raise _bad_source()


def _simple_fields(directive: str) -> tuple[str, str, str]:
    if (
        len(directive) > _MAX_PHYSICAL_LINE_CHARS or directive.splitlines() != [directive]
        or any(char != "\t" and category(char) in {"Cc", "Cf", "Cs"} for char in directive)
    ):
        raise _bad_source()
    # This grammar is only an admission cap. The native parser and comparator,
    # not token recognition here, still decide semantics and contradictions.
    tokens = re.split(r"[ \t]+", directive)
    if len(tokens) != 4 or tokens[0] != "@fact":
        raise _bad_source()
    fields = {}
    for token in tokens[1:]:
        pair = _FACT_TOKEN.fullmatch(token)
        if pair is None or pair[1] in fields:
            raise _bad_source()
        fields[pair[1]] = pair[2]
    if set(fields) != set(_FIELD_NAMES) or fields["predicate"] in _SPECIAL_RULE_PREDICATES:
        raise _bad_source()
    return fields["subject"], fields["predicate"], fields["value"]


def _plain_fact(directive: ParsedDirective, *, explicit: bool) -> bool:
    attrs = directive.attrs
    return (
        directive.kind == "fact"
        and (not explicit or attrs.get("input_form") == "directive")
        and attrs.get("predicate") not in _SPECIAL_RULE_PREDICATES
        and all(type(attrs.get(key)) is str and attrs[key].strip() for key in _FIELD_NAMES)
        and not attrs.get("time")
        and attrs.get("modality") == "asserted"
        and attrs.get("source_scope") == "narrator"
        and attrs.get("certainty") == "certain"
        and attrs.get("polarity") == "affirmative"
        and not directive.noncanonical_frame
        and directive.narrative_relation is None
        and directive.knowledge_acquisition is None
        and directive.semantic_state is None
        and directive.narrative_time_scope is None
        and eligible_for_deterministic_rules(directive)
    )


def _span_key(span: EvidenceSpan) -> tuple[str, str, int, int, str]:
    return span.document_id, span.document_name, span.line_start, span.line_end, span.text


def _prepare_source_view(document: DocumentInput, raw: bytes):
    source = document.content
    semantic_line, start, end = _singleton_string(source)
    fields = _simple_fields(semantic_line)
    line, raw_line = _physical_source_line(source, start, end)
    byte_start = len(source[:start].encode("utf-8"))
    byte_end = byte_start + len(source[start:end].encode("utf-8"))
    try:
        if json.loads(raw[byte_start:byte_end]) != semantic_line:
            raise _bad_source()
    except (UnicodeError, ValueError):
        raise _bad_source() from None
    # The shadow is decoded directive text even when the authoritative logical
    # name ends in .json. The original source is never parsed as this shadow.
    semantic_document = replace(
        document, content="\n" * (line - 1) + semantic_line, interpretation_kind="plain_text",
    )
    parsed = parse_document(
        semantic_document.id, semantic_document.name, semantic_document.content,
        interpretation_kind=semantic_document.interpretation_kind,
    )
    if parsed.warnings or len(parsed.directives) != 1:
        raise _bad_source()
    (directive,) = parsed.directives
    if (
        not _plain_fact(directive, explicit=True)
        or tuple(directive.attrs[key] for key in _FIELD_NAMES) != fields
        or _span_key(directive.evidence) != (document.id, document.name, line, line, semantic_line)
    ):
        raise _bad_source()
    return semantic_document, line, byte_start, byte_end, raw_line, semantic_line, fields


def can_preview_affected_json_fact(name: str, content: str) -> bool:
    """Check only the supported shape/coordinates, not a frozen run identity."""
    if not name.lower().endswith(_JSON_FACT_LOGICAL_SUFFIXES) or not 1 <= len(content) <= _MAX_SOURCE_CHARS:
        return False
    try:
        _prepare_source_view(DocumentInput("review-format-preview", name, content), content.encode("utf-8"))
    except (UnsupportedJsonFact, UnicodeError, RecursionError):
        return False
    return True


def prepare_affected_json_fact(
    document: DocumentInput,
    *,
    input_id: str,
    run_id: str,
    project_id: str,
    document_version: int,
    content_sha256: str,
) -> tuple[DocumentInput, JsonFactAnchor]:
    """Verify a singleton explicit fact, keeping both source and semantic lanes."""
    if (
        not all(type(value) is str and value.strip()
                for value in (input_id, run_id, project_id, document.id, document.name))
        or not document.name.lower().endswith(_JSON_FACT_LOGICAL_SUFFIXES)
        or type(document_version) is not int or document_version < 1
        or type(content_sha256) is not str or _SHA256.fullmatch(content_sha256) is None
        or type(document.content) is not str or not 1 <= len(document.content) <= _MAX_SOURCE_CHARS
        or any(value is not None and (type(value) is not str or not value.strip())
               for value in (document.role, document.scope))
    ):
        raise _bad_source()
    source = document.content
    try:
        raw = source.encode("utf-8")
    except UnicodeError:
        raise _bad_source() from None
    if sha256(raw).hexdigest() != content_sha256:
        raise _bad_source()
    semantic_document, line, byte_start, byte_end, raw_line, semantic_line, fields = _prepare_source_view(document, raw)
    return semantic_document, JsonFactAnchor(
        input_id=input_id, run_id=run_id, project_id=project_id,
        document_id=document.id, document_name=document.name,
        document_version=document_version, content_sha256=content_sha256,
        role=document.role, scope=document.scope,
        physical_line=line, byte_start=byte_start, byte_end=byte_end,
        raw_line=raw_line, semantic_line=semantic_line, fact_fields=fields,
    )


def _verified_raw_span(
    span: EvidenceSpan, source: DocumentInput, lines_cache: dict[str, list[str]],
) -> bool:
    if (
        span.document_id != source.id or span.document_name != source.name
        or span.line_start != span.line_end or span.line_start < 1
    ):
        return False
    lines = lines_cache.get(source.id)
    if lines is None:
        lines = source.content.splitlines()
        lines_cache[source.id] = lines
    if span.line_start > len(lines):
        return False
    raw_line = lines[span.line_start - 1]
    return span.text in (raw_line, raw_line.strip())


def _bound_record(directive: ParsedDirective, source: DocumentInput, *, explicit: bool) -> bool:
    return (
        _plain_fact(directive, explicit=explicit)
        and directive.provenance_sources == frozenset({"baseline"})
        and (source.scope is None or directive.attrs.get("story_scope") == source.scope)
        and (source.role is None or directive.attrs.get("document_role") == source.role)
    )


def project_json_fact_review(
    result: PipelineResult, documents: list[DocumentInput], anchors: dict[str, JsonFactAnchor],
) -> None:
    """Project genuine native fact results onto their original frozen raw lines.

    Documents are the verified untouched raw inputs. Only the affected records
    and their matching issue evidence change. A refusal leaves result untouched.
    """
    if not anchors:
        return
    if (
        not 1 <= len(documents) <= _MAX_INPUTS or len(anchors) > len(documents)
        or result.model_used is not False
        or result.prompt_tokens != 0 or result.completion_tokens != 0
        or not isinstance(result.diagnostics, dict)
        or any(name in result.diagnostics for name in (
            "character_consistency", "evidence_investigator", "issue_evidence_review",
        ))
    ):
        raise _bad_result()
    model = result.diagnostics.get("model")
    if (
        not isinstance(model, dict)
        or model.get("enabled") is not False or model.get("configured") is not False
        or any(type(model.get(key)) is not int or model[key] != 0
               for key in ("attempted_chunks", "succeeded_chunks", "failed_chunks"))
        or model.get("review_agent_attempted") is not False
        or model.get("repair_attempted") is not False
        or model.get("provider_calls") not in (None, [])
    ):
        raise _bad_result()
    originals = {document.id: document for document in documents}
    if len(originals) != len(documents) or not anchors.keys() <= originals.keys():
        raise _bad_result()
    if any(type(anchor) is not JsonFactAnchor for anchor in anchors.values()):
        raise _bad_result()
    run_project = {(anchor.run_id, anchor.project_id) for anchor in anchors.values()}
    if len(run_project) != 1 or len({anchor.input_id for anchor in anchors.values()}) != len(anchors):
        raise _bad_result()
    semantic_docs = dict(originals)
    for doc_id, anchor in anchors.items():
        semantic_document, expected = prepare_affected_json_fact(
            originals[doc_id],
            input_id=anchor.input_id, run_id=anchor.run_id, project_id=anchor.project_id,
            document_version=anchor.document_version, content_sha256=anchor.content_sha256,
        )
        if anchor != expected:
            raise _bad_result()
        semantic_docs[doc_id] = semantic_document

    by_span = {}
    remapped_spans: dict[tuple[str, str, int, int, str], EvidenceSpan] = {}
    seen_affected = set()
    records = []
    for directive in result.directives:
        span = directive.evidence
        key = _span_key(span)
        by_span.setdefault(key, []).append(directive)
        anchor = anchors.get(span.document_id)
        if anchor is None:
            records.append(directive)
            continue
        if (
            span.document_id in seen_affected
            or key != (anchor.document_id, anchor.document_name, anchor.physical_line,
                       anchor.physical_line, anchor.semantic_line)
            or not _bound_record(directive, originals[span.document_id], explicit=True)
            or tuple(directive.attrs[key] for key in _FIELD_NAMES) != anchor.fact_fields
        ):
            raise _bad_result()
        seen_affected.add(span.document_id)
        remapped = span.model_copy(update={"text": anchor.raw_line})
        remapped_spans[key] = remapped
        records.append(directive.model_copy(update={"evidence": remapped}))
    if seen_affected != anchors.keys():
        raise _bad_result()

    issues = []
    raw_lines: dict[str, list[str]] = {}
    for issue in result.issues:
        if not any(span.document_id in anchors for span in issue.evidence):
            issues.append(issue)
            continue
        if (
            issue.category != IssueCategory.fact_conflict
            or set(issue.metadata) != {"subject", "predicate"}
            or len(issue.evidence) != 2
        ):
            raise _bad_result()
        rows = []
        evidence = []
        for span in issue.evidence:
            key = _span_key(span)
            source = originals.get(span.document_id)
            candidates = by_span.get(key, [])
            remapped = remapped_spans.get(key)
            if (
                source is None or len(candidates) != 1
                or not _bound_record(candidates[0], source, explicit=remapped is not None)
                or not _verified_raw_span(remapped if remapped is not None else span, source, raw_lines)
                or any(candidates[0].attrs[key] != issue.metadata[key] for key in ("subject", "predicate"))
            ):
                raise _bad_result()
            rows.append(candidates[0])
            evidence.append(remapped if remapped is not None else span)
        if rows[0].attrs["value"] == rows[1].attrs["value"]:
            raise _bad_result()
        issues.append(issue.model_copy(update={"evidence": evidence}))

    try:
        current_provenance = build_result_provenance(
            result.directives, result.issues, list(semantic_docs.values()),
        )
        if result.diagnostics.get("provenance") != current_provenance:
            raise _bad_result()
        frozen_provenance = build_result_provenance(records, issues, documents)
    except (TypeError, ValueError):
        raise _bad_result() from None
    result.directives = records
    result.issues = issues
    result.diagnostics = {**result.diagnostics, "provenance": frozen_provenance}
