from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.errors import JobLeaseError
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
SUBJECT = SubjectRef(
    tenant_id=TenantId("postgres-tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("postgres-queue"),
)


async def test_postgres_queue_dedup_and_fencing(
    postgres_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    await SubjectService(postgres_factory, FakeClock(NOW)).create_or_get_subject(
        SUBJECT
    )
    async with postgres_factory() as uow:
        first = await uow.job_queue.enqueue(
            SUBJECT,
            JobKind.FEATURE_REBUILD_SUBJECT,
            {"subject_id": SUBJECT.subject_id.root},
            "default",
            "0.3.0",
            now=NOW,
            max_attempts=2,
        )
        await uow.commit()

    async with postgres_factory() as uow:
        duplicate = await uow.job_queue.enqueue(
            SUBJECT,
            JobKind.FEATURE_REBUILD_SUBJECT,
            {"subject_id": SUBJECT.subject_id.root},
            "default",
            "0.3.0",
            now=NOW + timedelta(seconds=1),
            max_attempts=2,
        )
        assert duplicate.id == first.id
        claimed = (
            await uow.job_queue.claim_ready(
                "postgres-worker", now=NOW, lease_duration=timedelta(minutes=1)
            )
        )[0]
        assert claimed.lease_token is not None
        await uow.commit()

    async with postgres_factory() as uow:
        assert claimed.lease_token is not None
        with pytest.raises(JobLeaseError):
            await uow.job_queue.complete(
                SUBJECT,
                first.id,
                "postgres-worker",
                UUID(int=999),
                now=NOW + timedelta(seconds=2),
            )
        completed = await uow.job_queue.complete(
            SUBJECT,
            first.id,
            "postgres-worker",
            claimed.lease_token,
            now=NOW + timedelta(seconds=2),
        )
        assert completed.status == JobStatus.SUCCEEDED
        await uow.commit()


async def test_postgres_claim_skips_locked_rows(
    postgres_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    await SubjectService(postgres_factory, FakeClock(NOW)).create_or_get_subject(
        SUBJECT
    )
    async with postgres_factory() as uow:
        await uow.job_queue.enqueue(
            SUBJECT,
            JobKind.MEMORY_CONSOLIDATE,
            {"memory_revision": 2},
            "default",
            "0.3.0",
            now=NOW,
        )
        await uow.commit()

    async def claim(worker: str) -> list[UUID]:
        async with postgres_factory() as uow:
            jobs = await uow.job_queue.claim_ready(
                worker, now=NOW, lease_duration=timedelta(minutes=1)
            )
            await uow.commit()
            return [job.id for job in jobs]

    results = await asyncio.gather(
        claim("postgres-worker-a"), claim("postgres-worker-b")
    )
    assert sum(len(result) for result in results) == 1
