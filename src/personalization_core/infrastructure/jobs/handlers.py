"""Strict, stable dispatch handlers for DurableJob kinds."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Literal
from uuid import UUID

from pydantic import ValidationError

from personalization_core.application.dto import ProfileRefreshOptions
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.application.memory_projection_service import (
    MemoryConsolidationService,
)
from personalization_core.application.profile_service import ProfileService
from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.errors import DomainError, InvalidArgumentError
from personalization_core.domain.jobs import DurableJob, JobKind
from personalization_core.domain.types import JsonValue, UtcDatetime

JobHandler = Callable[[DurableJob], Awaitable[object]]
PipelineResolver = Callable[[str, str], InferencePipelineConfig | None]


class PermanentJobError(Exception):
    """The job cannot succeed without changing its payload or configuration."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class RetryableJobError(Exception):
    """A transient handler failure that should use queue retry policy."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _PayloadBase(StrictFrozenDomainModel):
    @classmethod
    def parse(cls, payload: dict[str, JsonValue]):
        try:
            return cls.model_validate(payload, strict=False)  # type: ignore[attr-defined]
        except ValidationError as exc:
            raise PermanentJobError("INVALID_JOB_PAYLOAD") from exc


class FeatureProcessEventPayload(_PayloadBase):
    event_id: UUID


class FeatureRebuildPayload(_PayloadBase):
    as_of: UtcDatetime
    dimension: str | None = None


class ProfileRebuildPayload(_PayloadBase):
    as_of: UtcDatetime | None = None
    horizon: Literal["long_term", "short_term"] = "long_term"


class MemoryConsolidatePayload(_PayloadBase):
    as_of: UtcDatetime | None = None


class InferenceJobHandlers:
    """Build the exactly-once-by-kind handler map used by ``JobWorker``."""

    def __init__(
        self,
        *,
        feature_service: FeatureService,
        profile_service: ProfileService,
        memory_consolidation_service: MemoryConsolidationService,
        pipeline_resolver: PipelineResolver | None = None,
    ) -> None:
        self._feature_service = feature_service
        self._profile_service = profile_service
        self._memory_consolidation_service = memory_consolidation_service
        self._pipeline_resolver = pipeline_resolver
        self.handlers: Mapping[JobKind, JobHandler] = {
            JobKind.FEATURE_PROCESS_EVENT: self.process_event,
            JobKind.FEATURE_REBUILD_SUBJECT: self.rebuild_subject,
            JobKind.PROFILE_REBUILD: self.rebuild_profile,
            JobKind.MEMORY_CONSOLIDATE: self.consolidate_memory,
        }

    async def process_event(self, job: DurableJob) -> object:
        payload = FeatureProcessEventPayload.parse(job.payload)
        return await self._feature_service.process_event(
            job.subject,
            payload.event_id,
            pipeline=self._pipeline(job),
            enqueue_followups=True,
        )

    async def rebuild_subject(self, job: DurableJob) -> object:
        payload = FeatureRebuildPayload.parse(job.payload)
        return await self._feature_service.rebuild(
            job.subject,
            pipeline=self._pipeline(job),
            as_of=payload.as_of,
            dimension=payload.dimension,
            enqueue_followups=True,
        )

    async def rebuild_profile(self, job: DurableJob) -> object:
        self._pipeline(job)
        payload = ProfileRebuildPayload.parse(job.payload)
        return await self._profile_service.refresh_profile(
            job.subject,
            ProfileRefreshOptions(as_of=payload.as_of, horizon=payload.horizon),
        )

    async def consolidate_memory(self, job: DurableJob) -> object:
        self._pipeline(job)
        payload = MemoryConsolidatePayload.parse(job.payload)
        return await self._memory_consolidation_service.consolidate(
            job.subject,
            pipeline_name=job.pipeline_name,
            pipeline_version=job.pipeline_version,
            as_of=payload.as_of,
        )

    def _pipeline(self, job: DurableJob) -> InferencePipelineConfig | None:
        if job.pipeline_name == "legacy" and job.pipeline_version == "0.2.0":
            return None
        if self._pipeline_resolver is None:
            raise PermanentJobError("UNKNOWN_PIPELINE")
        try:
            pipeline = self._pipeline_resolver(job.pipeline_name, job.pipeline_version)
        except Exception as exc:
            raise PermanentJobError("UNKNOWN_PIPELINE") from exc
        if pipeline is None:
            raise PermanentJobError("UNKNOWN_PIPELINE")
        if (
            pipeline.name != job.pipeline_name
            or pipeline.version != job.pipeline_version
        ):
            raise PermanentJobError("PIPELINE_VERSION_MISMATCH")
        return pipeline


def classify_handler_error(error: Exception) -> tuple[str, bool]:
    """Return stable error code and whether the worker should retry it."""

    if isinstance(error, PermanentJobError):
        return error.code, False
    if isinstance(error, (InvalidArgumentError, ValidationError)):
        return "INVALID_JOB_INPUT", False
    if isinstance(error, DomainError):
        return error.code.value, True
    if isinstance(error, RetryableJobError):
        return error.code, True
    return "HANDLER_FAILED", True
