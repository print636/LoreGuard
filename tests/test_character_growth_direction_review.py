"""Growth relations are separately sourced opinions, not verdicts."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.character_consistency_stage import _published_growth_direction_receipts
from app.character_explanation_assertions import (
    growth_direction_receipt_payload, payload_sha256, valid_assertion_binding,
)
from app.character_explanation_review import (
    EXPLANATION_REVIEW_SCHEMA_V3,
    EXPLANATION_REVIEW_SCHEMA_V4,
    EXPLANATION_REVIEW_SYSTEM_PROMPT_V3,
    EXPLANATION_REVIEW_SYSTEM_PROMPT_V4,
    EXPLANATION_REVIEW_USER_PREFIX,
    ExplanationBaselineSummary,
    ExplanationCandidate,
    ExplanationObservationSummary,
    run_character_explanation_review,
)
from app.config import CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1, CHARACTER_GROWTH_DIRECTION_POLICY_V1
from app.character_drift import (
    CHARACTER_REVIEW_POLICY_VERSION, CharacterDriftCase, ConfirmedTraitSnapshot,
    prepare_character_drift, promote_character_drift,
)
from app.character_trait_extraction import CharacterSignal
from app.domain import EvidenceSpan
from app.narrative_context import NarrativeScopeV1
from tests.test_character_explanation_assertions import selection_for
from tests.test_character_explanation_review import _settings
from tests.test_character_single_event_policy import event, payload, review

GROWTH = "结训后林浣变得会在收到暗号时先向围观者说明风险；没有暗号时她仍坚持不先开口。"
A = "次日校舍口，同伴打出暗号后，林浣先向围观者说明了砖墙松动的危险。"
B = "又过一天，在水门边没有人打出暗号，林浣却先向围观者说明了潮水上涨的危险。"


def _span(document_id, line, text):
    return EvidenceSpan(
        document_id=document_id, document_name=document_id + ".md", line_start=line, line_end=line, text=text,
    )


def _fixtures(history_kind="published_history"):
    is_history = history_kind == "published_history"
    candidate = ExplanationCandidate(
        citation="E01", source_kind=history_kind,
        publication_status="published" if is_history else "draft",
        authority_tier="formal_record" if is_history else "draft",
        resolution_state="confirmed", source_ordinal=1, eligible_draft_document_ids=("draft",),
        evidence=_span("history" if is_history else "draft", 1, GROWTH),
    )
    baseline = ExplanationBaselineSummary(
        character="林浣", dimension="core_personality", trait_key="public_speaking",
        statement="林浣面对围观者时谨慎，不主动先开口。",
    )
    observations = tuple(
        ExplanationObservationSummary(
            citation=f"C0{index}", observation_id=f"cs_{index:032x}", document_id="draft",
            statement="林浣主动向围观者开口说明风险", source_ordinal=3,
            evidence=_span("draft", index * 2 + 1, text),
        )
        for index, text in enumerate((A, B), 1)
    )
    return candidate, baseline, observations


class Provider:
    def __init__(self, choices=("supports", "opposes"), *, item_updates=None, tamper=False):
        self.choices = choices
        self.calls = []
        self.item_updates = item_updates or {}
        self.tamper = tamper

    def complete(self, system, user):
        payload = json.loads(user.removeprefix(EXPLANATION_REVIEW_USER_PREFIX))
        self.calls.append((system, payload))
        candidate, = payload["candidates"]
        item = {
            "citation": candidate["citation"], "explanation_type": "growth_or_recovery",
            "actuality": "actual", "actor_relation": "same", "axis_relation": "same",
            "temporal_relation": "prior_or_active", "causal_relation": "explicit_causal",
            "assertion_links": [], "applicable_observation_citations": [],
            **self.item_updates,
        }
        for i, (choice, current) in enumerate(zip(self.choices, payload["observations"], strict=True)):
            if choice == "not-linked":
                continue
            statement = candidate["assertion_index"]["assertions"][i]["text"]
            item["applicable_observation_citations"].append(current["citation"])
            link = {
                "observation_citation": current["citation"], "independence": "independent_fact",
                "explanation": selection_for(candidate, statement),
                "observation": selection_for(current, current["evidence"]["text"]),
            }
            if choice is not None:
                link["direction"] = choice
            if self.tamper and choice == "opposes":
                link["explanation"]["quote"] = "历史从未出现的句子"
            item["assertion_links"].append(link)
        response = {"schema_version": payload["schema_version"], "request_digest": payload["request_digest"], "items": [item]}
        return SimpleNamespace(text=json.dumps(response, ensure_ascii=False), prompt_tokens=17, completion_tokens=30)


def _run(provider, *, old=False, history_kind="published_history"):
    config = _settings()
    config._character_explanation_assertions_policy = CHARACTER_EXPLANATION_ASSERTIONS_POLICY_V1
    if not old:
        config._character_growth_direction_policy = CHARACTER_GROWTH_DIRECTION_POLICY_V1
    candidate, baseline, observations = _fixtures(history_kind)
    return run_character_explanation_review(
        (candidate,), baseline=baseline, observations=observations, provider=provider, settings=config,
    )


def test_v4_same_growth_supports_one_conduct_and_opposes_the_other():
    provider = Provider()
    result = _run(provider)
    assert len(provider.calls) == 1
    system, request = provider.calls[0]
    assert system == EXPLANATION_REVIEW_SYSTEM_PROMPT_V4 and request["schema_version"] == EXPLANATION_REVIEW_SCHEMA_V4
    assert result.coverage == "complete"
    assert [(row.direction, row.observation_id) for row in result.growth_directions] == [
        ("supports", "cs_00000000000000000000000000000001"), ("opposes", "cs_00000000000000000000000000000002"),
    ]
    (support,) = result.support_evidence
    assert support.kind == "causal_bridge" and support.applicable_observation_ids == ("cs_00000000000000000000000000000001",)
    candidate, _, observations = _fixtures()
    for direction in result.growth_directions:
        assert len(direction.binding["links"]) == 1
        assert direction.binding["links"][0]["observation_id"] == direction.observation_id
        assert valid_assertion_binding(direction.binding, candidate.evidence, {
            observation.observation_id: observation.evidence for observation in observations
        })
    assert "growth_directions" not in result.model_dump(mode="json")


def test_v4_prompt_distinguishes_positive_causality_from_negative_source_links():
    old = "并确实解释当前目标下的行为"
    assert old in EXPLANATION_REVIEW_SYSTEM_PROMPT_V3
    assert old not in EXPLANATION_REVIEW_SYSTEM_PROMPT_V4
    assert "具体做法与成长后的要求明确相反" in EXPLANATION_REVIEW_SYSTEM_PROMPT_V4
    assert "即使为 none，有明确相反出处的 C 仍须列入" in EXPLANATION_REVIEW_SYSTEM_PROMPT_V4
    assert "候选级字段只描述正向因果，不给每个 C 继承" in EXPLANATION_REVIEW_SYSTEM_PROMPT_V4


def test_opposition_with_no_causal_explanation_does_not_become_G_or_P():
    result = _run(Provider(("unclear", "opposes"), item_updates={"causal_relation": "none"}))
    assert not result.support_evidence and result.coverage == "partial"
    assert result.diagnostics.safe_dict()["unresolved_growth_direction_count"] == 1
    assert [(row.direction, row.observation_id) for row in result.growth_directions] == [
        ("unclear", "cs_00000000000000000000000000000001"), ("opposes", "cs_00000000000000000000000000000002"),
    ]


def test_verified_unresolved_growth_blocks_formal_verdict_without_inventing_support():
    explanation = _run(Provider(("unclear", "opposes"), item_updates={"causal_relation": "none"}))
    _, summary, sources = _fixtures()
    baseline = ConfirmedTraitSnapshot(
        id="ct_compound_growth", character=summary.character, dimension=summary.dimension,
        trait_key=summary.trait_key, statement=summary.statement, polarity="positive",
        stability="stable", origin="explicit_setting",
        evidence=(_span("profile", 1, summary.statement),),
    )
    observations = tuple(
        CharacterSignal(id=source.observation_id, character=baseline.character,
                        dimension=baseline.dimension, trait_key=baseline.trait_key,
                        statement=source.statement, polarity="negative", stability="temporary",
                        observation_kind="action", source_kind="draft", evidence=source.evidence)
        for source in sources
    )
    case = CharacterDriftCase(
        id="cdc_compound_growth", baseline=baseline, observations=observations,
        support_evidence=explanation.support_evidence, scope_compatibility="compatible",
        material_coverage="complete", explanation_coverage=explanation.coverage,
    )
    # C01 remains actual and truly opposed to B. C02 is separately reviewed;
    # neither outcome can stand in for the still-unclear E/C01 explanation.
    decision = payload(event("C01"), event("C02"), citations=("B01", "C01"))
    candidate = prepare_character_drift(case, review_policy=CHARACTER_REVIEW_POLICY_VERSION)
    main_review, _ = review(candidate, decision)
    rejected = promote_character_drift(candidate, main_review)
    assert rejected.outcome == "needs_confirmation"
    assert rejected.reason == "explanation_search_incomplete"

    # Reproduce the prior false-closure condition with exactly the same B/C.
    unchecked = prepare_character_drift(
        case.model_copy(update={"explanation_coverage": "complete"}),
        review_policy=CHARACTER_REVIEW_POLICY_VERSION,
    )
    unchecked_review, _ = review(unchecked, decision)
    assert promote_character_drift(unchecked, unchecked_review).outcome == "conflict"


def test_not_linked_and_explicit_opposition_do_not_mark_explanation_partial():
    result = _run(Provider(("not-linked", "opposes"), item_updates={"causal_relation": "none"}))
    assert result.coverage == "complete" and not result.support_evidence
    assert [row.direction for row in result.growth_directions] == ["opposes"]
    assert "unresolved_growth_direction_count" not in result.diagnostics.safe_dict()


@pytest.mark.parametrize("updates", [
    {"actor_relation": "different"},
    {"axis_relation": "different"},
    {"actuality": "hypothetical"},
    {"temporal_relation": "future"},
])
def test_wrong_actor_axis_future_and_hypothetical_cannot_produce_advisory_direction(updates):
    result = _run(Provider(item_updates=updates))
    assert not result.growth_directions and not result.support_evidence


def test_unknown_source_quote_or_draft_is_not_published_growth_contrast():
    forged = _run(Provider(tamper=True))
    assert [row.direction for row in forged.growth_directions] == ["supports"]
    assert forged.support_evidence[0].applicable_observation_ids == ("cs_00000000000000000000000000000001",)
    current_draft = _run(Provider(), history_kind="draft")
    assert not current_draft.growth_directions
    assert all(row.kind != "causal_bridge" for row in current_draft.support_evidence)


def test_old_v3_is_unchanged_and_v4_does_not_silently_use_missing_directions():
    provider = Provider((None, "not-linked"))
    result = _run(provider, old=True)
    assert provider.calls[0][0] == EXPLANATION_REVIEW_SYSTEM_PROMPT_V3
    assert provider.calls[0][1]["schema_version"] == EXPLANATION_REVIEW_SCHEMA_V3
    assert not result.growth_directions and result.support_evidence[0].applicable_observation_ids == ("cs_00000000000000000000000000000001",)

    incomplete = Provider((None, "opposes"))
    result = _run(incomplete)
    assert result.coverage == "partial" and not result.growth_directions and not result.support_evidence
    assert result.diagnostics.contract_failure_counts["item_schema_invalid"] == len(incomplete.calls)


def test_stage_receipts_check_published_scope_actor_and_hash_direction_without_changing_promotion():
    result = _run(Provider())
    _, _, observations = _fixtures()
    scope = NarrativeScopeV1()
    history = SimpleNamespace(source_kind="published_history", scope=scope, resolution_state="confirmed",
                              publication_status="published")
    draft = SimpleNamespace(source_kind="draft", scope=scope, resolution_state="confirmed", publication_status="draft")
    kwargs = {
        "observations": observations, "frozen_by_document": {"history": history, "draft": draft},
        "character_key": "林浣", "actor_literals_by_character": {"林浣": ("林浣",)},
        "case_id": "cdc_fixture", "confirmed_candidate_id": "baseline-id", "baseline_payload_sha256": "a" * 64,
    }
    receipts = list(_published_growth_direction_receipts(result.growth_directions, **kwargs))
    assert len(receipts) == 2 and len({key for key, _ in receipts}) == 2
    payload = growth_direction_receipt_payload([receipt for _, receipt in receipts], 0)
    assert payload["schema_version"] == "growth-direction-refs-v1"
    assert payload["payload_sha256"] == payload_sha256({key: value for key, value in payload.items() if key != "payload_sha256"})
    payload["receipts"][1]["direction"] = "supports"
    assert payload["payload_sha256"] != payload_sha256({key: value for key, value in payload.items() if key != "payload_sha256"})
    history.scope = NarrativeScopeV1(timeline_key="其他线")
    assert not list(_published_growth_direction_receipts(result.growth_directions, **kwargs))
