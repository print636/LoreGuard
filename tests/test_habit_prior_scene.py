"""Primary reviewer contract for a frozen scene premise, without any network provider."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.character_drift import (
    CHARACTER_HABIT_CONTEXT_REVIEW_SYSTEM_PROMPT,
    CHARACTER_HABIT_PRIOR_SCENE_REVIEW_SYSTEM_PROMPT,
    CHARACTER_REVIEW_POLICY_VERSION,
    CharacterConsistencyReviewer,
    CharacterDriftCase,
    ConfirmedTraitSnapshot,
    HabitPriorScene,
    habit_prior_scene_for_observation,
    prepare_character_drift,
    validated_prior_scene_checks,
    with_habit_prior_scenes,
)
from app.character_trait_extraction import CharacterSignal
from app.config import HABIT_PRIOR_SCENE_POLICY_V1, Settings
from app.domain import EvidenceSpan


SCENE = "工坊还在逐页校对药柜清单。管事念到了缺药交接一栏。"
ACTION = "程雨夺过话头，没等管事念完，就把自己拟好的交接清单递给誊录员。"
ACTION_QUOTE = "没等管事念完，就把自己拟好的交接清单递给誊录员"
BASELINE = "逐页校对药柜清单时，程雨总等管事念完才递交自己的意见。"


def span(document, line, text):
    return EvidenceSpan(
        document_id=document, document_name=document + ".md",
        line_start=line, line_end=line, text=text,
    )


def candidate(*, current_line=5):
    baseline = ConfirmedTraitSnapshot(
        id="ct_fictional", character="程雨", dimension="contextual_behavior", trait_key="turn_taking",
        statement=BASELINE, polarity="positive", stability="stable", contexts=("校对药柜清单时",),
        origin="explicit_setting", evidence=(span("setting", 1, BASELINE),),
    )
    observation = CharacterSignal(
        id="cs_" + "1" * 32, character="程雨", dimension="contextual_behavior", trait_key="turn_taking",
        statement=ACTION, polarity="negative", stability="temporary", observation_kind="action",
        context="从模型来的摘要，不是场景原文", source_kind="draft", evidence=span("chapter", current_line, ACTION),
    )
    prepared = prepare_character_drift(CharacterDriftCase(
        id="cdc_fictional", baseline=baseline, observations=(observation,),
        scope_compatibility="compatible", material_coverage="complete", explanation_coverage="complete",
    ), review_policy=CHARACTER_REVIEW_POLICY_VERSION)
    return prepared, observation


def attach(prepared, observation, content=f"# 第一节\n\n{SCENE}\n\n{ACTION}"):
    scene = habit_prior_scene_for_observation(observation, frozen_content=content)
    assert scene is not None
    return with_habit_prior_scenes(prepared, HABIT_PRIOR_SCENE_POLICY_V1, (scene,))


def response(*, check=None, relation="same", actuality="actual", actor_match="same"):
    return dict(
        policy_version=CHARACTER_REVIEW_POLICY_VERSION,
        verdict="needs_confirmation", explanation="还需核对这一实际表现。", citations=["B01", "C01"],
        events=[dict(current_citations=["C01"], verdict="needs_confirmation", explanation="核对这一实际表现。",
                     actor_match=actor_match, trait_match="same", actuality=actuality, object_match="not_applicable",
                     situation_match=relation, context_checks=[check if check is not None else {
                         "citation": "C01", "relation": relation, "quote": ACTION_QUOTE,
                     }])],
    )


class RecordProvider:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def complete(self, system, user):
        self.calls.append((system, json.loads(user)))
        return SimpleNamespace(text=json.dumps(self.answer, ensure_ascii=False), prompt_tokens=20, completion_tokens=20)


def run(prepared, answer, *, active=True, **settings_options):
    provider = RecordProvider(answer)
    settings = Settings(_env_file=None, enable_character_consistency=True, **settings_options).model_copy(update={
        "_character_habit_prior_scene_policy": HABIT_PRIOR_SCENE_POLICY_V1 if active else None,
    })
    return CharacterConsistencyReviewer(provider, settings=settings).review(prepared), provider.calls


@pytest.mark.parametrize("relation", ["same", "different"])
def test_only_primary_anchor_contains_real_prior_and_unmodified_action(relation):
    prepared, observation = candidate()
    prepared = attach(prepared, observation)
    answer = response(relation=relation, check={
        "citation": "C01", "relation": relation, "quote": ACTION_QUOTE, "prior_scene_quote": SCENE,
    })
    review, calls = run(prepared, answer)
    assert review.diagnostics.outcome == "completed"
    assert review.decision.citations == ("B01", "C01")
    assert validated_prior_scene_checks(prepared, review) == ((observation.id, relation, span("chapter", 3, SCENE)),)
    (system, wire), = calls
    assert system == CHARACTER_HABIT_PRIOR_SCENE_REVIEW_SYSTEM_PROMPT
    baseline, action = wire["evidence"]
    assert baseline["id"] == "B01" and action["id"] == "C01"
    assert action["text"] == ACTION and action["line_start"] == action["line_end"] == 5
    assert action["prior_scene"] == {"line_start": 3, "line_end": 3, "text": SCENE}
    assert observation.context not in json.dumps(wire, ensure_ascii=False)


def test_old_and_new_without_anchor_use_unchanged_payload_and_reject_new_slot():
    prepared, _ = candidate()
    old, original_calls = run(prepared, response(), active=False)
    no_anchor, no_anchor_calls = run(prepared, response())
    assert len(original_calls) == 1 and no_anchor_calls == original_calls
    assert original_calls[0][0] == CHARACTER_HABIT_CONTEXT_REVIEW_SYSTEM_PROMPT
    assert "prior_scene" not in original_calls[0][1]["evidence"][1]
    assert old.diagnostics.outcome == no_anchor.diagnostics.outcome == "completed"
    assert validated_prior_scene_checks(prepared, old) == ()
    invented, _ = run(prepared, response(check={
        "citation": "C01", "relation": "same", "quote": ACTION_QUOTE, "prior_scene_quote": None,
    }), active=False)
    assert invented.decision is None and invented.diagnostics.contract_failure == "comparison"


@pytest.mark.parametrize("source", [
    f"# 第一节\n{SCENE}\n\n\n{ACTION}",  # more than one blank line
    f"# 第一节\n{SCENE}\n\n---\n{ACTION}",  # an explicit marked scene break, not scene text
    f"# 第一节\n\n> {SCENE}\n\n{ACTION}",  # reported/quoted context is not a narrator premise
    f"# 第一节\n\n{SCENE}\n\n{ACTION}另一动作。",  # C does not bind to the frozen line
])
def test_source_candidate_is_bounded_to_same_frozen_action_and_no_structural_break(source):
    _, observation = candidate()
    assert habit_prior_scene_for_observation(observation, frozen_content=source) is None


@pytest.mark.parametrize(("amend_check", "event_values"), [
    ({"prior_scene_quote": "工坊还在逐页校对药柜清单。"}, {}),  # cannot crop the deciding premise
    ({"quote": SCENE}, {}),  # scene is not a valid action quote
    ({"continues_from": "C01"}, {}),  # do not blend separate continuation protocols
    ({}, {"actuality": "non_actual"}),
    ({}, {"actor_match": "different"}),
])
def test_wrong_unbound_and_hypothetical_uses_do_not_yield_a_scene_certificate(amend_check, event_values):
    prepared, observation = candidate()
    prepared = attach(prepared, observation)
    review, _ = run(prepared, response(check={
        "citation": "C01", "relation": "same", "quote": ACTION_QUOTE, "prior_scene_quote": SCENE, **amend_check,
    }, **event_values))
    assert review.decision is None and review.diagnostics.contract_failure == "comparison"
    assert validated_prior_scene_checks(prepared, review) == ()


def test_wrong_document_or_duplicate_anchor_never_attaches_and_omission_stays_unresolved():
    prepared, observation = candidate()
    real, = attach(prepared, observation).habit_prior_scenes
    other = HabitPriorScene(observation_id=observation.id, evidence=span("other", 3, SCENE))
    for scenes in ((other,), (real, real)):
        assert not with_habit_prior_scenes(prepared, HABIT_PRIOR_SCENE_POLICY_V1, scenes).habit_prior_scenes
    attached = attach(prepared, observation)
    abstained, _ = run(attached, response(relation="unclear", check={"citation": "C01", "relation": "unclear", "quote": ""}))
    assert abstained.diagnostics.outcome == "completed"
    assert validated_prior_scene_checks(attached, abstained) == ()


def test_optional_scene_does_not_prevent_a_review_within_the_existing_completion_cap():
    prepared, observation = candidate()
    attached = attach(prepared, observation)
    cap = {"character_drift_max_completion_tokens": 760}
    original, original_calls = run(prepared, response(), **cap)
    reduced, actual_calls = run(attached, response(), **cap)
    assert original.diagnostics.outcome == reduced.diagnostics.outcome == "completed"
    assert len(actual_calls) == 1 and actual_calls == original_calls
    assert validated_prior_scene_checks(attached, reduced) == ()
    invented, _ = run(attached, response(check={
        "citation": "C01", "relation": "same", "quote": ACTION_QUOTE, "prior_scene_quote": SCENE,
    }), **cap)
    assert invented.decision is None and invented.diagnostics.contract_failure == "comparison"
