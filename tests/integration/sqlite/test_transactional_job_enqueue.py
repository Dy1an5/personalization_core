from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.application.dto import EventIngestionInput, MemoryCreateInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.application.job_service import JobService
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import MemoryKind, Polarity
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.jobs import DurableJob, JobKind, JobStatus
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.ports.unit_of_work import UnitOfWork
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)


def event_input(key: str) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="view",
            source="job-chain-test",
            idempotency_key=key,
            occurred_at=NOW,
            schema_version="1",
            polarity=Polarity.POSITIVE,
        )
    )


class TopicExtractor:
    name = "topic"
    version = "1.0"
    supported_event_types = frozenset({"view"})

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key="python",
                value={"label": "Python"},
                score=0.8,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            )
        ]


def pipeline() -> InferencePipelineConfig:
    return InferencePipelineConfig(
        name="chain",
        version="1.0",
        extractors=(PluginRef(name="topic", version="1.0"),),
        aggregators=(PluginRef(name="frequency", version="2.0"),),
    )


async def list_jobs(
    factory: SQLAlchemyUnitOfWorkFactory, subject: SubjectRef
) -> list[DurableJob]:
    async with factory() as uow:
        jobs = list(await uow.job_queue.list(subject))
        await uow.commit()
        return jobs


async def test_created_and_replayed_event_enqueue_once(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    jobs = JobService(clock)
    events = EventService(sqlite_factory, clock, subjects, job_service=jobs)
    subject = subject_ref("event-chain")

    first = await events.ingest_event(subject, event_input("same"))
    replay = await events.ingest_event(subject, event_input("same"))
    stored_jobs = await list_jobs(sqlite_factory, subject)

    assert first.status.value == "created"
    assert replay.status.value == "replayed"
    assert len(stored_jobs) == 1
    assert stored_jobs[0].kind is JobKind.FEATURE_PROCESS_EVENT
    assert stored_jobs[0].status is JobStatus.PENDING
    assert stored_jobs[0].payload == {"event_id": str(first.event.id)}


async def test_enqueue_failure_rolls_back_event_and_job(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)

    class FailingJobService(JobService):
        async def enqueue_feature_process_event(
            self,
            uow: UnitOfWork,
            subject: SubjectRef,
            event_id: UUID,
            *,
            pipeline: InferencePipelineConfig | None = None,
        ) -> DurableJob | None:
            del uow, subject, event_id, pipeline
            raise RuntimeError("queue unavailable")

    events = EventService(
        sqlite_factory,
        clock,
        subjects,
        job_service=FailingJobService(clock),
    )
    subject = subject_ref("event-rollback")

    with pytest.raises(RuntimeError, match="queue unavailable"):
        await events.ingest_event(subject, event_input("rollback"))

    async with sqlite_factory() as uow:
        assert await uow.subjects.get_by_ref(subject) is None
        assert await uow.job_queue.list(subject) == []
        await uow.commit()


async def test_feature_followups_and_explicit_memory_profile_job_are_deduplicated(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    jobs = JobService(clock)
    events = EventService(sqlite_factory, clock, subjects, job_service=jobs)
    memories = MemoryService(
        sqlite_factory,
        clock,
        subjects,
        job_service=jobs,
    )
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor())
    features = FeatureService(
        sqlite_factory,
        clock,
        subjects,
        registry,
        job_service=jobs,
    )
    subject = subject_ref("chain-dedupe")
    event = await events.ingest_event(subject, event_input("chain"))

    await features.process_event(
        subject,
        event.event.id,
        enqueue_followups=True,
    )
    await features.process_event(
        subject,
        event.event.id,
        enqueue_followups=True,
    )
    await memories.add_memory(
        subject,
        MemoryCreateInput(
            key="language",
            kind=MemoryKind.PREFERENCE,
            content="Python",
        ),
    )
    stored_jobs = await list_jobs(sqlite_factory, subject)

    assert [job.kind for job in stored_jobs].count(JobKind.FEATURE_PROCESS_EVENT) == 1
    assert [job.kind for job in stored_jobs].count(JobKind.MEMORY_CONSOLIDATE) == 1
    assert [job.kind for job in stored_jobs].count(JobKind.PROFILE_REBUILD) == 1
    assert all("Python" not in str(job.payload) for job in stored_jobs)
    assert {
        (job.kind, job.pipeline_name, job.pipeline_version) for job in stored_jobs
    } == {
        (JobKind.FEATURE_PROCESS_EVENT, "legacy", "0.2.0"),
        (JobKind.MEMORY_CONSOLIDATE, "legacy", "0.2.0"),
        (JobKind.PROFILE_REBUILD, "legacy", "0.2.0"),
    }
