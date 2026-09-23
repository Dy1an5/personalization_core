"""SQLite integration: scoped online feedback query (Step 4.4)."""

from datetime import UTC, datetime, timedelta

import pytest

from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.online_evaluation_service import (
    OnlineEvaluationService,
)
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import FeedbackKind
from personalization_core.domain.errors import SubjectNotFoundError
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


@pytest.mark.asyncio
async def test_online_summary_on_sqlite_and_isolated_by_subject(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    events = EventService(sqlite_factory, clock, subjects)
    feedback = FeedbackService(sqlite_factory, clock, events)
    service = OnlineEvaluationService(sqlite_factory, clock)

    owner = subject_ref("online-owner")
    other = subject_ref("online-other")
    for key, kind in (("a", FeedbackKind.ACCEPTED), ("s", FeedbackKind.SHOWN)):
        await feedback.record(
            owner,
            FeedbackEventPayload(
                feedback_kind=kind,
                source="app-ui",
                idempotency_key=f"o-{key}",
                decision_id="exposure-1",
                occurred_at=NOW,
            ),
        )
    await feedback.record(
        other,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.REJECTED,
            source="app-ui",
            idempotency_key="x",
            occurred_at=NOW,
        ),
    )

    summary = await service.feedback_summary(
        owner, window_start=NOW, window_end=NOW + timedelta(hours=1)
    )
    assert summary.counts["accepted"] == 1
    assert summary.counts["rejected"] == 0  # other subject's rejection not visible
    assert summary.exposures == 1  # shown + accepted share one decision_id

    after_delete = await subjects.purge_subject(
        owner, confirmation=owner.subject_id.root
    )
    assert after_delete.purged is True
    with pytest.raises(SubjectNotFoundError):
        await service.feedback_summary(
            owner, window_start=NOW, window_end=NOW + timedelta(hours=1)
        )
