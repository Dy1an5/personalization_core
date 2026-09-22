from datetime import UTC, datetime
from types import TracebackType
from typing import cast
from uuid import uuid4

import pytest

from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.application.job_service import JobService
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import DurableJob, JobKind
from personalization_core.domain.subjects import Subject
from personalization_core.domain.types import JsonValue, UtcDatetime
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("subject"),
)
PIPELINE = InferencePipelineConfig(name="test", version="1.0")


class FixedClock:
    def now(self) -> datetime:
        return NOW


class RecordingQueue:
    def __init__(self) -> None:
        self.calls: list[tuple[JobKind, dict[str, JsonValue], str, str]] = []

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
        self.calls.append((kind, payload, pipeline_name, pipeline_version))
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


class QueueUow:
    def __init__(self, queue: RecordingQueue) -> None:
        self.job_queue = queue


@pytest.mark.asyncio
async def test_followup_payloads_are_stable_and_content_free() -> None:
    queue = RecordingQueue()
    service = JobService(FixedClock())

    await service.enqueue_feature_followups(
        cast(UnitOfWork, QueueUow(queue)), SUBJECT, pipeline=PIPELINE
    )
    await service.enqueue_feature_followups(
        cast(UnitOfWork, QueueUow(queue)), SUBJECT, pipeline=PIPELINE
    )

    assert [call[0] for call in queue.calls] == [
        JobKind.MEMORY_CONSOLIDATE,
        JobKind.PROFILE_REBUILD,
        JobKind.MEMORY_CONSOLIDATE,
        JobKind.PROFILE_REBUILD,
    ]
    assert queue.calls[0][1] == queue.calls[2][1] == {"as_of": None}
    assert (
        queue.calls[1][1]
        == queue.calls[3][1]
        == {
            "as_of": None,
            "horizon": "long_term",
        }
    )
    assert all("subject" not in str(call[1]) for call in queue.calls)
    assert all(call[2:] == ("test", "1.0") for call in queue.calls)


@pytest.mark.asyncio
async def test_manual_rebuild_payload_keeps_exact_pipeline_and_as_of() -> None:
    queue = RecordingQueue()

    class SubjectRepository:
        async def get_by_ref(self, subject: SubjectRef) -> Subject:
            return Subject(
                id=uuid4(),
                ref=subject,
                metadata={},
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )

    class ManualUow(QueueUow):
        def __init__(self) -> None:
            super().__init__(queue)
            self.subjects = SubjectRepository()

        async def __aenter__(self) -> "ManualUow":
            return self

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            traceback: TracebackType | None,
        ) -> None:
            return None

        async def commit(self) -> None:
            return None

    class Factory:
        def __call__(self) -> ManualUow:
            return ManualUow()

    service = JobService(FixedClock(), cast(UnitOfWorkFactory, Factory()))
    job = await service.enqueue_feature_rebuild(
        SUBJECT,
        as_of=NOW,
        pipeline=PIPELINE,
        dimension="topic",
    )

    assert job.kind is JobKind.FEATURE_REBUILD_SUBJECT
    assert queue.calls == [
        (
            JobKind.FEATURE_REBUILD_SUBJECT,
            {"as_of": NOW.isoformat(), "dimension": "topic"},
            "test",
            "1.0",
        )
    ]
