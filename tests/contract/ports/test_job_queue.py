from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import DurableJob, JobKind, JobStatus
from personalization_core.domain.types import JsonValue, UtcDatetime
from personalization_core.ports.job_queue import DurableJobQueue

pytestmark = pytest.mark.contract
NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("subject"),
)


class FakeDurableJobQueue:
    async def enqueue(
        self,
        subject: SubjectRef,
        kind: JobKind,
        payload: dict[str, JsonValue],
        pipeline_name: str,
        pipeline_version: str,
        *,
        now: UtcDatetime,
        max_attempts: int = 3,
        available_at: UtcDatetime | None = None,
    ) -> DurableJob:
        return DurableJob.enqueue(
            subject=subject,
            kind=kind,
            payload=payload,
            pipeline_name=pipeline_name,
            pipeline_version=pipeline_version,
            now=now,
            max_attempts=max_attempts,
            available_at=available_at,
        )

    async def claim_ready(
        self,
        lease_owner: str,
        *,
        now: UtcDatetime,
        lease_duration: timedelta,
        limit: int = 1,
    ) -> list[DurableJob]:
        del lease_owner, now, lease_duration, limit
        return []

    async def heartbeat(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        *,
        now: UtcDatetime,
        lease_duration: timedelta,
    ) -> DurableJob:
        del subject, job_id, lease_owner, lease_token, now, lease_duration
        raise NotImplementedError

    async def complete(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        *,
        now: UtcDatetime,
    ) -> DurableJob:
        del subject, job_id, lease_owner, lease_token, now
        raise NotImplementedError

    async def fail(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        error_code: str,
        *,
        now: UtcDatetime,
        retry_at: UtcDatetime | None = None,
    ) -> DurableJob:
        del subject, job_id, lease_owner, lease_token, error_code, now, retry_at
        raise NotImplementedError

    async def get(self, subject: SubjectRef, job_id: UUID) -> DurableJob | None:
        del subject, job_id
        return None

    async def list(
        self,
        subject: SubjectRef,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DurableJob]:
        del subject, status, limit, offset
        return []


def test_durable_job_queue_protocol_is_scope_explicit() -> None:
    queue = FakeDurableJobQueue()
    assert isinstance(queue, DurableJobQueue)


@pytest.mark.asyncio
async def test_enqueue_contract_preserves_subject_and_pipeline() -> None:
    queue = FakeDurableJobQueue()
    job = await queue.enqueue(
        SUBJECT,
        JobKind.PROFILE_REBUILD,
        {"snapshot_version": 4},
        "default",
        "0.3.0",
        now=NOW,
    )
    assert job.subject == SUBJECT
    assert job.kind == JobKind.PROFILE_REBUILD
    assert job.pipeline_version == "0.3.0"
