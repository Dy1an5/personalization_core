"""Contract tests: feedback persists through the Event repository (Step 1.2)."""

from datetime import UTC, datetime

import pytest

from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import FeedbackKind
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.ports.repositories import EventFilter, Page
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 23, 9, tzinfo=UTC)


def _service() -> tuple[FeedbackService, EventService, InMemoryUnitOfWorkFactory]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    events = EventService(factory, clock, SubjectService(factory, clock))
    return FeedbackService(factory, clock, events), events, factory


def _payload(**overrides: object) -> FeedbackEventPayload:
    base: dict[str, object] = {
        "feedback_kind": FeedbackKind.SHOWN,
        "source": "app-ui",
        "idempotency_key": "shown-1",
        "occurred_at": NOW,
    }
    base.update(overrides)
    return FeedbackEventPayload(**base)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_feedback_is_retrievable_via_event_idempotency_key() -> None:
    service, _, factory = _service()
    ref = subject_ref()

    recorded = await service.record(ref, _payload())

    async with factory() as uow:
        stored = await uow.events.get_by_idempotency_key(ref, "app-ui", "shown-1")
        page = await uow.events.list(
            ref, EventFilter(event_type="feedback.recorded"), Page()
        )

    assert stored is not None
    assert stored.id == recorded.event.id
    assert stored.schema_version == "feedback-1.0"
    assert stored.properties["feedback_kind"] == "shown"
    assert [e.id for e in page] == [recorded.event.id]


@pytest.mark.asyncio
async def test_feedback_is_scoped_to_its_subject() -> None:
    service, _, factory = _service()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")

    recorded = await service.record(owner, _payload())

    async with factory() as uow:
        by_id = await uow.events.get(other, recorded.event.id)
        by_key = await uow.events.get_by_idempotency_key(other, "app-ui", "shown-1")

    assert by_id is None
    assert by_key is None
