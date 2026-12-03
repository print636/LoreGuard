"""Source-only regression for the explicitly selected rule-exception policy."""

import json

from app.aliases import canonicalize_entities
from app.candidate_normalizer import DeterministicCandidateNormalizer
from app.domain import apply_semantic_quality_gate_with_provenance
from app.pipeline import (
    BaselineExtractor,
    DocumentInput,
    RuleChecker,
    _bind_directive_context,
    _label_closed_normalizer_directive,
    _merge_final_directive_sources,
    _sort_directives,
)
from app.rules import detect_issues
from app.semantic_quality import canonicalize_evidenced_titles, eligible_for_deterministic_rules


_ROOM = "绢帆库"
_OTHER_ROOM = "西拱廊"
_TOOL = "拓印滚轮"
_FIRST = "迟央"
_SECOND = "洛禾"
_OTHER_ACTOR = "杭哲"
_KEY = f"scope_action:{_ROOM}:{_TOOL}"
_RULE = f"在{_ROOM}内，禁止使用{_TOOL}。"
_ACTIONS = {
    actor: f"{actor}在{_ROOM}内使用了{_TOOL}。" for actor in (_FIRST, _SECOND)
}
_TARGETS = frozenset({"draft"})


def _records(documents):
    # Same pure admission/canonicalization sequence as AnalysisPipeline.run,
    # without constructing Settings, a transport, the server, or the worker.
    extractor = BaselineExtractor()
    parsed = [row for doc in documents for row in extractor.extract(doc).directives]
    parsed_ids = {id(row) for row in parsed}
    contexts = {doc.id: doc for doc in documents}
    normalized = DeterministicCandidateNormalizer().enrich(documents, parsed)
    bound = [
        _bind_directive_context(
            _label_closed_normalizer_directive(row)
            if id(row) not in parsed_ids and not row.provenance_sources else row,
            contexts[row.evidence.document_id],
        )
        for row in normalized.directives
    ]
    admitted = apply_semantic_quality_gate_with_provenance(bound)
    aliased = canonicalize_entities(documents, admitted.directives)
    canonical, _, _ = canonicalize_evidenced_titles(documents, aliased.directives)
    return _sort_directives(documents, _merge_final_directive_sources(canonical))


def _actors_from_formal_issues(issues, source_lines, *, denied_source=None):
    actors = set()
    for issue in issues:
        if issue.category.value != "world_rule_conflict" or issue.metadata.get("key") != _KEY:
            continue
        rule, *middle, action = issue.evidence
        assert (rule.document_id, rule.document_name, rule.line_start, rule.line_end, rule.text) == (
            "history", "绢帆库规章.md", 1, 1, _RULE,
        )
        assert action.document_id == "draft"
        assert action.document_name == "绢帆库巡检.md"
        assert action.line_start == action.line_end and 1 <= action.line_start <= len(source_lines)
        assert action.text == source_lines[action.line_start - 1]
        named = {actor for actor, sentence in _ACTIONS.items() if sentence in action.text}
        assert len(named) == 1
        actor, = named
        actors.add(actor)
        if denied_source is not None and actor == _FIRST:
            denial, = middle
            name, literal = denied_source
            assert (
                denial.document_id, denial.document_name, denial.line_start, denial.line_end, denial.text
            ) == ("permission", name, 1, 1, literal)
        else:
            assert not middle
    return actors


def _active_source(actor, room):
    return f"档案簿记下：{actor}的{room}{_TOOL}许可已发放，当前有效。"


