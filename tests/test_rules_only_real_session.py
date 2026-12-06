"""Real-session, in-process ASGI regression of the rules-only review contract.

The fixture uses isolated Alembic SQLite, synthetic identities and inputs, no
lifespan or listener. Dispatch is recorded, then the production worker runs
exactly that persisted job. Neither authentication nor review is substituted.
"""
from __future__ import annotations

import json
import re
import socket
from hashlib import sha256
from http.cookies import SimpleCookie
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from app import account_provider, auth, main, service
from app.config import Settings
from app.db import (
    AccountProviderBindingRow, AccountProviderConfigRow, AnalysisDiagnosticRow,
    AnalysisRunRow, AuthSessionRow, ProjectRow, enable_sqlite_foreign_keys,
)
from app.embeddings import OpenAICompatibleEmbeddingProvider
from app.provider import OpenAICompatibleProvider
from app.report_export import _quoted
from app.review_input_format import REVIEW_FORMAT_COVERAGE_KEY, RULES_ONLY_IDENTITY
from tests.test_project_import_foundation_migration import _config
from tests.test_review_batch import _document
from tests.test_rules_only_format_platform import EXECUTION, POLICY, _snapshot


_ORIGIN = "https://lantern-rules-session.invalid"
_PROVIDER_ORIGIN = "https://unreachable-rules-session.invalid"
_SOURCE_FACT = "@fact subject=测风木梭 predicate=梭身材质 value=香樟"
_TARGET_FACT = "@fact subject=测风木梭 predicate=梭身材质 value=青石"
_HISTORY = "# 晴角仓入账记录\n\n" + _SOURCE_FACT + "\n"
_BODY = '{\r\n  "directives": [\r\n    ' + json.dumps(_TARGET_FACT, ensure_ascii=True) + '\r\n  ]\r\n}\r\n'


def _provider_rows(conn, owner):
    binding = conn.execute(select(AccountProviderBindingRow.__table__).where(
        AccountProviderBindingRow.user_id == owner,
    )).one()
    config = conn.execute(select(AccountProviderConfigRow.__table__).where(
        AccountProviderConfigRow.id == binding.current_config_id,
    )).one()
    return binding, config


