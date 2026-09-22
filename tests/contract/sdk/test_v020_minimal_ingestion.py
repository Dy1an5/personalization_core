import hashlib
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import httpx
import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.context import ContextBundle
from personalization_core.domain.enums import Polarity
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.sdk import (
    AsyncPersonalizationClient,
    PersonalizationClient,
)

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, tzinfo=UTC)


def _subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("demo"),
        subject_id=SubjectId("user-1"),
    )


def _input() -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="content.viewed",
            source="sdk",
            idempotency_key="sdk-1",
            occurred_at=NOW,
            schema_version="1",
            properties={"topic": "python"},
        )
    )


def _event(status: str) -> Event:
    subject = _subject()
    return Event(
        id=UUID("00000000-0000-0000-0000-000000000001"),
        subject=subject,
        event_type="content.viewed",
        entity=None,
        source="sdk",
        idempotency_key="sdk-1",
        value=None,
        polarity=Polarity.UNKNOWN,
        properties={"topic": "python", "status": status},
        occurred_at=NOW,
        observed_at=NOW,
        schema_version="1",
    )


def _result(status: str) -> dict[str, object]:
    return {
        "status": status,
        "event": _event(status).model_dump(mode="json"),
        "evidence": None,
    }


def _bundle() -> ContextBundle:
    return ContextBundle(
        subject=_subject(),
        query_hash=hashlib.sha256(b"python").hexdigest(),
        generated_at=NOW,
    )


@pytest.mark.asyncio
async def test_async_remote_sdk_preserves_status_request_id_and_context() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if request.url.path.endswith("context:resolve"):
            data: object = _bundle().model_dump(mode="json")
        else:
            data = _result("created" if calls == 1 else "replayed")
        return httpx.Response(
            201 if calls == 1 else 200,
            json={"data": data, "request_id": f"request-{calls}"},
            headers={"X-Request-Id": f"request-{calls}"},
        )

    async with AsyncPersonalizationClient(
        base_url="http://example.test",
        api_key="token",
        tenant_id="tenant-a",
        namespace="demo",
        transport=httpx.MockTransport(handler),
    ) as client:
        created = await client.events.ingest_event("user-1", _input())
        replayed = await client.events.ingest_event("user-1", _input())
        context = await client.context.resolve("user-1", query="python")

    assert created.status.value == "created"
    assert replayed.status.value == "replayed"
    assert context.subject == _subject()
    assert client.last_request_id == "request-3"


def test_sync_remote_sdk_uses_same_generic_event_contract() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            201 if calls == 1 else 200,
            json={
                "data": _result("created" if calls == 1 else "replayed"),
                "request_id": f"request-{calls}",
            },
        )

    client = PersonalizationClient(
        base_url="http://example.test",
        api_key="token",
        tenant_id="tenant-a",
        namespace="demo",
        transport=httpx.MockTransport(handler),
    )
    try:
        remote_events = cast(Any, client.events)
        created = remote_events.ingest_event("user-1", _input())
        replayed = remote_events.ingest_event("user-1", _input())
    finally:
        client.close()

    assert created.status.value == "created"
    assert replayed.status.value == "replayed"
