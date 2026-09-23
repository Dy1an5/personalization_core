"""Unit tests for FeedbackProjectionService (Step 1.6)."""

from datetime import UTC, datetime
from typing import Any

import pytest

from personalization_core.application.dto import MemoryCreateInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_projection_service import (
    FeedbackProjectionService,
)
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import (
    FeedbackAssertion,
    FeedbackKind,
    MemoryAuthority,
    MemoryKind,
    MemoryState,
    Polarity,
)
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.ports.repositories import MemoryFilter, Page
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


def make_service() -> tuple[
    FeedbackProjectionService, MemoryService, InMemoryUnitOfWorkFactory
]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    events = EventService(factory, clock, subjects)
    memories = MemoryService(factory, clock, subjects)
    feedback = FeedbackService(factory, clock, events)
    return FeedbackProjectionService(feedback, memories), memories, factory


def correction(**overrides: Any) -> FeedbackEventPayload:
    base: dict[str, Any] = {
        "feedback_kind": FeedbackKind.CORRECTED,
        "source": "app-ui",
        "idempotency_key": "c-1",
        "target_type": "memory_slot",
        "target_id": "topic:horror",
        "change": {
            "slot_dimension": "topic",
            "slot_value_key": "horror",
            "assertion": FeedbackAssertion.AFFIRM,
            "value": True,
            "polarity": Polarity.POSITIVE,
        },
        "occurred_at": NOW,
    }
    base.update(overrides)
    return FeedbackEventPayload(**base)


@pytest.mark.asyncio
async def test_explicit_correction_creates_event_and_memory() -> None:
    service, memories, _ = make_service()
    ref = subject_ref()

    result = await service.record(ref, correction())

    assert result.projected is True
    assert result.event.event_type == "feedback.recorded"
    assert result.memory is not None
    assert result.memory.authority is MemoryAuthority.EXPLICIT
    assert result.memory.state is MemoryState.ACTIVE
    assert result.memory.polarity is Polarity.POSITIVE
    assert result.memory.target is not None
    assert result.memory.target.dimension == "topic"
    listed = await memories.list_memories(
        ref, MemoryFilter(key="explicit:topic:horror"), Page()
    )
    assert [m.id for m in listed.items] == [result.memory.id]


@pytest.mark.asyncio
async def test_repeat_correction_is_idempotent_without_new_revision() -> None:
    service, _, _ = make_service()
    ref = subject_ref()
    payload = correction()

    first = await service.record(ref, payload)
    second = await service.record(ref, payload)

    assert second.ingestion_status.value == "replayed"
    assert second.memory is not None
    assert first.memory is not None
    assert second.memory.id == first.memory.id
    assert second.memory.revision == first.memory.revision


@pytest.mark.asyncio
async def test_correction_supersedes_prior_slot_memory() -> None:
    service, memories, _ = make_service()
    ref = subject_ref()
    await memories.add_memory(
        ref,
        MemoryCreateInput(
            key="explicit:topic:horror",
            kind=MemoryKind.PREFERENCE,
            content="prior explicit value",
            polarity=Polarity.NEGATIVE,
        ),
    )

    result = await service.record(ref, correction())

    assert result.memory is not None
    assert result.memory.revision == 1
    listed = await memories.list_memories(
        ref, MemoryFilter(key="explicit:topic:horror"), Page()
    )
    states = {m.state for m in listed.items}
    assert MemoryState.SUPERSEDED in states


@pytest.mark.asyncio
async def test_non_correction_feedback_does_not_project() -> None:
    service, memories, _ = make_service()
    ref = subject_ref()

    result = await service.record(
        ref,
        correction(
            feedback_kind=FeedbackKind.ACCEPTED,
            change=None,
            idempotency_key="a-1",
        ),
    )

    assert result.projected is False
    assert result.memory is None
    assert (await memories.list_memories(ref, MemoryFilter(), Page())).items == []


@pytest.mark.asyncio
async def test_correction_without_structured_change_is_not_projected() -> None:
    service, memories, _ = make_service()
    ref = subject_ref()

    result = await service.record(ref, correction(change=None, idempotency_key="n-1"))

    assert result.projected is False
    assert (await memories.list_memories(ref, MemoryFilter(), Page())).items == []


@pytest.mark.asyncio
async def test_projection_does_not_write_memory_across_subjects() -> None:
    service, memories, _ = make_service()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")

    await service.record(owner, correction())
    # Give the other subject its own (non-projecting) feedback so it exists.
    await service.record(
        other,
        correction(
            feedback_kind=FeedbackKind.SHOWN, change=None, idempotency_key="shown-b"
        ),
    )

    assert (await memories.list_memories(other, MemoryFilter(), Page())).items == []
    owner_listed = await memories.list_memories(
        owner, MemoryFilter(key="explicit:topic:horror"), Page()
    )
    assert len(owner_listed.items) == 1


@pytest.mark.asyncio
async def test_projected_memory_is_bound_to_correction_event_evidence() -> None:
    service, _, factory = make_service()
    ref = subject_ref()

    result = await service.record(ref, correction())
    assert result.memory is not None

    async with factory() as uow:
        evidence_ids = list(await uow.memories.list_evidence_ids(ref, result.memory.id))
    assert len(evidence_ids) == 1


@pytest.mark.asyncio
async def test_projection_rolls_back_feedback_event_if_memory_write_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, memories, factory = make_service()

    async def fail_memory_write(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("simulated memory write failure")

    monkeypatch.setattr(memories, "add_memory_in_uow", fail_memory_write)
    with pytest.raises(RuntimeError, match="simulated memory write failure"):
        await service.record(subject_ref(), correction())

    assert factory.store.events == {}
    assert factory.store.memories == {}
