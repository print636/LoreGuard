"""Synthetic exact-route coverage of the dormant, explicit rules-only path.

The shared fixture migrates disposable SQLite and uses in-process ASGI.
Identity is synthetic; CSRF, imports, authoring, plan, worker, readers and
exports are production code. The tests seed unreachable synthetic provider
metadata; no provider service or credential store is used.
"""
from __future__ import annotations

import json
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from xml.sax.saxutils import escape
from zipfile import ZipFile

import pytest
from sqlalchemy import event, select

from app import account_provider, auth, main, service
from app.auth import AuthContext, get_auth_context
from app.db import (
    AccountProviderBindingRow, AccountProviderConfigRow, AnalysisDiagnosticRow,
    AnalysisRecordRow, AnalysisRunComparisonRow, AnalysisRunExecutionRow,
    AnalysisRunInputReviewFormatRow, AnalysisRunInputRow, AnalysisRunRow,
    DocumentNarrativeContextRevisionRow, DocumentRevisionReviewFormatRow, DocumentRow,
    DocumentUploadReceiptRow, IssueRow, LOCAL_USER_ID, LOCAL_WORKSPACE_ID, RunEventRow,
    UserRow, WorkspaceMemberRow, WorkspaceRow,
)
from app.embeddings import OpenAICompatibleEmbeddingProvider
from app.parser import STRUCTURED_INPUT_EXCLUSIONS_KEY
from app.provider import OpenAICompatibleProvider
from app.report_export import _quoted
from app.review_input_format import REVIEW_FORMAT_COVERAGE_KEY, RULES_ONLY_IDENTITY
from tests.test_cross_format_review_platform import cross_format_api
from tests.test_docx_import import make_docx
from tests.test_review_batch import _document, _project


EXECUTION = "deterministic_rules_v1"
POLICY = "explicit-review-format-rules-only-v1"
PLAIN_HISTORY = "# 晴汀馆展签清单\n\n@fact subject=浮雕铭牌 predicate=牌面材质 value=黑铁\n"
JSON_FACT = "@fact subject=浮雕铭牌 predicate=牌面材质 value=象牙色瓷"
BODY = '{\r\n  "directives": [\r\n    ' + json.dumps(JSON_FACT, ensure_ascii=True) + '\r\n  ]\r\n}\r\n'
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PROVIDER_ORIGIN = "https://rules-only-fixture.invalid"
_PROVIDER_BASE_URL = _PROVIDER_ORIGIN + "/v1"
_PROVIDER_CONFIG_ID = "38976cb2-c69e-4e78-b603-c00bc9325f10"
_OTHER_AUTHOR_ID = "912931b5-a5c6-40d2-872e-b7f700a8c719"
_FOREIGN_AUTHOR_ID = "5c28acd3-0404-4d81-9a9d-b05415747e99"
_FOREIGN_WORKSPACE_ID = "21b0e2e5-9d79-413f-a239-870a287c64a6"


