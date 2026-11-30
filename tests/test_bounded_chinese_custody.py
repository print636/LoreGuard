"""Independent synthetic proof contracts. No original manuscripts or report data."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.bounded_chinese_custody import ChineseCustodySourceProof
from app.chunking import chunk_document
from app.config import (
    BOUNDED_CHINESE_CUSTODY_POLICY_KEY, BOUNDED_CHINESE_CUSTODY_POLICY_V1,
    SEMANTIC_STATE_POLICY_V1, Settings,
)
from app.db import AnalysisRunRow
from app.domain import EvidenceSpan, ParsedDirective
from app.model_extractor import ModelEnhancedExtractor
from app.narrative_relations import NarrativeTimeExtraction, bind_relation
from app.pipeline import AnalysisPipeline, DocumentInput, ParsedDocument
from app.semantic_quality import eligible_for_deterministic_rules
from app.semantic_state import custody_comparisons, supported_semantic_state
from app.service import _narrative_settings_for_run
from tests.test_semantic_state import record, state_fixture


FROZEN = Path(__file__).parent / "fixtures" / "synthetic-bounded-custody"
HISTORY_SHA = "5dd2130a515254a1ab49bfb8ff6370b5530d7496df29f196cfab4572e61fed68"
TARGET_SHA = "d84797e793f8ab2213d901022274b726710cb3ad6f8e77052dd9efac63724650"
START = "2041年7月8日06:25"
END = "2041年7月8日17:35"
USED = "2041年7月8日11:20"
RANGE = f"从{START}至{END}"
RING = "蓝釉刻度环"
SCOOP = "灰陶量勺"
RING_CUSTODY = f"{RANGE}，刻度环始终由沈青封闭保管，期间没有交给任何人"
SCOOP_CUSTODY = f"{RANGE}，“{SCOOP}”始终由工匠范霁保管，期间没有交给其他人"
RING_USE = f"值班技师周澈取出“{RING}”，用它校正了测深仪的指针"
SCOOP_USE = f"工匠范霁使用自己的“{SCOOP}”称取槽里的湿砂"


def frozen_texts():
    loaded = []
    for name, pin in (("inventory-history.md", HISTORY_SHA), ("survey-draft.md", TARGET_SHA)):
        raw = (FROZEN / name).read_bytes()
        assert sha256(raw).hexdigest() == pin
        loaded.append(raw.decode("utf-8"))
    return tuple(loaded)


def make_rows(history, draft, *, time=RANGE, through=END, action_time=USED,
              custody_quote=RING_CUSTODY, action_quote=RING_USE, action_actor="周澈",
              object_name=RING, owner="沈青", history_line=5, action_line=5, scope="main",
              custody_raw_changes=None, use_raw_changes=None):
    h = record("item", custody_quote, {"item": object_name, "owner": owner},
               time=time, through=through, state="retained_custody", retention="bounded", line=history_line)
    a = record("uses", action_quote, {"item": object_name, "user": action_actor}, time=action_time, line=action_line)
    if custody_raw_changes:
        custody_raw_changes(h)
    if use_raw_changes:
        use_raw_changes(a)
    return (
        state_fixture(history, h, document_id="history"),
        state_fixture(draft, a, document_id="target", scope=scope),
    )


def synthetic_ring_pair():
    history, draft = frozen_texts()
    return make_rows(history, draft), {"history": history, "target": draft}


def synthetic_control_pair():
    history, draft = frozen_texts()
    rows = make_rows(history, draft, custody_quote=SCOOP_CUSTODY, action_quote=SCOOP_USE,
                     action_actor="范霁", object_name=SCOOP, owner="范霁", history_line=6)
    return rows, {"history": history, "target": draft}


def assert_item_issue(issues, metadata=None, lines=(5, 5)):
    assert len(issues) == 1
    issue = issues[0]
    assert issue.category.value == "item_ownership"
    assert issue.metadata == (metadata or {"item": RING, "expected_owner": "沈青", "actual_user": "周澈"})
    assert {(e.document_id, e.line_start, e.line_end) for e in issue.evidence} == {
        ("history", lines[0], lines[0]), ("target", lines[1], lines[1])}


def test_exact_synthetic_frozen_pair_and_same_actor_control():
    rows, sources = synthetic_ring_pair()
    control, control_sources = synthetic_control_pair()
    assert sources == control_sources
    assert all(supported_semantic_state(row) and eligible_for_deterministic_rules(row) for row in (*rows, *control))
    assert custody_comparisons(list(rows)) == ([], 1)  # no source map cannot authorize the new path
    issues, unresolved = custody_comparisons([*rows, *control], frozen_sources=sources)
    assert_item_issue(issues)
    assert unresolved == 0
    assert custody_comparisons(list(control), frozen_sources=sources) == ([], 0)
    assert rows[0].attrs["time"] == RANGE and rows[0].attrs["through_time"] == END
    assert rows[1].attrs["time"] == USED


@pytest.mark.parametrize(("time", "expected", "unknown"), (
    (START, True, 0),
    (END, True, 0),
    ("2041年7月8日06:24", False, 0),
    ("2041年7月8日17:36", False, 0),
    ("2041年7月9日11:20", False, 0),
    ("11:20", False, 1),
))
def test_closed_interval_other_dates_and_unqualified_clock(time, expected, unknown):
    history, original_draft = frozen_texts()
    draft = original_draft.replace(USED, time)
    rows = make_rows(history, draft, action_time=time)
    assert all(eligible_for_deterministic_rules(r) for r in rows)
    issues, unresolved = custody_comparisons(list(rows), frozen_sources={"history": history, "target": draft})
    if expected:
        assert_item_issue(issues)
    else:
        assert issues == []
    assert unresolved == unknown


@pytest.mark.parametrize("case", ("different_final_endpoint", "bare_custody_start",
                                  "use_after_unrelated_semicolon", "prefix_aliases_another_action",
                                  "date_of_unrelated_first_action", "use_time_in_quote", "use_hypothetical", "cross_scope"))
def test_ambiguous_or_nonactual_times_cannot_be_promoted(case):
    history, draft = frozen_texts()
    options = {}
    if case == "different_final_endpoint":
        history = history.replace(f"{RING_CUSTODY}。", f"{RING_CUSTODY}，另有截止记录2041年7月8日16:05。")
        options["through"] = "2041年7月8日16:05"
    elif case == "bare_custody_start":
        history = history.replace(RANGE, f"从06:25至{END}", 1)
        options.update(time=f"从06:25至{END}", custody_quote=RING_CUSTODY.replace(RANGE, f"从06:25至{END}"))
    elif case == "use_after_unrelated_semicolon":
        draft = draft.replace(f"{USED}，{RING_USE}", f"{USED}，站长检查窗帘；{RING_USE}")
    elif case == "prefix_aliases_another_action":
        draft = draft.replace(f"{USED}，{RING_USE}", f"值班经理{USED}检查气压，{RING_USE}")
    elif case == "date_of_unrelated_first_action":
        draft = draft.replace(f"{USED}，{RING_USE}", f"{USED}，站长检查窗帘，{RING_USE}")
    elif case == "use_time_in_quote":
        draft = draft.replace(f"{USED}，{RING_USE}", f"“{USED}，{RING_USE}”")
    elif case == "use_hypothetical":
        draft = draft.replace(f"{USED}，{RING_USE}", f"{USED}，如果{RING_USE}，仪表将亮起")
    elif case == "cross_scope":
        options["scope"] = "sibling"
    rows = make_rows(history, draft, **options)
    if case not in {"use_time_in_quote", "use_hypothetical"}:
        assert all(eligible_for_deterministic_rules(r) for r in rows), case
    issues, unresolved = custody_comparisons(list(rows), frozen_sources={"history": history, "target": draft})
    assert issues == []
    if case in {"different_final_endpoint", "bare_custody_start", "use_after_unrelated_semicolon",
                "prefix_aliases_another_action", "date_of_unrelated_first_action"}:
        assert unresolved == 1
    if case == "cross_scope":
        assert unresolved == 0


@pytest.mark.parametrize("condition_on", ("uses", "retained_custody"))
def test_inline_condition_after_named_actor_is_not_an_actual_timed_action(condition_on):
    history, draft = frozen_texts()
    if condition_on == "uses":
        prop = f"周澈如果使用“{RING}”校准仪器"
        draft = draft.replace(f"{USED}，{RING_USE}", f"{USED}，{prop}，就会记录结果")
        rows = make_rows(history, draft, action_quote=prop)
    else:
        prop = f"{RANGE}，沈青如果继续封闭保管刻度环，期间没有交给任何人"
        history = history.replace(RING_CUSTODY, prop)
        rows = make_rows(history, draft, custody_quote=prop)
    # A controlled input can have an accepted per-record proof even though its
    # time is in an inline conditional. The new comparator must not upgrade it.
    assert all(eligible_for_deterministic_rules(r) for r in rows)
    assert custody_comparisons(list(rows), frozen_sources={"history": history, "target": draft}) == ([], 1)


@pytest.mark.parametrize("frame", ("explicit_rule_header", "bare_obligation", "quoted_ascii", "inline_code", "custody_obligation"))
def test_rules_and_their_quoted_actions_are_not_actual_time(frame):
    history, draft = frozen_texts()
    if frame == "custody_obligation":
        prop = f"{RANGE}，沈青必须封闭保管刻度环，期间没有交给任何人"
        history = history.replace(RING_CUSTODY, prop)
        rows = make_rows(history, draft, custody_quote=prop)
    else:
        if frame in {"explicit_rule_header", "bare_obligation"}:
            prop = f"周澈必须使用“{RING}”校准仪器"
            header = "根据规则：" if frame == "explicit_rule_header" else ""
            rendered = f"{USED}，{header}{prop}"
        else:
            prop = f"周澈使用“{RING}”校准仪器"
            mark = "'" if frame == "quoted_ascii" else chr(96)
            rendered = f"{USED}，{mark}{prop}{mark}"
        draft = draft.replace(f"{USED}，{RING_USE}", rendered)
        rows = make_rows(history, draft, action_quote=prop)
    assert all(supported_semantic_state(r) for r in rows)
    issues, _ = custody_comparisons(list(rows), frozen_sources={"history": history, "target": draft})
    assert not issues


@pytest.mark.parametrize("first_action", (
    f"沈青从未保管{RING}",
    f"沈青并未保管{RING}",
    f"沈青没有保管{RING}",
    f"沈青从未封闭保管{RING}",
    f"{RING}并非由沈青保管",
    f"沈青没保管{RING}",
    f"{RING}没由沈青保管",
    f"沈青不负责保管{RING}",
    f"委员会拒绝由沈青保管{RING}",
    f"委员会拒绝沈青保管{RING}",
    f"沈青保管不了{RING}",
    f"沈青保管不住{RING}",
), ids=("never", "did-not", "did-not-have", "kept-closed", "not-by-owner", "bare-no", "bare-no-passive",
        "denied-responsibility", "rejected-passive", "rejected-active", "post-verb-inability", "post-verb-failure"))
def test_real_admission_of_mistagged_custody_negation_cannot_create_conflict(first_action):
    history, draft = frozen_texts()
    rejected_custody = f"{RANGE}，{first_action}，期间没有交给任何人"
    controlled_history = history.replace(RING_CUSTODY, rejected_custody)
    assert controlled_history != history
    config = Settings(_env_file=None, enable_model_extraction=False, enable_embeddings=False)
    config._semantic_state_policy = SEMANTIC_STATE_POLICY_V1
    # Supply the raw mistaken label to the actual production record-admission
    # method, not directly to a forged ParsedDirective. This provider has no
    # transport or completion methods.
    extractor = ModelEnhancedExtractor(provider=SimpleNamespace(settings=config))

    def admitted(historical_text, custody_prop):
        historical = DocumentInput("history", "history.md", historical_text, "chapter", "main")
        target = DocumentInput("target", "target.md", draft, "chapter", "main")
        raw_custody = record(
            "item", custody_prop, {"item": RING, "owner": "沈青"}, time=RANGE,
            through=END, state="retained_custody", retention="bounded", line=5,
        )
        raw_use = record("uses", RING_USE, {"item": RING, "user": "周澈"}, time=USED, line=5)
        output = []
        for index, (doc, raw) in enumerate(((historical, raw_custody), (target, raw_use)), 1):
            actual, repair, _ = extractor._validate_or_quarantine(
                doc, chunk_document(doc, 12000)[0], raw, source_record_index=index,
                repair_index=index, doc_ref=f"d{index}")
            assert repair is None and actual is not None
            # The existing admission path still accepts the wrong SemanticState
            # label. The narrow time addition must not give it a formal issue.
            assert supported_semantic_state(actual) and eligible_for_deterministic_rules(actual)
            assert actual.attrs["modality"] == "asserted"
            output.append(actual)
        return output

    negated = admitted(controlled_history, rejected_custody)
    negated_sources = {"history": controlled_history, "target": draft}
    assert ChineseCustodySourceProof(negated_sources).pair(*negated) is None
    issues, unresolved = custody_comparisons(negated, frozen_sources=negated_sources)
    assert not issues and unresolved == 1
    affirmed = admitted(history, RING_CUSTODY)
    affirmative_sources = {"history": history, "target": draft}
    assert ChineseCustodySourceProof(affirmative_sources).pair(*affirmed) is not None
    issues, unresolved = custody_comparisons(affirmed, frozen_sources=affirmative_sources)
    assert_item_issue(issues)
    assert unresolved == 0


@pytest.mark.parametrize("passive", (False, True), ids=("active", "passive"))
def test_affirmed_custody_is_not_negated_by_item_name_or_no_handover(passive):
    item = "未央铜尺"
    first_action = f"“{item}”始终由沈青封闭保管" if passive else f"沈青一直保管“{item}”"
    history = f"{RANGE}，{first_action}，期间没有交给任何人。"
    draft = f"{USED}，周澈使用“{item}”校准支架。"
    rows = make_rows(history, draft, object_name=item, history_line=1, action_line=1,
                     custody_quote=history[:-1], action_quote=f"周澈使用“{item}”校准支架")
    sources = {"history": history, "target": draft}
    assert ChineseCustodySourceProof(sources).pair(*rows) is not None
    issues, unresolved = custody_comparisons(list(rows), frozen_sources=sources)
    assert_item_issue(issues, {"item": item, "expected_owner": "沈青", "actual_user": "周澈"}, (1, 1))
    assert unresolved == 0


def test_snapshot_must_match_bytes_of_each_bound_evidence_line():
    rows, sources = synthetic_ring_pair()
    changed = {**sources, "history": sources["history"].replace("刻度环始终由沈青", "刻度环此后由沈青")}
    state_before = deepcopy(rows[0].attrs)
    assert custody_comparisons(list(rows), frozen_sources=changed) == ([], 1)
    assert rows[0].attrs == state_before


def relation_row(rows, sources, relation, *, certain=True):
    text = ("两份记录确实发生在不同日期。" if relation == "different_day" else
            "清单认定第一处保管晚于第二处使用。" if relation == "after" else
            "清单认定第一处保管早于第二处使用。" if relation == "before" else
            "记录所示时点不能证实。")
    refs = {}
    fields = {}
    for index, (key, row) in enumerate(zip(("history", "target"), rows, strict=True), 1):
        doc = DocumentInput(key, key + ".md", sources[key], "chapter", "main")
        ref = f"d{index}"
        refs[ref] = (doc, chunk_document(doc, 12000)[0])
        fields["left" if index == 1 else "right"] = dict(
            doc_ref=ref, line_start=row.evidence.line_start, line_end=row.evidence.line_end, time=row.attrs["time"])
    relation_fields = NarrativeTimeExtraction(
        kind="narrative_time_relation", source_line_start=1, source_line_end=1,
        modality="asserted", source_scope="narrator", certainty="certain" if certain else "possible",
        basis="explicit", relation_quote=text, relation=relation, **fields)
    return bind_relation(
        relation_fields,
        ParsedDirective(kind="narrative_time_relation", attrs={"document_role": "chapter", "story_scope": "main"},
                        evidence=EvidenceSpan(document_id="relation", document_name="relation.md",
                                              line_start=1, line_end=1, text=text)), refs)


@pytest.mark.parametrize(("relation", "certain"), (("different_day", True), ("after", True), ("unclear", False)))
def test_grounded_contrary_or_indeterminate_relations_are_not_overridden(relation, certain):
    rows, sources = synthetic_ring_pair()
    witness = relation_row(rows, sources, relation, certain=certain)
    sources = {**sources, "relation": witness.evidence.text}
    assert custody_comparisons([*rows, witness], frozen_sources=sources) == ([], 1)


def test_supported_agreeing_relation_keeps_its_original_evidence():
    rows, sources = synthetic_ring_pair()
    witness = relation_row(rows, sources, "before")
    sources = {**sources, "relation": witness.evidence.text}
    issues, unresolved = custody_comparisons([*rows, witness], frozen_sources=sources)
    assert len(issues) == 1 and unresolved == 0
    assert issues[0].metadata == {"item": RING, "expected_owner": "沈青", "actual_user": "周澈"}
    assert {(e.document_id, e.line_start, e.line_end) for e in issues[0].evidence} == {
        ("history", 5, 5), ("target", 5, 5), ("relation", 1, 1)
    }


def plain_iso_pair():
    start, end, time = "2041-07-08 06:25", "2041-07-08 17:35", "2041-07-08 11:20"
    record_clause = f"{start}，沈青始终保管蓝釉刻度环，至{end}期间没有交给任何人。"
    used_clause = f"{time}，周澈使用蓝釉刻度环。"
    rows = make_rows(record_clause, used_clause, time=start, through=end, action_time=time,
                     custody_quote=record_clause, action_quote=used_clause, history_line=1, action_line=1)
    return rows, {"history": record_clause, "target": used_clause}


def test_existing_iso_behavior_and_evidence_is_not_rewritten():
    rows, sources = plain_iso_pair()
    baseline, old_unknown = custody_comparisons(list(rows))
    now, unknown = custody_comparisons(list(rows), frozen_sources=sources)
    assert old_unknown == unknown == 0
    assert_item_issue(now, lines=(1, 1))
    assert [r.model_dump(exclude={"id"}) for r in baseline] == [r.model_dump(exclude={"id"}) for r in now]


@pytest.mark.parametrize("frozen", [None, "unknown", BOUNDED_CHINESE_CUSTODY_POLICY_V1])
def test_stock_pipeline_routes_exact_text_only_with_the_frozen_policy(frozen):
    # Independent minimal source context: no replay of the physical author/model run.
    hist = f"{RANGE}，沈青持续保管蓝釉刻度环，期间没有交给任何人。"
    draft = f"{USED}，周澈使用蓝釉刻度环。"
    rows = make_rows(hist, draft, history_line=1, action_line=1,
                     custody_quote=hist[:-1], action_quote="周澈使用蓝釉刻度环")
    by_id = {row.evidence.document_id: row for row in rows}

    class ControlledRecordsOnly:
        def extract(self, document):
            return ParsedDocument(document.id, document.name, directives=[by_id[document.id]], warnings=[])

    cfg = Settings(_env_file=None, enable_model_extraction=False, enable_embeddings=False)
    cfg._semantic_state_policy = SEMANTIC_STATE_POLICY_V1
    cfg._bounded_chinese_custody_policy = frozen
    pipeline = AnalysisPipeline(settings=cfg, extractor=ControlledRecordsOnly())
    result = pipeline.run([DocumentInput("history", "history.md", hist, "chapter", "main"),
                           DocumentInput("target", "target.md", draft, "chapter", "main")])
    problems = [entry for entry in result.issues if entry.category.value == "item_ownership"]
    if frozen == BOUNDED_CHINESE_CUSTODY_POLICY_V1:
        assert_item_issue(problems, lines=(1, 1))
        assert result.diagnostics["semantic_state_comparison"]["unresolved_pairs"] == 0
    else:
        assert problems == []
        assert result.diagnostics["semantic_state_comparison"]["unresolved_pairs"] == 1
    assert not result.model_used


@pytest.mark.parametrize(("mode", "frozen", "characters", "semantic", "enabled"), [
    ("draft_review", BOUNDED_CHINESE_CUSTODY_POLICY_V1, False, SEMANTIC_STATE_POLICY_V1, True),
    ("draft_review", None, False, SEMANTIC_STATE_POLICY_V1, False),
    ("draft_review", "unknown", False, SEMANTIC_STATE_POLICY_V1, False),
    ("draft_review", BOUNDED_CHINESE_CUSTODY_POLICY_V1, True, SEMANTIC_STATE_POLICY_V1, False),
    ("draft_review", BOUNDED_CHINESE_CUSTODY_POLICY_V1, False, None, False),
    ("full_review", BOUNDED_CHINESE_CUSTODY_POLICY_V1, False, SEMANTIC_STATE_POLICY_V1, False),
])
def test_worker_restores_exact_ordinary_frozen_policy(mode, frozen, characters, semantic, enabled):
    cfg = Settings(_env_file=None, enable_model_extraction=False, enable_embeddings=False)
    cfg._bounded_chinese_custody_policy = BOUNDED_CHINESE_CUSTODY_POLICY_V1
    coverage = {"character_review_enabled": characters, "semantic_state_policy": semantic}
    if frozen is not None:
        coverage[BOUNDED_CHINESE_CUSTODY_POLICY_KEY] = frozen
    scoped = _narrative_settings_for_run(cfg, AnalysisRunRow(batch_mode=mode, batch_coverage=coverage))
    assert scoped._bounded_chinese_custody_policy == (BOUNDED_CHINESE_CUSTODY_POLICY_V1 if enabled else None)
    assert "_bounded_chinese_custody_policy" not in scoped.model_dump()
