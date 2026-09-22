"""Create the durable job queue table and its claim indexes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeEngine

revision = "0004_durable_jobs"
down_revision = "0003_inference_provenance"
branch_labels = None
depends_on = None


def _uuid() -> TypeEngine:
    return sa.String(length=36).with_variant(
        postgresql.UUID(as_uuid=True), "postgresql"
    )


def _json() -> TypeEngine:
    return sa.Text().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "durable_jobs",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("subject_pk", _uuid(), nullable=False),
        sa.Column("kind", sa.String(100), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("payload", _json(), nullable=False),
        sa.Column("payload_digest", sa.String(64), nullable=False),
        sa.Column("pipeline_name", sa.String(100), nullable=False),
        sa.Column("pipeline_version", sa.String(100), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(200)),
        sa.Column("lease_token", _uuid()),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(100)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name="pk_durable_jobs"),
        sa.UniqueConstraint(
            "subject_pk",
            "kind",
            "pipeline_name",
            "pipeline_version",
            "payload_digest",
            name="uq_durable_jobs_dedupe",
        ),
        sa.ForeignKeyConstraint(
            ["subject_pk"],
            ["subjects.id"],
            name="fk_durable_jobs_subject_pk_subjects",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_durable_jobs_attempts"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_durable_jobs_max_attempts"),
        sa.CheckConstraint(
            "attempts <= max_attempts", name="ck_durable_jobs_attempts_limit"
        ),
    )
    op.create_index(
        "ix_durable_jobs_ready",
        "durable_jobs",
        ["status", "available_at", "lease_expires_at", "created_at"],
    )
    op.create_index(
        "ix_durable_jobs_subject_created",
        "durable_jobs",
        ["subject_pk", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_durable_jobs_subject_created", table_name="durable_jobs")
    op.drop_index("ix_durable_jobs_ready", table_name="durable_jobs")
    op.drop_table("durable_jobs")
