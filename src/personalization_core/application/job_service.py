"""Transactional enqueue helpers for inference derivation jobs."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.domain.errors import (
    InvalidArgumentError,
    SubjectDeletedError,
    SubjectNotFoundError,
)
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.jobs import DurableJob, JobKind
from personalization_core.domain.types import JsonValue
from personalization_core.ports.clock import Clock
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory


class JobService:
    """Enqueue stable, content-free inference jobs in an existing UoW."""

    def __init__(
        self, clock: Clock, uow_factory: UnitOfWorkFactory | None = None
    ) -> None:
        self._clock = clock
        self._uow_factory = uow_factory

    async def enqueue_feature_process_event(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        event_id: UUID,
        *,
        pipeline: InferencePipelineConfig | None = None,
    ) -> DurableJob | None:
        return await self._enqueue(
            uow,
            subject,
            JobKind.FEATURE_PROCESS_EVENT,
            {"event_id": str(event_id)},
            pipeline=pipeline,
        )

    async def enqueue_feature_followups(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        *,
        pipeline: InferencePipelineConfig | None = None,
    ) -> tuple[DurableJob | None, DurableJob | None]:
        """Enqueue burst-deduplicated Memory and Profile projections."""

        memory_job = await self._enqueue(
            uow,
            subject,
            JobKind.MEMORY_CONSOLIDATE,
            {"as_of": None},
            pipeline=pipeline,
        )
        profile_job = await self._enqueue(
            uow,
            subject,
            JobKind.PROFILE_REBUILD,
            {"as_of": None, "horizon": "long_term"},
            pipeline=pipeline,
        )
        return memory_job, profile_job

    async def enqueue_profile_rebuild_in_uow(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        *,
        pipeline: InferencePipelineConfig | None = None,
        horizon: str = "long_term",
        as_of: datetime | None = None,
    ) -> DurableJob | None:
        if horizon not in {"long_term", "short_term"}:
            raise InvalidArgumentError("profile horizon is invalid")
        payload: dict[str, JsonValue] = {
            "as_of": None if as_of is None else _isoformat(as_of),
            "horizon": horizon,
        }
        return await self._enqueue(
            uow,
            subject,
            JobKind.PROFILE_REBUILD,
            payload,
            pipeline=pipeline,
        )

    async def enqueue_feature_rebuild(
        self,
        subject: SubjectRef,
        *,
        as_of: datetime,
        pipeline: InferencePipelineConfig | None = None,
        dimension: str | None = None,
    ) -> DurableJob:
        """Persist one exact-pipeline rebuild request as a durable job."""

        if self._uow_factory is None:
            raise InvalidArgumentError("durable job queue is not configured")
        async with self._uow_factory() as uow:
            stored_subject = await uow.subjects.get_by_ref(subject)
            if stored_subject is None:
                raise SubjectNotFoundError("subject does not exist")
            if stored_subject.deleted_at is not None:
                raise SubjectDeletedError("subject is deleted")
            job = await self._enqueue(
                uow,
                subject,
                JobKind.FEATURE_REBUILD_SUBJECT,
                {"as_of": _isoformat(as_of), "dimension": dimension},
                pipeline=pipeline,
            )
            if job is None:
                raise InvalidArgumentError("durable job queue is not configured")
            await uow.commit()
            return job

    async def enqueue_profile_rebuild(
        self,
        subject: SubjectRef,
        *,
        as_of: datetime | None = None,
        horizon: str = "long_term",
    ) -> DurableJob:
        if self._uow_factory is None:
            raise InvalidArgumentError("durable job queue is not configured")
        async with self._uow_factory() as uow:
            stored_subject = await uow.subjects.get_by_ref(subject)
            if stored_subject is None:
                raise SubjectNotFoundError("subject does not exist")
            if stored_subject.deleted_at is not None:
                raise SubjectDeletedError("subject is deleted")
            job = await self.enqueue_profile_rebuild_in_uow(
                uow, subject, horizon=horizon, as_of=as_of
            )
            if job is None:
                raise InvalidArgumentError("durable job queue is not configured")
            await uow.commit()
            return job

    async def get_job(self, subject: SubjectRef, job_id: UUID) -> DurableJob | None:
        if self._uow_factory is None:
            raise InvalidArgumentError("durable job queue is not configured")
        async with self._uow_factory() as uow:
            job = await uow.job_queue.get(subject, job_id)
            await uow.commit()
            return job

    async def _enqueue(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        kind: JobKind,
        payload: dict[str, JsonValue],
        *,
        pipeline: InferencePipelineConfig | None,
    ) -> DurableJob | None:
        queue = getattr(uow, "job_queue", None)
        if queue is None:
            return None
        pipeline_name, pipeline_version = _pipeline_ref(pipeline)
        return await queue.enqueue(
            subject,
            kind,
            payload,
            pipeline_name,
            pipeline_version,
            now=self._clock.now(),
        )


def _pipeline_ref(
    pipeline: InferencePipelineConfig | None,
) -> tuple[str, str]:
    if pipeline is None:
        return "legacy", "0.2.0"
    return pipeline.name, pipeline.version


def _isoformat(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidArgumentError("job as_of must be timezone-aware")
    return value.astimezone(UTC).isoformat()