def _seed_provider_and_other_authors(state):
    # The origin is deliberately unroutable and the envelope has no registered
    # key. Do not initialize a keyring, decrypt, resolve DNS or call a provider.
    base_url = account_provider.normalize_provider_base_url(
        _PROVIDER_BASE_URL, allowed_origins=(_PROVIDER_ORIGIN,),
    )
    endpoint_sha = account_provider.provider_endpoint_sha256(base_url)
    with state.sessions.begin() as db:
        db.add_all([
            UserRow(id=_OTHER_AUTHOR_ID, email="coauthor@rules-only-fixture.invalid",
                    display_name="合成同作品作者", password_hash="not-a-login-hash"),
            UserRow(id=_FOREIGN_AUTHOR_ID, email="foreign@rules-only-fixture.invalid",
                    display_name="合成其它空间作者", password_hash="not-a-login-hash"),
            WorkspaceRow(id=_FOREIGN_WORKSPACE_ID, name="合成其它空间"),
            AccountProviderConfigRow(
                id=_PROVIDER_CONFIG_ID, user_id=LOCAL_USER_ID, created_by_user_id=LOCAL_USER_ID,
                revision=1, base_url=base_url, model_name="synthetic-unreachable-model",
                endpoint_sha256=endpoint_sha, state="usable",
                secret_ciphertext=bytes(32), secret_nonce=bytes(12),
                encryption_key_id="synthetic-not-registered", secret_schema_version=1,
            ),
        ])
        db.flush()
        db.add_all([
            WorkspaceMemberRow(workspace_id=LOCAL_WORKSPACE_ID, user_id=_OTHER_AUTHOR_ID, role="owner"),
            WorkspaceMemberRow(workspace_id=_FOREIGN_WORKSPACE_ID, user_id=_FOREIGN_AUTHOR_ID, role="owner"),
            AccountProviderBindingRow(user_id=LOCAL_USER_ID, current_config_id=_PROVIDER_CONFIG_ID, lock_version=1),
        ])

    # Read back from a new session before adding the SQL tripwire, using the
    # production binding lookup but not the resolver or any secret operation.
    with state.sessions() as db:
        binding, config = account_provider._current_config(db, LOCAL_USER_ID)
        assert binding is not None and config is not None
        assert (binding.user_id, binding.current_config_id, binding.lock_version) == (
            LOCAL_USER_ID, _PROVIDER_CONFIG_ID, 1,
        )
        assert (config.id, config.user_id, config.revision, config.state, config.endpoint_sha256) == (
            _PROVIDER_CONFIG_ID, LOCAL_USER_ID, 1, "usable", endpoint_sha,
        )
        memberships = set(db.execute(select(
            WorkspaceMemberRow.user_id, WorkspaceMemberRow.workspace_id, WorkspaceMemberRow.role,
        ).where(WorkspaceMemberRow.user_id.in_([_OTHER_AUTHOR_ID, _FOREIGN_AUTHOR_ID]))))
        assert memberships == {
            (_OTHER_AUTHOR_ID, LOCAL_WORKSPACE_ID, "owner"),
            (_FOREIGN_AUTHOR_ID, _FOREIGN_WORKSPACE_ID, "owner"),
        }


def _provider_fixture_snapshot(state):
    # Test-only DB reads outside the guarded execution window. No envelope is
    # interpreted or exposed, and the snapshot isn't included in assertions' output.
    with state.sessions() as db:
        return (
            db.execute(select(AccountProviderBindingRow.__table__).where(
                AccountProviderBindingRow.user_id == LOCAL_USER_ID,
            )).one(),
            db.execute(select(AccountProviderConfigRow.__table__).where(
                AccountProviderConfigRow.id == _PROVIDER_CONFIG_ID,
            )).one(),
        )


@pytest.fixture
def zero_model_tripwires(cross_format_api, monkeypatch):
    state = cross_format_api
    _seed_provider_and_other_authors(state)
    seeded = _provider_fixture_snapshot(state)
    calls = []

    def trap(name):
        def blocked(*_args, **_kwargs):
            calls.append(name)
            raise AssertionError(f"rules-only touched prohibited model boundary: {name}")
        return blocked

    for source, names in (
        (main, ("account_provider_runtime", "bind_account_provider_to_run", "enforce_daily_model_budget")),
        (service, ("runtime_for_analysis_run", "_CharacterConsistencyAccountingProvider", "configured_cost_usd")),
        (account_provider, ("account_provider_runtime", "runtime_for_analysis_run",
                            "bind_account_provider_to_run", "_decrypt_row", "load_provider_keyring")),
        (OpenAICompatibleProvider, ("__init__",)),
        (OpenAICompatibleEmbeddingProvider, ("__init__",)),
    ):
        for name in names:
            monkeypatch.setattr(source, name, trap(name))

    forbidden_tables = (AccountProviderBindingRow.__tablename__, AccountProviderConfigRow.__tablename__)

    def no_account_provider_sql(_conn, _cursor, statement, _params, _context, _executemany):
        if any(table in statement.casefold() for table in forbidden_tables):
            calls.append("account_provider_sql")
            raise AssertionError("rules-only queried account provider metadata")

    with state.sessions() as db:
        engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", no_account_provider_sql)
    try:
        yield calls
        assert calls == [] and state.attempts == []
    finally:
        event.remove(engine, "before_cursor_execute", no_account_provider_sql)
    unchanged = _provider_fixture_snapshot(state) == seeded
    assert unchanged, "synthetic provider binding/config unexpectedly changed"


