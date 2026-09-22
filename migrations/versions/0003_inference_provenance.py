"""Persist v0.3 inference provenance and validity fields."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy.types import TypeEngine

revision = "0003_inference_provenance"
down_revision = "0002_privacy_audit"
branch_labels = None
depends_on = None


def _uuid() -> TypeEngine:
    return sa.String(length=36).with_variant(
        postgresql.UUID(as_uuid=True), "postgresql"
    )


def _json() -> TypeEngine:
    return sa.Text().with_variant(postgresql.JSONB(), "postgresql")


def _backfill_state_defaults() -> None:
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT id, long_term_score, short_term_score, confidence, "
            "positive_evidence_count, negative_evidence_count, "
            "neutral_evidence_count, updated_at, first_evidence_at "
            "FROM feature_states"
        )
    ).mappings()
    update = sa.text(
        "UPDATE feature_states SET status=:status, confidence_factors=:factors, "
        "as_of=:as_of, valid_from=:valid_from, pipeline_name=:pipeline_name, "
        "pipeline_version=:pipeline_version WHERE id=:id"
    ).bindparams(sa.bindparam("factors", type_=sa.JSON()))
    for row in rows:
        evidence_count = (
            row["positive_evidence_count"]
            + row["negative_evidence_count"]
            + row["neutral_evidence_count"]
        )
        consistency = (
            max(
                row["positive_evidence_count"],
                row["negative_evidence_count"],
                row["neutral_evidence_count"],
            )
            / evidence_count
            if evidence_count
            else 0.0
        )
        factors = {
            "source_reliability": 1.0,
            "behavior_strength": max(
                abs(row["long_term_score"]), abs(row["short_term_score"])
            ),
            "evidence_sufficiency": min(1.0, evidence_count / 5),
            "temporal_freshness": 1.0,
            "model_confidence": row["confidence"],
            "consistency": consistency,
            "overall": row["confidence"],
        }
        connection.execute(
            update,
            {
                "id": row["id"],
                "status": "candidate",
                "factors": factors,
                "as_of": row["updated_at"],
                "valid_from": row["first_evidence_at"],
                "pipeline_name": "legacy",
                "pipeline_version": "0.2.0",
            },
        )


def upgrade() -> None:
    with op.batch_alter_table("feature_observations", recreate="always") as batch:
        batch.add_column(sa.Column("source_reliability", sa.Float(), nullable=True))
        batch.add_column(sa.Column("valid_from", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("valid_until", sa.DateTime(timezone=True)))

    op.execute(
        sa.text(
            "UPDATE feature_observations SET source_reliability = 1.0 "
            "WHERE source_reliability IS NULL"
        )
    )
    with op.batch_alter_table("feature_observations", recreate="always") as batch:
        batch.alter_column(
            "source_reliability",
            existing_type=sa.Float(),
            nullable=False,
        )

    with op.batch_alter_table("feature_states", recreate="always") as batch:
        batch.add_column(sa.Column("status", sa.String(30), nullable=True))
        batch.add_column(sa.Column("confidence_factors", _json(), nullable=True))
        batch.add_column(sa.Column("as_of", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("valid_from", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("valid_until", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("pipeline_name", sa.String(100), nullable=True))
        batch.add_column(sa.Column("pipeline_version", sa.String(100), nullable=True))
        batch.drop_constraint("uq_feature_states_subject_pk", type_="unique")
        batch.create_unique_constraint(
            "uq_feature_states_subject_pipeline",
            [
                "subject_pk",
                "dimension",
                "value_key",
                "aggregator_name",
                "algorithm_version",
                "pipeline_name",
                "pipeline_version",
            ],
        )

    _backfill_state_defaults()
    with op.batch_alter_table("feature_states", recreate="always") as batch:
        for column in (
            "status",
            "confidence_factors",
            "as_of",
            "pipeline_name",
            "pipeline_version",
        ):
            batch.alter_column(column, nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("feature_states", recreate="always") as batch:
        batch.drop_constraint("uq_feature_states_subject_pipeline", type_="unique")
        batch.create_unique_constraint(
            "uq_feature_states_subject_pk",
            ["subject_pk", "dimension", "value_key", "aggregator_name"],
        )
        for column in (
            "pipeline_version",
            "pipeline_name",
            "valid_until",
            "valid_from",
            "as_of",
            "status",
            "confidence_factors",
        ):
            batch.drop_column(column)

    with op.batch_alter_table("feature_observations", recreate="always") as batch:
        batch.drop_column("valid_until")
        batch.drop_column("valid_from")
        batch.drop_column("source_reliability")
