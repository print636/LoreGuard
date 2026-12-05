"""Store immutable revision and frozen-input review format without backfilling."""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0027_document_review_format"
down_revision = "0026_document_import_metadata"
branch_labels = None
depends_on = None

_DOCUMENT_FORMAT_TABLE = "document_revision_review_formats"
_INPUT_FORMAT_TABLE = "analysis_run_input_review_formats"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "review_format_version" not in {col["name"] for col in inspector.get_columns("documents")}:
        # An inline column check works with native ADD COLUMN on both engines.
        # A separate ALTER ADD CONSTRAINT would require copying documents on SQLite.
        op.execute(sa.text(
            "ALTER TABLE documents ADD COLUMN review_format_version INTEGER "
            "CONSTRAINT ck_documents_review_format_version "
            "CHECK (review_format_version IS NULL OR review_format_version = 1)"
        ))
    if not inspector.has_table(_DOCUMENT_FORMAT_TABLE):
        op.create_table(
            _DOCUMENT_FORMAT_TABLE,
            sa.Column("document_id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36), nullable=False),
            sa.Column("document_version", sa.Integer(), nullable=False),
            sa.Column("content_sha256", sa.String(64), nullable=False),
            sa.Column("interpretation_kind", sa.String(24), nullable=False),
            sa.ForeignKeyConstraint(
                ["project_id", "document_id"], ["documents.project_id", "documents.id"],
                name="fk_document_revision_review_format_document", ondelete="CASCADE",
            ),
            sa.CheckConstraint("document_version > 0", name="ck_document_revision_review_format_version"),
            sa.CheckConstraint(
                "length(content_sha256) = 64", name="ck_document_revision_review_format_content_hash",
            ),
            sa.CheckConstraint(
                "interpretation_kind IN ('json_directives', 'plain_text')",
                name="ck_document_revision_review_format_kind",
            ),
        )
    if not inspector.has_table(_INPUT_FORMAT_TABLE):
        op.create_table(
            _INPUT_FORMAT_TABLE,
            sa.Column(
                "input_id", sa.String(36), sa.ForeignKey("analysis_run_inputs.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("interpretation_kind", sa.String(24), nullable=False),
            sa.Column("binding_sha256", sa.String(64), nullable=False),
            sa.CheckConstraint(
                "interpretation_kind IN ('json_directives', 'plain_text', 'legacy_name')",
                name="ck_analysis_run_input_review_format_kind",
            ),
            sa.CheckConstraint(
                "length(binding_sha256) = 64", name="ck_analysis_run_input_review_format_binding_hash",
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    has_mark = "review_format_version" in {col["name"] for col in inspector.get_columns("documents")}
    tables = [table for table in (_INPUT_FORMAT_TABLE, _DOCUMENT_FORMAT_TABLE) if inspector.has_table(table)]
    # A stamp must not be handed to the legacy worker even if every companion
    # row was lost. Test for key presence (including a damaged null value).
    if bind.dialect.name == "sqlite":
        stamped_condition = "json_type(batch_coverage, '$.frozen_review_format_v1') IS NOT NULL"
    elif bind.dialect.name == "postgresql":
        stamped_condition = "CAST(batch_coverage AS jsonb) ? 'frozen_review_format_v1'"
    else:
        raise RuntimeError("review format downgrade only supports SQLite and PostgreSQL")
    if (
        bind.execute(sa.text(f"SELECT 1 FROM analysis_runs WHERE {stamped_condition} LIMIT 1")).first()
        or any(bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first() for table in tables)
        or (
            has_mark and bind.execute(sa.text(
                "SELECT 1 FROM documents WHERE review_format_version IS NOT NULL LIMIT 1"
            )).first()
        )
    ):
        raise RuntimeError("review format history exists; downgrade requires an explicit backup and controlled rollback")
    if has_mark and bind.dialect.name == "sqlite":
        version = tuple(int(part) for part in bind.execute(sa.text("SELECT sqlite_version()")).scalar_one().split("."))
        if version < (3, 35, 0):
            raise RuntimeError("review format downgrade requires native SQLite DROP COLUMN; no table copy is allowed")
    for table in tables:
        op.drop_table(table)
    if has_mark:
        op.drop_column("documents", "review_format_version")
