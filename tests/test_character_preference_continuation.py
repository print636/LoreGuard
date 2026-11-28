from hashlib import sha256
import json
from time import perf_counter
from types import SimpleNamespace

import pytest

from app.character_observations import CharacterObservationIntegrityError, CharacterObservationRecorder, project_character_observations
from app.character_scope_review import ScopeReviewSourceIdentity
from app.db import CharacterObservationRow
from app.character_preference_continuation import (
    PREFERENCE_CONTINUATION_SYSTEM,
    review_preference_continuation,
    validate_preference_continuation_origin,
)
from app.character_trait_extraction import CharacterSignalChunk, CharacterSignalExtractor
from app.config import PREFERENCE_CONTINUATION_POLICY_V1
from app.service import _character_stage_settings_for_run
from tests.test_character_observations import db, observation, seed
from tests.test_character_target_bound_draft_review_v3 import _settings, _signal_target, _source, _V3Provider


OBJECT = "麦茶"
TEXT = "\n".join((
    "沈砚把店旗挂好。",
    "伙计递过那碗麦茶。沈砚道了谢，把茶碗推回去。‘先留着吧，’她说，‘我晚点再来。’",
    "隔壁店铺收起了门帘。",
))


def _target():
    return _signal_target(key_object=OBJECT, comparison_key="preference:麦茶",
                          baseline_hint="沈砚长期喜欢麦茶")


class _Provider(_V3Provider):
    def __init__(self, *, change=None):
        super().__init__(object_text=OBJECT)
        self.input = []
        self.change = change

    def complete(self, system, user):
        if system != PREFERENCE_CONTINUATION_SYSTEM:
            return super().complete(system, user)
        envelope = json.loads(user)
        self.input.append(envelope)
        window, = envelope["request"]["windows"]
        ledger = {row["text"]: row["id"] for row in window["clauses"]}
        proof = dict(action=ledger["把茶碗推回去"], actor=ledger["沈砚道了谢"], actor_quote="沈砚",
            object=next(clause_id for text, clause_id in ledger.items() if text.startswith("伙计递过")),
            object_quote=OBJECT, actor_relation="target",
            object_relation="same_whole_target", actuality="actual", situation="same",
            direction="requested_behavior", correction="none")
        item = dict(line=window["line"], status="supported", proof=proof)
        result = dict(schema_version=PREFERENCE_CONTINUATION_POLICY_V1, request_digest=envelope["request_digest"], items=[item])
        if self.change is not None:
            self.change(ledger, item, result)
        return SimpleNamespace(text=json.dumps(result, ensure_ascii=False), prompt_tokens=13, completion_tokens=21)


def _run(provider, text=TEXT):
    source = _source(text)
    chunk = CharacterSignalChunk(source.document_id, "scene.md", text, 1, "draft")
    answer = review_preference_continuation(chunk=chunk, target=_target(), target_ordinal=1,
        source_identity=source, frozen_content=text, ranges=((1, 1), (2, 2)), provider=provider,
        settings=_settings(), token_budget=30_000, remaining_deadline_seconds=60, monotonic=perf_counter)
    assert answer is not None
    return source, answer


def test_final_clean_empty_verification_reuses_one_call_and_records_temporary_action():
    provider, settings = _Provider(), _settings()
    settings._character_preference_continuation_v1 = True
    source = _source(TEXT)
    chunk = CharacterSignalChunk(source.document_id, "scene.md", TEXT, 1, "draft")
    result = CharacterSignalExtractor(provider, settings=settings).extract_targeted(chunk, (_target(),),
        candidate_evidence_ranges=((1, 1), (2, 2)), source_identity=source, frozen_content=TEXT)
    assert (provider.signal_calls, provider.review_calls, len(provider.input)) == (1, 0, 1)
    assert result.diagnostics.attempted_calls == 2
    assert result.bound_review_submitted_ranges == ((2, 2),)
    assert result.diagnostics.reason_counts["preference_continuation_supported"] == 1
    signal, = result.signals
    assert signal.observation_kind == "action" and signal.stability == "temporary"
    assert signal.statement == "把茶碗推回去" and signal.key_object == OBJECT
    assert signal.evidence.text == TEXT.splitlines()[1]
    window, = provider.input[0]["request"]["windows"]
    assert window["text"] == signal.evidence.text
    assert all(c["id"] not in window["selectable_clause_ids"] for c in window["clauses"] if "‘" in c["text"])
    source_row = SimpleNamespace(id=source.run_input_id, document_id=source.document_id,
        document_version=source.document_version, content_sha256=source.content_sha256, content=TEXT)
    args = dict(source=source_row, target=signal.target_bound_target, evidence=signal.evidence,
                observation_id=signal.id, statement=signal.statement, key_object=signal.key_object)
    proof = validate_preference_continuation_origin(signal.preference_continuation_origin, **args)
    assert proof.actor.clause != proof.object.clause != proof.action.clause
    tampered = {**signal.preference_continuation_origin, "actor": {**signal.preference_continuation_origin["actor"], "start": 0}}
    with pytest.raises(ValueError):
        validate_preference_continuation_origin(tampered, **args)


@pytest.mark.parametrize("reason", ["other_actor", "different_object", "quoted_action", "stale_digest", "uncertain"])
def test_independent_verification_does_not_create_an_observation_from_an_invalid_or_uncertain_binding(reason):
    def change(ledger, item, result):
        if reason == "other_actor":
            item["proof"].update(actor=ledger["伙计递过那碗麦茶"], actor_quote="伙计")
        elif reason == "different_object":
            item["proof"].update(object_quote="青茶")
        elif reason == "quoted_action":
            item["proof"].update(action=next(clause_id for text, clause_id in ledger.items() if "‘" in text))
        elif reason == "stale_digest":
            result["request_digest"] = "a" * 64
        else:
            item.update(status="uncertain", proof=None)
    provider = _Provider(change=change)
    _, (outcome, ranges) = _run(provider)
    assert outcome.attempted_calls == 1 and outcome.unresolved_count == 1
    assert not outcome.signals and ranges == ((2, 2),)


