"""Real in-process offer/confirmation endpoints in a disposable SQLite database.

P129 already exercises the worker; these cases stop before dispatch execution.
The model-binding fixture uses a nonfunctional envelope and real SQL guard.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from sqlalchemy import select

from app import auth, main, rules_only_confirmation, service
from app.auth import AuthContext, get_auth_context
from app.db import AnalysisRunRow, LOCAL_USER_ID, LOCAL_WORKSPACE_ID
from app.review_input_format import REVIEW_FORMAT_COVERAGE_KEY, RULES_ONLY_IDENTITY
from tests.test_cross_format_review_platform import cross_format_api
from tests.test_rules_only_format_platform import (
    BODY, EXECUTION, JSON_FACT, POLICY, _documents, _require_owner_csrf, _snapshot,
    _FOREIGN_AUTHOR_ID, _FOREIGN_WORKSPACE_ID, _OTHER_AUTHOR_ID, zero_model_tripwires,
)


def _preview(state, sample, csrf, *, intent=None):
    return state.client.post(sample.launch + "/input-plan", headers=csrf,
                             json=sample.legacy if intent is None else intent)


def _no_plan(response, status, code=None):
    assert response.status_code == status, response.text
    data = response.json()
    assert "plan_signature" not in data and "id" not in data
    if code is not None:
        assert data["detail"]["code"] == code
    return data["detail"]


def _offer(response, sample):
    detail = _no_plan(response, 409, "review_format_policy_incompatible")
    assert set(detail) == {"code", "message", "rules_only_offer"}
    assert response.headers["cache-control"] == "private, no-store"
    offer = detail["rules_only_offer"]
    assert isinstance(offer, dict) and set(offer) == {
        "schema", "project_id", "execution", "scope_sha256", "intent", "targets", "backgrounds",
    }
    assert offer["schema"] == "rules-only-offer-v1" and re.fullmatch(r"[a-f0-9]{64}", offer["scope_sha256"])
    assert offer["project_id"] == sample.project_id and offer["execution"] == EXECUTION
    assert offer["intent"] == {
        "mode": "draft_review", "sensitivity": "balanced", "no_formal_context_expected": False,
        "character_review_enabled": False, "requested_target_document_ids": [sample.target["id"]],
    }
    for group, document, publication in (
        ("targets", sample.target, "draft"), ("backgrounds", sample.history, "published"),
    ):
        (row,) = offer[group]
        assert set(row) == {
            "document_id", "document_name", "document_version", "document_role",
            "publication_status", "resolution_state", "narrative_scope", "context_revision", "scope_sha256",
        }
        assert (row["document_id"], row["document_name"], row["document_version"]) == (
            document["id"], document["name"], document["version"],
        )
        assert (row["document_role"], row["publication_status"], row["resolution_state"]) == (
            "chapter", publication, "confirmed",
        )
        assert row["narrative_scope"]["timeline_key"] == "main"
        assert row["context_revision"] == document["narrative_context"]["context_revision"]
        assert row["scope_sha256"] == document["narrative_context"]["scope_sha256"]
    assert not any(v in response.text for v in ("plan_signature", "content_sha256", "authority_sha256", "provider", JSON_FACT))
    return offer


def _replace_target(state, sample, csrf, content):
    response = state.client.post(sample.root + "/documents/text", headers=csrf, json={
        "name": "opening-current.json", "replace_document_id": sample.target["id"], "document_role": "chapter",
        "content": content,
        "narrative_context": {"resolution_state": "confirmed", "publication_status": "draft",
                              "scope": {"timeline_key": "main"}},
    })
    assert response.status_code == 201, response.text
    current = response.json()
    assert (current["name"], current["version"], current["uploaded_format"]) == (sample.target["name"], 3, "json")
    assert current["id"] != sample.target["id"] and current["replaces_document_id"] == sample.target["id"]
    return current



def _local_author(state, monkeypatch, **identity):
    settings, csrf = _require_owner_csrf(state, monkeypatch, **identity)
    local = settings.model_copy(update={
        "auth_mode": "required", "deployment_environment": "local", "use_celery": False,
    })
    monkeypatch.setattr(main, "settings", local)
    monkeypatch.setattr(auth, "get_settings", lambda: local)
    monkeypatch.setattr(service, "get_settings", lambda: local)
    return local, csrf


def _explicit(sample, offer):
    return {**sample.intent, "rules_only_offer_scope": offer["scope_sha256"]}


def _require_plan(response, offer):
    assert response.status_code == 200, response.text
    plan = response.json()
    assert response.headers["cache-control"] == "private, no-store"
    assert re.fullmatch(r"[a-f0-9]{64}", plan["plan_signature"])
    assert re.fullmatch(r"[0-9]{1,12}\.[a-f0-9]{64}", plan["rules_only_confirmation"])
    assert plan["rules_only_offer_scope"] == offer["scope_sha256"]
    assert plan["targets"] == offer["targets"] and plan["backgrounds"] == offer["backgrounds"]
    assert plan["intent"] == {**offer["intent"], "review_execution": EXECUTION}
    return plan


def _signed(explicit, plan):
    return {**explicit, "rules_only_confirmation": plan["rules_only_confirmation"],
            "expected_review_plan_signature": plan["plan_signature"]}


def _not_retryable(response, code="review_rules_only_unavailable"):
    detail = _no_plan(response, 409, code)
    assert set(detail) == {"code", "message"}


def test_rules_only_offer_and_preview_never_start_before_independent_author_confirmation(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys,
):
    state = cross_format_api
    client = state.client
    sample = _documents(state)
    settings, csrf = _local_author(state, monkeypatch)

    legacy = _no_plan(_preview(state, sample, csrf), 409, "review_format_policy_incompatible")
    assert set(legacy) == {"code", "message"}
    baseline = _snapshot(state)
    # This isolated settings class is the same per-instance ClassVar mechanism
    # used by Local Pro. No production config or application main is modified.
    monkeypatch.setattr(type(settings), "rules_only_author_choice_available", True)
    clock = SimpleNamespace(now=1_800_000_000)
    monkeypatch.setattr(rules_only_confirmation, "time", SimpleNamespace(time=lambda: clock.now))
    offer = _offer(_preview(state, sample, csrf), sample)
    assert offer == _offer(_preview(state, sample, csrf), sample)
    assert _snapshot(state) == baseline and state.dispatched == []
    explicit = _explicit(sample, offer)

    _not_retryable(_preview(state, sample, csrf, intent=sample.intent))
    _not_retryable(_preview(state, sample, csrf, intent={**explicit, "mode": "baseline_build",
                                                      "target_document_ids": None}))
    _not_retryable(_preview(state, sample, csrf, intent={**explicit, "rules_only_offer_scope": "0"*64}),
                   "review_input_plan_changed")
    assert _snapshot(state) == baseline and state.dispatched == []

    plan = _require_plan(_preview(state, sample, csrf, intent=explicit), offer)
    assert _snapshot(state) == baseline and state.dispatched == []
    payload = _signed(explicit, plan)
    malformed_confirmation = "invalid-short-lived-receipt"
    malformed = client.post(sample.launch, headers=csrf, json={
        **payload, "rules_only_confirmation": malformed_confirmation,
    })
    assert malformed.status_code == 422 and malformed_confirmation not in malformed.text
    misplaced = _preview(state, sample, csrf, intent={
        **explicit, "rules_only_confirmation": plan["rules_only_confirmation"],
    })
    assert misplaced.status_code == 422 and plan["rules_only_confirmation"] not in misplaced.text
    for invalid in (
        {k: v for k, v in payload.items() if k != "rules_only_confirmation"},
        {**payload, "rules_only_confirmation": plan["rules_only_confirmation"].split(".")[0] + "." + "0"*64},
        {k: v for k, v in payload.items() if k != "expected_review_plan_signature"},
        {k: v for k, v in payload.items() if k != "review_execution"},
    ):
        _not_retryable(client.post(sample.launch, headers=csrf, json=invalid))
    _not_retryable(client.post(sample.launch, headers=csrf,
                              json={**payload, "expected_review_plan_signature": "0"*64}))
    _no_plan(client.post(sample.launch, json=payload), 403)
    assert plan["rules_only_confirmation"].split(".")[0] == str(clock.now)
    clock.now += 600  # Actual previously authentic token; cutoff, not a forged timestamp/MAC.
    _not_retryable(client.post(sample.launch, headers=csrf, json=payload))
    assert _snapshot(state) == baseline and state.dispatched == []
    renewed = _require_plan(_preview(state, sample, csrf, intent=explicit), offer)
    assert renewed["plan_signature"] == plan["plan_signature"]
    assert renewed["rules_only_confirmation"] != plan["rules_only_confirmation"]
    payload = _signed(explicit, renewed)
    assert _snapshot(state) == baseline and state.dispatched == []

    accepted = client.post(sample.launch, headers={**csrf, "Idempotency-Key": "rules-only-offer-proof"},
                           json=payload)
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]
    assert state.dispatched == [run_id]
    # Genuine, queued submission; do not repeat P129's worker proof here.
    with state.sessions() as db:
        row, = list(db.scalars(select(AnalysisRunRow)))
        assert (row.id, row.status, row.requested_by_user_id) == (run_id, "queued", LOCAL_USER_ID)
        assert row.provider_config_id is None and row.provider_identity == RULES_ONLY_IDENTITY
        assert row.batch_coverage["review_execution"] == EXECUTION
        assert row.batch_coverage[REVIEW_FORMAT_COVERAGE_KEY]["policy"] == POLICY
        assert row.batch_coverage["expected_review_plan_signature"] == plan["plan_signature"]
        assert "rules_only_confirmation" not in row.batch_coverage
    assert zero_model_tripwires == [] and state.attempts == []
    with capsys.disabled():
        print("P130_NATIVE_OFFER_AND_CONFIRMATION_SEPARATE_FROM_START", flush=True)


def test_rules_only_offer_is_author_scoped_and_changes_after_actual_revision(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys,
):
    state = cross_format_api
    sample = _documents(state)
    settings, csrf = _local_author(state, monkeypatch)
    monkeypatch.setattr(type(settings), "rules_only_author_choice_available", True)
    baseline = _snapshot(state)
    _no_plan(_preview(state, sample, {}), 403)
    offer = _offer(_preview(state, sample, csrf), sample)
    intended = _explicit(sample, offer)
    plan = _require_plan(_preview(state, sample, csrf, intent=intended), offer)

    with monkeypatch.context() as unauthorized:
        unauthorized.setitem(main.app.dependency_overrides, get_auth_context, lambda: AuthContext(
            user_id=LOCAL_USER_ID, workspace_id=LOCAL_WORKSPACE_ID, role="owner", anonymous=True,
        ))
        detail = _no_plan(_preview(state, sample, {}), 409, "review_format_policy_incompatible")
        assert "rules_only_offer" not in detail
    def same_actor_session(session_id):
        return AuthContext(user_id=LOCAL_USER_ID, workspace_id=LOCAL_WORKSPACE_ID, role="owner",
                           anonymous=False, session_id=session_id,
                           csrf_hash=auth._digest_token(csrf["X-CSRF-Token"], settings))

    with monkeypatch.context() as no_session:
        no_session.setitem(main.app.dependency_overrides, get_auth_context, lambda: same_actor_session(None))
        assert "rules_only_offer" not in _no_plan(
            _preview(state, sample, csrf), 409, "review_format_policy_incompatible",
        )
        _not_retryable(_preview(state, sample, csrf, intent=intended))
        _not_retryable(state.client.post(sample.launch, headers=csrf, json=_signed(intended, plan)))
    with monkeypatch.context() as other_session:
        other_session.setitem(main.app.dependency_overrides, get_auth_context,
                              lambda: same_actor_session("fresh-synthetic-session"))
        new_session_offer = _offer(_preview(state, sample, csrf), sample)
        assert new_session_offer["scope_sha256"] != offer["scope_sha256"]
        _not_retryable(_preview(state, sample, csrf, intent=intended), "review_input_plan_changed")
        _not_retryable(state.client.post(sample.launch, headers=csrf, json=_signed(intended, plan)))
    _, other_csrf = _local_author(state, monkeypatch, user_id=_OTHER_AUTHOR_ID)
    other = _offer(_preview(state, sample, other_csrf), sample)
    assert other["scope_sha256"] != offer["scope_sha256"]
    _not_retryable(_preview(state, sample, other_csrf, intent=intended), "review_input_plan_changed")
    _not_retryable(state.client.post(sample.launch, headers=other_csrf, json=_signed(intended, plan)))
    _, outside_csrf = _local_author(state, monkeypatch, user_id=_FOREIGN_AUTHOR_ID, workspace_id=_FOREIGN_WORKSPACE_ID)
    _no_plan(_preview(state, sample, outside_csrf), 404)
    assert _snapshot(state) == baseline and state.dispatched == []

    _, csrf = _local_author(state, monkeypatch)
    new_target = _replace_target(state, sample, csrf, BODY)
    actual = type(sample)(**vars(sample))
    actual.target = new_target
    actual.legacy = {**sample.legacy, "target_document_ids": [new_target["id"]]}
    actual.intent = {**actual.legacy, "review_execution": EXECUTION}
    observed = _snapshot(state)
    fresh = _offer(_preview(state, actual, csrf), actual)
    assert fresh["scope_sha256"] != offer["scope_sha256"]
    _no_plan(_preview(state, sample, csrf, intent=intended), 404)
    _not_retryable(_preview(state, actual, csrf, intent=_explicit(actual, offer)), "review_input_plan_changed")
    _not_retryable(state.client.post(sample.launch, headers=csrf, json=_signed(_explicit(actual, offer), plan)),
                   "review_input_plan_changed")
    assert _snapshot(state) == observed and state.dispatched == [] and zero_model_tripwires == []
    with capsys.disabled():
        print("P130_NATIVE_OFFER_AUTHOR_SCOPE_AND_CURRENT_REVISION", flush=True)


@pytest.mark.parametrize("unsupported", [False, True])
def test_rules_only_offer_never_replaces_repair_or_unsupported_source_guidance(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys, unsupported,
):
    state = cross_format_api
    sample = _documents(state)
    settings, csrf = _local_author(state, monkeypatch)
    monkeypatch.setattr(type(settings), "rules_only_author_choice_available", True)
    body = (json.dumps({"directives": [JSON_FACT]}) if unsupported
            else json.dumps({"directives": [JSON_FACT, {"not": "a directive"}]}))
    current = _replace_target(state, sample, csrf, body)
    intent = {**sample.legacy, "target_document_ids": [current["id"]]}
    baseline = _snapshot(state)
    detail = _no_plan(_preview(state, sample, csrf, intent=intent), 409, "review_format_policy_incompatible")
    assert "rules_only_offer" not in detail
    if unsupported:
        assert set(detail) == {"code", "message"}
    else:
        assert set(detail) == {"code", "message", "repair_only"}
        repair, = detail["repair_only"]["items"]
        assert (repair["document_id"], repair["document_version"], repair["invalid_item_index"]) == (
            current["id"], 3, 2,
        )
    assert _snapshot(state) == baseline and state.dispatched == [] and zero_model_tripwires == []
    with capsys.disabled():
        print("P130_NATIVE_NO_OFFER_UNLOCATABLE_JSON" if unsupported else
              "P130_NATIVE_REPAIR_ONLY_NOT_REPLACED_BY_OFFER", flush=True)



def test_rules_only_validation_never_echoes_a_real_session_confirmation(
    cross_format_api, zero_model_tripwires, monkeypatch, caplog, capsys,
):
    state = cross_format_api
    client = state.client
    sample = _documents(state)
    settings, csrf = _local_author(state, monkeypatch)
    monkeypatch.setattr(type(settings), "rules_only_author_choice_available", True)

    offer = _offer(_preview(state, sample, csrf), sample)
    explicit = _explicit(sample, offer)
    plan = _require_plan(_preview(state, sample, csrf, intent=explicit), offer)
    confirmation = plan["rules_only_confirmation"]
    # Credentials, CSRF, checksum, authentic MAC and its suffix are all
    # synthetic sentinels. Do not insert any into expected diagnostic text.
    secret = settings.auth_secret_key
    canaries = (
        confirmation, confirmation.split(".", 1)[1], secret,
        csrf["X-CSRF-Token"], plan["plan_signature"],
    )
    before = _snapshot(state)
    caplog.clear()
    capsys.readouterr()

    def post_raw(url, value):
        return client.post(url, headers={**csrf, "Content-Type": "application/json"},
                           content=json.dumps(value, separators=(",", ":")).encode("utf-8"))

    def check_no_echo(response, label):
        captured = capsys.readouterr()
        evidence = (response.text, caplog.text, captured.out, captured.err)
        if any(value in text for value in canaries for text in evidence):
            caplog.clear()
            pytest.fail(f"{label}: protected value was reflected (value withheld)", pytrace=False)

    def errors(response, expected, label):
        check_no_echo(response, label)
        assert response.status_code == 422, label
        envelope = response.json()
        assert set(envelope) == {"detail"} and type(envelope["detail"]) is list
        detail = envelope["detail"]
        assert all(type(error) is dict and set(error) == {"type", "loc", "msg"}
                   and type(error["msg"]) is str and error["msg"] for error in detail)
        assert sorted((tuple(error["loc"]), error["type"]) for error in detail) == sorted(expected)

    safe_body_types = {"model_attributes_type", "model_type"}
    with caplog.at_level("DEBUG"):
        for suffix, valid in (("/input-plan", explicit), ("", _signed(explicit, plan))):
            route = sample.launch + suffix
            label = "preview_route" if suffix else "launch_route"

            # A request-model boundary can carry the whole malformed body in
            # FastAPI's error "input", even when there is no field-level loc.
            response = post_raw(route, [{"rules_only_confirmation": confirmation}, secret])
            check_no_echo(response, f"{label}/top_level_array")
            assert response.status_code == 422
            error, = response.json()["detail"]
            assert set(error) == {"type", "loc", "msg"}
            assert error["loc"] == ["body"] and error["type"] in safe_body_types

            # These are known, unrelated enum fields. Their fixed locations
            # can be retained; the caller-provided values must not be.
            response = post_raw(route, {**valid, "sensitivity": confirmation, "mode": secret})
            errors(response, [(("body", "sensitivity"), "literal_error"), (("body", "mode"), "literal_error")],
                   f"{label}/unrelated_field_values")

            # The MAC can be placed in an extra key and otherwise would
            # survive in FastAPI's dynamic loc, independent of error input.
            response = post_raw(route, {**valid, f"extra_{confirmation}": secret})
            errors(response, [(("body",), "extra_forbidden")], f"{label}/dynamic_extra_name")

            without_offer = {**sample.legacy, "mode": "legacy-control-invalid-enum"}
            errors(post_raw(route, without_offer), [(("body", "mode"), "literal_error")],
                   f"{label}/legacy_validation")

        errors(post_raw(sample.launch + "/input-plan", {**explicit, "rules_only_confirmation": confirmation}),
               [(("body",), "extra_forbidden")], "preview/known_sibling_key_is_still_extra")

        # Unrelated route keeps ordinary FastAPI validation, using a public
        # benign canary to demonstrate its input/field loc was not modified.
        public = ["legacy-public-validation-control"]
        unrelated = post_raw(sample.root + "/documents/text", {"name": "control.md", "content": public})
        check_no_echo(unrelated, "unrelated_route")
        assert unrelated.status_code == 422
        error, = unrelated.json()["detail"]
        assert error["type"] == "string_type" and error["loc"] == ["body", "content"]
        assert error["input"] == public

    assert _snapshot(state) == before and not state.dispatched and not zero_model_tripwires and not state.attempts
    with capsys.disabled():
        print("P131_NATIVE_CONFIRMATION_VALIDATION_NO_REFLECTION", flush=True)
