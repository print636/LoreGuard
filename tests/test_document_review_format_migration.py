"""Verify the format schema on an isolated synthetic legacy database."""
from datetime import datetime
from hashlib import sha256

import pytest
from alembic import command
from sqlalchemy import MetaData, Table, create_engine, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from app.db import (
    AnalysisRunInputReviewFormatRow,
    DocumentRevisionReviewFormatRow,
    DocumentRow,
    LOCAL_WORKSPACE_ID,
    enable_sqlite_foreign_keys,
)
from app.project_sort import project_name_sort_key
from tests.test_project_import_foundation_migration import _config

PREVIOUS = "0026_document_import_metadata"
CURRENT = "0027_document_review_format"
DOCUMENT_FORMAT = "document_revision_review_formats"
INPUT_FORMAT = "analysis_run_input_review_formats"
WHEN = datetime(2026, 12, 1)
BODY = "隔离样稿，保留原始换行。\r\n"
DIGEST = sha256(BODY.encode("utf-8")).hexdigest()


def _seed_legacy(engine):
    schema = MetaData()
    projects, documents, runs, inputs = (
        Table(name, schema, autoload_with=engine)
        for name in ("projects", "documents", "analysis_runs", "analysis_run_inputs")
    )
    with engine.begin() as db:
        db.execute(projects.insert(), [
            {"id": key, "workspace_id": LOCAL_WORKSPACE_ID, "name": label,
             "name_sort_key": project_name_sort_key(label), "description": "", "created_at": WHEN}
            for key, label in (("story-project", "虚构作品"), ("other-project", "另一部虚构作品"))
        ])
        db.execute(documents.insert(), [
            {"id": key, "project_id": "story-project", "name": name, "content": BODY,
             "version": 1, "active": True, "created_at": WHEN}
            for key, name in (("old-doc", "old.md"), ("spare-doc", "spare.md"))
        ])
        db.execute(runs.insert(), {
            "id": "old-run", "project_id": "story-project", "status": "completed",
            "created_at": WHEN, "input_chars": len(BODY), "prompt_tokens": 0,
            "completion_tokens": 0, "estimated_cost_usd": 0, "cancel_requested": False,
            "batch_mode": "draft_review", "sensitivity": "balanced", "batch_coverage": {},
        })
        db.execute(inputs.insert(), [
            {"id": key, "run_id": "old-run", "document_id": doc_id,
             "document_name": name, "document_version": 1, "content": BODY,
             "content_sha256": DIGEST, "ordinal": ordinal}
            for key, doc_id, name, ordinal in (
                ("old-input", "old-doc", "old.md", 0), ("spare-input", "spare-doc", "spare.md", 1),
            )
        ])


def _legacy_source(db):
    mutable = db.exec_driver_sql(
        "SELECT id, project_id, name, version, content FROM documents WHERE id='old-doc'"
    ).one()
    frozen = db.exec_driver_sql(
        "SELECT run_id, document_id, document_name, document_version, content, content_sha256 "
        "FROM analysis_run_inputs WHERE id='old-input'"
    ).one()
    return tuple(mutable), tuple(frozen)