def _require_owner_csrf(
    state, monkeypatch, *, role="owner", user_id=LOCAL_USER_ID, workspace_id=LOCAL_WORKSPACE_ID,
):
    locked = state.settings.model_copy(update={
        "enable_model_extraction": True, "enable_character_consistency": True,
        "auth_secret_key": "synthetic-only-csrf-key-for-rules-platform",
        "account_model_allowed_origins": _PROVIDER_ORIGIN,
    })
    monkeypatch.setattr(main, "settings", locked)
    monkeypatch.setattr(auth, "get_settings", lambda: locked)
    monkeypatch.setattr(service, "get_settings", lambda: locked)
    token = f"synthetic-csrf-{user_id}-{workspace_id}"
    state.client.cookies.set(auth.CSRF_COOKIE, token)
    actor = AuthContext(user_id=user_id, workspace_id=workspace_id, role=role,
                        anonymous=False, session_id=f"synthetic-session-{user_id}",
                        csrf_hash=auth._digest_token(token, locked))
    monkeypatch.setitem(main.app.dependency_overrides, get_auth_context, lambda: actor)
    return locked, {"X-CSRF-Token": token}


def _documents(state):
    client = state.client
    project_id = _project(client)["id"]
    root = f"/api/v1/projects/{project_id}"
    history = _document(client, project_id, name="card-register.md", role="chapter",
                        publication="published", content=PLAIN_HISTORY)
    context = json.dumps({"resolution_state": "confirmed", "publication_status": "draft",
                          "scope": {"timeline_key": "main"}})
    word = make_docx(f"<w:p><w:r><w:t>{escape('晴汀馆旧版开馆稿')}</w:t></w:r></w:p>")
    response = client.post(root + "/documents", files={"file": ("opening.docx", word, DOCX_MIME)},
                           data={"document_role": "chapter", "narrative_context": context})
    assert response.status_code == 201, response.text
    original = response.json()
    assert (original["name"], original["version"], original["uploaded_format"]) == ("opening.docx", 1, "docx")
    response = client.post(root + "/documents",
                           files={"file": ("opening-facts.json", BODY.encode(), "application/json")},
                           data={"document_role": "chapter", "narrative_context": context,
                                 "replace_document_id": original["id"]})
    assert response.status_code == 201, response.text
    target = response.json()
    assert (target["name"], target["version"], target["uploaded_format"]) == ("opening.docx", 2, "json")
    assert (target["replaces_document_id"], target["replaces_document_version"]) == (original["id"], 1)
    legacy = {"mode": "draft_review", "character_review_enabled": False, "target_document_ids": [target["id"]]}
    return SimpleNamespace(
        project_id=project_id, root=root, launch=root + "/analysis-runs", history=history,
        original=original, target=target, legacy=legacy, intent={**legacy, "review_execution": EXECUTION},
        sources={history["id"]: (1, PLAIN_HISTORY, "background", history["name"]),
                 target["id"]: (2, BODY, "target", target["name"])},
    )


def _snapshot(state):
    models = (
        DocumentRow, DocumentNarrativeContextRevisionRow, DocumentRevisionReviewFormatRow, DocumentUploadReceiptRow,
        AnalysisRunRow, AnalysisRunInputRow, AnalysisRunInputReviewFormatRow, AnalysisRunExecutionRow,
        AnalysisDiagnosticRow, AnalysisRunComparisonRow, AnalysisRecordRow, IssueRow, RunEventRow,
    )
    with state.sessions() as db:
        return tuple(tuple(db.execute(select(model.__table__).order_by(*model.__table__.primary_key.columns)))
                     for model in models)


def _plan(state, sample, csrf, intent=None):
    response = state.client.post(sample.launch + "/input-plan", json=sample.intent if intent is None else intent,
                                 headers=csrf)
    assert response.status_code == 200, response.text
    return response.json()