@pytest.fixture
def isolated_session_review(tmp_path, monkeypatch):
    url = URL.create("sqlite+pysqlite", database=str(tmp_path.resolve() / "native-rules-session.sqlite"))
    command.upgrade(_config(str(url)), "head")
    engine = create_engine(url, connect_args={"check_same_thread": False})
    enable_sqlite_foreign_keys(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    # Factory-equivalent opt-in class flags, no factory or runtime secrets.
    class SessionReviewSettings(Settings):
        character_review_requires_opt_in = True
        rules_only_author_choice_available = True

    settings = SessionReviewSettings.model_construct(
        database_url=str(url), deployment_environment="local", auth_mode="required",
        auth_secret_key="synthetic-p136-session-auth-signing-key-never-used-outside-tests",
        auth_cookie_secure=True, auth_cookie_samesite="lax", use_celery=False,
        openai_base_url=_PROVIDER_ORIGIN + "/v1", openai_api_key="", embedding_api_key="",
        account_model_allowed_origins=_PROVIDER_ORIGIN, local_model_gateway_enabled=False,
        enable_model_extraction=True, enable_character_consistency=True,
        enable_embeddings=False, enable_review_agent=False,
        enable_evidence_investigator=False, enable_issue_evidence_review=False,
    )
    for module in (main, service, auth):
        monkeypatch.setattr(module, "SessionLocal", session_factory)
    monkeypatch.setattr(main, "settings", settings)
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    assert Settings.rules_only_author_choice_available is False
    assert main.rules_only_author_entry_enabled() is True
    assert auth.get_auth_context not in main.app.dependency_overrides
    assert auth.require_csrf not in main.app.dependency_overrides

    blocked, dispatched = [], []
    monkeypatch.setattr(main, "dispatch_analysis", dispatched.append)

    def tripwire(name):
        def stop(*_args, **_kwargs):
            blocked.append(name)
            raise AssertionError(f"offline rules-only test touched {name}")
        return stop

    for source, names in (
        (main, ("account_provider_runtime", "bind_account_provider_to_run", "enforce_daily_model_budget")),
        (service, ("runtime_for_analysis_run", "_CharacterConsistencyAccountingProvider", "configured_cost_usd")),
        (account_provider, ("account_provider_runtime", "runtime_for_analysis_run",
                            "bind_account_provider_to_run", "_decrypt_row", "load_provider_keyring", "_current_config")),
        (OpenAICompatibleProvider, ("__init__", "complete", "complete_with_tools")),
        (OpenAICompatibleEmbeddingProvider, ("__init__", "embed")),
        (httpx.HTTPTransport, ("handle_request",)),
        (httpx.AsyncHTTPTransport, ("handle_async_request",)),
        (socket.socket, ("connect", "connect_ex", "sendto")),
        (socket, ("getaddrinfo",)),
    ):
        for name in names:
            monkeypatch.setattr(source, name, tripwire(name))

    forbidden = (AccountProviderBindingRow.__tablename__, AccountProviderConfigRow.__tablename__)
    fixture_connection = None

    def reject_provider_sql(conn, _cursor, statement, _params, _context, _executemany):
        if conn is not fixture_connection and any(table in statement.casefold() for table in forbidden):
            blocked.append("account_provider_sql")
            raise AssertionError("rules-only consulted provider metadata")

    def isolated_provider_fixture(owner, *, seed=False):
        nonlocal fixture_connection
        # The bypass is only this explicit test-owned Connection, never a
        # SessionLocal connection used by HTTP or the worker.
        with engine.begin() as conn:
            fixture_connection = conn
            try:
                if seed:
                    base_url = _PROVIDER_ORIGIN + "/v1"
                    config_id = str(uuid4())
                    conn.execute(AccountProviderConfigRow.__table__.insert().values(
                        id=config_id, user_id=owner, created_by_user_id=owner, revision=1,
                        base_url=base_url, model_name="unreachable-fixture",
                        endpoint_sha256=account_provider.provider_endpoint_sha256(base_url),
                        state="usable", secret_ciphertext=bytes(32), secret_nonce=bytes(12),
                        encryption_key_id="synthetic-no-key", secret_schema_version=1,
                    ))
                    conn.execute(AccountProviderBindingRow.__table__.insert().values(
                        user_id=owner, current_config_id=config_id, lock_version=1,
                    ))
                return _provider_rows(conn, owner)
            finally:
                fixture_connection = None

    main.write_limiter.events.clear()
    local_client = TestClient(main.app, base_url=_ORIGIN, follow_redirects=False)
    new_client = TestClient(main.app, base_url=_ORIGIN, follow_redirects=False)
    event.listen(engine, "before_cursor_execute", reject_provider_sql)
    try:
        yield local_client, new_client, session_factory, dispatched, blocked, isolated_provider_fixture
        assert not blocked
    finally:
        event.remove(engine, "before_cursor_execute", reject_provider_sql)
        new_client.close()
        local_client.close()
        engine.dispose()
        main.write_limiter.events.clear()


def _issued(client, response):
    csrf = response.headers["X-CSRF-Token"]
    session = client.cookies.get(auth.SESSION_COOKIE)
    session_headers = [row for row in response.headers.get_list("set-cookie")
                       if row.startswith(auth.SESSION_COOKIE + "=")]
    if not (len(session_headers) == 1 and "HttpOnly" in session_headers[0] and "Secure" in session_headers[0]
            and session and csrf and client.cookies.get(auth.CSRF_COOKIE) == csrf):
        pytest.fail("native secure session/CSRF pair was not issued", pytrace=False)
    client.headers["X-CSRF-Token"] = csrf
    return session, csrf


def _sent(response, session, csrf=None):
    cookies = SimpleCookie(response.request.headers.get("cookie", ""))
    if auth.SESSION_COOKIE not in cookies or cookies[auth.SESSION_COOKIE].value != session:
        pytest.fail("request did not carry its server-issued session", pytrace=False)
    if csrf is not None and (response.request.headers.get("X-CSRF-Token") != csrf
                             or auth.CSRF_COOKIE not in cookies or cookies[auth.CSRF_COOKIE].value != csrf):
        pytest.fail("request did not use this session's server-issued CSRF", pytrace=False)


def _offer(response, sources):
    assert response.status_code == 409 and response.headers["Cache-Control"] == "private, no-store"
    detail = response.json()["detail"]
    assert set(detail) == {"code", "message", "rules_only_offer"}
    assert detail["code"] == "review_format_policy_incompatible"
    offer = detail["rules_only_offer"]
    assert set(offer) == {"schema", "project_id", "execution", "scope_sha256", "intent", "targets", "backgrounds"}
    assert offer["schema"] == "rules-only-offer-v1" and offer["execution"] == EXECUTION
    assert {(item["document_id"], item["document_version"], group)
            for group in ("targets", "backgrounds") for item in offer[group]} == sources
    return offer


def _plan(client, preview_url, ordinary, offer):
    intent = {**ordinary, "review_execution": EXECUTION, "rules_only_offer_scope": offer["scope_sha256"]}
    response = client.post(preview_url, json=intent)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "private, no-store"
    plan = response.json()
    assert plan["intent"] == {**offer["intent"], "review_execution": EXECUTION}
    assert (plan["targets"], plan["backgrounds"]) == (offer["targets"], offer["backgrounds"])
    assert plan["rules_only_offer_scope"] == offer["scope_sha256"]
    if not (re.fullmatch(r"[a-f0-9]{64}", plan.get("plan_signature") or "")
            and re.fullmatch(r"[0-9]{1,12}\.[a-f0-9]{64}", plan.get("rules_only_confirmation") or "")):
        pytest.fail("native V3 preview proof shape is not supported", pytrace=False)
    return response, intent, plan


def test_owner_rules_only_confirmation_requires_its_real_session_and_runs_once(isolated_session_review, capsys):
    author, other_session, sessions, dispatched, blocked, provider_fixture = isolated_session_review
    state = SimpleNamespace(sessions=sessions)
    credentials = {"email": "wind-shuttle-author@rules-session.invalid", "password": "synthetic-only-test-passphrase"}
    assert author.get("/api/v1/auth/me").status_code == 401
    registered = author.post("/api/v1/auth/register", json={**credentials, "display_name": "测风木梭作者"})
    assert registered.status_code == 201
    cookie_a, csrf_a = _issued(author, registered)
    owner = author.get("/api/v1/auth/me")
    assert owner.status_code == 200
    _sent(owner, cookie_a)
    identity = owner.json()
    assert identity["mode"] == "required"
    assert (identity["workspace"]["kind"], identity["workspace"]["role"]) == ("personal", "owner")
    author_id = identity["user"]["id"]

    provider_fixture(author_id, seed=True)
    seeded = provider_fixture(author_id)
    assert (seeded[0].user_id, seeded[0].current_config_id, seeded[1].user_id, seeded[1].state) == (
        author_id, seeded[1].id, author_id, "usable",
    )

    project = author.post("/api/v1/projects", json={"name": "晴角仓木梭：仅规则会话合成"})
    assert project.status_code == 201
    _sent(project, cookie_a, csrf_a)
    project_id = project.json()["id"]
    history = _document(author, project_id, name="loft-history.md", role="chapter",
                        publication="published", content=_HISTORY)
    draft = _document(author, project_id, name="loft-opening.md", role="chapter",
                      publication="draft", content="风向牌已经搬到窗前。")
    target = _document(author, project_id, name="loft-structured.json", role="chapter",
                       publication="draft", replace_document_id=draft["id"], content=_BODY)
    assert (target["name"], target["version"], target["uploaded_format"], target["replaces_document_id"]) == (
        draft["name"], 2, "json", draft["id"],
    )

    sources = {(target["id"], 2, "targets"), (history["id"], 1, "backgrounds")}
    launch = f"/api/v1/projects/{project_id}/analysis-runs"
    preview_url = launch + "/input-plan"
    ordinary = {"mode": "draft_review", "character_review_enabled": False, "target_document_ids": [target["id"]]}
    before = _snapshot(state)
    initial = author.post(preview_url, json=ordinary)
    _sent(initial, cookie_a, csrf_a)
    offer_a = _offer(initial, sources)
    assert offer_a["project_id"] == project_id
    plan_response_a, intent_a, plan_a = _plan(author, preview_url, ordinary, offer_a)
    _sent(plan_response_a, cookie_a, csrf_a)
    assert _snapshot(state) == before and not dispatched

    # Both cookie jars are live for the same registered author, so rejection
    # cannot be explained by another workspace, a logged-out session or a changed source.
    assert other_session.get("/api/v1/auth/me").status_code == 401
    logged = other_session.post("/api/v1/auth/login", json=credentials)
    assert logged.status_code == 200
    cookie_b, csrf_b = _issued(other_session, logged)
    if cookie_a == cookie_b or csrf_a == csrf_b:
        pytest.fail("login did not issue an independent session and CSRF pair", pytrace=False)
    for client, cookie in ((author, cookie_a), (other_session, cookie_b)):
        who = client.get("/api/v1/auth/me")
        assert who.status_code == 200 and who.json() == identity
        _sent(who, cookie)
    with sessions() as db:
        rows = db.execute(select(AuthSessionRow.id, AuthSessionRow.revoked_at).where(
            AuthSessionRow.user_id == author_id,
        )).all()
        assert len(rows) == 2 and len({row.id for row in rows}) == 2 and all(row.revoked_at is None for row in rows)

    wrong_csrf = other_session.post(preview_url, headers={"X-CSRF-Token": csrf_a}, json=ordinary)
    assert wrong_csrf.status_code == 403
    stale_offer = other_session.post(preview_url, json=intent_a)
    _sent(stale_offer, cookie_b, csrf_b)
    assert stale_offer.status_code == 409 and stale_offer.json()["detail"]["code"] == "review_input_plan_changed"
    initial_b = other_session.post(preview_url, json=ordinary)
    _sent(initial_b, cookie_b, csrf_b)
    offer_b = _offer(initial_b, sources)
    assert offer_b["targets"] == offer_a["targets"] and offer_b["backgrounds"] == offer_a["backgrounds"]
    assert offer_b["scope_sha256"] != offer_a["scope_sha256"]
    plan_response_b, intent_b, plan_b = _plan(other_session, preview_url, ordinary, offer_b)
    _sent(plan_response_b, cookie_b, csrf_b)
    assert plan_b["plan_signature"] == plan_a["plan_signature"]
    if plan_b["rules_only_confirmation"] == plan_a["rules_only_confirmation"]:
        pytest.fail("separate login minted the same confirmation", pytrace=False)
    # Use B's current valid scope and plan and change only the confirmation.
    # This cannot pass by failing the old-scope comparison instead of the MAC.
    rejected = other_session.post(launch, json={
        **intent_b, "expected_review_plan_signature": plan_b["plan_signature"],
        "rules_only_confirmation": plan_a["rules_only_confirmation"],
    })
    _sent(rejected, cookie_b, csrf_b)
    assert rejected.status_code == 409
    assert set(rejected.json()) == {"detail"} and rejected.json()["detail"]["code"] == "review_rules_only_unavailable"
    assert _snapshot(state) == before and not dispatched and not blocked

    started = author.post(launch, headers={"Idempotency-Key": "synthetic-p136-first-confirmed"},
                          json={**intent_a, "expected_review_plan_signature": plan_a["plan_signature"],
                                "rules_only_confirmation": plan_a["rules_only_confirmation"]})
    _sent(started, cookie_a, csrf_a)
    assert started.status_code == 202
    run_id = started.json()["id"]
    assert started.json()["deduplicated"] is False and dispatched == [run_id]
    with sessions() as db:
        queued, = db.scalars(select(AnalysisRunRow)).all()
        assert (queued.id, queued.status, queued.requested_by_user_id, queued.project_id) == (
            run_id, "queued", author_id, project_id,
        )
        assert db.get(ProjectRow, queued.project_id).workspace_id == identity["workspace"]["id"]
    service.execute_analysis(run_id, raise_on_failure=True)
    with sessions() as db:
        run, = db.scalars(select(AnalysisRunRow)).all()
        assert (run.id, run.status, run.provider_identity, run.provider_config_id) == (
            run_id, "completed", RULES_ONLY_IDENTITY, None,
        )
        assert (run.prompt_tokens, run.completion_tokens, run.estimated_cost_usd) == (0, 0, 0)
        marker = run.batch_coverage[REVIEW_FORMAT_COVERAGE_KEY]
        assert (marker["policy"], marker["member_count"], marker["review_plan_signature"]) == (
            POLICY, 2, plan_a["plan_signature"],
        )
        assert run.batch_coverage["review_execution"] == EXECUTION
        assert "rules_only_confirmation" not in run.batch_coverage
        diag = db.get(AnalysisDiagnosticRow, run_id).payload
        assert diag["model"]["used"] is False and diag["model"]["provider_calls"] == []
        assert diag["rules_only_execution"] == {"profile": EXECUTION, "model_requested": False}

    run_url = f"/api/v1/analysis-runs/{run_id}"
    report = author.get(run_url)
    _sent(report, cookie_a)
    assert report.status_code == 200 and report.json()["status"] == "completed"
    assert report.json()["input_snapshot_available"] is True
    assert report.json()["model_execution"]["status"] == "not_used"
    assert report.json()["model_execution"]["planned_source"] == "deterministic_only"
    issues = author.get(run_url + "/issues")
    _sent(issues, cookie_a)
    assert issues.status_code == 200
    issue, = issues.json()
    assert (issue["report_class"], issue["category"]) == ("formal", "fact_conflict")
    expected = {history["id"]: (history["name"], 1, _HISTORY), target["id"]: (target["name"], 2, _BODY)}
    assert len(issue["evidence"]) == 2 and {span["document_id"] for span in issue["evidence"]} == set(expected)
    for i, span in enumerate(issue["evidence"]):
        name, version, body = expected[span["document_id"]]
        reader = author.get(run_url + "/evidence-preview",
                            params={"kind": "issue", "item_id": issue["id"], "evidence_index": i})
        _sent(reader, cookie_a)
        assert reader.status_code == 200 and reader.headers["Cache-Control"] == "no-store"
        page = reader.json()
        assert page["run"] == {"id": run_id, "project_id": project_id}
        assert page["source"]["source_run_id"] == run_id and page["source"]["provenance"] == "run_input"
        assert page["source"]["availability"] == "full_context" and page["source"]["document_version"] == version
        assert page["source"]["content_sha256"] == sha256(body.encode()).hexdigest()
        assert page["reference"] == {
            "kind": "issue", "item_id": issue["id"], "evidence_index": i, "document_id": span["document_id"],
            "document_name": name, "line_start": 3, "line_end": 3, "text": body.splitlines()[2],
        }
        assert [line["text"] for line in page["lines"]] == body.splitlines()
    markdown = author.get(run_url + "/export.md")
    _sent(markdown, cookie_a)
    assert markdown.status_code == 200 and "一致性问题：1 条" in markdown.text
    assert all("\n".join(_quoted(body.splitlines()[2])) in markdown.text
               for _name, _version, body in expected.values())

    assert provider_fixture(author_id) == seeded
    assert dispatched == [run_id] and not blocked
    with capsys.disabled():
        print("P136_NATIVE_RULES_ONLY_REAL_SESSION_HMAC_FROZEN_BOTH_ZERO_MODEL", flush=True)
