import asyncio
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.api.local import upgrade_local_sqlite_schema
from personalization_core.sdk import PersonalizationEngine
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract


def _app() -> tuple[PersonalizationEngine, FastAPI]:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "local"}),
        initialize_engine=False,
        local_web_enabled=True,
    )
    return engine, app


def test_local_web_ingests_and_reads_subject_data() -> None:
    asyncio.run(_test_local_web_ingests_and_reads_subject_data())


async def _test_local_web_ingests_and_reads_subject_data() -> None:
    engine, app = _app()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        home = await client.get("/")
        created = await client.post(
            "/ui/ingest",
            json={
                "tenant_id": "local",
                "namespace": "default",
                "subject_id": "user-1",
                "event_type": "article.viewed",
                "source": "manual-web",
                "idempotency_key": "view-1",
                "polarity": "positive",
                "properties": {"topic": "python"},
                "occurred_at": "2026-09-23T00:00:00Z",
                "schema_version": "1",
            },
        )
        memory = await client.post(
            "/ui/memory",
            json={
                "tenant_id": "local",
                "namespace": "default",
                "subject_id": "user-1",
                "key": "favorite.topic",
                "kind": "preference",
                "content": "喜欢 Python 相关内容",
                "polarity": "positive",
                "confidence": 1.0,
            },
        )
        data = await client.get(
            "/ui/data",
            params={
                "tenant_id": "local",
                "namespace": "default",
                "subject_id": "user-1",
            },
        )
    await engine.close()

    assert home.status_code == 200
    assert "写入 Event" in home.text
    assert "写入 Memory" in home.text
    assert "setAutoDefaults" in home.text
    assert 'class="input-grid"' in home.text
    assert 'name="source" value="manual-web" disabled' in home.text
    assert 'name="schema_version" value="1" disabled' in home.text
    assert 'name="actor" value="user" disabled' in home.text
    assert created.status_code == 200
    assert created.json()["data"]["status"] == "created"
    assert memory.status_code == 200
    assert memory.json()["data"]["key"] == "favorite.topic"
    assert data.status_code == 200
    assert data.json()["data"]["events"][0]["event_type"] == "article.viewed"
    assert data.json()["data"]["events"][0]["properties"] == {"topic": "python"}
    assert data.json()["data"]["events"][0]["value"] is None
    assert data.json()["data"]["memories"][0]["key"] == "favorite.topic"
    assert data.json()["data"]["memories"][0]["scope_value"] is None


def test_local_web_repairs_legacy_schema_marker(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);
            INSERT INTO alembic_version VALUES ('0001_initial');
            CREATE TABLE purge_audit_log (id TEXT);
            CREATE TABLE durable_jobs (id TEXT);
            CREATE TABLE memory_assertions (id TEXT);
            CREATE TABLE feature_observations (id TEXT, occurred_at TEXT);
            CREATE TABLE feature_states (
                id TEXT, confidence REAL, long_term_score REAL,
                short_term_score REAL, positive_evidence_count INTEGER,
                negative_evidence_count INTEGER, neutral_evidence_count INTEGER,
                updated_at TEXT, first_evidence_at TEXT
            );
            CREATE TABLE memories (id TEXT);
            CREATE TABLE profile_snapshots (id TEXT, candidates TEXT);
            """
        )

    upgrade_local_sqlite_schema(path)

    with sqlite3.connect(path) as db:
        version = db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        feature_columns = {
            row[1] for row in db.execute("PRAGMA table_info(feature_states)")
        }
        memory_columns = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
    assert version == "0006_profile_candidates"
    assert {"confidence_factors", "as_of", "pipeline_name"} <= feature_columns
    assert {"producer_name", "source_feature_keys"} <= memory_columns
