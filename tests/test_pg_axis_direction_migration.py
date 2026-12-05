"""PostgreSQL gate for upgrading populated 0017 author-axis data to 0018."""

from __future__ import annotations

import hashlib
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app import main as app_main
from app.narrative_context import payload_sha256


ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = "0017_character_trait_withdraw"
HEAD = "0018_character_axis_direction"
LOCAL_ID = "00000000-0000-0000-0000-000000000001"
WHEN = datetime(2026, 9, 1)


def _config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.attributes["database_url"] = url
    return config


@contextmanager
def _isolated_postgres_url():
    base_url = os.environ["LOREGUARD_TEST_POSTGRES_URL"]
    schema = f"loreguard_axis_{uuid.uuid4().hex[:12]}"
    admin = create_engine(base_url)
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        url = make_url(base_url).update_query_dict(
            {"options": f"-csearch_path={schema},public"}
        ).render_as_string(hide_password=False)
        try:
            yield url
        finally:
            with admin.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        admin.dispose()


def _seed_populated_0017(engine) -> dict[str, Table]:
    metadata = MetaData()
    tables = {
        name: Table(name, metadata, autoload_with=engine)
        for name in (
            "projects", "analysis_runs", "character_trait_axes",
            "character_trait_candidates", "character_trait_reviews",
            "analysis_run_character_trait_inputs",
        )
    }
    scope = {"schema_version": 1, "timeline_key": "main"}
    evidence = [{"document_id": "doc-old", "text": "角色拒绝冒用签名。"}]
    frozen = {
        "schema_version": 1,
        "candidate_id": "candidate-old",
        "approved_axis_id": "axis-old",
        "polarity": "positive",
        "evidence": evidence,
    }
    with engine.begin() as connection:
        for project_id in ("project-old", "project-other"):
            connection.execute(tables["projects"].insert().values(
                id=project_id, workspace_id=LOCAL_ID, name=project_id,
                description="", created_at=WHEN,
            ))
        for run_id in ("run-source", "run-frozen"):
            connection.execute(tables["analysis_runs"].insert().values(
                id=run_id, project_id="project-old", status="completed",
                created_at=WHEN, completed_at=WHEN, input_chars=20,
                prompt_tokens=0, completion_tokens=0, estimated_cost_usd=0.0,
                cancel_requested=False, batch_mode="full_review",
                sensitivity="balanced", batch_coverage={},
            ))
        for axis_id, project_id in (
            ("axis-old", "project-old"), ("axis-other", "project-other")
        ):
            connection.execute(tables["character_trait_axes"].insert().values(
                id=axis_id, project_id=project_id, trait_type="core_personality",
                version=1, display_name="签名行为", definition="是否冒用签名",
                definition_sha256="a" * 64, created_by_user_id=LOCAL_ID,
                created_at=WHEN,
            ))
        connection.execute(tables["character_trait_candidates"].insert().values(
            id="candidate-old", project_id="project-old",
            source_run_id="run-source", character_key="角色",
            character_display_name="角色", trait_type="core_personality",
            trait_key="signature_integrity", value="拒绝冒用签名",
            polarity="positive", stability="stable", contexts=[],
            origin="explicit_setting", authority_tier="formal_record",
            confidence=0.9, scope_payload=scope,
            scope_sha256=payload_sha256(scope), evidence=evidence,
            evidence_sha256=payload_sha256(evidence),
            support_binding_mode="legacy_v1", candidate_fingerprint="f" * 64,
            generator_version="test-v1", provenance={}, review_state="confirmed",
            lock_version=1, approved_axis_id="axis-old", approved_axis_version=1,
            reviewed_at=WHEN, reviewed_by_user_id=LOCAL_ID, created_at=WHEN,
        ))
        connection.execute(tables["character_trait_reviews"].insert().values(
            id="confirm-old", project_id="project-old",
            candidate_id="candidate-old", decision="confirm",
            approved_axis_id="axis-old", approved_axis_version=1,
            expected_lock_version=0, idempotency_key="legacy-confirm",
            comment="legacy axis confirmation", created_by_user_id=LOCAL_ID,
            created_at=WHEN,
        ))
        connection.execute(tables["analysis_run_character_trait_inputs"].insert().values(
            id="snapshot-old", run_id="run-frozen", project_id="project-old",
            candidate_id="candidate-old", confirmation_review_id="confirm-old",
            candidate_lock_version=1, ordinal=0, payload=frozen,
            payload_sha256=payload_sha256(frozen),
        ))
    return tables


