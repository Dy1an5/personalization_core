import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.context import ContextBundle
from personalization_core.domain.events import EventCreate
from personalization_core.sdk import AsyncPersonalizationClient, PersonalizationEngine
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.e2e


def test_remote_sdk_reaches_http_for_minimal_event_and_context() -> None:
    asyncio.run(_run_remote_e2e())


async def _run_remote_e2e() -> None:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    event = EventIngestionInput(
        event=EventCreate(
            event_type="content.viewed",
            source="remote-sdk",
            idempotency_key="remote-1",
            occurred_at=datetime(2026, 9, 22, tzinfo=UTC),
            schema_version="1",
        )
    )
    async with AsyncPersonalizationClient(
        base_url="http://test",
        api_key="token",
        tenant_id="tenant-a",
        namespace="demo",
        transport=httpx.ASGITransport(app=app),
    ) as client:
        created = await asyncio.wait_for(
            client.events.ingest_event("user-1", event), timeout=5
        )
        replayed = await asyncio.wait_for(
            client.events.ingest_event("user-1", event), timeout=5
        )
        context = await asyncio.wait_for(
            client.context.resolve("user-1", query="python"), timeout=5
        )

    assert created.status.value == "created"
    assert replayed.status.value == "replayed"
    assert isinstance(context, ContextBundle)
    assert context.subject.namespace.root == "demo"