def test_additive_review_format_upgrade_and_guarded_native_downgrade(tmp_path, capsys):
    url = f"sqlite:///{(tmp_path / 'review-format-0027.sqlite').as_posix()}"
    config = _config(url)
    engine = create_engine(url)
    enable_sqlite_foreign_keys(engine)
    try:
        command.upgrade(config, PREVIOUS)
        _seed_legacy(engine)
        with engine.connect() as db:
            baseline = _legacy_source(db)
            indexes = inspect(db).get_indexes("documents")
        command.upgrade(config, CURRENT)
        with engine.connect() as db:
            assert _legacy_source(db) == baseline
            mark = next(col for col in inspect(db).get_columns("documents")
                        if col["name"] == "review_format_version")
            assert mark["nullable"] and mark["default"] is None
            assert db.exec_driver_sql(
                "SELECT review_format_version FROM documents ORDER BY id"
            ).scalars().all() == [None, None]
            assert db.exec_driver_sql(f"SELECT COUNT(*) FROM {DOCUMENT_FORMAT}").scalar_one() == 0
            assert db.exec_driver_sql(f"SELECT COUNT(*) FROM {INPUT_FORMAT}").scalar_one() == 0
            assert inspect(db).get_indexes("documents") == indexes
            assert db.exec_driver_sql("PRAGMA foreign_key_check").all() == []

        for sql, params in (
            ("UPDATE documents SET review_format_version=2 WHERE id='old-doc'", ()),
            (f"INSERT INTO {DOCUMENT_FORMAT} VALUES (?,?,?,?,?)",
             ("old-doc", "other-project", 1, DIGEST, "json_directives")),
            (f"INSERT INTO {DOCUMENT_FORMAT} VALUES (?,?,?,?,?)",
             ("old-doc", "story-project", 0, DIGEST, "json_directives")),
            (f"INSERT INTO {DOCUMENT_FORMAT} VALUES (?,?,?,?,?)",
             ("old-doc", "story-project", 1, "short", "json_directives")),
            (f"INSERT INTO {DOCUMENT_FORMAT} VALUES (?,?,?,?,?)",
             ("old-doc", "story-project", 1, DIGEST, "legacy_name")),
            (f"INSERT INTO {INPUT_FORMAT} VALUES (?,?,?)", ("missing-input", "plain_text", DIGEST)),
            (f"INSERT INTO {INPUT_FORMAT} VALUES (?,?,?)", ("old-input", "bogus", DIGEST)),
            (f"INSERT INTO {INPUT_FORMAT} VALUES (?,?,?)", ("old-input", "legacy_name", "short")),
        ):
            with pytest.raises(IntegrityError), engine.begin() as db:
                db.exec_driver_sql(sql, params)

        # Each independent blocker must refuse before dropping either table.
        with engine.begin() as db:
            db.exec_driver_sql("UPDATE documents SET review_format_version=1 WHERE id='old-doc'")
        with pytest.raises(RuntimeError, match="explicit backup"):
            command.downgrade(config, PREVIOUS)
        with engine.begin() as db:
            assert db.exec_driver_sql(
                "SELECT review_format_version FROM documents WHERE id='old-doc'"
            ).scalar_one() == 1
            db.exec_driver_sql("UPDATE documents SET review_format_version=NULL WHERE id='old-doc'")
            db.exec_driver_sql(f"INSERT INTO {DOCUMENT_FORMAT} VALUES (?,?,?,?,?)",
                               ("spare-doc", "story-project", 1, DIGEST, "json_directives"))
        with pytest.raises(RuntimeError, match="explicit backup"):
            command.downgrade(config, PREVIOUS)
        with engine.begin() as db:
            assert db.exec_driver_sql(f"SELECT document_id FROM {DOCUMENT_FORMAT}").scalar_one() == "spare-doc"
            db.exec_driver_sql("DELETE FROM documents WHERE id='spare-doc'")
            assert db.exec_driver_sql(f"SELECT COUNT(*) FROM {DOCUMENT_FORMAT}").scalar_one() == 0
            db.exec_driver_sql(f"INSERT INTO {INPUT_FORMAT} VALUES (?,?,?)",
                               ("spare-input", "legacy_name", DIGEST))
        with pytest.raises(RuntimeError, match="explicit backup"):
            command.downgrade(config, PREVIOUS)
        with engine.begin() as db:
            assert db.exec_driver_sql(f"SELECT input_id FROM {INPUT_FORMAT}").scalar_one() == "spare-input"
            assert db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == CURRENT
            assert {DOCUMENT_FORMAT, INPUT_FORMAT} <= set(inspect(db).get_table_names())
            db.exec_driver_sql("DELETE FROM analysis_run_inputs WHERE id='spare-input'")
            assert db.exec_driver_sql(f"SELECT COUNT(*) FROM {INPUT_FORMAT}").scalar_one() == 0
            # A damaged mark without any proof rows cannot be handed to an old writer.
            db.exec_driver_sql("UPDATE analysis_runs SET batch_coverage=? WHERE id='old-run'",
                               ('{"frozen_review_format_v1":null}',))
        with pytest.raises(RuntimeError, match="explicit backup"):
            command.downgrade(config, PREVIOUS)
        with engine.begin() as db:
            assert db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == CURRENT
            db.exec_driver_sql("UPDATE analysis_runs SET batch_coverage='{}' WHERE id='old-run'")
            sqlite_version = tuple(map(int, db.exec_driver_sql("SELECT sqlite_version()").scalar_one().split(".")))
        if sqlite_version < (3, 35, 0):
            with pytest.raises(RuntimeError, match="no table copy"):
                command.downgrade(config, PREVIOUS)
            with engine.connect() as db:
                assert {DOCUMENT_FORMAT, INPUT_FORMAT} <= set(inspect(db).get_table_names())
            return
        command.downgrade(config, PREVIOUS)
        with engine.connect() as db:
            assert db.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == PREVIOUS
            assert "review_format_version" not in {col["name"] for col in inspect(db).get_columns("documents")}
            assert not ({DOCUMENT_FORMAT, INPUT_FORMAT} & set(inspect(db).get_table_names()))
            assert _legacy_source(db) == baseline
            assert inspect(db).get_indexes("documents") == indexes
            assert db.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert db.exec_driver_sql("PRAGMA quick_check").scalar_one() == "ok"
    finally:
        engine.dispose()
    with capsys.disabled():
        print("P110_NATIVE_SQLITE_0027_POPULATED_CLEAN_ROLLBACK")


def test_review_format_postgresql_schema_compiles_nullable_and_bound():
    dialect = postgresql.dialect()
    document = str(CreateTable(DocumentRow.__table__).compile(dialect=dialect))
    revision = str(CreateTable(DocumentRevisionReviewFormatRow.__table__).compile(dialect=dialect))
    frozen = str(CreateTable(AnalysisRunInputReviewFormatRow.__table__).compile(dialect=dialect))
    assert "review_format_version INTEGER" in document
    assert "review_format_version INTEGER NOT NULL" not in document
    assert "review_format_version INTEGER DEFAULT" not in document
    assert "review_format_version IS NULL OR review_format_version = 1" in document
    assert "FOREIGN KEY(project_id, document_id) REFERENCES documents (project_id, id) ON DELETE CASCADE" in revision
    assert "document_version > 0" in revision and "length(content_sha256) = 64" in revision
    assert "PRIMARY KEY (document_id)" in revision and "'legacy_name'" not in revision
    assert "FOREIGN KEY(input_id) REFERENCES analysis_run_inputs (id) ON DELETE CASCADE" in frozen
    assert "PRIMARY KEY (input_id)" in frozen and "'legacy_name'" in frozen
    assert "length(binding_sha256) = 64" in frozen