def _old_rows(engine, tables: dict[str, Table]) -> dict[str, dict]:
    # These Table objects were reflected at 0017, so only historical columns
    # are compared after 0018 adds nullable direction fields.
    identities = {
        "character_trait_axes": "axis-old",
        "character_trait_candidates": "candidate-old",
        "character_trait_reviews": "confirm-old",
        "analysis_run_character_trait_inputs": "snapshot-old",
    }
    with engine.connect() as connection:
        return {
            name: dict(connection.execute(
                select(table).where(table.c.id == identities[name])
            ).mappings().one())
            for name, table in tables.items() if name in identities
        }


@unittest.skipUnless(
    os.environ.get("LOREGUARD_TEST_POSTGRES_URL"),
    "requires an explicitly disposable PostgreSQL/pgvector test database",
)
class PgAxisDirectionMigrationTests(unittest.TestCase):
    def test_populated_0017_upgrade_constraints_and_guarded_downgrade(self):
        with _isolated_postgres_url() as url:
            config = _config(url)
            command.upgrade(config, PREVIOUS)
            engine = create_engine(url)
            try:
                tables = _seed_populated_0017(engine)
                before = _old_rows(engine, tables)
                command.upgrade(config, HEAD)
                self.assertEqual(_old_rows(engine, tables), before)
                with engine.connect() as connection:
                    self.assertEqual(connection.execute(text(
                        "SELECT version_num FROM alembic_version"
                    )).scalar_one(), HEAD)
                    self.assertEqual(connection.execute(text(
                        "SELECT positive_proposition FROM character_trait_axes "
                        "WHERE id='axis-old'"
                    )).scalar_one(), None)
                    self.assertEqual(connection.execute(text(
                        "SELECT axis_alignment, axis_polarity, "
                        "axis_positive_proposition_sha256 "
                        "FROM character_trait_candidates WHERE id='candidate-old'"
                    )).one(), (None, None, None))
                    self.assertEqual(connection.execute(text(
                        "SELECT axis_alignment, axis_polarity, "
                        "axis_positive_proposition_sha256 "
                        "FROM character_trait_reviews WHERE id='confirm-old'"
                    )).one(), (None, None, None))

                def rejected(sql: str, **params) -> None:
                    with self.assertRaises(IntegrityError):
                        with engine.begin() as connection:
                            connection.execute(text(sql), params)

                rejected(
                    "UPDATE character_trait_candidates SET approved_axis_id='axis-other' "
                    "WHERE id='candidate-old'"
                )
                rejected(
                    "UPDATE character_trait_candidates SET approved_axis_version=2 "
                    "WHERE id='candidate-old'"
                )
                rejected(
                    "UPDATE character_trait_candidates SET axis_alignment='same', "
                    "axis_polarity='negative', "
                    "axis_positive_proposition_sha256=:digest "
                    "WHERE id='candidate-old'", digest="c" * 64,
                )
                rejected(
                    "UPDATE character_trait_reviews SET axis_alignment='same' "
                    "WHERE id='confirm-old'"
                )
                rejected(
                    "UPDATE character_trait_axes SET positive_proposition='冒用签名' "
                    "WHERE id='axis-old'"
                )
                self.assertEqual(_old_rows(engine, tables), before)

                command.downgrade(config, PREVIOUS)
                self.assertEqual(_old_rows(engine, tables), before)
                self.assertNotIn("axis_alignment", {
                    column["name"] for column in inspect(engine).get_columns(
                        "character_trait_reviews"
                    )
                })
                command.upgrade(config, HEAD)
                self.assertEqual(_old_rows(engine, tables), before)

                # A confirm review may have direction data even when its
                # candidate is still legacy-unverified. Rollback must keep it.
                with engine.begin() as connection:
                    connection.execute(text(
                        "UPDATE character_trait_reviews SET axis_alignment='same', "
                        "axis_polarity='positive', "
                        "axis_positive_proposition_sha256=:digest "
                        "WHERE id='confirm-old'"
                    ), {"digest": "c" * 64})
                with self.assertRaisesRegex(RuntimeError, "direction decisions"):
                    command.downgrade(config, PREVIOUS)
                with engine.begin() as connection:
                    self.assertEqual(connection.execute(text(
                        "SELECT version_num FROM alembic_version"
                    )).scalar_one(), HEAD)
                    self.assertEqual(connection.execute(text(
                        "SELECT axis_alignment FROM character_trait_reviews "
                        "WHERE id='confirm-old'"
                    )).scalar_one(), "same")
                    connection.execute(text(
                        "UPDATE character_trait_reviews SET axis_alignment=NULL, "
                        "axis_polarity=NULL, axis_positive_proposition_sha256=NULL "
                        "WHERE id='confirm-old'"
                    ))

                proposition = "角色未经授权冒用签名"
                digest = hashlib.sha256(proposition.encode("utf-8")).hexdigest()
                with engine.begin() as connection:
                    connection.execute(text(
                        "UPDATE character_trait_axes SET "
                        "positive_proposition=:proposition, "
                        "positive_proposition_sha256=:digest, "
                        "positive_proposition_authored_at=:authored_at, "
                        "positive_proposition_authored_by_user_id=:user_id "
                        "WHERE id='axis-old'"
                    ), {"proposition": proposition, "digest": digest,
                        "authored_at": WHEN, "user_id": LOCAL_ID})
                    connection.execute(text(
                        "UPDATE character_trait_candidates SET "
                        "axis_alignment='opposite', axis_polarity='negative', "
                        "axis_positive_proposition_sha256=:digest "
                        "WHERE id='candidate-old'"
                    ), {"digest": digest})
                    connection.execute(text(
                        "UPDATE character_trait_reviews SET "
                        "axis_alignment='opposite', axis_polarity='negative', "
                        "axis_positive_proposition_sha256=:digest "
                        "WHERE id='confirm-old'"
                    ), {"digest": digest})
                with engine.connect() as connection:
                    self.assertEqual(connection.execute(text(
                        "SELECT polarity, axis_alignment, axis_polarity "
                        "FROM character_trait_candidates WHERE id='candidate-old'"
                    )).one(), ("positive", "opposite", "negative"))
                    self.assertEqual(connection.execute(text(
                        "SELECT payload_sha256 FROM analysis_run_character_trait_inputs "
                        "WHERE id='snapshot-old'"
                    )).scalar_one(), before[
                        "analysis_run_character_trait_inputs"
                    ]["payload_sha256"])
                rejected(
                    "UPDATE character_trait_axes SET "
                    "positive_proposition='different' WHERE id='axis-old'"
                )
                with self.assertRaisesRegex(RuntimeError, "direction decisions"):
                    command.downgrade(config, PREVIOUS)
                with engine.connect() as connection:
                    self.assertEqual(connection.execute(text(
                        "SELECT version_num FROM alembic_version"
                    )).scalar_one(), HEAD)
                    self.assertEqual(connection.execute(text(
                        "SELECT positive_proposition_sha256 FROM character_trait_axes "
                        "WHERE id='axis-old'"
                    )).scalar_one(), digest)
            finally:
                engine.dispose()

    def test_competing_author_propositions_commit_once(self):
        with _isolated_postgres_url() as url:
            config = _config(url)
            command.upgrade(config, PREVIOUS)
            engine = create_engine(url)
            try:
                _seed_populated_0017(engine)
                # The API uses the current ORM, including columns added after 0018.
                command.upgrade(config, "head")
                ready = Barrier(2)

                def author(proposition: str) -> tuple[int, str | None]:
                    ready.wait(timeout=10)
                    response = client.post(
                        "/api/v1/projects/project-old/character-trait-axes/"
                        "axis-old/positive-proposition",
                        json={"positive_proposition": proposition,
                              "expected_axis_version": 1},
                    )
                    return (
                        response.status_code,
                        response.json().get("positive_proposition"),
                    )

                pg_session = sessionmaker(bind=engine, expire_on_commit=False)
                with patch.object(app_main, "SessionLocal", pg_session):
                    with TestClient(app_main.app) as client:
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            first = pool.submit(author, "角色主动交谈")
                            second = pool.submit(author, "角色拒绝交谈")
                            results = [first.result(timeout=20), second.result(timeout=20)]
                self.assertEqual(sorted(status for status, _ in results), [200, 409])
                winner = next(value for status, value in results if status == 200)
                with engine.connect() as connection:
                    stored = connection.execute(text(
                        "SELECT positive_proposition, positive_proposition_sha256, "
                        "positive_proposition_authored_by_user_id "
                        "FROM character_trait_axes WHERE id='axis-old'"
                    )).one()
                self.assertEqual(stored[0], winner)
                self.assertEqual(
                    stored[1], hashlib.sha256(winner.encode("utf-8")).hexdigest()
                )
                self.assertEqual(stored[2], LOCAL_ID)
            finally:
                engine.dispose()