def test_explicit_directive_exception_values_and_scope_do_not_hide_another_actors_actual_action():
    both = {_FIRST, _SECOND}
    second = {_SECOND}
    default = (_FIRST, _ROOM, "active", "true")
    cases = (
        # Name, submitted value, author fields, literal source, legacy and new reports.
        ("allowed", "allowed", default, _active_source(_FIRST, _ROOM), second, second),
        ("granted", "granted", default, _active_source(_FIRST, _ROOM), second, second),
        ("pending", "pending", default, f"{_FIRST}的{_ROOM}{_TOOL}许可仍在登记中。", second, both),
        ("near-value", "granted_pending", default, f"{_FIRST}的{_ROOM}{_TOOL}许可仍在登记中。", second, both),
        ("denied", "denied", default, f"{_FIRST}没有取得{_ROOM}{_TOOL}的授权。", both, both),
        ("wrong-actor", "allowed", (_OTHER_ACTOR, _ROOM, "active", "true"),
         _active_source(_OTHER_ACTOR, _ROOM), both, both),
        ("wrong-key", "granted", (_FIRST, _OTHER_ROOM, "active", "true"),
         _active_source(_FIRST, _OTHER_ROOM), both, both),
        ("expired", "allowed", (_FIRST, _ROOM, "expired", "false"),
         f"档案簿记下：{_FIRST}的{_ROOM}{_TOOL}许可已过期。", both, both),
    )
    lines = list(_ACTIONS.values())
    for extension in ("md", "json"):
        for name, value, (subject, room, status, current), source, old_actors, new_actors in cases:
            context = (extension, name)
            exception_key = f"scope_action:{room}:{_TOOL}"
            permission_name = f"绢帆库许可.{extension}"
            directive = (
                f"@fact subject={subject} predicate=rule_exception value={value} "
                f"key={exception_key} status={status} current={current} | {source}"
            )
            permission = (
                json.dumps({"directives": [directive]}, ensure_ascii=False, indent=2)
                if extension == "json" else directive
            )
            documents = [
                DocumentInput("history", "绢帆库规章.md", _RULE, role="canon", scope="global"),
                DocumentInput("permission", permission_name, permission, role="canon", scope="global"),
                DocumentInput("draft", "绢帆库巡检.md", "\n".join(lines), role="chapter", scope="global"),
            ]
            compared = _records(documents)
            # Only the permit has a logical JSON directive line. Actual action
            # evidence comes from physical lines in the separate Markdown draft.
            assert any(
                row.kind == "fact" and row.attrs.get("predicate") == "rule_exception"
                and row.attrs.get("input_form") == "directive" and row.attrs.get("value") == value
                and row.attrs.get("subject") == subject and row.attrs.get("key") == exception_key
                and row.attrs.get("status") == status and row.attrs.get("current") == current
                and "baseline" in row.provenance_sources and eligible_for_deterministic_rules(row)
                and (
                    row.evidence.document_id, row.evidence.document_name, row.evidence.line_start,
                    row.evidence.line_end, row.evidence.text,
                ) == ("permission", permission_name, 1, 1, source)
                for row in compared
            ), context
            for index, (actor, sentence) in enumerate(_ACTIONS.items(), start=1):
                assert any(
                    row.kind == "world_assert" and row.attrs.get("key") == _KEY
                    and row.attrs.get("actor") == actor and row.attrs.get("value") == "performed"
                    and eligible_for_deterministic_rules(row) and row.evidence.document_id == "draft"
                    and row.evidence.line_start == row.evidence.line_end == index
                    and row.evidence.text == sentence == lines[index - 1]
                    for row in compared
                ), (context, actor)

            legacy = detect_issues(compared, target_document_ids=_TARGETS)
            explicitly_legacy = detect_issues(
                compared, target_document_ids=_TARGETS, explicit_rule_exception_policy=False,
            )
            strict = RuleChecker(
                target_document_ids=_TARGETS, explicit_rule_exception_policy=True,
            ).check(compared)
            denied_source = (permission_name, source) if name == "denied" else None
            # Compare the real actors/evidence, not a fragile raw issue count.
            for result, expected in ((legacy, old_actors), (explicitly_legacy, old_actors), (strict, new_actors)):
                assert _actors_from_formal_issues(result, lines, denied_source=denied_source) == expected, context


def test_exact_allowed_from_ordinary_prose_keeps_only_the_other_actor_conflict():
    permission = f"{_FIRST}拥有在{_ROOM}使用{_TOOL}的例外资格，当前有效。"
    lines = list(_ACTIONS.values())
    documents = [
        DocumentInput("history", "绢帆库规章.md", _RULE + "\n" + permission, role="canon", scope="global"),
        DocumentInput("draft", "绢帆库巡检.md", "\n".join(lines), role="chapter", scope="global"),
    ]
    compared = _records(documents)
    assert any(
        row.kind == "fact" and row.attrs.get("predicate") == "rule_exception"
        and row.attrs.get("value") == "allowed" and row.attrs.get("subject") == _FIRST
        and row.attrs.get("key") == _KEY and row.attrs.get("input_form") != "directive"
        and eligible_for_deterministic_rules(row)
        and (row.evidence.document_id, row.evidence.line_start, row.evidence.line_end, row.evidence.text)
            == ("history", 2, 2, permission)
        for row in compared
    )
    assert {
        row.attrs.get("actor") for row in compared
        if row.kind == "world_assert" and row.attrs.get("key") == _KEY
        and row.evidence.document_id == "draft" and eligible_for_deterministic_rules(row)
    } == {_FIRST, _SECOND}
    strict = detect_issues(compared, target_document_ids=_TARGETS, explicit_rule_exception_policy=True)
    assert _actors_from_formal_issues(strict, lines) == {_SECOND}


def test_legacy_granted_alias_requires_explicit_author_provenance():
    lines = list(_ACTIONS.values())
    permission_name = "绢帆库许可.md"
    documents = [
        DocumentInput("history", "绢帆库规章.md", _RULE, role="canon", scope="global"),
        DocumentInput(
            "permission", permission_name,
            f"@fact subject={_FIRST} predicate=rule_exception value=granted key={_KEY} "
            f"status=active current=true | {_active_source(_FIRST, _ROOM)}",
            role="canon", scope="global",
        ),
        DocumentInput("draft", "绢帆库巡检.md", "\n".join(lines), role="chapter", scope="global"),
    ]
    compared = _records(documents)
    grants = [row for row in compared if row.attrs.get("value") == "granted"]
    assert len(grants) == 1 and "baseline" in grants[0].provenance_sources
    checker = RuleChecker(target_document_ids=_TARGETS, explicit_rule_exception_policy=True)
    assert _actors_from_formal_issues(checker.check(compared), lines) == {_SECOND}
    # Change only provenance to isolate this guard; no model output or
    # alternative author-ingress behavior is being simulated.
    non_author = [
        row.model_copy(update={"provenance_sources": frozenset({"model"})})
        if row is grants[0] else row
        for row in compared
    ]
    assert _actors_from_formal_issues(checker.check(non_author), lines) == {_FIRST, _SECOND}
