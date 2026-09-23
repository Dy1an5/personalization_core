"""Local-only SQLite Web UI factory."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi import FastAPI

from personalization_core.sdk.async_client import PersonalizationEngine

from .app import create_app
from .auth import TokenAuthenticator


def _repair_legacy_sqlite_version(database_path: Path, config: Config) -> None:
    """Repair files created by ``Base.metadata.create_all`` before migrations.

    Older local files can contain tables from later code while their Alembic
    marker is still ``0001_initial``. Running the migrations from that marker
    would try to recreate already-existing tables. Validate the known legacy
    shape, add missing 0003/0005 columns, then let Alembic apply 0006.
    """

    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "alembic_version" not in tables:
            return
        version_row = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        if version_row is None or version_row[0] != "0001_initial":
            return

        required_tables = {"purge_audit_log", "durable_jobs", "memory_assertions"}
        if not required_tables.issubset(tables):
            return

        def columns(table: str) -> set[str]:
            return {
                row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')
            }

        feature_observations = columns("feature_observations")
        if "source_reliability" not in feature_observations:
            connection.execute(
                "ALTER TABLE feature_observations "
                "ADD COLUMN source_reliability REAL NOT NULL DEFAULT 1.0"
            )
        if "valid_from" not in feature_observations:
            connection.execute(
                "ALTER TABLE feature_observations ADD COLUMN valid_from DATETIME"
            )
            connection.execute(
                "UPDATE feature_observations SET valid_from = occurred_at "
                "WHERE valid_from IS NULL"
            )
        if "valid_until" not in feature_observations:
            connection.execute(
                "ALTER TABLE feature_observations ADD COLUMN valid_until DATETIME"
            )

        feature_states = columns("feature_states")
        if "status" not in feature_states:
            connection.execute(
                "ALTER TABLE feature_states ADD COLUMN status VARCHAR(30) "
                "NOT NULL DEFAULT 'candidate'"
            )
        if "confidence_factors" not in feature_states:
            connection.execute(
                "ALTER TABLE feature_states ADD COLUMN confidence_factors TEXT"
            )
        if "as_of" not in feature_states:
            connection.execute("ALTER TABLE feature_states ADD COLUMN as_of DATETIME")
        if "valid_from" not in feature_states:
            connection.execute(
                "ALTER TABLE feature_states ADD COLUMN valid_from DATETIME"
            )
        if "valid_until" not in feature_states:
            connection.execute(
                "ALTER TABLE feature_states ADD COLUMN valid_until DATETIME"
            )
        if "pipeline_name" not in feature_states:
            connection.execute(
                "ALTER TABLE feature_states ADD COLUMN pipeline_name VARCHAR(100) "
                "NOT NULL DEFAULT 'legacy'"
            )
        if "pipeline_version" not in feature_states:
            connection.execute(
                "ALTER TABLE feature_states ADD COLUMN pipeline_version VARCHAR(100) "
                "NOT NULL DEFAULT '0.2.0'"
            )
        rows = connection.execute(
            "SELECT id, confidence, long_term_score, short_term_score, "
            "positive_evidence_count, negative_evidence_count, "
            "neutral_evidence_count, updated_at, first_evidence_at "
            "FROM feature_states"
        ).fetchall()
        for row in rows:
            evidence_count = row[4] + row[5] + row[6]
            consistency = (
                max(row[4], row[5], row[6]) / evidence_count if evidence_count else 0.0
            )
            factors = json.dumps(
                {
                    "source_reliability": 1.0,
                    "behavior_strength": max(abs(row[2]), abs(row[3])),
                    "evidence_sufficiency": min(1.0, evidence_count / 5),
                    "temporal_freshness": 1.0,
                    "model_confidence": row[1],
                    "consistency": consistency,
                    "overall": row[1],
                },
                separators=(",", ":"),
            )
            connection.execute(
                "UPDATE feature_states SET confidence_factors=?, as_of=?, "
                "valid_from=?, pipeline_name=COALESCE(pipeline_name, 'legacy'), "
                "pipeline_version=COALESCE(pipeline_version, '0.2.0') WHERE id=?",
                (factors, row[7], row[8], row[0]),
            )

        memories = columns("memories")
        if "producer_name" not in memories:
            connection.execute(
                "ALTER TABLE memories ADD COLUMN producer_name VARCHAR(100)"
            )
        if "producer_version" not in memories:
            connection.execute(
                "ALTER TABLE memories ADD COLUMN producer_version VARCHAR(100)"
            )
        if "source_feature_keys" not in memories:
            connection.execute(
                "ALTER TABLE memories ADD COLUMN source_feature_keys TEXT "
                "NOT NULL DEFAULT '[]'"
            )
        connection.commit()

        profile_columns = columns("profile_snapshots")
        stamp = "head" if "candidates" in profile_columns else "0005_memory_provenance"
        command.stamp(config, stamp)


def upgrade_local_sqlite_schema(database_path: Path) -> None:
    """Bring the local SQLite file to the repository's migration head."""

    project_root = Path(__file__).resolve().parents[3]
    alembic_ini = project_root / "alembic.ini"
    migrations = project_root / "migrations"
    if not alembic_ini.is_file() or not migrations.is_dir():
        raise RuntimeError("local SQLite migrations are not available")

    config = Config(str(alembic_ini))
    config.set_main_option("script_location", str(migrations))
    migration_url = f"sqlite:///{database_path.resolve().as_posix()}"
    config.set_main_option("sqlalchemy.url", migration_url.replace("%", "%%"))
    _repair_legacy_sqlite_version(database_path.resolve(), config)
    command.upgrade(config, "head")


def create_local_web_app() -> FastAPI:
    """Create the browser UI backed by a local SQLite database.

    The UI routes are intentionally opt-in and do not replace the authenticated
    ``/v1`` API. Bind this factory to localhost unless an external auth layer is
    added by the caller.
    """

    database_path = Path(os.environ.get("PERSONALIZATION_DB", "personalization.db"))
    database_path.expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    upgrade_local_sqlite_schema(database_path)
    api_key = os.environ.get("LOCAL_WEB_API_KEY", "local-development-key")
    tenant_id = os.environ.get("LOCAL_WEB_TENANT", "local")
    engine = PersonalizationEngine.from_sqlite(database_path)
    return create_app(
        engine=engine,
        authenticator=TokenAuthenticator({api_key: tenant_id}),
        job_worker_enabled=True,
        job_worker_limit=1,
        job_worker_poll_interval=0.25,
        local_web_enabled=True,
    )


def main() -> None:
    import uvicorn

    uvicorn.run(
        "personalization_core.api.local:create_local_web_app",
        factory=True,
        host=os.environ.get("LOCAL_WEB_HOST", "127.0.0.1"),
        port=int(os.environ.get("LOCAL_WEB_PORT", "8000")),
    )