@unittest.skipUnless(
    os.environ.get("LOREGUARD_TEST_POSTGRES_URL"),
    "requires an explicitly disposable PostgreSQL/pgvector test database",
)
class PgReviewFormatMigrationTests(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _capture_native_completion_marker(self, request):
        # Scoped to this new PG-only class; existing migration tests are untouched.
        self._native_marker_capture = request.getfixturevalue("capsys")

    def test_populated_0026_review_format_upgrade_and_guarded_downgrade(self):
        # This is native PostgreSQL DDL/DML, not a compiled schema assertion.
        # Reuse the gate's disposable random schema; never use the public schema.
        from app.db import DocumentRow, DocumentRevisionReviewFormatRow
        from app.project_sort import project_name_sort_key
        from app.review_input_format import add_document_review_format

        previous = "0026_document_import_metadata"
        current = "0027_document_review_format"
        document_format = "document_revision_review_formats"
        input_format = "analysis_run_input_review_formats"
        body = "# 纸桥旧稿\r\n原始空白与中文均须保留。  \r\n"
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        with _isolated_postgres_url() as url:
            config = _config(url)
            command.upgrade(config, previous)
            engine = create_engine(url)
            try:
                historical = MetaData()
                tables = {name: Table(name, historical, autoload_with=engine) for name in (
                    "projects", "documents", "document_upload_receipts",
                    "analysis_runs", "analysis_run_inputs",
                )}
                with engine.begin() as connection:
                    connection.execute(tables["projects"].insert(), [
                        {"id": key, "workspace_id": LOCAL_ID, "name": name,
                         "name_sort_key": project_name_sort_key(name),
                         "description": "", "created_at": WHEN}
                        for key, name in (("format-project", "纸桥故事"), ("other-format-project", "另一部故事"))
                    ])
                    connection.execute(tables["documents"].insert(), [
                        {"id": key, "project_id": "format-project", "name": "anthology.md",
                         "content": body, "version": version, "active": active, "created_at": WHEN}
                        for key, version, active in (("format-old-v1", 1, False), ("format-old-v2", 2, True))
                    ])
                    connection.execute(tables["document_upload_receipts"].insert(), {
                        "id": "format-old-receipt", "project_id": "format-project",
                        "idempotency_key": "old-format-upload", "request_sha256": digest,
                        "document_id": "format-old-v2", "superseded_document_ids": ["format-old-v1"],
                        "created_at": WHEN, "import_metadata": {
                            "schema_version": "document-import-v1", "uploaded_filename": "source.txt",
                            "uploaded_format": "text", "logical_name": "anthology.md",
                            "replaces_document_id": "format-old-v1", "replaces_document_version": 1,
                        },
                    })
                    connection.execute(tables["analysis_runs"].insert(), {
                        "id": "format-old-run", "project_id": "format-project", "status": "completed",
                        "created_at": WHEN, "completed_at": WHEN, "input_chars": len(body),
                        "prompt_tokens": 0, "completion_tokens": 0, "estimated_cost_usd": 0.0,
                        "cancel_requested": False, "batch_mode": "draft_review", "sensitivity": "balanced",
                        "batch_coverage": {"mode": "draft_review", "target_document_ids": ["format-old-v1"]},
                    })
                    connection.execute(tables["analysis_run_inputs"].insert(), {
                        "id": "format-old-input", "run_id": "format-old-run", "document_id": "format-old-v1",
                        "document_name": "anthology.md", "document_version": 1, "content": body,
                        "content_sha256": digest, "ordinal": 0,
                    })

                # Reflected 0026 columns remain the authoritative comparison,
                # including receipt JSON, the complete run, CRLF and body hash.
                identities = {}
                with engine.connect() as connection:
                    for name, table in tables.items():
                        identities[name] = tuple(connection.execute(select(table.c.id)).scalars())
                    original_indexes = {row["name"] for row in inspect(connection).get_indexes("documents")}

                def old_rows():
                    with engine.connect() as connection:
                        return {name: [dict(row) for row in connection.execute(
                            select(table).where(table.c.id.in_(identities[name])).order_by(table.c.id)
                        ).mappings()] for name, table in tables.items()}

                before = old_rows()

                def version():
                    with engine.connect() as connection:
                        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()

                def assert_empty_protocol():
                    with engine.connect() as connection:
                        self.assertEqual(connection.execute(text(
                            "SELECT review_format_version FROM documents ORDER BY id"
                        )).scalars().all(), [None, None])
                        for table_name in (document_format, input_format):
                            self.assertEqual(connection.execute(text(
                                f"SELECT COUNT(*) FROM {table_name}"
                            )).scalar_one(), 0)
                    self.assertEqual(old_rows(), before)

                command.upgrade(config, current)
                self.assertEqual(version(), current)
                assert_empty_protocol()
                column = next(row for row in inspect(engine).get_columns("documents")
                              if row["name"] == "review_format_version")
                self.assertTrue(column["nullable"])
                self.assertIsNone(column["default"])
                self.assertEqual({row["name"] for row in inspect(engine).get_indexes("documents")}, original_indexes)
                self.assertTrue({"uq_documents_project_lower_name_active", "uq_documents_project_lower_name_version"}
                                <= original_indexes)
                self.assertIn("uq_analysis_run_input_ordinal", {
                    row["name"] for row in inspect(engine).get_unique_constraints("analysis_run_inputs")
                })
                receipt_fk = next(row for row in inspect(engine).get_foreign_keys("document_upload_receipts")
                                  if row["name"] == "fk_document_upload_receipt_project_document")
                self.assertEqual(receipt_fk["options"]["ondelete"], "RESTRICT")

                # Historical data alone does not block a genuinely unused
                # 0027 protocol's native rollback, and can be upgraded again.
                command.downgrade(config, previous)
                self.assertEqual(version(), previous)
                self.assertEqual(old_rows(), before)
                self.assertNotIn("review_format_version", {
                    row["name"] for row in inspect(engine).get_columns("documents")
                })
                self.assertFalse({document_format, input_format} & set(inspect(engine).get_table_names()))
                command.upgrade(config, current)
                assert_empty_protocol()

                new_schema = MetaData()
                formats = Table(document_format, new_schema, autoload_with=engine)
                frozen_formats = Table(input_format, new_schema, autoload_with=engine)

                def rejected(statement, constraint):
                    with self.assertRaises(IntegrityError) as failure:
                        with engine.begin() as connection:
                            connection.execute(statement)
                    self.assertEqual(failure.exception.orig.diag.constraint_name, constraint)

                rejected(text("UPDATE documents SET review_format_version=2 WHERE id='format-old-v1'"),
                         "ck_documents_review_format_version")
                base_format = {"document_id": "format-old-v1", "project_id": "format-project",
                               "document_version": 1, "content_sha256": digest, "interpretation_kind": "json_directives"}
                for change, constraint in (
                    ({"project_id": "other-format-project"}, "fk_document_revision_review_format_document"),
                    ({"document_version": 0}, "ck_document_revision_review_format_version"),
                    ({"content_sha256": "short"}, "ck_document_revision_review_format_content_hash"),
                    ({"interpretation_kind": "legacy_name"}, "ck_document_revision_review_format_kind"),
                ):
                    rejected(formats.insert().values(**(base_format | change)), constraint)
                base_input_format = {"input_id": "format-old-input", "interpretation_kind": "legacy_name",
                                     "binding_sha256": digest}
                for change, constraint in (
                    ({"input_id": "missing-format-input"}, "analysis_run_input_review_formats_input_id_fkey"),
                    ({"interpretation_kind": "bogus"}, "ck_analysis_run_input_review_format_kind"),
                    ({"binding_sha256": "short"}, "ck_analysis_run_input_review_format_binding_hash"),
                ):
                    rejected(frozen_formats.insert().values(**(base_input_format | change)), constraint)
                for doc_version, active, constraint in (
                    (3, True, "uq_documents_project_lower_name_active"),
                    (2, False, "uq_documents_project_lower_name_version"),
                ):
                    rejected(tables["documents"].insert().values(
                        id="format-invalid-duplicate", project_id="format-project", name="ANTHOLOGY.MD",
                        content=body, version=doc_version, active=active, created_at=WHEN,
                    ), constraint)
                rejected(tables["documents"].delete().where(tables["documents"].c.id == "format-old-v2"),
                         "fk_document_upload_receipt_project_document")
                assert_empty_protocol()

                def decline_downgrade():
                    with self.assertRaisesRegex(RuntimeError, "explicit backup"):
                        command.downgrade(config, previous)
                    self.assertEqual(version(), current)
                    self.assertTrue({document_format, input_format} <= set(inspect(engine).get_table_names()))

                # Independently retain orphan markers/sidecars, before any DDL.
                with engine.begin() as connection:
                    connection.execute(text("UPDATE documents SET review_format_version=1 WHERE id='format-old-v1'"))
                decline_downgrade()
                with engine.begin() as connection:
                    self.assertEqual(connection.execute(text(
                        "SELECT review_format_version FROM documents WHERE id='format-old-v1'"
                    )).scalar_one(), 1)
                    connection.execute(text("UPDATE documents SET review_format_version=NULL WHERE id='format-old-v1'"))
                    connection.execute(formats.insert().values(**base_format))
                decline_downgrade()
                with engine.begin() as connection:
                    self.assertEqual(dict(connection.execute(select(formats)).mappings().one()), base_format)
                    connection.execute(formats.delete())
                    connection.execute(frozen_formats.insert().values(**base_input_format))
                decline_downgrade()
                with engine.begin() as connection:
                    self.assertEqual(dict(connection.execute(select(frozen_formats)).mappings().one()), base_input_format)
                    connection.execute(frozen_formats.delete())
                    connection.execute(tables["analysis_runs"].update().where(
                        tables["analysis_runs"].c.id == "format-old-run"
                    ).values(batch_coverage={"frozen_review_format_v1": None}))
                decline_downgrade()
                with engine.begin() as connection:
                    self.assertEqual(connection.execute(select(tables["analysis_runs"].c.batch_coverage)).scalar_one(),
                                     {"frozen_review_format_v1": None})
                    connection.execute(tables["analysis_runs"].update().values(
                        batch_coverage=before["analysis_runs"][0]["batch_coverage"]
                    ))
                assert_empty_protocol()

                # The actual storage helper requires no upload receipt/key.
                # Both the document and its format must share commit/rollback.
                pg_session = sessionmaker(bind=engine, expire_on_commit=False)
                with self.assertRaisesRegex(RuntimeError, "abort synthetic format insert"):
                    with pg_session.begin() as session:
                        row = DocumentRow(id="format-aborted", project_id="format-project", name="aborted.md",
                                          content=body, version=1)
                        session.add(row)
                        session.flush()
                        add_document_review_format(session, row, uploaded_format="json")
                        session.flush()
                        self.assertEqual(session.get(DocumentRevisionReviewFormatRow, row.id).content_sha256, digest)
                        raise RuntimeError("abort synthetic format insert")
                with pg_session() as session:
                    self.assertIsNone(session.get(DocumentRow, "format-aborted"))
                    self.assertIsNone(session.get(DocumentRevisionReviewFormatRow, "format-aborted"))
                assert_empty_protocol()
                with pg_session.begin() as session:
                    row = DocumentRow(id="format-committed", project_id="format-project", name="committed.md",
                                      content=body, version=1)
                    session.add(row)
                    session.flush()
                    add_document_review_format(session, row, uploaded_format="json")
                with engine.begin() as connection:
                    self.assertEqual(connection.execute(text(
                        "SELECT review_format_version FROM documents WHERE id='format-committed'"
                    )).scalar_one(), 1)
                    self.assertEqual(dict(connection.execute(select(formats)).mappings().one()), {
                        **base_format, "document_id": "format-committed",
                    })
                    self.assertEqual(connection.execute(text("SELECT COUNT(*) FROM document_upload_receipts")).scalar_one(), 1)
                    connection.execute(tables["analysis_run_inputs"].insert().values(
                        id="format-new-input", run_id="format-old-run", document_id="format-committed",
                        document_name="committed.md", document_version=1, content=body,
                        content_sha256=digest, ordinal=1,
                    ))
                    connection.execute(frozen_formats.insert().values(**(base_input_format | {"input_id": "format-new-input"})))
                decline_downgrade()
                with engine.begin() as connection:
                    connection.execute(tables["documents"].delete().where(tables["documents"].c.id == "format-committed"))
                    self.assertEqual(connection.execute(select(formats)).all(), [])
                    # Frozen proof belongs to its input, not to the live document.
                    self.assertEqual(connection.execute(select(frozen_formats.c.input_id)).scalar_one(), "format-new-input")
                    self.assertEqual(connection.execute(select(tables["analysis_run_inputs"].c.content).where(
                        tables["analysis_run_inputs"].c.id == "format-new-input"
                    )).scalar_one(), body)
                decline_downgrade()
                with engine.begin() as connection:
                    connection.execute(tables["analysis_run_inputs"].delete().where(
                        tables["analysis_run_inputs"].c.id == "format-new-input"
                    ))
                    self.assertEqual(connection.execute(select(frozen_formats)).all(), [])
                assert_empty_protocol()
                command.downgrade(config, previous)
                self.assertEqual(version(), previous)
                self.assertEqual(old_rows(), before)
                self.assertEqual({row["name"] for row in inspect(engine).get_indexes("documents")}, original_indexes)
                self.assertFalse({document_format, input_format} & set(inspect(engine).get_table_names()))
            finally:
                engine.dispose()
        # Reached only after all native assertions AND disposable-schema cleanup.
        with self._native_marker_capture.disabled():
            print("P110_PG_REVIEW_FORMAT_NATIVE_OK", flush=True)
