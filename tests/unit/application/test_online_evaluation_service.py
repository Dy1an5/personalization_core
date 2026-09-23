"""Unit tests for OnlineEvaluationService (Step 4.4)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.online_evaluation_service import (
    OnlineEvaluationService,
)
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import FeedbackKind
from personalization_core.domain.errors import SubjectNotFoundError
from personalization_core.domain.events import EventCreate
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.identifiers import SubjectRef
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
WINDOW_END = NOW + timedelta(hours=2)


def make_services() -> tuple[
    OnlineEvaluationService, FeedbackService, EventService, InMemoryUnitOfWorkFactory
]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    events = EventService(factory, clock, subjects)
    feedback = FeedbackService(factory, clock, events)
    return OnlineEvaluationService(factory, clock), feedback, events, factory


def _feedback(
    kind: FeedbackKind,
    key: str,
    occurred_at: datetime = NOW,
    decision_id: str | None = None,
) -> FeedbackEventPayload:
    return FeedbackEventPayload(
        feedback_kind=kind,
        source="app-ui",
        idempotency_key=key,
        decision_id=decision_id,
        occurred_at=occurred_at,
    )


async def _raw_feedback(
    events: EventService,
    subject: SubjectRef,
    schema_version: str,
    props: dict[str, Any],
) -> None:
    await events.ingest_event(
        subject,
        EventIngestionInput(
            event=EventCreate(
                event_type="feedback.recorded",
                source="app-ui",
                idempotency_key=f"raw-{schema_version}-{list(props.values())}",
                occurred_at=NOW,
                schema_version=schema_version,
                properties=props,
            )
        ),
    )


@pytest.mark.asyncio
async def test_counts_and_rates_over_a_window() -> None:
    service, feedback, _, _ = make_services()
    ref = subject_ref()
    await feedback.record(ref, _feedback(FeedbackKind.SHOWN, "s1"))
    await feedback.record(ref, _feedback(FeedbackKind.ACCEPTED, "a1"))
    await feedback.record(ref, _feedback(FeedbackKind.REJECTED, "r1"))

    summary = await service.feedback_summary(
        ref, window_start=NOW, window_end=WINDOW_END
    )
    assert summary.counts["shown"] == 1
    assert summary.counts["accepted"] == 1
    assert summary.counts["rejected"] == 1
    # exposure denominator = shown + decisions = 1 + 2 = 3
    assert summary.shown == 3
    assert summary.acceptance_rate == pytest.approx(1 / 3)
    assert summary.correct_rate == 0.0


@pytest.mark.asyncio
async def test_shown_and_decision_with_same_id_count_one_exposure() -> None:
    service, feedback, _, _ = make_services()
    ref = subject_ref()
    await feedback.record(
        ref, _feedback(FeedbackKind.SHOWN, "s1", decision_id="decision-1")
    )
    await feedback.record(
        ref, _feedback(FeedbackKind.ACCEPTED, "a1", decision_id="decision-1")
    )

    summary = await service.feedback_summary(
        ref, window_start=NOW, window_end=WINDOW_END
    )

    assert summary.counts["shown"] == 1
    assert summary.counts["accepted"] == 1
    assert summary.exposures == summary.shown == 1
    assert summary.acceptance_rate == 1.0


@pytest.mark.asyncio
async def test_window_end_is_exclusive() -> None:
    service, feedback, _, _ = make_services()
    ref = subject_ref()
    await feedback.record(ref, _feedback(FeedbackKind.ACCEPTED, "in", NOW))
    await feedback.record(
        ref, _feedback(FeedbackKind.ACCEPTED, "at", NOW + timedelta(hours=2))
    )

    summary = await service.feedback_summary(
        ref, window_start=NOW, window_end=WINDOW_END
    )
    assert summary.counts["accepted"] == 1


@pytest.mark.asyncio
async def test_unknown_schema_and_corrupt_are_counted_not_silent() -> None:
    service, _, events, factory = make_services()
    ref = subject_ref()
    await SubjectService(factory, FakeClock(NOW)).create_or_get_subject(ref)
    await _raw_feedback(events, ref, "feedback-2.0", {"feedback_kind": "accepted"})
    await _raw_feedback(events, ref, "feedback-1.0", {"nope": 1})

    summary = await service.feedback_summary(
        ref, window_start=NOW, window_end=WINDOW_END
    )
    assert summary.ignored_unknown_schema == 1
    assert summary.corrupt_events == 1
    assert summary.counts["accepted"] == 0
    assert "feedback-2.0" in summary.schema_versions


@pytest.mark.asyncio
async def test_feedback_is_scoped_to_subject() -> None:
    service, feedback, _, _ = make_services()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")
    await feedback.record(owner, _feedback(FeedbackKind.ACCEPTED, "a1"))
    await feedback.record(other, _feedback(FeedbackKind.SHOWN, "s1"))

    summary = await service.feedback_summary(
        other, window_start=NOW, window_end=WINDOW_END
    )
    assert summary.counts["accepted"] == 0
    assert summary.counts["shown"] == 1


@pytest.mark.asyncio
async def test_missing_subject_raises() -> None:
    service, _, _, _ = make_services()
    with pytest.raises(SubjectNotFoundError):
        await service.feedback_summary(
            subject_ref("ghost"), window_start=NOW, window_end=WINDOW_END
        )


@pytest.mark.asyncio
async def test_empty_window_has_no_rates() -> None:
    service, _, _, factory = make_services()
    ref = subject_ref()
    await SubjectService(factory, FakeClock(NOW)).create_or_get_subject(ref)

    summary = await service.feedback_summary(
        ref, window_start=NOW, window_end=WINDOW_END
    )
    assert summary.shown == 0
    assert summary.acceptance_rate is None
