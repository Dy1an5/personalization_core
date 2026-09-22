from __future__ import annotations

from datetime import timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from personalization_core.domain.errors import (
    InvalidArgumentError,
    JobLeaseError,
    JobTransitionError,
    SubjectNotFoundError,
)
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import DurableJob, JobKind, JobStatus
from personalization_core.domain.types import JsonValue, UtcDatetime
from personalization_core.ports.job_queue import DurableJobQueue

from .sqlalchemy_models import DurableJobRow, SubjectRow


def _subject_ref(row: SubjectRow) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(row.tenant_id),
        namespace=Namespace(row.namespace),
        subject_id=SubjectId(row.external_subject_id),
    )


async def _subject_pk(session: AsyncSession, subject: SubjectRef) -> UUID | None:
    return await session.scalar(
        select(SubjectRow.id).where(
            SubjectRow.tenant_id == subject.tenant_id.root,
            SubjectRow.namespace == subject.namespace.root,
            SubjectRow.external_subject_id == subject.subject_id.root,
        )
    )


async def _subject_for_pk(session: AsyncSession, subject_pk: UUID) -> SubjectRef:
    row = await session.scalar(select(SubjectRow).where(SubjectRow.id == subject_pk))
    if row is None:
        raise SubjectNotFoundError("subject does not exist")
    return _subject_ref(row)


def _domain(row: DurableJobRow, subject: SubjectRef) -> DurableJob:
    return DurableJob.model_validate(
        {
            "id": row.id,
            "subject": subject,
            "kind": JobKind(row.kind),
            "status": JobStatus(row.status),
            "payload": row.payload,
            "payload_digest": row.payload_digest,
            "pipeline_name": row.pipeline_name,
            "pipeline_version": row.pipeline_version,
            "attempts": row.attempts,
            "max_attempts": row.max_attempts,
            "available_at": row.available_at,
            "lease_owner": row.lease_owner,
            "lease_token": row.lease_token,
            "lease_expires_at": row.lease_expires_at,
            "last_error_code": row.last_error_code,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "finished_at": row.finished_at,
        }
    )


def _values(job: DurableJob, subject_pk: UUID) -> dict[str, object]:
    return {
        "subject_pk": subject_pk,
        "kind": job.kind.value,
        "status": job.status.value,
        "payload": job.payload,
        "payload_digest": job.payload_digest,
        "pipeline_name": job.pipeline_name,
        "pipeline_version": job.pipeline_version,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "available_at": job.available_at,
        "lease_owner": job.lease_owner,
        "lease_token": job.lease_token,
        "lease_expires_at": job.lease_expires_at,
        "last_error_code": job.last_error_code,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "finished_at": job.finished_at,
    }


def _validate_limit(limit: int, offset: int = 0) -> None:
    if limit < 1 or limit > 500:
        raise InvalidArgumentError("limit must be between 1 and 500")
    if offset < 0:
        raise InvalidArgumentError("offset must be non-negative")


def _validate_lease_duration(lease_duration: timedelta) -> None:
    if lease_duration <= timedelta(0):
        raise InvalidArgumentError("lease_duration must be positive")


