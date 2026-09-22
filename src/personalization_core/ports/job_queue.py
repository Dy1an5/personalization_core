from __future__ import annotations

from datetime import timedelta
from typing import Protocol, runtime_checkable
from uuid import UUID

from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.jobs import DurableJob, JobKind, JobStatus
from personalization_core.domain.types import JsonValue, UtcDatetime


@runtime_checkable
class DurableJobQueue(Protocol):
    """Persistence boundary for at-least-once durable job execution."""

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
        raise NotImplementedError

    async def claim_ready(
        self,
        lease_owner: str,
        *,
        now: UtcDatetime,
        lease_duration: timedelta,
        limit: int = 1,
    ) -> list[DurableJob]:
        """Claim across scopes; the worker is the authorization boundary."""

        raise NotImplementedError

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
        raise NotImplementedError

    async def get(self, subject: SubjectRef, job_id: UUID) -> DurableJob | None:
        raise NotImplementedError

    async def list(
        self,
        subject: SubjectRef,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DurableJob]:
        raise NotImplementedError
