"""Unit tests for FeedbackService (Step 1.2)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import FeedbackKind, Polarity
from personalization_core.domain.errors import (
    IdempotencyConflictError,
    InvalidArgumentError,
)
from personalization_core.domain.events import EventCreate
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.ports.repositories import EventFilter, Page
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


def make_service() -> tuple[FeedbackService, EventService, InMemoryUnitOfWorkFactory]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    events = EventService(factory, clock, SubjectService(factory, clock))
    return FeedbackService(factory, clock, events), events, factory


def fb(**overrides: object) -> FeedbackEventPayload:
    base: dict[str, object] = {
        "feedback_kind": FeedbackKind.ACCEPTED,
        "source": "app-ui",
        "occurred_at": NOW,
    }
    base.update(overrides)
    return FeedbackEventPayload(**base)  # type: ignore[arg-type]


def trace_input() -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="trace.context_usage",
            source="sdk",
            idempotency_key="trace-1",
            occurred_at=NOW,
            schema_version="context-usage-trace-1.0",
            properties={"trace_id": "placeholder"},
        )
    )


@pytest.mark.asyncio
async def test_records_feedback_as_append_only_event() -> None:
    service, _, _ = make_service()
    ref = subject_ref()

    result = await service.record(ref, fb(idempotency_key="k1"))

    assert result.status.value == "created"
    assert result.event.event_type == "feedback.recorded"
    assert result.event.schema_version == "feedback-1.0"
    assert result.event.properties["feedback_kind"] == "accepted"
    assert result.evidence is not None
    assert result.evidence.event_id == result.event.id


@pytest.mark.asyncio
async def test_duplicate_feedback_is_replayed_without_new_event() -> None:
    service, _, _ = make_service()
    ref = subject_ref()

    first = await service.record(ref, fb(idempotency_key="k1"))
    second = await service.record(ref, fb(idempotency_key="k1"))

    assert second.status.value == "replayed"
    assert second.event.id == first.event.id


@pytest.mark.asyncio
async def test_derived_key_replays_identical_statement() -> None:
    service, _, _ = make_service()
    ref = subject_ref()

    first = await service.record(ref, fb(idempotency_key=None))
    second = await service.record(ref, fb(idempotency_key=None))

    assert second.status.value == "replayed"
    assert second.event.id == first.event.id


@pytest.mark.asyncio
async def test_same_key_different_content_conflicts() -> None:
    service, _, _ = make_service()
    ref = subject_ref()

    await service.record(
        ref, fb(idempotency_key="k1", feedback_kind=FeedbackKind.ACCEPTED)
    )
    with pytest.raises(IdempotencyConflictError):
        await service.record(
            ref, fb(idempotency_key="k1", feedback_kind=FeedbackKind.REJECTED)
        )


@pytest.mark.asyncio
async def test_missing_trace_reference_is_rejected() -> None:
    service, _, _ = make_service()
    ref = subject_ref()

    with pytest.raises(InvalidArgumentError):
        await service.record(ref, fb(trace_id=str(uuid4())))


@pytest.mark.asyncio
async def test_valid_trace_reference_is_accepted() -> None:
    service, events, _ = make_service()
    ref = subject_ref()
    trace = await events.ingest_event(ref, trace_input())

    result = await service.record(
        ref, fb(idempotency_key="k1", trace_id=str(trace.event.id))
    )

    assert result.status.value == "created"
    assert result.event.properties["trace_id"] == str(trace.event.id)


@pytest.mark.asyncio
async def test_cross_scope_trace_reference_is_rejected_identically() -> None:
    service, events, _ = make_service()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")
    trace = await events.ingest_event(owner, trace_input())

    with pytest.raises(InvalidArgumentError):
        await service.record(other, fb(trace_id=str(trace.event.id)))


@pytest.mark.asyncio
async def test_feedback_is_not_visible_across_subjects() -> None:
    service, _, factory = make_service()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")

    await service.record(owner, fb(idempotency_key="k1"))
    async with factory() as uow:
        items = await uow.events.list(
            other, EventFilter(event_type="feedback.recorded"), Page()
        )

    assert list(items) == []


@pytest.mark.asyncio
async def test_correction_polarity_is_not_written_into_envelope() -> None:
    service, _, _ = make_service()
    ref: SubjectRef = subject_ref()

    result = await service.record(
        ref,
        fb(
            idempotency_key="k1",
            feedback_kind=FeedbackKind.CORRECTED,
            change={
                "slot_dimension": "topic",
                "slot_value_key": "horror",
                "assertion": "affirm",
                "value": True,
                "polarity": Polarity.POSITIVE,
            },
        ),
    )

    assert result.event.polarity is Polarity.UNKNOWN
