"""SQLite integration: explicit correction reaches later Profile rebuild (Step 1.6)."""

from datetime import UTC, datetime

import pytest

from personalization_core.application.dto import ProfileRefreshOptions
from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_projection_service import (
    FeedbackProjectionService,
)
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import (
    FeedbackAssertion,
    FeedbackKind,
    MemoryAuthority,
    MemoryState,
    Polarity,
    ResolutionType,
)
from personalization_core.domain.feedback import FeedbackChange, FeedbackEventPayload
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from personalization_core.ports.repositories import MemoryFilter, Page
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


@pytest.mark.asyncio
async def test_correction_projects_to_memory_and_profile(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    events = EventService(sqlite_factory, clock, subjects)
    memories = MemoryService(sqlite_factory, clock, subjects)
    profiles = ProfileService(sqlite_factory, clock, subjects)
    projection = FeedbackProjectionService(
        FeedbackService(sqlite_factory, clock, events), memories
    )
    ref = subject_ref("projection-profile")

    result = await projection.record(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.CORRECTED,
            source="app-ui",
            idempotency_key="c-profile",
            change=FeedbackChange(
                slot_dimension="topic",
                slot_value_key="horror",
                assertion=FeedbackAssertion.AFFIRM,
                value=True,
                polarity=Polarity.POSITIVE,
            ),
            occurred_at=NOW,
        ),
    )

    assert result.projected is True
    assert result.memory is not None
    assert result.memory.authority is MemoryAuthority.EXPLICIT
    assert result.memory.state is MemoryState.ACTIVE

    # The correction is now a governed explicit fact the profile rebuild consumes.
    listed = await memories.list_memories(
        ref, MemoryFilter(key="explicit:topic:horror"), Page()
    )
    assert len(listed.items) == 1

    snapshot = await profiles.refresh_profile(ref, ProfileRefreshOptions(as_of=NOW))
    preference = next(
        (
            p
            for p in snapshot.preferences
            if p.dimension == "topic" and p.value_key == "horror"
        ),
        None,
    )
    assert preference is not None
    assert preference.resolution is ResolutionType.EXPLICIT_ONLY
    assert preference.effective_polarity is Polarity.POSITIVE
    assert result.memory.id in preference.explicit_memory_ids
    assert preference.evidence_refs  # carries the event-backed evidence reference


@pytest.mark.asyncio
async def test_non_correction_leaves_profile_unchanged(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    events = EventService(sqlite_factory, clock, subjects)
    memories = MemoryService(sqlite_factory, clock, subjects)
    projection = FeedbackProjectionService(
        FeedbackService(sqlite_factory, clock, events), memories
    )
    ref = subject_ref("projection-neg")

    result = await projection.record(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.REJECTED,
            source="app-ui",
            idempotency_key="r-1",
            occurred_at=NOW,
        ),
    )

    assert result.projected is False
    assert (await memories.list_memories(ref, MemoryFilter(), Page())).items == []
