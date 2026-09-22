from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import JobKind, JobStatus
from personalization_core.sdk import (
    AsyncPersonalizationClient,
    PersonalizationClient,
    PersonalizationEngine,
)

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, tzinfo=UTC)
JOB_ID = UUID("00000000-0000-0000-0000-000000000301")


def _subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("default"),
        subject_id=SubjectId("user-1"),
    )


def _event() -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="article.viewed",
            source="v030-sdk-contract",
            idempotency_key="v030-sdk-event-1",
            occurred_at=NOW,
            schema_version="1",
        )
    )


def _job_accepted() -> dict[str, object]:
    return {
        "id": str(JOB_ID),
        "kind": JobKind.PROFILE_REBUILD.value,
        "status": JobStatus.PENDING.value,
        "created_at": NOW.isoformat(),
    }


def _job_status() -> dict[str, object]:
    return {
        **_job_accepted(),
        "attempts": 0,
        "max_attempts": 3,
        "available_at": NOW.isoformat(),
        "updated_at": NOW.isoformat(),
        "finished_at": None,
        "last_error_code": None,
    }


def test_embedded_and_remote_clients_share_job_dtos(tmp_path: Path) -> None:
    async def run_embedded() -> None:
        engine = PersonalizationEngine.from_sqlite(tmp_path / "embedded.sqlite")
        await engine.initialize()
        try:
            subject = _subject()
            await engine.events.ingest_event(subject, _event())
            accepted = await engine.profiles.rebuild(subject)
            status = await engine.jobs.get(subject, accepted.id)
            assert accepted.kind is JobKind.PROFILE_REBUILD
            assert status is not None
            assert status.id == accepted.id
            assert not hasattr(status, "payload")
            assert not hasattr(status, "lease_token")
        finally:
            await engine.close()

    asyncio.run(run_embedded())

    async def run_remote() -> None:
        engine = PersonalizationEngine.from_sqlite(tmp_path / "remote.sqlite")
        app = create_app(
            engine=engine,
            authenticator=TokenAuthenticator({"token": "tenant-a"}),
            initialize_engine=False,
        )
        await engine.initialize()
        try:
            async with AsyncPersonalizationClient(
                base_url="http://test",
                api_key="token",
                tenant_id="tenant-a",
                namespace="default",
                transport=httpx.ASGITransport(app=app),
            ) as client:
                await client.events.ingest_event("user-1", _event())
                accepted = await client.profiles.rebuild("user-1")
                status = await client.jobs.get("user-1", accepted.id)
                assert accepted.kind is JobKind.PROFILE_REBUILD
                assert status is not None
                assert status.id == accepted.id
        finally:
            await engine.close()

    asyncio.run(run_remote())


def test_sync_remote_job_operations_decode_the_same_dtos() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("profiles:rebuild"):
            return httpx.Response(202, json={"data": _job_accepted()})
        assert request.url.path.endswith(f"jobs/{JOB_ID}")
        return httpx.Response(200, json={"data": _job_status()})

    client: Any = PersonalizationClient(
        base_url="http://example.test",
        api_key="token",
        tenant_id="tenant-a",
        namespace="default",
        transport=httpx.MockTransport(handler),
    )
    try:
        accepted = client.profiles.rebuild("user-1")
        status = client.jobs.get("user-1", accepted.id)
        assert accepted.kind is JobKind.PROFILE_REBUILD
        assert status is not None
        assert status.id == accepted.id
        assert not hasattr(status, "payload")
        assert not hasattr(status, "lease_token")
    finally:
        client.close()
