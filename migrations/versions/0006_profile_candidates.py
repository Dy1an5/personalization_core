"""Persist governed Profile candidates separately from formal preferences."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006_profile_candidates"
down_revision = "0005_memory_provenance"
branch_labels = None
depends_on = None


def _json() -> sa.types.TypeEngine:
    return sa.Text().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("profile_snapshots", recreate="always") as batch:
        batch.add_column(
            sa.Column("candidates", _json(), nullable=False, server_default="[]")
        )


def downgrade() -> None:
    with op.batch_alter_table("profile_snapshots", recreate="always") as batch:
        batch.drop_column("candidates")