class SQLAlchemyDurableJobQueue(DurableJobQueue):
    """SQLite/PostgreSQL durable queue backed by the current UoW session."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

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
        subject_pk = await _subject_pk(self.session, subject)
        if subject_pk is None:
            raise SubjectNotFoundError("subject does not exist")
        job = DurableJob.enqueue(
            subject=subject,
            kind=kind,
            payload=payload,
            pipeline_name=pipeline_name,
            pipeline_version=pipeline_version,
            now=now,
            max_attempts=max_attempts,
            available_at=available_at,
        )
        row = DurableJobRow(id=job.id, **_values(job, subject_pk))
        try:
            async with self.session.begin_nested():
                self.session.add(row)
                await self.session.flush()
        except IntegrityError:
            existing = await self.session.scalar(
                select(DurableJobRow).where(
                    DurableJobRow.subject_pk == subject_pk,
                    DurableJobRow.kind == job.kind.value,
                    DurableJobRow.pipeline_name == job.pipeline_name,
                    DurableJobRow.pipeline_version == job.pipeline_version,
                    DurableJobRow.payload_digest == job.payload_digest,
                )
            )
            if existing is None:
                raise
            return _domain(existing, subject)
        return job

    async def claim_ready(
        self,
        lease_owner: str,
        *,
        now: UtcDatetime,
        lease_duration: timedelta,
        limit: int = 1,
    ) -> list[DurableJob]:
        _validate_limit(limit)
        _validate_lease_duration(lease_duration)
        lease_expires_at = now + lease_duration
        claimed: list[DurableJob] = []
        seen: set[UUID] = set()
        while len(claimed) < limit:
            ready = and_(
                DurableJobRow.status.in_(
                    [JobStatus.PENDING.value, JobStatus.RETRY_SCHEDULED.value]
                ),
                DurableJobRow.available_at <= now,
            )
            expired = and_(
                DurableJobRow.status == JobStatus.RUNNING.value,
                DurableJobRow.lease_expires_at.is_not(None),
                DurableJobRow.lease_expires_at <= now,
            )
            conditions = [or_(ready, expired)]
            if seen:
                conditions.append(~DurableJobRow.id.in_(seen))
            stmt = (
                select(DurableJobRow)
                .where(*conditions)
                .order_by(
                    DurableJobRow.available_at,
                    DurableJobRow.created_at,
                    DurableJobRow.id,
                )
                .limit(limit - len(claimed))
            )
            if self.session.get_bind().dialect.name == "postgresql":
                stmt = stmt.with_for_update(skip_locked=True)
            rows = (await self.session.scalars(stmt)).all()
            if not rows:
                break
            for row in rows:
                seen.add(row.id)
                subject = await _subject_for_pk(self.session, row.subject_pk)
                current = _domain(row, subject)
                is_expired = current.status == JobStatus.RUNNING
                if is_expired:
                    try:
                        current = current.reclaim_expired(now)
                    except JobTransitionError:
                        continue
                    if current.status == JobStatus.DEAD_LETTER:
                        await self.session.execute(
                            update(DurableJobRow)
                            .where(
                                DurableJobRow.id == row.id,
                                DurableJobRow.status == JobStatus.RUNNING.value,
                                DurableJobRow.lease_expires_at <= now,
                            )
                            .values(**_values(current, row.subject_pk))
                        )
                        continue
                try:
                    next_job = current.claim(
                        lease_owner,
                        now,
                        lease_expires_at,
                    )
                except (JobTransitionError, ValueError):
                    continue
                if is_expired:
                    predicate = and_(
                        DurableJobRow.id == row.id,
                        DurableJobRow.status == JobStatus.RUNNING.value,
                        DurableJobRow.lease_expires_at <= now,
                    )
                else:
                    predicate = and_(
                        DurableJobRow.id == row.id,
                        DurableJobRow.status.in_(
                            [JobStatus.PENDING.value, JobStatus.RETRY_SCHEDULED.value]
                        ),
                        DurableJobRow.available_at <= now,
                    )
                result = cast(
                    CursorResult[Any],
                    await self.session.execute(
                        update(DurableJobRow)
                        .where(predicate)
                        .values(**_values(next_job, row.subject_pk))
                    ),
                )
                if result.rowcount == 1:
                    claimed.append(next_job)
                    if len(claimed) == limit:
                        break
        return claimed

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
        _validate_lease_duration(lease_duration)
        current, subject_pk = await self._scoped_job(subject, job_id)
        next_job = current.heartbeat(
            lease_owner, lease_token, now, now + lease_duration
        )
        return await self._persist_lease_transition(
            subject_pk, current, next_job, lease_owner, lease_token
        )

    async def complete(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        *,
        now: UtcDatetime,
    ) -> DurableJob:
        current, subject_pk = await self._scoped_job(subject, job_id)
        next_job = current.complete(lease_owner, lease_token, now)
        return await self._persist_lease_transition(
            subject_pk, current, next_job, lease_owner, lease_token
        )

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
        current, subject_pk = await self._scoped_job(subject, job_id)
        next_job = current.fail(
            lease_owner, lease_token, now, error_code, retry_at=retry_at
        )
        return await self._persist_lease_transition(
            subject_pk, current, next_job, lease_owner, lease_token
        )

    async def dead_letter(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        error_code: str,
        *,
        now: UtcDatetime,
    ) -> DurableJob:
        current, subject_pk = await self._scoped_job(subject, job_id)
        next_job = current.dead_letter(lease_owner, lease_token, now, error_code)
        return await self._persist_lease_transition(
            subject_pk, current, next_job, lease_owner, lease_token
        )

    async def queue_metrics(self, *, now: UtcDatetime) -> dict[str, float]:
        result = await self.session.execute(
            select(DurableJobRow.status, func.count(DurableJobRow.id)).group_by(
                DurableJobRow.status
            )
        )
        counts: dict[str, int] = {status: int(count) for status, count in result.all()}
        oldest_ready = await self.session.scalar(
            select(func.min(DurableJobRow.available_at)).where(
                DurableJobRow.status.in_(
                    [JobStatus.PENDING.value, JobStatus.RETRY_SCHEDULED.value]
                ),
                DurableJobRow.available_at <= now,
            )
        )
        oldest_age = 0.0
        if oldest_ready is not None:
            oldest_age = max((now - oldest_ready).total_seconds(), 0.0)
        return {
            "ready": float(
                counts.get(JobStatus.PENDING.value, 0)
                + counts.get(JobStatus.RETRY_SCHEDULED.value, 0)
            ),
            "running": float(counts.get(JobStatus.RUNNING.value, 0)),
            "retry_scheduled": float(counts.get(JobStatus.RETRY_SCHEDULED.value, 0)),
            "dead_letter": float(counts.get(JobStatus.DEAD_LETTER.value, 0)),
            "oldest_ready_age_seconds": oldest_age,
        }

    async def get(self, subject: SubjectRef, job_id: UUID) -> DurableJob | None:
        subject_pk = await _subject_pk(self.session, subject)
        if subject_pk is None:
            return None
        row = await self.session.scalar(
            select(DurableJobRow).where(
                DurableJobRow.id == job_id,
                DurableJobRow.subject_pk == subject_pk,
            )
        )
        return None if row is None else _domain(row, subject)

    async def list(
        self,
        subject: SubjectRef,
        *,
        status: JobStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DurableJob]:
        _validate_limit(limit, offset)
        subject_pk = await _subject_pk(self.session, subject)
        if subject_pk is None:
            return []
        stmt = (
            select(DurableJobRow)
            .where(DurableJobRow.subject_pk == subject_pk)
            .order_by(DurableJobRow.created_at, DurableJobRow.id)
            .limit(limit)
            .offset(offset)
        )
        if status is not None:
            stmt = stmt.where(DurableJobRow.status == status.value)
        rows = (await self.session.scalars(stmt)).all()
        return [_domain(row, subject) for row in rows]

    async def _scoped_job(
        self, subject: SubjectRef, job_id: UUID
    ) -> tuple[DurableJob, UUID]:
        subject_pk = await _subject_pk(self.session, subject)
        if subject_pk is None:
            raise SubjectNotFoundError("subject does not exist")
        row = await self.session.scalar(
            select(DurableJobRow).where(
                DurableJobRow.id == job_id,
                DurableJobRow.subject_pk == subject_pk,
            )
        )
        if row is None:
            raise JobTransitionError("job does not exist in subject scope")
        return _domain(row, subject), subject_pk

    async def _persist_lease_transition(
        self,
        subject_pk: UUID,
        current: DurableJob,
        next_job: DurableJob,
        lease_owner: str,
        lease_token: UUID,
    ) -> DurableJob:
        result = cast(
            CursorResult[Any],
            await self.session.execute(
                update(DurableJobRow)
                .where(
                    DurableJobRow.id == current.id,
                    DurableJobRow.subject_pk == subject_pk,
                    DurableJobRow.status == JobStatus.RUNNING.value,
                    DurableJobRow.lease_owner == lease_owner.strip(),
                    DurableJobRow.lease_token == lease_token,
                )
                .values(**_values(next_job, subject_pk))
            ),
        )
        if result.rowcount != 1:
            raise JobLeaseError("lease owner or fencing token does not match")
        return next_job
