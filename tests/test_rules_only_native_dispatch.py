"""A real non-Celery launch in a disposable process; no scheduler substitutions.

The process boundary puts a hard bound on an unexpected stuck daemon. All
synchronization is with actual Python Thread objects and committed SQLite data.
This is ASGI TestClient coverage, not an installed daemon or Chromium test.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


_MARKER = "P142_NATIVE_RULES_ONLY_THREAD_CLAIM_RENEW_COMPLETE_JOIN_ZERO_MODEL"
_CHILD = "p142-scratch-child"
_LIMIT = 90


def test_rules_only_http_start_dispatches_and_releases_the_native_thread(tmp_path, capsys):
    import pytest

    if sys.platform != "linux":
        pytest.skip("native disposable subprocess is qualified only in the Linux test runner")
    scratch = tmp_path / "p142-owned"
    scratch.mkdir(mode=0o700)
    env = {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": str(scratch), "TMPDIR": str(scratch)}
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), _CHILD, str(scratch)],
            cwd=scratch, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=_LIMIT, check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("native dispatch child timed out and only that disposable process was terminated", pytrace=False)
    if proc.returncode:
        # Keep the stage name but do not dump auth secrets, headers, SQL or
        # model-shaped settings from a failing subprocess.
        stages = [line for line in proc.stdout.decode("utf-8", "replace").splitlines()
                  if line in {"P142_FAIL:preflight", "P142_FAIL:transport", "P142_FAIL:preflight_db",
                              "P142_FAIL:author", "P142_FAIL:offer_and_preview", "P142_FAIL:launch",
                              "P142_FAIL:observe_running", "P142_FAIL:join", "P142_FAIL:report",
                              "P142_FAIL:lease_teardown", "P142_FAIL:pool_teardown"}]
        pytest.fail("native dispatch child failed: " + (stages[-1] if stages else "unexpected child exit"),
                    pytrace=False)
    proof = json.loads((scratch / "p142-result.json").read_bytes())
    assert proof == {
        "one_real_202": True, "one_dispatch": True, "one_worker": True, "one_heartbeat_thread": True,
        "committed_running_lease": True, "checkpoint_renewed": True, "terminal_and_joined": True,
        "frozen_sources": 2, "forbidden_model_and_transport_attempts": 0,
        "active_connections_after_join": 0, "owned_connections_after_dispose": 0,
    }
    with capsys.disabled():
        print(_MARKER, flush=True)


def _child(scratch):
    import re
    import secrets
    import socket
    import stat
    import threading
    from hashlib import sha256
    from time import monotonic

    stage = "preflight"
    release_observation = threading.Event()
    client = None
    lock = threading.RLock()
    forbidden_calls = []

    def require(ok):
        if not ok:
            raise RuntimeError("native-dispatch gate")

    def denied(name):
        def stop(*_args, **_kwargs):
            with lock:
                forbidden_calls.append(name)
            raise AssertionError("prohibited boundary in native dispatch child: " + name)
        return stop

    try:
        require(sys.platform == "linux" and scratch.is_absolute() and scratch == Path.cwd() == scratch.resolve())
        info = scratch.stat()
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700 and not any(scratch.iterdir()))
        repo = Path(__file__).resolve().parents[1]
        require(repo.is_dir() and (repo / "app/main.py").is_file() and (repo / "alembic.ini").is_file())
        require(not any(name == "app" or name.startswith("app.") for name in sys.modules))
        sys.path.insert(0, str(repo))
        stage = "transport"

        # Guard this disposable child and any of its normal threads before
        # importing the app. Neither the Python client test transport nor the
        # event loop's internal socketpair is an outbound socket operation.
        audited = {"socket.connect", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname",
                   "socket.gethostbyaddr", "socket.bind", "subprocess.Popen", "os.system", "os.posix_spawn"}

        db_file = scratch / "owned.sqlite3"

        def audit(event_name, args):
            if event_name in audited:
                denied(event_name)()
            if event_name == "sqlite3.connect" and (not args or os.fspath(args[0]) != str(db_file)):
                denied("sqlite_outside_owned_file")()

        sys.addaudithook(audit)
        for obj, names in (
            (socket.socket, ("connect", "connect_ex", "sendto", "sendmsg")),
            (socket, ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr")),
        ):
            for name in names:
                if hasattr(obj, name):
                    setattr(obj, name, denied(name))

        import httpx
        from fastapi.testclient import TestClient
        from pydantic_settings import SettingsConfigDict
        from sqlalchemy import event, select
        from sqlalchemy.engine import URL

        httpx.HTTPTransport.handle_request = denied("sync_http_transport")
        httpx.AsyncHTTPTransport.handle_async_request = denied("async_http_transport")
        from app import config

        class NativeDispatchSettings(config.Settings):
            model_config = SettingsConfigDict(env_file=None, secrets_dir=None)
            character_review_requires_opt_in = True
            rules_only_author_choice_available = True

            @classmethod
            def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
                return (init_settings,)

        base_url = "https://native-dispatch-p142.invalid"
        unavailable_provider = "https://unreachable-p142.invalid"
        settings = NativeDispatchSettings(
            _env_file=None, deployment_environment="local", auth_mode="required",
            auth_secret_key=secrets.token_urlsafe(48), auth_cookie_secure=True, auth_cookie_samesite="lax",
            database_url=URL.create("sqlite+pysqlite", database=str(db_file)).render_as_string(hide_password=False),
            use_celery=False, cors_allowed_origins=base_url,
            enable_model_extraction=True, enable_character_consistency=True,
            enable_review_agent=False, enable_embeddings=False,
            enable_issue_evidence_review=False, enable_evidence_investigator=False,
            openai_base_url=unavailable_provider + "/v1", openai_api_key="", embedding_api_key="",
            account_model_allowed_origins=unavailable_provider, local_model_gateway_enabled=False,
            account_model_keyring_file="", account_model_keyring_json="",
            account_model_local_key_path=str(scratch / "never-created.key"),
        )
        config.get_settings = lambda: settings

        from app import account_provider, auth, db, main, provider_credentials, service
        from app.embeddings import OpenAICompatibleEmbeddingProvider
        from app.provider import OpenAICompatibleProvider
        from app.review_input_format import REVIEW_FORMAT_COVERAGE_KEY, RULES_ONLY_IDENTITY
        from app.time_utils import utc_now_naive
        from tests.test_review_batch import _document
        from tests.test_rules_only_real_session import _issued, _offer, _plan, _sent
        from tests.test_rules_only_format_platform import EXECUTION, POLICY

        stage = "preflight_db"
        require(main.Thread is threading.Thread and service.Thread is threading.Thread
                and main.execute_analysis is service.execute_analysis and not main.app.dependency_overrides
                and main.rules_only_author_entry_enabled() and main.settings is settings
                and auth.get_settings() is settings and service.get_settings() is settings)
        require(main.SessionLocal is auth.SessionLocal is service.SessionLocal is db.SessionLocal)
        engine = db.engine
        require(engine.url.get_backend_name() == "sqlite" and engine.url.database == str(db_file)
                and db_file.parent == scratch and not db_file.exists())
        db.init_db()
        require(db_file.is_file() and not db_file.is_symlink())
        opened, borrowed = set(), {}
        for source, names in (
            (main, ("account_provider_runtime", "bind_account_provider_to_run", "enforce_daily_model_budget")),
            (service, ("runtime_for_analysis_run", "_CharacterConsistencyAccountingProvider", "configured_cost_usd")),
            (account_provider, ("account_provider_runtime", "runtime_for_analysis_run",
                                "bind_account_provider_to_run", "_current_config", "_decrypt_row", "load_provider_keyring")),
            (provider_credentials, ("load_provider_keyring",)),
            (OpenAICompatibleProvider, ("__init__", "complete", "complete_with_tools")),
            (OpenAICompatibleEmbeddingProvider, ("__init__", "embed")),
        ):
            for name in names:
                setattr(source, name, denied(name))

        model_tables = (db.AccountProviderBindingRow.__tablename__, db.AccountProviderConfigRow.__tablename__)

        def check_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
            if any(name in statement.casefold() for name in model_tables):
                denied("account_model_sql")()

        def allocated(raw, _record):
            with lock:
                opened.add(id(raw))

        def taken(raw, _record, _proxy):
            with lock:
                borrowed[id(raw)] = threading.current_thread()

        def returned(raw, record):
            with lock:
                key = id(raw) if raw is not None else record.info.get("p142_raw_id")
                borrowed.pop(key, None)

        def remember(raw, record, _proxy):
            record.info["p142_raw_id"] = id(raw)

        def closed(raw, _record):
            with lock:
                opened.discard(id(raw))

        # Any idle connection in the already-owned pool (if any) is closed
        # before accounting is armed. This is still the exact same app engine.
        engine.dispose()
        event.listen(engine, "before_cursor_execute", check_sql)
        event.listen(engine, "connect", allocated)
        event.listen(engine, "checkout", remember)
        event.listen(engine, "checkout", taken)
        event.listen(engine, "checkin", returned)
        event.listen(engine, "close", closed)
        with db.SessionLocal() as session:
            require(session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1)
            live = session.connection().exec_driver_sql("PRAGMA database_list").all()
            require([Path(row[2]).resolve() for row in live if row[1] == "main"] == [db_file])
        require(not borrowed)

        stage = "author"
        client = TestClient(main.app, base_url=base_url, follow_redirects=False)
        require(client.get("/api/v1/auth/me").status_code == 401)
        registered = client.post("/api/v1/auth/register", json={
            "email": "tide-rope-author@native-dispatch-p142.invalid", "password": "p142-synthetic-phrase-only",
            "display_name": "泊舟绳合成作者",
        })
        require(registered.status_code == 201)
        cookie, csrf = _issued(client, registered)
        actor = registered.json()["user"]["id"]
        project = client.post("/api/v1/projects", json={"name": "泊舟绳规则线程隔离"})
        require(project.status_code == 201)
        _sent(project, cookie, csrf)
        project_id = project.json()["id"]
        history_body = "# 清点旧物\n\n@fact subject=系岛绳 predicate=绳身材质 value=亚麻\n"
        target_fact = "@fact subject=系岛绳 predicate=绳身材质 value=丝绸"
        json_body = '{\r\n  "directives": [\r\n    ' + json.dumps(target_fact, ensure_ascii=True) + '\r\n  ]\r\n}\r\n'
        history = _document(client, project_id, name="rope-register.md", role="chapter",
                            publication="published", content=history_body)
        draft = _document(client, project_id, name="rope-arrival.md", role="chapter",
                          publication="draft", content="那条绳挂在门边。")
        target = _document(client, project_id, name="rope-structured.json", role="chapter",
                           publication="draft", content=json_body, replace_document_id=draft["id"])
        require((target["name"], target["version"], target["uploaded_format"], target["replaces_document_id"])
                == (draft["name"], 2, "json", draft["id"]))
        source_set = {(history["id"], 1, "backgrounds"), (target["id"], 2, "targets")}
        launch = f"/api/v1/projects/{project_id}/analysis-runs"
        intent = {"mode": "draft_review", "character_review_enabled": False, "target_document_ids": [target["id"]]}

        stage = "offer_and_preview"
        offered = client.post(launch + "/input-plan", json=intent)
        _sent(offered, cookie, csrf)
        offer = _offer(offered, source_set)
        listed, typed, plan = _plan(client, launch + "/input-plan", intent, offer)
        _sent(listed, cookie, csrf)
        with db.SessionLocal() as session:
            require(not session.scalars(select(db.AnalysisRunRow.id)).all() and not forbidden_calls)

        # Only record these exact code identities. The production dispatcher,
        # Thread class, start(), worker and heartbeat are never replaced.
        codes = {
            main.dispatch_analysis.__code__: "dispatch", service.execute_analysis.__code__: "worker",
            service.claim_analysis_run.__code__: "claim", service._renew_execution_lease.__code__: "renew",
            service.ExecutionLeaseHeartbeat._run.__code__: "heartbeat", service.emit.__code__: "emit",
        }
        seen = []
        rendezvous = {}
        committed_progress = threading.Event()
        timed_out = threading.Event()

        def profile(frame, trace, value):
            action = codes.get(frame.f_code)
            if trace not in ("call", "return") or action is None:
                return
            local = frame.f_locals
            run_id = local["self"].run_id if action == "heartbeat" else local.get("run_id")
            if type(run_id) is not str:
                return
            thread = threading.current_thread()
            if action in ("dispatch", "worker", "heartbeat") or (
                action in ("claim", "renew") and trace == "return" and value is True
            ):
                with lock:
                    seen.append((action, trace, run_id, thread))
            if action != "emit" or trace != "return" or value is not True:
                return
            # The bounded rendezvous is after the real emit() commit and only
            # on its actual worker. Never pause while that worker owns a
            # checked-out SQL connection; never read token or message values.
            with lock:
                is_worker = ("worker", "call", run_id, thread) in seen
                free = thread not in borrowed.values()
                pause = not rendezvous and is_worker and free
                if pause:
                    rendezvous.update(run_id=run_id, thread=thread)
                    committed_progress.set()
            if pause and not release_observation.wait(12):
                timed_out.set()

        stage = "launch"
        require(threading.getprofile() is None)
        threading.setprofile(profile)
        accepted = client.post(launch, headers={"Idempotency-Key": "synthetic-p142-single-start"}, json={
            **typed, "expected_review_plan_signature": plan["plan_signature"],
            "rules_only_confirmation": plan["rules_only_confirmation"],
        })
        _sent(accepted, cookie, csrf)
        require(accepted.status_code == 202 and accepted.json()["deduplicated"] is False)
        run_id = accepted.json()["id"]
        require(type(run_id) is str and re.fullmatch(r"[a-f0-9-]{36}", run_id))

        stage = "observe_running"
        try:
            require(committed_progress.wait(20) and not timed_out.is_set() and rendezvous["run_id"] == run_id)
            worker = rendezvous["thread"]
            require(worker.daemon and worker is not threading.current_thread() and worker.is_alive())
            with db.SessionLocal() as session:
                state = session.execute(select(db.AnalysisRunRow.status, db.AnalysisRunRow.requested_by_user_id,
                    db.AnalysisRunExecutionRow.attempt_no, db.AnalysisRunExecutionRow.worker_token.is_not(None),
                    db.AnalysisRunExecutionRow.claimed_at, db.AnalysisRunExecutionRow.lease_expires_at,
                    db.AnalysisRunExecutionRow.last_heartbeat_at).join(
                    db.AnalysisRunExecutionRow, db.AnalysisRunExecutionRow.run_id == db.AnalysisRunRow.id,
                ).where(db.AnalysisRunRow.id == run_id)).one()
                require(tuple(state[:4]) == ("running", actor, 1, True)
                        and state[4] <= state[6] < state[5] and utc_now_naive() < state[5] and worker.is_alive())
        finally:
            release_observation.set()

        stage = "join"
        until = monotonic() + 30
        worker.join(max(0, until - monotonic()))
        require(not worker.is_alive() and not timed_out.is_set())
        with lock:
            observed = tuple(seen)
        require(all(entry[2] == run_id for entry in observed))
        require(sum(action == "dispatch" and trace == "call" for action, trace, _run, _thread in observed) == 1)
        require([(entry[1], entry[3]) for entry in observed if entry[0] == "worker"] == [
            ("call", worker), ("return", worker),
        ])
        require([entry[3] for entry in observed if entry[0] == "claim"] == [worker])
        require(("renew", "return", run_id, worker) in observed)   # synchronous checkpoint renewal
        helper, = [entry[3] for entry in observed if entry[0] == "heartbeat" and entry[1] == "call"]
        require(helper is not worker and helper.daemon and helper.name == "analysis-lease-" + run_id)
        helper.join(max(0, until - monotonic()))
        require(not helper.is_alive() and ("heartbeat", "return", run_id, helper) in observed)
        threading.setprofile(None)
        require(not borrowed and not forbidden_calls)

        stage = "lease_teardown"
        with db.SessionLocal() as session:
            finished, = session.scalars(select(db.AnalysisRunRow)).all()
            require((finished.id, finished.status, finished.requested_by_user_id, finished.provider_config_id,
                     finished.provider_identity) == (run_id, "completed", actor, None, RULES_ONLY_IDENTITY))
            require((finished.prompt_tokens, finished.completion_tokens, finished.estimated_cost_usd) == (0, 0, 0))
            require(finished.batch_coverage["review_execution"] == EXECUTION
                    and finished.batch_coverage[REVIEW_FORMAT_COVERAGE_KEY]["policy"] == POLICY)
            final_lease = session.execute(select(db.AnalysisRunExecutionRow.attempt_no,
                db.AnalysisRunExecutionRow.worker_token.is_(None), db.AnalysisRunExecutionRow.lease_expires_at.is_(None),
                db.AnalysisRunExecutionRow.claimed_at, db.AnalysisRunExecutionRow.last_heartbeat_at).where(
                db.AnalysisRunExecutionRow.run_id == run_id,
            )).one()
            require(tuple(final_lease[:3]) == (1, True, True)
                    and final_lease.claimed_at == state[4] and final_lease.last_heartbeat_at >= state[6])
            terminals = session.execute(select(db.RunEventRow.stage, db.RunEventRow.progress).where(
                db.RunEventRow.run_id == run_id, db.RunEventRow.stage.in_(("completed", "failed", "cancelled")),
            )).all()
            require(terminals == [("completed", 100)])

        stage = "report"
        run_url = f"/api/v1/analysis-runs/{run_id}"
        status = client.get(run_url)
        _sent(status, cookie)
        require(status.status_code == 200 and status.json()["id"] == run_id and status.json()["status"] == "completed")
        require(status.json()["model_execution"]["planned_source"] == "deterministic_only"
                and status.json()["model_execution"]["status"] == "not_used")
        issues = client.get(run_url + "/issues")
        _sent(issues, cookie)
        require(issues.status_code == 200)
        issue, = issues.json()
        require((issue["report_class"], issue["category"]) == ("formal", "fact_conflict"))
        frozen = {history["id"]: (1, history_body), target["id"]: (2, json_body)}
        require(len(issue["evidence"]) == 2 and {span["document_id"] for span in issue["evidence"]} == set(frozen))
        for index, span in enumerate(issue["evidence"]):
            reader = client.get(run_url + "/evidence-preview", params={
                "kind": "issue", "item_id": issue["id"], "evidence_index": index,
            })
            _sent(reader, cookie)
            require(reader.status_code == 200)
            result = reader.json()
            version, original = frozen[span["document_id"]]
            require(result["run"] == {"id": run_id, "project_id": project_id}
                    and (result["reference"]["kind"], result["reference"]["item_id"],
                         result["reference"]["evidence_index"]) == ("issue", issue["id"], index)
                    and result["reference"]["document_id"] == span["document_id"]
                    and result["reference"]["text"] == original.splitlines()[2]
                    and result["reference"]["line_start"] == result["reference"]["line_end"] == 3
                    and result["source"]["source_run_id"] == run_id and result["source"]["provenance"] == "run_input"
                    and result["source"]["document_version"] == version
                    and result["source"]["availability"] == "full_context"
                    and result["source"]["content_sha256"] == sha256(original.encode()).hexdigest()
                    and [line["text"] for line in result["lines"]] == original.splitlines())

        stage = "pool_teardown"
        client.close()
        client = None
        require(not borrowed and not forbidden_calls and not worker.is_alive() and not helper.is_alive())
        engine.dispose()
        require(not opened and not borrowed and not forbidden_calls and not (scratch / "never-created.key").exists())
        with (scratch / "p142-result.json").open("x", encoding="utf-8") as out:
            json.dump({
                "one_real_202": True, "one_dispatch": True, "one_worker": True, "one_heartbeat_thread": True,
                "committed_running_lease": True, "checkpoint_renewed": True, "terminal_and_joined": True,
                "frozen_sources": 2, "forbidden_model_and_transport_attempts": 0,
                "active_connections_after_join": 0, "owned_connections_after_dispose": 0,
            }, out)
        return 0
    except Exception:
        print("P142_FAIL:" + stage, flush=True)
        return 1
    finally:
        # On failure keep traps installed and do not dispose a live engine.
        # The isolated child exits (or the parent deadline terminates it).
        release_observation.set()
        if client is not None:
            client.close()


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != _CHILD:
        raise SystemExit(2)
    raise SystemExit(_child(Path(sys.argv[2])))
