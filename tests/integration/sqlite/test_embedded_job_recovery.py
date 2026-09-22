from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.enums import Polarity
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import JobStatus
from personalization_core.sdk import PersonalizationEngine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("embedded-recovery"),
)


def event_input() -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="article.viewed",
            source="embedded-recovery",
            idempotency_key="recovery-event",
            occurred_at=NOW,
            schema_version="1",
            polarity=Polarity.POSITIVE,
        )
    )


async def test_embedded_pending_jobs_survive_close_and_reopen(
    tmp_path: Path,
) -> None:
    path = tmp_path / "recovery.sqlite"
    first = PersonalizationEngine.from_sqlite(path)
    await first.initialize()
    await first.events.ingest_event(SUBJECT, event_input())
    await first.refresh_job_metrics()
    assert first.metrics.snapshot()["gauges"]["durable_jobs_ready"] == 1.0
    await first.close()

    reopened = PersonalizationEngine.from_sqlite(path)
    await reopened.initialize()
    try:
        for _ in range(4):
            result = await reopened.run_pending_jobs(limit=10)
            if result.claimed == 0:
                break

        profile = await reopened.profiles.get_latest(SUBJECT)
        async with reopened.uow_factory() as uow:
            jobs = await uow.job_queue.list(SUBJECT)
            await uow.commit()
        assert profile is not None
        assert jobs
        assert all(job.status is JobStatus.SUCCEEDED for job in jobs)
        assert reopened.metrics.snapshot()["gauges"]["durable_jobs_ready"] == 0.0
    finally:
        await reopened.close()
