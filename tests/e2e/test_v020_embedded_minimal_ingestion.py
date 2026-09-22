from datetime import UTC, datetime

import pytest

from personalization_core.public import (
    ContextBundle,
    ContextRequest,
    EventCreate,
    EventIngestionInput,
    EventIngestionStatus,
    Namespace,
    PersonalizationEngine,
    SubjectId,
    SubjectRef,
    TenantId,
)
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.e2e


def _subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("demo-tenant"),
        namespace=Namespace("demo"),
        subject_id=SubjectId("user-1"),
    )


def _event() -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="content.viewed",
            source="demo",
            idempotency_key="view-1",
            occurred_at=datetime(2026, 9, 22, 12, tzinfo=UTC),
            schema_version="1",
            properties={"topic": "python"},
        )
    )


@pytest.mark.asyncio
async def test_embedded_minimal_event_and_context_flow() -> None:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory(),
        clock=FakeClock(datetime(2026, 9, 22, tzinfo=UTC)),
    )
    subject = _subject()
    created = await engine.events.ingest_event(subject, _event())
    replayed = await engine.events.ingest_event(subject, _event())
    context = await engine.context.resolve(
        ContextRequest(subject=subject, query="python")
    )
    await engine.close()

    assert created.status is EventIngestionStatus.CREATED
    assert replayed.status is EventIngestionStatus.REPLAYED
    assert isinstance(context, ContextBundle)
    assert context.subject == subject
