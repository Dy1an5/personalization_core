from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.sdk import PersonalizationEngine

pytestmark = pytest.mark.contract


def _event_body() -> dict[str, object]:
    return {
        "event": {
            "event_type": "article.viewed",
            "source": "v030-contract",
            "idempotency_key": "v030-event-1",
            "occurred_at": datetime(2026, 9, 22, tzinfo=UTC).isoformat(),
            "schema_version": "1",
            "properties": {"topic": "python"},
        }
    }


def test_rebuild_and_job_status_are_scoped_and_content_free(tmp_path: Path) -> None:
    async def run() -> None:
        engine = PersonalizationEngine.from_sqlite(tmp_path / "api.sqlite")
        app = create_app(
            engine=engine,
            authenticator=TokenAuthenticator(
                {"tenant-a-token": "tenant-a", "tenant-b-token": "tenant-b"}
            ),
            initialize_engine=False,
        )
        await engine.initialize()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                headers = {
                    "Authorization": "Bearer tenant-a-token",
                    "Idempotency-Key": "v030-event-1",
                }
                created = await client.post(
                    "/v1/subjects/user-1/events",
                    headers=headers,
                    json=_event_body(),
                )
                assert created.status_code == 201

                rebuild = await client.post(
                    "/v1/subjects/user-1/profiles:rebuild",
                    headers={"Authorization": "Bearer tenant-a-token"},
                    json={"horizon": "short_term"},
                )
                assert rebuild.status_code == 202
                accepted = rebuild.json()["data"]
                assert set(accepted) == {"id", "kind", "status", "created_at"}
                assert accepted["kind"] == "profile.rebuild"
                job_id = accepted["id"]

                replay = await client.post(
                    "/v1/subjects/user-1/profiles:rebuild",
                    headers={"Authorization": "Bearer tenant-a-token"},
                    json={"horizon": "short_term"},
                )
                assert replay.status_code == 202
                assert replay.json()["data"]["id"] == job_id

                status = await client.get(
                    f"/v1/subjects/user-1/jobs/{job_id}",
                    headers={"Authorization": "Bearer tenant-a-token"},
                )
                assert status.status_code == 200
                status_data = status.json()["data"]
                assert status_data["id"] == job_id
                assert status_data["status"] == "pending"
                assert "payload" not in status_data
                assert "lease_token" not in status_data
                assert "lease_owner" not in status_data

                cross_scope = await client.get(
                    f"/v1/subjects/user-1/jobs/{job_id}",
                    headers={"Authorization": "Bearer tenant-b-token"},
                )
                assert cross_scope.status_code == 404
                assert cross_scope.json()["error"]["code"] == "JOB_NOT_FOUND"

                profile = await client.post(
                    "/v1/subjects/user-1/profiles:refresh",
                    headers={"Authorization": "Bearer tenant-a-token"},
                )
                assert profile.status_code == 200
                profile_data = profile.json()["data"]
                assert "preferences" in profile_data
                assert "candidates" in profile_data
                assert "coverage" in profile_data

                exported = await client.get(
                    "/v1/subjects/user-1:export",
                    headers={"Authorization": "Bearer tenant-a-token"},
                )
                assert exported.status_code == 200
                export_data = exported.json()["data"]
                assert "memory_assertions" in export_data
                assert export_data["jobs"]
                assert "payload" not in export_data["jobs"][0]
                assert "lease_token" not in export_data["jobs"][0]
        finally:
            await engine.close()

    asyncio.run(run())