def test_named_other_actors_cannot_inherit_the_prior_target_certificate():
    other_action = "伙计把旧碗收了起来"
    changed = TEXT.replace("把茶碗推回去。", f"把茶碗推回去，{other_action}。")

    def select_other(ledger, item, _result):
        item["proof"]["action"] = ledger[other_action]

    _, (outcome, _) = _run(_Provider(change=select_other), text=changed)
    assert outcome.unresolved_count == 1 and not outcome.signals


@pytest.mark.parametrize("text", (
    TEXT.replace("沈砚道了谢，把", "沈砚道了谢，伙计接过去，把"),
    TEXT.replace("伙计递过那碗麦茶。", "伙计递过那碗麦茶和另一碗饮料。"),
    TEXT.replace("伙计递过那碗麦茶。", "伙计递过那碗麦茶的标签。"),
))
def test_continuation_rejects_a_skipped_actor_and_competing_or_modifier_object_anchors(text):
    _, (outcome, _) = _run(_Provider(), text=text)
    assert outcome.unresolved_count == 1 and not outcome.signals


def test_no_new_call_for_legacy_run_or_without_admitted_preference_window():
    source = _source(TEXT)
    chunk = CharacterSignalChunk(source.document_id, "scene.md", TEXT, 1, "draft")
    for enabled, ranges in ((False, ((1, 1), (2, 2))), (True, ((1, 1),))):
        provider, settings = _Provider(), _settings()
        settings._character_preference_continuation_v1 = enabled
        result = CharacterSignalExtractor(provider, settings=settings).extract_targeted(chunk, (_target(),),
            candidate_evidence_ranges=ranges, source_identity=source, frozen_content=TEXT)
        assert not provider.input and provider.review_calls == 1
        assert not result.signals


def test_strategy_is_frozen_to_opted_in_draft_run_with_exact_account_provider(monkeypatch):
    settings = _settings()
    monkeypatch.setattr(type(settings), "character_review_requires_opt_in", True)
    settings.provider_runtime_config_id = "provider"
    settings.provider_runtime_user_id = "owner"
    coverage = {"character_review_enabled": True, "character_baseline_run_id": "baseline",
                "preference_continuation_policy": PREFERENCE_CONTINUATION_POLICY_V1}
    fields = dict(sensitivity="balanced", batch_mode="draft_review", requested_by_user_id="owner",
                  provider_config_id="provider", batch_coverage=coverage)
    assert _character_stage_settings_for_run(settings, SimpleNamespace(**fields))._character_preference_continuation_v1
    for changes in (dict(requested_by_user_id="another-owner"), dict(batch_mode="full_review"),
                    dict(batch_coverage={key: value for key, value in coverage.items() if key != "preference_continuation_policy"})):
        run = SimpleNamespace(**(fields | changes))
        assert not _character_stage_settings_for_run(settings, run)._character_preference_continuation_v1


def test_recorder_revalidates_private_source_proof_and_old_runs_cannot_save_it(db):
    project, run, source = seed(db)
    source.content = TEXT
    source.content_sha256 = sha256(TEXT.encode()).hexdigest()
    identity = ScopeReviewSourceIdentity(run_input_id=source.id, document_id=source.document_id,
        document_version=source.document_version, content_sha256=source.content_sha256)
    chunk = CharacterSignalChunk(source.document_id, source.document_name, TEXT, 1, "draft")
    result, _ = review_preference_continuation(chunk=chunk, target=_target(), target_ordinal=1,
        source_identity=identity, frozen_content=TEXT, ranges=((2, 2),), provider=_Provider(),
        settings=_settings(), token_budget=30_000, remaining_deadline_seconds=60, monotonic=perf_counter)
    signal, = result.signals
    row = observation(source, observation_id=signal.id, character=signal.character, dimension=signal.dimension,
        trait_key=signal.trait_key, key_object=signal.key_object, statement=signal.statement,
        polarity=signal.polarity, stability=signal.stability, observation_kind=signal.observation_kind,
        preference_continuation_origin=signal.preference_continuation_origin,
        target_bound_target=signal.target_bound_target, target_bound_target_digest=signal.target_bound_target_digest,
        target_bound_target_ordinal=signal.target_bound_target_ordinal,
        target_bound_object_relation=signal.target_bound_object_relation,
        target_bound_object_basis_id=signal.target_bound_object_basis_id, evidence=signal.evidence)
    recorder = CharacterObservationRecorder()
    with pytest.raises(CharacterObservationIntegrityError, match="origin unauthorized"):
        recorder.record(db, run_id=run.id, project_id=project.id, observations=[row])
    run.batch_coverage = {"character_review_enabled": True,
                          "preference_continuation_policy": PREFERENCE_CONTINUATION_POLICY_V1}
    wrong = row.model_copy(update={"target_bound_object_basis_id": "L2:A19"})
    with pytest.raises(CharacterObservationIntegrityError, match="origin invalid"):
        recorder.record(db, run_id=run.id, project_id=project.id, observations=[wrong])
    recorder.record(db, run_id=run.id, project_id=project.id, observations=[row])
    persisted = db.get(CharacterObservationRow, (run.id, signal.id))
    assert persisted.payload["preference_continuation_origin"] == signal.preference_continuation_origin
    public, = project_character_observations(db, run)["items"]
    assert "preference_continuation_origin" not in public and public["statement"] == "把茶碗推回去"
