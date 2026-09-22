from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import JobKind, JobStatus
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)


def subject_ref(subject_id: str, tenant: str = "tenant") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace("default"),
        subject_id=SubjectId(subject_id),
    )


async def seed_subject(
    factory: SQLAlchemyUnitOfWorkFactory, subject: SubjectRef
) -> None:
    await SubjectService(factory, FakeClock(NOW)).create_or_get_subject(subject)


async def test_sqlite_queue_dedup_lifecycle_and_scope_isolation(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    subject = subject_ref("queue-subject")
    other = subject_ref("queue-other")
    await seed_subject(sqlite_factory, subject)
    await seed_subject(sqlite_factory, other)

    async with sqlite_factory() as uow:
        first = await uow.job_queue.enqueue(
            subject,
            JobKind.FEATURE_PROCESS_EVENT,
            {"event_id": "event-1", "pipeline": {"version": "0.3.0"}},
            "default",
            "0.3.0",
            now=NOW,
        )
        await uow.commit()

    async with sqlite_factory() as uow:
        duplicate = await uow.job_queue.enqueue(
            subject,
            JobKind.FEATURE_PROCESS_EVENT,
            {"pipeline": {"version": "0.3.0"}, "event_id": "event-1"},
            "default",
            "0.3.0",
            now=NOW + timedelta(seconds=1),
        )
        assert duplicate.id == first.id
        assert await uow.job_queue.get(other, first.id) is None
        claimed = await uow.job_queue.claim_ready(
            "worker-a", now=NOW, lease_duration=timedelta(minutes=1)
        )
        assert [job.id for job in claimed] == [first.id]
        assert claimed[0].status == JobStatus.RUNNING
        assert claimed[0].lease_token is not None
        await uow.commit()

    async with sqlite_factory() as uow:
        running = await uow.job_queue.get(subject, first.id)
        assert running is not None and running.lease_token is not None
        extended = await uow.job_queue.heartbeat(
            subject,
            first.id,
            "worker-a",
            running.lease_token,
            now=NOW + timedelta(seconds=10),
            lease_duration=timedelta(minutes=2),
        )
        assert extended.lease_token is not None
        completed = await uow.job_queue.complete(
            subject,
            first.id,
            "worker-a",
            extended.lease_token,
            now=NOW + timedelta(seconds=20),
        )
        assert completed.status == JobStatus.SUCCEEDED
        await uow.commit()

    async with sqlite_factory() as uow:
        jobs = await uow.job_queue.list(subject)
        assert len(jobs) == 1
        assert jobs[0].status == JobStatus.SUCCEEDED
        assert (
            await uow.job_queue.claim_ready(
                "worker-b",
                now=NOW + timedelta(hours=1),
                lease_duration=timedelta(minutes=1),
            )
            == []
        )


async def test_sqlite_queue_retries_and_dead_letters(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    subject = subject_ref("queue-retry")
    await seed_subject(sqlite_factory, subject)

    async with sqlite_factory() as uow:
        job = await uow.job_queue.enqueue(
            subject,
            JobKind.PROFILE_REBUILD,
            {"subject_id": subject.subject_id.root},
            "default",
            "0.3.0",
            now=NOW,
            max_attempts=2,
        )
        await uow.commit()

    async with sqlite_factory() as uow:
        claimed = (
            await uow.job_queue.claim_ready(
                "worker-a", now=NOW, lease_duration=timedelta(seconds=5)
            )
        )[0]
        assert claimed.lease_token is not None
        retried = await uow.job_queue.fail(
            subject,
            job.id,
            "worker-a",
            claimed.lease_token,
            "TEMPORARY",
            now=NOW + timedelta(seconds=1),
            retry_at=NOW + timedelta(seconds=2),
        )
        assert retried.status == JobStatus.RETRY_SCHEDULED
        await uow.commit()

    async with sqlite_factory() as uow:
        claimed = (
            await uow.job_queue.claim_ready(
                "worker-b",
                now=NOW + timedelta(seconds=2),
                lease_duration=timedelta(seconds=5),
            )
        )[0]
        assert claimed.lease_token is not None
        dead = await uow.job_queue.fail(
            subject,
            job.id,
            "worker-b",
            claimed.lease_token,
            "FINAL",
            now=NOW + timedelta(seconds=3),
        )
        assert dead.status == JobStatus.DEAD_LETTER
        await uow.commit()

    async with sqlite_factory() as uow:
        assert (await uow.job_queue.list(subject))[0].status == JobStatus.DEAD_LETTER


async def test_sqlite_claim_is_atomic_for_two_workers(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    subject = subject_ref("queue-concurrent")
    await seed_subject(sqlite_factory, subject)
    async with sqlite_factory() as uow:
        await uow.job_queue.enqueue(
            subject,
            JobKind.MEMORY_CONSOLIDATE,
            {"memory_revision": 1},
            "default",
            "0.3.0",
            now=NOW,
        )
        await uow.commit()

    async def claim(worker: str) -> list[UUID]:
        async with sqlite_factory() as uow:
            jobs = await uow.job_queue.claim_ready(
                worker, now=NOW, lease_duration=timedelta(minutes=1)
            )
            await uow.commit()
            return [job.id for job in jobs]

    results = await asyncio.gather(claim("worker-a"), claim("worker-b"))
    assert sum(len(result) for result in results) == 1


async def test_sqlite_queue_is_removed_by_subject_purge(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    subject = subject_ref("queue-purge")
    await seed_subject(sqlite_factory, subject)
    async with sqlite_factory() as uow:
        job = await uow.job_queue.enqueue(
            subject,
            JobKind.FEATURE_REBUILD_SUBJECT,
            {"subject_id": subject.subject_id.root},
            "default",
            "0.3.0",
            now=NOW,
        )
        await uow.commit()

    await SubjectService(sqlite_factory, FakeClock(NOW)).purge_subject(
        subject, subject.subject_id.root
    )
    async with sqlite_factory() as uow:
        assert await uow.job_queue.get(subject, job.id) is None
