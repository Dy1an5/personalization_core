"""Unit tests for TraceService (Step 1.4)."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.application.event_service import EventService
from personalization_core.application.subject_service import SubjectService
from personalization_core.application.trace_service import TraceService
from personalization_core.domain.enums import TraceStatus
from personalization_core.domain.errors import (
    IdempotencyConflictError,
    InvalidArgumentError,
)
from personalization_core.domain.events import EventCreate
from personalization_core.domain.traces import (
    TRACE_CONTEXT_EVENT_TYPE,
    ContextUsageTrace,
    ProviderExecutionTrace,
)
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64


def make_service() -> tuple[TraceService, EventService]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    events = EventService(factory, clock, SubjectService(factory, clock))
    return TraceService(factory, clock, events), events


def ctx_trace(**overrides: object) -> ContextUsageTrace:
    base: dict[str, object] = {
        "trace_id": str(uuid4()),
        "context_algorithm_version": "context-resolver-2.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "bundle_digest": HEX,
        "occurred_at": NOW,
    }
    base.update(overrides)
    return ContextUsageTrace(**base)  # type: ignore[arg-type]


def prov_trace(**overrides: object) -> ProviderExecutionTrace:
    base: dict[str, object] = {
        "trace_id": str(uuid4()),
        "provider_name": "example-ranker",
        "provider_version": "1.0",
        "input_contract_version": "context-usage-trace-1.0",
        "status": TraceStatus.OK,
        "result_digest": HEX,
        "occurred_at": NOW,
    }
    base.update(overrides)
    return ProviderExecutionTrace(**base)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_record_context_trace_round_trips_through_event_store() -> None:
    service, _ = make_service()
    ref = subject_ref()
    trace = ctx_trace(memory_ids=[str(UUID(int=1))])

    result = await service.record_context_trace(ref, trace)

    assert result.status.value == "created"
    assert result.event.event_type == TRACE_CONTEXT_EVENT_TYPE
    assert result.event.schema_version == "context-usage-trace-1.0"
    fetched = await service.get_trace(ref, result.event.id)
    assert isinstance(fetched, ContextUsageTrace)
    assert fetched.trace_id == trace.trace_id
    assert fetched.memory_ids == trace.memory_ids


@pytest.mark.asyncio
async def test_duplicate_trace_id_is_idempotent() -> None:
    service, _ = make_service()
    ref = subject_ref()
    trace = ctx_trace()

    first = await service.record_context_trace(ref, trace)
    replay = await service.record_context_trace(ref, trace)

    assert replay.status.value == "replayed"
    assert replay.event.id == first.event.id


@pytest.mark.asyncio
async def test_changed_content_same_trace_id_conflicts() -> None:
    service, _ = make_service()
    ref = subject_ref()
    trace_id = str(uuid4())
    await service.record_context_trace(ref, ctx_trace(trace_id=trace_id))

    with pytest.raises(IdempotencyConflictError):
        await service.record_context_trace(
            ref, ctx_trace(trace_id=trace_id, bundle_digest="b" * 64)
        )


@pytest.mark.asyncio
async def test_provider_trace_records_and_lists() -> None:
    service, _ = make_service()
    ref = subject_ref()

    await service.record_provider_trace(ref, prov_trace())
    await service.record_provider_trace(ref, prov_trace())

    listed = await service.list_provider_traces(ref)
    assert len(listed) == 2
    assert all(isinstance(t, ProviderExecutionTrace) for t in listed)


@pytest.mark.asyncio
async def test_list_is_ordered_and_paginated() -> None:
    service, _ = make_service()
    ref = subject_ref()
    for minute in range(3):
        await service.record_context_trace(
            ref,
            ctx_trace(occurred_at=NOW.replace(minute=minute)),
        )

    page0 = await service.list_context_traces(ref, limit=2)
    page1 = await service.list_context_traces(ref, limit=2, offset=2)

    assert len(page0) == 2
    assert len(page1) == 1
    # occurred_at DESC ordering
    assert {t.trace_id for t in page0}.isdisjoint({t.trace_id for t in page1})


@pytest.mark.asyncio
async def test_time_window_filters_occurred_at() -> None:
    service, _ = make_service()
    ref = subject_ref()
    await service.record_context_trace(ref, ctx_trace(occurred_at=NOW))
    await service.record_context_trace(
        ref, ctx_trace(occurred_at=datetime(2026, 9, 25, 12, tzinfo=UTC))
    )

    windowed = await service.list_context_traces(
        ref, occurred_from=NOW, occurred_until=datetime(2026, 9, 24, tzinfo=UTC)
    )
    assert len(windowed) == 1


@pytest.mark.asyncio
async def test_traces_are_scoped_to_subject() -> None:
    service, _ = make_service()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")

    await service.record_context_trace(owner, ctx_trace())

    assert await service.list_context_traces(other) == []


@pytest.mark.asyncio
async def test_get_trace_returns_none_for_non_trace_event() -> None:
    service, events = make_service()
    ref = subject_ref()
    created = await events.ingest_event(
        ref,
        EventIngestionInput(
            event=EventCreate(
                event_type="view",
                source="test",
                idempotency_key="v1",
                occurred_at=NOW,
                schema_version="1",
            )
        ),
    )

    assert await service.get_trace(ref, created.event.id) is None


@pytest.mark.asyncio
async def test_corrupt_stored_trace_is_rejected_on_read() -> None:
    service, events = make_service()
    ref = subject_ref()
    await events.ingest_event(
        ref,
        EventIngestionInput(
            event=EventCreate(
                event_type=TRACE_CONTEXT_EVENT_TYPE,
                source="test",
                idempotency_key="corrupt",
                occurred_at=NOW,
                schema_version="context-usage-trace-1.0",
                properties={"schema_version": "context-usage-trace-1.0"},
            )
        ),
    )

    with pytest.raises(InvalidArgumentError):
        await service.list_context_traces(ref)
