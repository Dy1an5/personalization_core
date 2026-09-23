import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from personalization_core.api import TokenAuthenticator, create_app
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
    assert created.status_code == 200
    assert created.json()["data"]["status"] == "created"
    assert memory.status_code == 200
    assert memory.json()["data"]["key"] == "favorite.topic"
    assert data.status_code == 200
    assert data.json()["data"]["events"][0]["event_type"] == "article.viewed"
    assert data.json()["data"]["events"][0]["properties"] == {"topic": "python"}
    assert data.json()["data"]["memories"][0]["key"] == "favorite.topic"
