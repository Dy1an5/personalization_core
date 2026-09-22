from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.sdk import PersonalizationEngine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("server-user"),
)


def event_body() -> dict[str, object]:
    return {
        "event": {
            "event_type": "article.viewed",
            "source": "server-worker",
            "idempotency_key": "server-worker-event",
            "occurred_at": datetime(2026, 9, 22, tzinfo=UTC).isoformat(),
            "schema_version": "1",
            "polarity": "positive",
        }
    }


@pytest.mark.asyncio
async def test_server_worker_processes_jobs_and_ready_ignores_backlog(
    tmp_path: Path,
) -> None:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "server-worker.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant"}),
        job_worker_enabled=True,
        job_worker_limit=10,
        job_worker_poll_interval=0.01,
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            response = await client.post(
                "/v1/subjects/server-user/events",
                headers={
                    "Authorization": "Bearer token",
                    "Idempotency-Key": "server-worker-event",
                },
                json=event_body(),
            )
            assert response.status_code == 201

            ready = await client.get(
                "/v1/health/ready", headers={"Authorization": "Bearer token"}
            )
            assert ready.status_code == 200
            assert ready.json()["data"]["status"] == "ready"

            for _ in range(30):
                if await engine.profiles.get_latest(SUBJECT):
                    break
                await asyncio.sleep(0.01)
            assert await engine.profiles.get_latest(SUBJECT) is not None
    await engine.close()