def _start(state, sample, csrf, signature, *, intent=None, key=None):
    payload = {**(sample.intent if intent is None else intent)}
    if signature is not None:
        payload["expected_review_plan_signature"] = signature
    headers = {**csrf, **({"Idempotency-Key": key} if key else {})}
    return state.client.post(sample.launch, json=payload, headers=headers)


def test_rules_only_signed_owner_worker_keeps_exact_frozen_sources_without_provider(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys,
):
    state = cross_format_api
    client = state.client
    sample = _documents(state)
    # P125 compatibility control: both plans use the same live facts, but
    # only the explicit new intent may alter the signing material.
    inherited = _plan(state, sample, {}, intent=sample.legacy)
    assert "review_execution" not in inherited["intent"]
    _, csrf = _require_owner_csrf(state, monkeypatch)
    monkeypatch.setattr(main, "rules_only_author_entry_enabled", lambda: True)

    before = _snapshot(state)
    plan = _plan(state, sample, csrf)
    assert plan["intent"]["review_execution"] == EXECUTION
    signature = plan["plan_signature"]
    assert isinstance(signature, str) and len(signature) == 64 and signature != inherited["plan_signature"]
    assert [(row["document_id"], row["document_version"]) for row in plan["targets"]] == [(sample.target["id"], 2)]
    assert [(row["document_id"], row["document_version"]) for row in plan["backgrounds"]] == [(sample.history["id"], 1)]
    assert plan["structured_input_preflight"] == {"status": "checked", "items": [], "unchecked_count": 0}
    assert _snapshot(state) == before and not state.dispatched

    accepted = _start(state, sample, csrf, signature, key="synthetic-rules-author-1")
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]
    replay = _start(state, sample, csrf, signature, key="synthetic-rules-author-1")
    assert replay.status_code == 202 and replay.json()["id"] == run_id
    collision = _start(state, sample, csrf, signature, intent=sample.legacy, key="synthetic-rules-author-1")
    assert collision.status_code == 409 and collision.json()["detail"]["code"] == "idempotency_key_conflict"
    assert state.dispatched == [run_id]

    service.execute_analysis(run_id, raise_on_failure=True)
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "completed" and run.provider_config_id is None
        assert run.provider_identity == RULES_ONLY_IDENTITY
        assert (run.prompt_tokens, run.completion_tokens, run.estimated_cost_usd) == (0, 0, 0)
        assert run.batch_coverage["review_execution"] == EXECUTION
        marker = run.batch_coverage[REVIEW_FORMAT_COVERAGE_KEY]
        assert marker["policy"] == POLICY and marker["review_plan_signature"] == signature
        assert marker["member_count"] == 2 and marker["execution_profile"] == EXECUTION
        assert all(len(marker[key]) == 64 for key in ("authority_sha256", "context_sha256"))
        frozen = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert {row.document_id: (row.document_version, row.content, row.document_name) for row in frozen} == {
            k: (version, body, name) for k, (version, body, _role, name) in sample.sources.items()
        }
        assert all(row.content_sha256 == sha256(row.content.encode()).hexdigest() for row in frozen)
        assert {row.document_id: db.get(AnalysisRunInputReviewFormatRow, row.id).interpretation_kind
                for row in frozen} == {sample.history["id"]: "plain_text", sample.target["id"]: "json_directives"}
        diag = db.get(AnalysisDiagnosticRow, run_id).payload
        assert not diag.get(STRUCTURED_INPUT_EXCLUSIONS_KEY)
        assert diag["model"]["used"] is False and diag["model"]["enabled"] is False
        assert diag["model"]["provider_calls"] == []
        assert diag["character_consistency"]["enabled"] is False
        assert diag["rules_only_execution"] == {"profile": EXECUTION, "model_requested": False}
        warning_messages = list(db.scalars(select(RunEventRow.message).where(RunEventRow.run_id == run_id)))
        assert any("本次只按可定位的 JSON 显式事实核对结构化稿；原 JSON 文件未被改写。" in text
                   for text in warning_messages)
        accounting = diag.get("usage_accounting")
        if accounting is not None:
            assert all(accounting.get(k, 0) == 0 for k in (
                "logical_calls", "prompt_tokens", "completion_tokens", "charged_tokens",
            ))
            assert not accounting.get("provider_calls")
        issue, = list(db.scalars(select(IssueRow).where(IssueRow.run_id == run_id)))
        assert (issue.report_class, issue.category) == ("formal", "fact_conflict")
        assert issue.extra["subject"] == "浮雕铭牌" and issue.extra["predicate"] == "牌面材质"
        facts = [row for row in db.scalars(select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id))
                 if row.kind == "fact" and row.attrs.get("subject") == "浮雕铭牌"]
        assert len(facts) == 2
        record_by_doc = {row.evidence["document_id"]: row.id for row in facts}
        assert set(record_by_doc) == set(sample.sources)
        issue_id = issue.id

    run_url = f"/api/v1/analysis-runs/{run_id}"
    report_response = client.get(run_url)
    assert report_response.status_code == 200, report_response.text
    report = report_response.json()
    assert report["model_execution"]["planned_source"] == "deterministic_only"
    assert report["model_execution"]["status"] == "not_used"
    assert report["model_execution"]["configured"] is False
    assert report["prompt_tokens"] == report["completion_tokens"] == 0
    response = client.get(run_url + "/issues")
    assert response.status_code == 200, response.text
    persisted, = response.json()
    assert persisted["id"] == issue_id and persisted["report_class"] == "formal"
    assert len(persisted["evidence"]) == 2
    assert {row["document_id"] for row in persisted["evidence"]} == set(sample.sources)
    for index, span in enumerate(persisted["evidence"]):
        source_id = span["document_id"]
        version, body, _role, _name = sample.sources[source_id]
        assert span["line_start"] == span["line_end"] == 3 and span["text"] == body.splitlines()[2]
        for kind, item_id, evidence_index in (("issue", issue_id, index), ("record", record_by_doc[source_id], 0)):
            response = client.get(run_url + "/evidence-preview", params={
                "kind": kind, "item_id": item_id, "evidence_index": evidence_index,
            })
            assert response.status_code == 200, response.text
            proof = response.json()
            assert proof["run"] == {"id": run_id, "project_id": sample.project_id}
            assert proof["source"]["availability"] == "full_context" and proof["source"]["provenance"] == "run_input"
            assert proof["source"]["source_run_id"] == run_id and proof["source"]["document_version"] == version
            assert proof["source"]["content_sha256"] == sha256(body.encode()).hexdigest()
            assert proof["reference"]["text"] == body.splitlines()[2]
            assert proof["reference"]["line_start"] == proof["reference"]["line_end"] == 3
            assert [line["text"] for line in proof["lines"]] == body.splitlines()

    response = client.get(run_url + "/export.md")
    assert response.status_code == 200, response.text
    assert "一致性问题：1 条" in response.text and "第 3 行，版本 2" in response.text and "第 3 行，版本 1" in response.text
    assert all("\n".join(_quoted(body.splitlines()[2])) in response.text
               for _version, body, _role, _name in sample.sources.values())
    response = client.post(run_url + "/revision-packet.zip", headers=csrf, json={
        "issue_ids": [issue_id], "document_ids": list(sample.sources),
    })
    assert response.status_code == 200, response.text
    with ZipFile(BytesIO(response.content)) as archive:
        task = archive.read("修订任务.md").decode()
        assert "· v2，第 3 行" in task and "· v1，第 3 行" in task
        assert "原文未随包导出，或这处出处无法核对。" not in task.split("**原文位置**", 1)[1]
        assert sorted(archive.read(name) for name in archive.namelist()
                      if name not in ("资料目录.md", "修订任务.md")) == sorted(
            body.encode() for _version, body, _role, _name in sample.sources.values()
        )
    target_url = sample.root + "/documents/" + sample.target["id"] + "/publication-review-status"
    response = client.get(target_url, params={
        "document_version": 2, "context_revision": sample.target["narrative_context"]["context_revision"],
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "found" and response.json()["report"]["run_id"] == run_id
    assert response.json()["report"]["coverage"] == "rules_only"
    assert response.json()["report"]["character_review_enabled"] is False

    measured = _snapshot(state)
    impact = client.get(run_url + "/material-impact")
    assert impact.status_code == 200, impact.text
    assert impact.json()["recheck"]["can_prepare"] is False
    assert impact.json()["recheck"]["inputs_changed"] is None
    assert impact.json()["recheck"]["input_signature"] is None
    recheck = client.post(run_url + "/rechecks", json={}, headers=csrf)
    assert recheck.status_code == 409 and recheck.json()["detail"]["code"] == "recheck_review_format_incompatible"
    assert measured == _snapshot(state) and not zero_model_tripwires and state.dispatched == [run_id]
    with capsys.disabled():
        print("P127_RULES_ONLY_NATIVE_FROZEN_OUTPUT_ZERO_PROVIDER", flush=True)
        print("P128_RULES_ONLY_BOUND_ACCOUNT_FROZEN_OUTPUT_ZERO_PROVIDER", flush=True)


def test_rules_only_author_bound_signature_and_idempotency_scope(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys,
):
    state = cross_format_api
    sample = _documents(state)
    monkeypatch.setattr(main, "rules_only_author_entry_enabled", lambda: True)

    _, first_csrf = _require_owner_csrf(state, monkeypatch)
    first = _plan(state, sample, first_csrf)
    key = "synthetic-rules-author-scope"
    accepted = _start(state, sample, first_csrf, first["plan_signature"], key=key)
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]
    assert accepted.json()["deduplicated"] is False
    baseline = _snapshot(state)
    assert state.dispatched == [run_id]

    # Different real workspace members are supplied as synthetic AuthContext
    # instances: CSRF and routes are real; no login/session lookup is claimed.
    _, other_csrf = _require_owner_csrf(state, monkeypatch, user_id=_OTHER_AUTHOR_ID)
    missing = _start(state, sample, first_csrf, first["plan_signature"], key=key)
    assert missing.status_code == 403
    other = _plan(state, sample, other_csrf)
    assert other["intent"] == first["intent"]
    assert (other["project_id"], other["targets"], other["backgrounds"]) == (
        first["project_id"], first["targets"], first["backgrounds"],
    )
    assert other["plan_signature"] != first["plan_signature"]
    invalid = _start(state, sample, other_csrf, first["plan_signature"], key="synthetic-new-other-author")
    assert invalid.status_code == 409 and invalid.json()["detail"]["code"] == "review_input_plan_changed"
    for signature in (first["plan_signature"], other["plan_signature"]):
        duplicate = _start(state, sample, other_csrf, signature, key=key)
        assert duplicate.status_code == 409 and duplicate.json()["detail"]["code"] == "idempotency_key_conflict"
        assert "id" not in duplicate.json()
    assert _snapshot(state) == baseline and state.dispatched == [run_id]

    _, foreign_csrf = _require_owner_csrf(
        state, monkeypatch, user_id=_FOREIGN_AUTHOR_ID, workspace_id=_FOREIGN_WORKSPACE_ID,
    )
    foreign_plan = state.client.post(sample.launch + "/input-plan", json=sample.intent, headers=foreign_csrf)
    foreign_submit = _start(state, sample, foreign_csrf, first["plan_signature"], key=key)
    for response in (foreign_plan, foreign_submit):
        assert response.status_code == 404 and response.json() == {"detail": "项目不存在"}
    assert _snapshot(state) == baseline and state.dispatched == [run_id]

    _, restored_csrf = _require_owner_csrf(state, monkeypatch)
    replay = _start(state, sample, restored_csrf, first["plan_signature"], key=key)
    assert replay.status_code == 202 and replay.json()["id"] == run_id and replay.json()["deduplicated"] is True
    with state.sessions() as db:
        assert db.get(AnalysisRunRow, run_id).requested_by_user_id == LOCAL_USER_ID
    assert _snapshot(state) == baseline and state.dispatched == [run_id]
    assert zero_model_tripwires == [] and state.attempts == []
    with capsys.disabled():
        print("P128_RULES_ONLY_NATIVE_ACTOR_WORKSPACE_AND_IDEMPOTENCY_ISOLATED", flush=True)


def test_rules_only_dormant_by_default_and_rejects_non_author_stale_or_unproven_input(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys,
):
    state = cross_format_api
    client = state.client
    sample = _documents(state)
    legacy = _plan(state, sample, {}, intent=sample.legacy)
    settings, csrf = _require_owner_csrf(state, monkeypatch)

    def rejected(response, status, code=None):
        assert response.status_code == status, response.text
        if code:
            assert response.json()["detail"]["code"] == code
        assert "plan_signature" not in response.json()
        assert "repair_only" not in response.text

    initial = _snapshot(state)
    rejected(client.post(sample.launch + "/input-plan", json=sample.intent, headers=csrf),
             409, "review_rules_only_unavailable")
    rejected(_start(state, sample, csrf, legacy["plan_signature"]), 409)
    monkeypatch.setattr(main, "rules_only_author_entry_enabled", lambda: True)
    rejected(client.post(sample.launch + "/input-plan", json=sample.intent), 403)

    with monkeypatch.context() as member:
        _, member_csrf = _require_owner_csrf(state, member, role="editor")
        denied = client.post(sample.launch + "/input-plan", json=sample.intent, headers=member_csrf)
        rejected(denied, 409, "review_rules_only_unavailable")
    with monkeypatch.context() as anonymous:
        anonymous.setitem(main.app.dependency_overrides, get_auth_context, lambda: AuthContext(
            user_id=LOCAL_USER_ID, workspace_id=LOCAL_WORKSPACE_ID, role="owner", anonymous=True,
        ))
        denied = client.post(sample.launch + "/input-plan", json=sample.intent)
        rejected(denied, 409, "review_rules_only_unavailable")

    plan = _plan(state, sample, csrf)
    sig = plan["plan_signature"]
    omitted_choice = {k: v for k, v in sample.intent.items() if k != "character_review_enabled"}
    rejected(client.post(sample.launch + "/input-plan", json={**sample.intent, "review_execution": True},
                         headers=csrf), 422)
    missing_role = client.post(sample.launch + "/input-plan", json=omitted_choice, headers=csrf)
    rejected(missing_role, 409, "review_rules_only_unavailable")
    no_signature = _start(state, sample, csrf, None)
    rejected(no_signature, 409, "review_rules_only_unavailable")
    rejected(_start(state, sample, csrf, legacy["plan_signature"]), 409, "review_input_plan_changed")
    assert _start(state, sample, csrf, sig, intent=sample.legacy).status_code == 409

    for field in ("enable_review_agent", "enable_embeddings", "enable_evidence_investigator",
                  "enable_issue_evidence_review"):
        with monkeypatch.context() as changed:
            changed.setattr(main, "settings", settings.model_copy(update={field: True}))
            rejected(client.post(sample.launch + "/input-plan", json=sample.intent, headers=csrf),
                     409, "review_rules_only_unavailable")
            rejected(_start(state, sample, csrf, sig), 409)
    assert initial == _snapshot(state) and state.dispatched == []

    with state.sessions.begin() as db:
        row = db.get(DocumentRevisionReviewFormatRow, sample.target["id"])
        saved, row.content_sha256 = row.content_sha256, "0" * 64
    damaged = _snapshot(state)
    rejected(client.post(sample.launch + "/input-plan", json=sample.intent, headers=csrf), 409,
             "review_format_proof_unavailable")
    rejected(_start(state, sample, csrf, sig), 409)
    assert damaged == _snapshot(state)
    with state.sessions.begin() as db:
        db.get(DocumentRevisionReviewFormatRow, sample.target["id"]).content_sha256 = saved
    assert initial == _snapshot(state) and not zero_model_tripwires and state.dispatched == []

    malformed = client.post(sample.root + "/documents/text", headers=csrf, json={
        "name": "new-structured.json", "replace_document_id": sample.target["id"], "document_role": "chapter",
        "content": json.dumps({"directives": [JSON_FACT, {"not": "text"}]}),
        "narrative_context": {"resolution_state": "confirmed", "publication_status": "draft",
                              "scope": {"timeline_key": "main"}},
    })
    assert malformed.status_code == 201, malformed.text
    bad_target = malformed.json()
    assert (bad_target["name"], bad_target["version"], bad_target["uploaded_format"]) == ("opening.docx", 3, "json")
    after_replacement = _snapshot(state)
    rejected(client.post(sample.launch + "/input-plan",
                         json={**sample.intent, "target_document_ids": [bad_target["id"]]}, headers=csrf),
             409, "review_rules_only_unavailable")
    assert after_replacement == _snapshot(state) and not zero_model_tripwires and state.dispatched == []
    with capsys.disabled():
        print("P127_RULES_ONLY_NATIVE_DENIED_WITHOUT_SIDE_EFFECTS", flush=True)


@pytest.mark.parametrize("damage", [
    "extra-stage-drift", "marker-dropped", "marker-unknown", "intent-dropped", "existing-usage-ledger",
])
def test_rules_only_worker_refuses_drift_or_unbound_contract_and_cannot_retry(
    cross_format_api, zero_model_tripwires, monkeypatch, capsys, damage,
):
    state = cross_format_api
    sample = _documents(state)
    locked, csrf = _require_owner_csrf(state, monkeypatch)
    monkeypatch.setattr(main, "rules_only_author_entry_enabled", lambda: True)
    plan = _plan(state, sample, csrf)
    accepted = _start(state, sample, csrf, plan["plan_signature"])
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]

    if damage == "extra-stage-drift":
        bad = locked.model_copy(update={"enable_evidence_investigator": True})
        monkeypatch.setattr(service, "get_settings", lambda: bad)
    elif damage == "existing-usage-ledger":
        with state.sessions.begin() as db:
            db.add(AnalysisDiagnosticRow(run_id=run_id, payload={
                "usage_accounting": {"logical_calls": 1, "prompt_tokens": 0, "completion_tokens": 0},
            }))
    else:
        with state.sessions.begin() as db:
            run = db.get(AnalysisRunRow, run_id)
            coverage = dict(run.batch_coverage)
            if damage == "marker-dropped":
                del coverage[REVIEW_FORMAT_COVERAGE_KEY]
            elif damage == "marker-unknown":
                coverage[REVIEW_FORMAT_COVERAGE_KEY] = {
                    **coverage[REVIEW_FORMAT_COVERAGE_KEY], "policy": "synthetic-unknown-contract",
                }
            else:
                del coverage["review_execution"]
            run.batch_coverage = coverage

    service.execute_analysis(run_id)
    with state.sessions() as db:
        run = db.get(AnalysisRunRow, run_id)
        assert run.status == "failed" and run.error
        assert (run.prompt_tokens, run.completion_tokens, run.estimated_cost_usd) == (0, 0, 0)
        if damage == "existing-usage-ledger":
            assert db.get(AnalysisDiagnosticRow, run_id).payload == {
                "usage_accounting": {"logical_calls": 1, "prompt_tokens": 0, "completion_tokens": 0},
            }
        frozen = list(db.scalars(select(AnalysisRunInputRow).where(AnalysisRunInputRow.run_id == run_id)))
        assert len(frozen) == len(sample.sources)
        assert db.scalars(select(IssueRow).where(IssueRow.run_id == run_id)).all() == []
        assert db.scalars(select(AnalysisRecordRow).where(AnalysisRecordRow.run_id == run_id)).all() == []
        assert {row.document_id: row.content for row in frozen} == {
            k: body for k, (_version, body, _role, _name) in sample.sources.items()
        }
    final = _snapshot(state)
    response = state.client.post(f"/api/v1/analysis-runs/{run_id}/retry", headers=csrf)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "review_rules_only_unavailable"
    assert _snapshot(state) == final and state.dispatched == [run_id] and not zero_model_tripwires
    with capsys.disabled():
        print("P127_RULES_ONLY_NATIVE_WORKER_STOP_" + damage.upper().replace("-", "_"), flush=True)
