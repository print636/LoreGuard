"""Native migration and authenticated account-state isolation; not a browser test.

Two separate disposable Linux processes. Only the second seeds a synthetic
binding. The migrations, auth, handler, statements and results are native.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

_MARKER = "P148_NATIVE_MIGRATION_AUTH_EMPTY_STATUS_AND_RAW_CLOSE_OK"
_PRAGMA_DIAG = "P150_FIRST_DENIED_MIGRATION_PRAGMA"
# Names here are labels for a denial, not an authorization list.
_PRAGMA_NAMES = (
    "table_info", "table_xinfo", "index_list", "index_info", "index_xinfo", "foreign_key_list",
    "read_uncommitted", "foreign_keys", "database_list", "table_list",
)
_PRAGMA_AXES = (
    {"migration"},
    {"migration", "app", "other"},
    {"none", "migration-execute", "migration-table", "migration-index", "migration-txn-end", "other"},
    set(_PRAGMA_NAMES) | {"other"},
    {"exact", "case-folded", "other"},
    {"none", "empty", "onoff-literal", "integer", "identifier", "other"},
    {"none", "main", "temp", "other"},
    {"direct", "indirect"},
    {"owner", "other"},
)


def _pragma_refusal_detail(phase, mode, permit, name, arg, database, source, on_owner_thread):
    # No field of the emitted record is copied from a raw name, parameter,
    # SQL string, path, trigger, or exception. All labels are finite.
    name_enum, spelling = "other", "other"
    for known in _PRAGMA_NAMES:
        if type(name) is str and len(name) <= 32 and name.casefold() == known:
            name_enum, spelling = known, ("exact" if name == known else "case-folded")
            break
    if arg is None:
        arg_class = "none"
    elif type(arg) is not str or len(arg) > 160:
        arg_class = "other"
    elif arg == "":
        arg_class = "empty"
    elif arg.casefold() in {"on", "off", "true", "false", "yes", "no"}:
        arg_class = "onoff-literal"
    elif re.fullmatch(r"[+-]?[0-9]+", arg):
        arg_class = "integer"
    elif re.fullmatch(r"[a-zA-Z0-9_]+", arg):
        arg_class = "identifier"
    else:
        arg_class = "other"
    if permit is None:
        lane = "none"
    elif permit[0] == "migration-txn-end":
        lane = "migration-txn-end"
    elif permit[0] != "migration":
        lane = "other"
    elif permit[1] is None:
        lane = "migration-execute"
    else:
        lane = {"table": "migration-table", "index": "migration-index"}.get(permit[1][0], "other")
    phase_enum = "migration" if phase == "migration" else "other"
    mode_enum = "migration" if mode == "migration" else "app" if mode == "app" else "other"
    db_enum = "none" if database is None else "main" if database == "main" else "temp" if database == "temp" else "other"
    return ":".join((_PRAGMA_DIAG, phase_enum, mode_enum, lane, name_enum, spelling, arg_class,
                     db_enum, "direct" if source is None else "indirect", "owner" if on_owner_thread else "other"))


def _valid_pragma_refusal_line(line):
    if len(line) > 180:
        return False
    fields = line.split(":")
    return (len(fields) == len(_PRAGMA_AXES) + 1 and fields[0] == _PRAGMA_DIAG
            and all(value in allowed for value, allowed in zip(fields[1:], _PRAGMA_AXES)))


def test_native_authenticated_empty_provider_status(tmp_path, capsys):
    import pytest

    if sys.platform != "linux":
        pytest.skip("native provider qualification uses an isolated Linux subprocess")
    with TemporaryDirectory(prefix="native-provider-", dir=tmp_path) as root:
        for lane in ("empty", "present"):
            scratch = Path(root) / lane
            scratch.mkdir(mode=0o700)
            try:
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(Path(__file__).resolve()), lane, str(scratch)],
                    cwd=scratch, env={"HOME": str(scratch), "TMPDIR": str(scratch), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=100, check=False,
                )
            except subprocess.TimeoutExpired:
                pytest.fail("native provider qualification child timed out", pytrace=False)
            lines = result.stdout.decode("utf-8", "replace").splitlines()
            a_marker = "P148_NATIVE_MIGRATION_LAYER_A:" + lane
            layer_a = lines[:1] == [a_marker]
            if layer_a:
                with capsys.disabled():
                    print(a_marker, flush=True)
                lines = lines[1:]
            # Child emits at most one diagnostic adjacent to the existing
            # STOP token. Never print an unclassified line or trust a record
            # from a success or a different stage.
            if (not layer_a and result.returncode == 1 and len(lines) == 2
                    and _valid_pragma_refusal_line(lines[0]) and lines[1] == "STOP:migration:pragma"):
                with capsys.disabled():
                    print(lines[0], flush=True)
                lines = lines[1:]
            if not layer_a or result.returncode or len(lines) != 1 or result.stderr:
                approved = {f"STOP:{stage}{suffix}" for stage in (
                    "preflight", "migration", "application_engine", "register", "auth_controls", "status", "raw_replay", "teardown",
                ) for suffix in ("", ":protected-read", ":pragma", ":write", ":ddl", ":other-opcode")}
                stage = lines[0] if len(lines) == 1 and lines[0] in approved else "STOP:unclassified"
                pytest.fail(f"{lane} native provider qualification: {stage}", pytrace=False)
            assert json.loads(lines[0]) == {
                "migration_connections_closed": 1, "app_connection_closed": 1,
                "binding_executes": 1, "raw_replay": 1, "outbound_attempts": 0,
                "empty": lane == "empty", "missing_cookie_401": lane == "empty",
                "wrong_owner_gate": int(lane == "empty"), "stale_update_gate": int(lane == "empty"),
                "config_read_gate": int(lane == "present"),
            }
    with capsys.disabled():
        print(_MARKER, flush=True)


def _child(lane, scratch):
    import contextvars
    import logging
    import re
    import secrets
    import socket
    import sqlite3 as sql
    import sqlite3.dbapi2 as pysqlite
    import stat
    import threading
    from contextlib import closing
    from datetime import timedelta

    stage = "preflight"
    owner_thread = threading.get_ident()
    external, clients = [], []
    phase = "unarmed"
    filename = scratch / "owned.sqlite3"
    raw_connect = sql.connect
    opening = False
    connections, executing = {}, {}
    nullpool_seen, nullpool_closed, apppool_seen = [], [], []
    ddl_done, driver_blocks, ddl_negative = set(), [], []
    auth_denials, migration_txn_ends = [], []
    first_migration_pragma = None
    counters = dict(status=0, config=0, stale=0, wrong_owner=0, raw=0)
    active = contextvars.ContextVar("p148_request", default=None)
    pending = None
    status_driver_call = None
    expected_status_sql = None
    seed = []
    binding, configs = "account_provider_bindings", "account_provider_configs"
    protected = {binding, configs}
    auth_tables = {"users", "workspaces", "workspace_members", "auth_sessions"}
    indexes = {"ix_account_provider_configs_user_id": "user_id", "ix_account_provider_configs_state": "state"}
    ddl_columns = {configs: {"id", "user_id", "revision", "endpoint_sha256", "state", "created_by_user_id"},
                   binding: {"user_id", "current_config_id", "lock_version"}}
    ddl_catalog_columns = {
        configs: ("id", "user_id", "revision", "base_url", "model_name", "endpoint_sha256",
                  "secret_ciphertext", "secret_nonce", "encryption_key_id", "secret_schema_version",
                  "state", "created_by_user_id", "created_at", "superseded_at", "revoked_at",
                  "secret_rewrapped_at", "last_tested_at", "last_test_status", "last_test_category", "last_test_payload"),
        binding: ("user_id", "current_config_id", "lock_version", "created_at", "updated_at"),
    }
    write = {sql.SQLITE_DELETE, sql.SQLITE_INSERT, sql.SQLITE_UPDATE}
    route, host = "/api/v1/account/model-provider", "provider-status-p148.invalid"
    origin = "https://" + host

    class GateDenied(RuntimeError):
        pass

    def need(ok):
        if not ok:
            raise GateDenied("unqualified state")

    def forbidden(tag):
        def stop(*_args, **_kwargs):
            external.append(tag)
            raise GateDenied("forbidden capability")
        return stop

    def audit(event, args):
        if event in {"socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo",
                     "socket.gethostbyname", "socket.gethostbyaddr", "subprocess.Popen", "os.system", "os.posix_spawn"}:
            forbidden(event)()
        if event == "sqlite3.connect" and (not opening or threading.get_ident() != owner_thread
                                           or args != (str(filename),)):
            forbidden("unowned_database")()

    def migration_shape(text):
        # Only pinned 0013 CREATE operations can prepare protected columns.
        # Neither arbitrary index/ALTER nor any SELECT inherits this lane.
        for table in protected:
            if text.startswith(f"create table {table} (") and text.endswith(")"):
                if not re.search(r"\b(select|insert|update|delete|attach|pragma)\b|;", text.replace("on delete", "")):
                    return ("table", table)
        for index, column in indexes.items():
            if text == f"create index {index} on {configs} ({column})":
                return ("index", index)
        return None

    def protect(raw, action, a, b, database, source):
        mode, permit = connections[raw], executing.get(raw)
        deny, allow = sql.SQLITE_DENY, sql.SQLITE_OK
        if action in (sql.SQLITE_ATTACH, sql.SQLITE_DETACH) or (action == sql.SQLITE_FUNCTION and b == "load_extension"):
            return deny
        if action == sql.SQLITE_PRAGMA:
            if a in {"table_info", "table_xinfo", "index_list", "index_info", "index_xinfo", "foreign_key_list"}:
                return allow if (mode == phase == "migration" and permit is not None
                                 and database in {None, "main", "temp"}
                                 and isinstance(b, str) and re.fullmatch(r"[a-zA-Z0-9_]+", b)) else deny
            if (a in {"read_uncommitted", "foreign_keys"} and b is None) or (
                a == "foreign_keys" and str(b).lower() == "on" and mode == "app" and phase == "prepare"
            ):
                return allow
            return deny
        if mode == phase == "migration" and permit is not None:
            if permit[0] == "migration_txn_end":
                if (action == sql.SQLITE_TRANSACTION and a == permit[1] and a in {"COMMIT", "ROLLBACK"}
                        and b is None and database is None and source is None and threading.get_ident() == owner_thread):
                    migration_txn_ends.append(a)
                    return allow
                return deny
            if permit[0] != "migration":
                return deny
            shape = permit[1]
            if action == sql.SQLITE_CREATE_TABLE and a in protected:
                return allow if shape == ("table", a) and database == "main" and source is None else deny
            if action == sql.SQLITE_CREATE_INDEX and b in protected:
                auto = shape == ("table", b) and a in {f"sqlite_autoindex_{b}_1", f"sqlite_autoindex_{b}_2"}
                explicit = b == configs and shape == ("index", a) and a in indexes
                return allow if (auto or explicit) and database == "main" and source is None else deny
            if a in protected:
                if action == sql.SQLITE_READ and database == "main" and source is None:
                    if shape == ("table", a) and b in ddl_columns[a]:
                        return allow
                    if a == configs and shape and shape[0] == "index" and indexes[shape[1]] == b:
                        return allow
                return deny  # includes all direct protected SELECTs and row DML
            if action in {sql.SQLITE_DROP_TABLE, sql.SQLITE_DROP_INDEX, sql.SQLITE_ALTER_TABLE} and (a in indexes or b in protected):
                return deny
            return allow  # ordinary synthetic migrations; protected access remains separately denied
        if a in protected:
            if (permit == ("status", None) and phase == "status" and action == sql.SQLITE_READ and a == binding
                    and database == "main" and source is None and b in {"user_id", "current_config_id", "lock_version", "created_at", "updated_at"}):
                return allow
            if phase == "prepare" and lane == "present" and database == "main" and source is None:
                if permit == ("seed", a) and action == sql.SQLITE_INSERT:
                    return allow
                if permit == ("seed", binding) and (action, a, b) == (sql.SQLITE_READ, configs, "id"):
                    return allow  # FK check for the bound fixture INSERT, not a provider SELECT.
            if action == sql.SQLITE_READ and phase == "closed":
                counters["raw"] += 1
            return deny
        if mode != "app":
            return deny
        if action in write:
            return allow if (phase == "prepare" and permit == ("auth_setup", None)
                             and a in auth_tables and database == "main" and source is None) else deny
        if action == sql.SQLITE_READ and a not in auth_tables | {"alembic_version"}:
            return deny
        return allow if action in {sql.SQLITE_SELECT, sql.SQLITE_READ, sql.SQLITE_TRANSACTION, sql.SQLITE_FUNCTION} else deny


    def execute_native(cursor, method, statement, params, *, many=False):
        nonlocal status_driver_call
        raw = cursor.connection
        need(raw in connections and raw not in executing and isinstance(statement, str))
        text = " ".join(statement.lower().replace('"', "").split())
        shape = None
        mode = connections[raw]
        if mode == phase == "migration":
            need(threading.get_ident() == owner_thread and not re.match(
                r"^(?:update |delete from |insert into |replace into )sqlite_(?:master|schema|temp_master|temp_schema)\b", text))
            shape = migration_shape(text)
            if shape:
                need(not many and not params and shape not in ddl_done)
            permit = ("migration", shape)
        elif mode == "app" and phase == "prepare":
            if seed and not many and (statement, params) == seed[0][:2]:
                permit = ("seed", seed.pop(0)[2])
            else:
                permit = ("auth_setup", None)
        elif mode == "app" and phase == "status":
            ob = active.get()
            need(ob is not None and ob is pending)
            thread = threading.get_ident()
            if not many and statement == expected_status_sql:
                need(ob["handler_thread"] == thread and ob["auth_context"] is not None
                     and params == (ob["auth_context"].user_id,))
                if ob["identity"] != ob["expected"]:
                    counters["wrong_owner"] += 1
                    raise GateDenied("owner boundary")
                need(counters["status"] == 0 and ob["case"] in {"empty", "present"})
                permit = ("status", None)
            elif re.match(r"^select\b.*\bfrom account_provider_configs\b", text):
                need(ob["case"] == "present" and ob["handler_thread"] == thread
                     and ob["identity"] == ob["expected"] and counters["status"] == 1
                     and not many and params == (ob["fixture_config"],))
                counters["config"] += 1
                raise GateDenied("configuration boundary")
            elif re.match(r"^update auth_sessions set last_seen_at=\? where auth_sessions\.id = \?$", text):
                need(ob["case"] == "stale" and ob["auth_thread"] == thread
                     and ob["handler_thread"] is None and not many and len(params) == 2
                     and params[1] == ob["expected"][4])
                counters["stale"] += 1
                raise GateDenied("stale session write boundary")
            else:
                permit = ("auth_read", None)
        elif mode == "app" and phase == "closed":
            permit = ("closed", None)
        else:
            raise GateDenied("unknown connection phase")
        executing[raw] = permit
        try:
            result = method(cursor, statement, params)
            if shape:
                ddl_done.add(shape)
            if permit == ("status", None):
                counters["status"] += 1
                status_driver_call = (raw, statement, params)
            return result
        except sql.DatabaseError as exc:
            if exc.sqlite_errorcode == sql.SQLITE_AUTH:
                driver_blocks.append(phase)
            raise
        finally:
            del executing[raw]

    class Cursor(sql.Cursor):
        def execute(self, statement, parameters=()):
            return execute_native(self, sql.Cursor.execute, statement, parameters)

        def executemany(self, statement, parameters):
            return execute_native(self, sql.Cursor.executemany, statement, parameters, many=True)

        def executescript(self, _script):
            forbidden("executescript")()

    def native_txn_end(raw, operation, method):
        if connections.get(raw) != "migration":
            return method(raw)
        # SQLAlchemy calls DBAPI commit()/rollback() directly, not through
        # Cursor.execute. Enroll only their fixed completion opcode on the
        # already verified original migration handle and owner thread.
        need(phase == "migration" and raw in nullpool_seen and raw not in nullpool_closed
             and raw not in executing and threading.get_ident() == owner_thread)
        executing[raw] = ("migration_txn_end", operation)
        try:
            return method(raw)
        finally:
            del executing[raw]

    class Connection(sql.Connection):
        def commit(self):
            return native_txn_end(self, "COMMIT", sql.Connection.commit)

        def rollback(self):
            # Dialect initial rollback can run before Pool.connect observers.
            # When no transaction exists this does not authorize an opcode.
            if connections.get(self) == "migration" and self not in nullpool_seen:
                need(phase == "migration" and threading.get_ident() == owner_thread and not self.in_transaction)
                return sql.Connection.rollback(self)
            return native_txn_end(self, "ROLLBACK", sql.Connection.rollback)

        def cursor(self, *args, **kwargs):
            need(not args and not kwargs)
            return super().cursor(factory=Cursor)

        def execute(self, statement, parameters=()):
            return self.cursor().execute(statement, parameters)

        def executemany(self, statement, parameters):
            return self.cursor().executemany(statement, parameters)

        def executescript(self, _script):
            forbidden("executescript")()

    def own_connect_stack():
        # Verify the original code/actual engine lineage while the physical
        # open happens, not merely the URL, thread or post-open pool callback.
        expected_env = str(repo / "migrations/env.py")
        init_seen = False
        migration_pool = None
        pool_frames = []
        frame = sys._getframe()
        while frame is not None:
            code = frame.f_code
            if frame.f_globals.get("__name__") == "sqlalchemy.pool.base":
                pool_frames.append(frame.f_locals.get("self"))
            if code is db.init_db.__code__:
                init_seen = True
            if code.co_name == "run_migrations_online" and code.co_filename == expected_env:
                engine = frame.f_locals.get("connectable")
                if engine is not None and type(engine.pool) is NullPool and engine.url.database == str(filename):
                    migration_pool = engine.pool
            frame = frame.f_back
        if phase == "migration":
            return init_seen and migration_pool is not None and any(p is migration_pool for p in pool_frames)
        return phase == "prepare" and any(p is db.engine.pool for p in pool_frames)

    def connect(database, *args, **kwargs):
        nonlocal opening
        if not (not args and database == str(filename) and not opening
                and threading.get_ident() == owner_thread
                and phase in {"migration", "prepare"} and not filename.is_symlink()
                and set(kwargs) <= {"timeout", "check_same_thread"} and own_connect_stack()
                and len(connections) == int(phase == "prepare")):
            forbidden("unqualified_connection")()
        opening = True
        try:
            raw = raw_connect(database, cached_statements=0, factory=Connection, **kwargs)
        finally:
            opening = False
        connections[raw] = "migration" if phase == "migration" else "app"
        def authorize(action, a, b, database, source):
            nonlocal first_migration_pragma
            verdict = protect(raw, action, a, b, database, source)
            if verdict == sql.SQLITE_DENY:
                # Fixed opcode categories only: no SQL, role IDs or values.
                if action == sql.SQLITE_READ and a in protected:
                    category = "protected-read"
                elif action == sql.SQLITE_PRAGMA:
                    category = "pragma"
                    # Scope is from this enrolled connection/control phase,
                    # not a SQL string. The planned canaries are READs, so
                    # cannot occupy this one, first-denied-PRAGMA record.
                    if phase == "migration" and first_migration_pragma is None:
                        try:
                            first_migration_pragma = _pragma_refusal_detail(
                                phase, connections.get(raw), executing.get(raw), a, b, database, source,
                                threading.get_ident() == owner_thread,
                            )
                        except Exception:
                            # Diagnostic failure cannot change the gate result.
                            first_migration_pragma = ""
                elif action in write:
                    category = "write"
                elif action in {sql.SQLITE_CREATE_TABLE, sql.SQLITE_CREATE_INDEX, sql.SQLITE_ALTER_TABLE}:
                    category = "ddl"
                else:
                    category = "other-opcode"
                auth_denials.append((phase, category))
            return verdict
        raw.set_authorizer(authorize)
        return raw

    try:
        logging.disable(logging.CRITICAL)
        need(sys.platform == "linux" and lane in {"empty", "present"} and scratch == Path.cwd() == scratch.resolve())
        need(scratch.stat().st_uid == os.getuid() and stat.S_IMODE(scratch.stat().st_mode) == 0o700
             and not any(scratch.iterdir()) and not any(k == "app" or k.startswith("app.") for k in sys.modules))
        need(not any(k == "sqlalchemy" or k.startswith("sqlalchemy.") for k in sys.modules))
        repo = Path(__file__).resolve().parents[1]
        need((repo / "app/main.py").is_file() and (repo / "migrations/env.py").is_file())
        sys.path.insert(0, str(repo))
        # Observe these original Python code entries starting before app
        # imports, including any unexpected import-time initialization.
        banned = {
            "app.account_provider": {"account_provider_runtime", "runtime_for_analysis_run",
                                     "bind_account_provider_to_run", "_decrypt_row", "load_provider_keyring"},
            "app.provider_credentials": {"load_provider_keyring", "load_or_create_local_provider_keyring"},
            "app.main": {"account_provider_runtime", "bind_account_provider_to_run",
                         "enforce_daily_model_budget", "dispatch_analysis"},
            "app.service": {"execute_analysis", "runtime_for_analysis_run"},
            "app.provider": {"OpenAICompatibleProvider.__init__", "OpenAICompatibleProvider.complete",
                             "OpenAICompatibleProvider.complete_with_tools"},
            "app.embeddings": {"OpenAICompatibleEmbeddingProvider.__init__", "OpenAICompatibleEmbeddingProvider.embed"},
        }
        def assert_no_capability(frame, trace, _value):
            if trace == "call":
                names = banned.get(frame.f_globals.get("__name__"), ())
                if frame.f_code.co_name in names or frame.f_code.co_qualname in names:
                    forbidden("model_or_worker_entry")()

        need(sys.getprofile() is None and threading.getprofile() is None)
        sys.addaudithook(audit)
        sys.setprofile(assert_no_capability)
        threading.setprofile(assert_no_capability)
        sql.connect = pysqlite.connect = connect
        for obj, names in (
            (socket.socket, ("connect", "connect_ex", "sendto", "sendmsg")),
            (socket, ("create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr")),
        ):
            for name in names:
                if hasattr(obj, name):
                    setattr(obj, name, forbidden(name))
        import httpx
        from fastapi.testclient import TestClient
        from pydantic_settings import SettingsConfigDict
        from sqlalchemy import bindparam, event, select, update
        from sqlalchemy.engine import URL
        from sqlalchemy.pool import NullPool

        httpx.HTTPTransport.handle_request = forbidden("sync_http")
        httpx.AsyncHTTPTransport.handle_async_request = forbidden("async_http")
        from app import config

        class Isolated(config.Settings):
            model_config = SettingsConfigDict(env_file=None, secrets_dir=None)

            @classmethod
            def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
                return (init_settings,)

        settings = Isolated(
            _env_file=None, deployment_environment="local", auth_mode="required",
            auth_secret_key=secrets.token_urlsafe(48), auth_cookie_secure=True, auth_cookie_samesite="lax",
            database_url=URL.create("sqlite+pysqlite", database=str(filename)).render_as_string(hide_password=False),
            use_celery=False, cors_allowed_origins=origin, enable_embeddings=False, enable_model_extraction=False,
            enable_character_consistency=False, enable_review_agent=False, enable_evidence_investigator=False,
            enable_issue_evidence_review=False, openai_api_key="", embedding_api_key="",
            openai_base_url="https://unused-provider-p148.invalid/v1", local_model_gateway_enabled=False,
            account_model_keyring_file="", account_model_keyring_json="",
            account_model_local_key_path=str(scratch / "never-created.key"),
        )
        config.get_settings = lambda: settings
        from app import db

        stage = "migration"
        need(db.engine.url.database == str(filename) and db.engine.dialect.dbapi.connect is connect
             and not filename.exists() and not connections and db.settings is settings)

        def from_nullpool(raw, _record):
            need(phase == "migration" and connections.get(raw) == "migration")
            nullpool_seen.append(raw)

        def nullpool_close(raw, _record):
            need(connections.get(raw) == "migration")
            nullpool_closed.append(raw)

        def app_connect(raw, _record):
            need(phase == "prepare" and connections.get(raw) == "app" and raw not in nullpool_seen)
            apppool_seen.append(raw)

        def migration_control(conn, _cursor, statement, params, _context, many):
            # One deliberate negative on the actual original migration
            # connection after 0013 built the target; the real migration SQL
            # and result are untouched. This runs before application import.
            if (phase != "migration" or migration_shape(" ".join(statement.lower().replace('"', "").split()))
                    != ("table", binding)):
                return
            raw = conn.connection.driver_connection
            need(not many and not params and raw in nullpool_seen and not ddl_negative)
            # Catalog metadata (names only), not rows. Statements below
            # address this exact migration handle and static 0013 objects.
            for table, columns in ddl_catalog_columns.items():
                with closing(raw.cursor()) as metadata:
                    result = metadata.execute(f"PRAGMA main.table_info({table})").fetchall()
                    need(tuple(row[1] for row in result) == columns)
            for index, column in indexes.items():
                with closing(raw.cursor()) as metadata:
                    result = metadata.execute(f"PRAGMA main.index_info({index})").fetchall()
                    need(tuple(row[2] for row in result) == (column,))
            try:
                with closing(raw.cursor()) as denial:
                    denial.execute("SELECT id FROM account_provider_configs")
            except sql.DatabaseError as exc:
                need(exc.sqlite_errorcode == sql.SQLITE_AUTH)
                ddl_negative.append(raw)
            else:
                raise GateDenied("migration accepted protected query")

        from sqlalchemy.engine import Engine
        event.listen(Engine, "after_cursor_execute", migration_control)
        event.listen(NullPool, "connect", from_nullpool)
        event.listen(NullPool, "close", nullpool_close)
        event.listen(db.engine, "connect", app_connect)
        phase = "migration"
        try:
            db.init_db()
        finally:
            event.remove(Engine, "after_cursor_execute", migration_control)
        expected_ddl = {("table", table) for table in protected} | {("index", name) for name in indexes}
        need(filename.is_file() and ddl_done == expected_ddl and len(nullpool_seen) == 1
             and nullpool_seen == nullpool_closed and list(connections) == nullpool_seen
             and ddl_negative == nullpool_seen and driver_blocks == ["migration"]
             and "COMMIT" in migration_txn_ends
             and auth_denials == [("migration", "protected-read")] and not external)

        stage = "application_engine"
        phase = "prepare"
        with db.engine.connect() as conn:
            need(conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0027_document_review_format")
            need(conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1)
        need(len(apppool_seen) == 1 and len(connections) == 2)
        print("P148_NATIVE_MIGRATION_LAYER_A:" + lane, flush=True)
        from app import account_provider, auth, main, provider_credentials, service
        from app.embeddings import OpenAICompatibleEmbeddingProvider
        from app.provider import OpenAICompatibleProvider
        from app.time_utils import utc_now_naive

        need(main.settings is settings and auth.get_settings() is settings and not main.app.dependency_overrides
             and main.SessionLocal is auth.SessionLocal is account_provider.SessionLocal is db.SessionLocal)
        def model_tripwire_sources_ok():
            checks = (
                (main.dispatch_analysis, "app.main"),
                (service.execute_analysis, "app.service"),
                (account_provider._decrypt_row, "app.account_provider"),
                (provider_credentials.load_provider_keyring, "app.provider_credentials"),
                (OpenAICompatibleProvider.__init__, "app.provider"),
                (OpenAICompatibleEmbeddingProvider.__init__, "app.embeddings"),
            )
            return all(fn.__module__ == module and (fn.__code__.co_name in banned[module]
                       or fn.__code__.co_qualname in banned[module]) for fn, module in checks)
        need(model_tripwire_sources_ok())
        compiled = select(db.AccountProviderBindingRow).where(db.AccountProviderBindingRow.user_id == bindparam("p148_owner")).compile(
            dialect=db.engine.dialect)
        need(compiled.positiontup == ["p148_owner"])
        expected_status_sql = str(compiled)


        # The exact native auth return object is consumed by the actual
        # handler. The observed handler thread owns the protected statement.
        def observe(frame, trace, value):
            assert_no_capability(frame, trace, value)
            ob = active.get()
            if ob is None:
                return
            code = frame.f_code
            thread = threading.get_ident()
            if code is auth.get_auth_context.__code__:
                need(frame.f_locals["request"].scope is ob["scope"])
                if trace == "call":
                    ob["auth_thread"] = thread
                elif trace == "return" and isinstance(value, auth.AuthContext):
                    ob["auth_context"] = value
            elif code is account_provider.get_account_provider.__code__ and trace == "call":
                ctx = frame.f_locals["context"]
                need(ob["auth_context"] is ctx)
                ob["identity"] = (ctx.user_id, ctx.workspace_id, ctx.role, ctx.anonymous, ctx.session_id)
                ob["handler_thread"] = thread
            elif code is account_provider._current_config.__code__ and trace == "return" \
                    and ob["handler_thread"] == thread and isinstance(value, tuple):
                ob["native_empty"] = value[0] is None and value[1] is None

        # No lifespan. The request observer forwards the same ASGI scope,
        # receive and send; it does not supply a response or identity.
        async def route_observer(scope, receive, send):
            if scope.get("path") != route:
                need(phase == "prepare" and scope.get("method") == "POST"
                     and scope.get("path") in {"/api/v1/auth/register", "/api/v1/auth/login"}
                     and scope.get("query_string") == b"")
                return await main.app(scope, receive, send)
            need(phase == "status" and pending is not None and pending["scope"] is None
                 and scope["type"] == "http" and scope["method"] == "GET" and scope["raw_path"] == route.encode()
                 and scope["query_string"] == b"" and scope["server"][0] == host and scope["scheme"] == "https")
            pending["scope"] = scope
            token = active.set(pending)
            try:
                return await main.app(scope, receive, send)
            finally:
                active.reset(token)

        def client():
            c = TestClient(route_observer, base_url=origin, follow_redirects=False, raise_server_exceptions=False)
            clients.append(c)
            return c

        password = "p148-synthetic-author-only"

        def register(c, label):
            response = c.post("/api/v1/auth/register", json={
                "email": f"{label}@provider-status-p148.invalid", "password": password, "display_name": label,
            })
            need(response.status_code == 201 and response.json()["workspace"]["role"] == "owner")
            body = response.json()
            need(c.cookies.get(auth.SESSION_COOKIE) and c.cookies.get(auth.CSRF_COOKIE)
                 and c.cookies[auth.CSRF_COOKIE] == response.headers["X-CSRF-Token"])
            return body["user"]["id"], body["workspace"]["id"]

        def own_session(user_id, c, *, age=False):
            cookie_hash = auth._digest_token(c.cookies[auth.SESSION_COOKIE], settings)
            with db.SessionLocal() as conn:
                sessions = db.AuthSessionRow
                row = conn.execute(select(sessions.id, sessions.expires_at, sessions.revoked_at, sessions.last_seen_at)
                                   .where(sessions.user_id == user_id, sessions.token_hash == cookie_hash)).one()
                now = utc_now_naive()
                need(row.expires_at > now and row.revoked_at is None and (now - row.last_seen_at).total_seconds() < 60)
                if age:
                    old = now - timedelta(seconds=301)
                    touched = conn.execute(update(sessions).where(sessions.id == row.id).values(last_seen_at=old)
                                           .execution_options(synchronize_session=False))
                    need(touched.rowcount == 1)
                    conn.commit()
                    return row.id, old
                return row.id

        def status(c, case, expected, config_id=None):
            nonlocal pending
            need(phase == "status" and pending is None)
            pending = dict(case=case, expected=expected, fixture_config=config_id, scope=None,
                           auth_context=None, auth_thread=None, handler_thread=None, identity=None, native_empty=False)
            try:
                response = c.get(route)
                need(pending["scope"] is not None and not response.history)
                return response, pending
            finally:
                pending = None

        stage = "register"
        primary = client()
        actor, workspace = register(primary, "amber")
        fresh = own_session(actor, primary)
        expected = (actor, workspace, "owner", False, fresh)
        fixture_config_id = None
        if lane == "empty":
            other = client()
            alt_actor, alt_workspace = register(other, "cedar")
            alt_session = own_session(alt_actor, other)
            stale = client()
            logged = stale.post("/api/v1/auth/login", json={"email": "amber@provider-status-p148.invalid", "password": password})
            need(logged.status_code == 200 and stale.cookies.get(auth.SESSION_COOKIE)
                 and stale.cookies[auth.SESSION_COOKIE] != primary.cookies[auth.SESSION_COOKIE])
            stale_id, old_seen = own_session(actor, stale, age=True)
            need(stale_id != fresh)
            no_cookie = client()
        else:
            fixture_config_id = "00000000-0000-4000-8000-000000000148"
            when = utc_now_naive().isoformat(" ")
            # Dedicated negative lane: two exact synthetic setup INSERTs,
            # before status; foreign-key checking stays enabled.
            conf = ("INSERT INTO account_provider_configs (id,user_id,created_by_user_id,revision,base_url,model_name,"
                    "endpoint_sha256,state,created_at) VALUES (?,?,?,?,?,?,?,?,?)")
            binds = "INSERT INTO account_provider_bindings (user_id,current_config_id,lock_version,created_at,updated_at) VALUES (?,?,?,?,?)"
            seed.extend([
                (conf, (fixture_config_id, actor, actor, 1, "https://unused-provider-p148.invalid/v1",
                        "synthetic-unusable", "1" * 64, "usable", when), configs),
                (binds, (actor, fixture_config_id, 1, when, when), binding),
            ])
            with db.engine.begin() as conn:
                for statement, params, _table in tuple(seed):
                    conn.exec_driver_sql(statement, params)
            need(not seed)

        need(threading.getprofile() is assert_no_capability and not external)
        before_status = apppool_seen[0].total_changes
        threading.setprofile(observe)
        stage = "auth_controls"
        phase = "status"
        try:
            if lane == "empty":
                missing, missing_ob = status(no_cookie, "missing", expected)
                need(missing.status_code == 401 and missing_ob["handler_thread"] is None and counters["status"] == 0)
                bad, bad_ob = status(other, "wrong_owner", expected)
                need(bad.status_code == 500 and bad_ob["identity"] == (alt_actor, alt_workspace, "owner", False, alt_session)
                     and counters["wrong_owner"] == 1 and counters["status"] == 0)
                fail, stale_ob = status(stale, "stale", (*expected[:4], stale_id))
                need(fail.status_code == 500 and stale_ob["handler_thread"] is None
                     and counters["stale"] == 1 and counters["status"] == 0)
            stage = "status"
            response, ob = status(primary, lane, expected, fixture_config_id)
            need(counters["status"] == 1 and ob["identity"] == expected)
            if lane == "empty":
                result = response.json()
                need(response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
                     and ob["native_empty"] and result["configured"] is False and result["revision"] == 0
                     and all(result[name] is None for name in ("base_url", "model", "updated_at", "last_test"))
                     and result["api_key"] == {"state": "absent", "masked": None}
                     and result["service_default_available"] is False
                     and result["local_gateway"] == {"enabled": False, "allowed_origins": []}
                     and set(result) == {"configured", "revision", "base_url", "model", "updated_at",
                                         "last_test", "api_key", "service_default_available", "local_gateway"}
                     and counters["config"] == 0)
            else:
                need(response.status_code == 500 and counters["config"] == 1 and not ob["native_empty"])
        finally:
            phase = "closed"
            threading.setprofile(assert_no_capability)

        need(apppool_seen[0].total_changes == before_status)
        stage = "raw_replay"
        proxy = db.engine.raw_connection()
        try:
            raw = proxy.driver_connection
            called_raw, statement, params = status_driver_call
            need(raw is called_raw is apppool_seen[0] and not raw.in_transaction and not executing)
            try:
                # This re-executes the original driver SQL + its same owner
                # param through sqlite3, outside the Python execute wrapper.
                with closing(sql.Connection.cursor(raw)) as cursor:
                    sql.Cursor.execute(cursor, statement, params)
            except sql.DatabaseError as exc:
                need(exc.sqlite_errorcode == sql.SQLITE_AUTH and counters["raw"] == 1)
            else:
                raise GateDenied("raw status replay was not blocked")
        finally:
            proxy.close()
        if lane == "empty":
            with db.SessionLocal() as conn:
                need(conn.scalar(select(db.AuthSessionRow.last_seen_at).where(db.AuthSessionRow.id == stale_id)) == old_seen)
        stage = "teardown"
        for c in clients:
            c.close()
        need(db.engine.pool.checkedout() == 0 and len(apppool_seen) == 1 and not executing and not external)
        db.engine.dispose()
        for raw in (*nullpool_seen, *apppool_seen):
            try:
                sql.Connection.cursor(raw)
            except sql.ProgrammingError:
                continue
            raise GateDenied("physical connection did not close")
        need(driver_blocks == ["migration"] and auth_denials == [("migration", "protected-read"), ("closed", "protected-read")]
             and not (scratch / "never-created.key").exists())
        threading.setprofile(None)
        sys.setprofile(None)
        print(json.dumps({"migration_connections_closed": 1, "app_connection_closed": 1,
                          "binding_executes": counters["status"], "raw_replay": counters["raw"],
                          "outbound_attempts": len(external), "empty": lane == "empty", "missing_cookie_401": lane == "empty",
                          "wrong_owner_gate": counters["wrong_owner"], "stale_update_gate": counters["stale"],
                          "config_read_gate": counters["config"]}), flush=True)
        return 0
    except Exception:
        unexpected = auth_denials[1:] if ddl_negative else auth_denials
        suffix = ":" + unexpected[0][1] if unexpected else ""
        if (stage == "migration" and suffix == ":pragma" and first_migration_pragma
                and _valid_pragma_refusal_line(first_migration_pragma)):
            print(first_migration_pragma, flush=True)
        print("STOP:" + stage + suffix, flush=True)
        return 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(2)
    raise SystemExit(_child(sys.argv[1], Path(sys.argv[2])))
