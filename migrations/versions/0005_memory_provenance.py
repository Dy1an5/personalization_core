"""Add replayable Memory assertions and inferred producer provenance."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeEngine

revision = "0005_memory_provenance"
down_revision = "0004_durable_jobs"
branch_labels = None
depends_on = None


def _uuid() -> TypeEngine:
    return sa.String(length=36).with_variant(
        postgresql.UUID(as_uuid=True), "postgresql"
    )


def _json() -> TypeEngine:
    return sa.Text().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("memories", recreate="always") as batch:
        batch.add_column(sa.Column("producer_name", sa.String(100)))
        batch.add_column(sa.Column("producer_version", sa.String(100)))
        batch.add_column(
            sa.Column(
                "source_feature_keys", _json(), nullable=False, server_default="[]"
            )
        )

    op.create_table(
        "memory_assertions",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("subject_pk", _uuid(), nullable=False),
        sa.Column("logical_memory_id", _uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("assertion_type", sa.String(50), nullable=False),
        sa.Column("normalized_content", sa.Text(), nullable=False),
        sa.Column("snapshot", _json(), nullable=False),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence_id", _uuid(), nullable=False),
        sa.Column(
            "imported_baseline", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("schema_version", sa.String(30), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_memory_assertions"),
        sa.UniqueConstraint(
            "logical_memory_id",
            "revision",
            name="uq_memory_assertions_logical_revision",
        ),
        sa.ForeignKeyConstraint(
            ["subject_pk"],
            ["subjects.id"],
            name="fk_memory_assertions_subject_pk_subjects",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["evidence.id"],
            name="fk_memory_assertions_evidence_id_evidence",
            ondelete="NO ACTION",
        ),
    )
    op.create_index(
        "ix_memory_assertions_subject_occurred",
        "memory_assertions",
        ["subject_pk", "occurred_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_memory_assertions_subject_occurred", table_name="memory_assertions"
    )
    op.drop_table("memory_assertions")
    with op.batch_alter_table("memories", recreate="always") as batch:
        batch.drop_column("source_feature_keys")
        batch.drop_column("producer_version")
        batch.drop_column("producer_name")
