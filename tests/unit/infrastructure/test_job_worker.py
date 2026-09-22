import asyncio
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import cast
from uuid import UUID, uuid4

import pytest

from personalization_core.application.feature_service import FeatureService
from personalization_core.application.memory_projection_service import (
    MemoryConsolidationService,
)
from personalization_core.application.profile_service import ProfileService
from personalization_core.domain.errors import JobLeaseError
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import DurableJob, JobKind, JobStatus
from personalization_core.infrastructure.jobs.handlers import (
    InferenceJobHandlers,
    JobHandler,
    PermanentJobError,
    RetryableJobError,
)
from personalization_core.infrastructure.jobs.worker import JobWorker
from personalization_core.ports.unit_of_work import UnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 22, 0, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("subject"),
)


class FakeClock:
    def __init__(self, value: datetime = NOW) -> None:
        self.value = value

    def now(self) -> datetime:
        return self.value


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: dict[UUID, DurableJob] = {}
        self.heartbeat_error: JobLeaseError | None = None

    def add(self, job: DurableJob) -> None:
        self.jobs[job.id] = job

    async def claim_ready(
        self,
        lease_owner: str,
        *,
        now: datetime,
        lease_duration: timedelta,
        limit: int = 1,
    ) -> list[DurableJob]:
        claimed: list[DurableJob] = []
        for job in sorted(self.jobs.values(), key=lambda item: str(item.id)):
            if job.status not in {JobStatus.PENDING, JobStatus.RETRY_SCHEDULED}:
                continue
            if job.available_at > now or len(claimed) >= limit:
                continue
            next_job = job.claim(lease_owner, now, now + lease_duration)
            self.jobs[job.id] = next_job
            claimed.append(next_job)
        return claimed

    async def heartbeat(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        *,
        now: datetime,
        lease_duration: timedelta,
    ) -> DurableJob:
        if self.heartbeat_error is not None:
            raise self.heartbeat_error
        current = self.jobs[job_id]
        next_job = current.heartbeat(
            lease_owner,
            lease_token,
            now,
            now + lease_duration + timedelta(seconds=1),
        )
        self.jobs[job_id] = next_job
        return next_job

    async def complete(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        *,
        now: datetime,
    ) -> DurableJob:
        current = self.jobs[job_id]
        next_job = current.complete(lease_owner, lease_token, now)
        self.jobs[job_id] = next_job
        return next_job

    async def fail(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        error_code: str,
        *,
        now: datetime,
        retry_at: datetime | None = None,
    ) -> DurableJob:
        current = self.jobs[job_id]
        next_job = current.fail(
            lease_owner,
            lease_token,
            now,
            error_code,
            retry_at=retry_at,
        )
        self.jobs[job_id] = next_job
        return next_job

    async def dead_letter(
        self,
        subject: SubjectRef,
        job_id: UUID,
        lease_owner: str,
        lease_token: UUID,
        error_code: str,
        *,
        now: datetime,
    ) -> DurableJob:
        current = self.jobs[job_id]
        next_job = current.dead_letter(lease_owner, lease_token, now, error_code)
        self.jobs[job_id] = next_job
        return next_job


class FakeUnitOfWork:
    def __init__(self, queue: FakeQueue) -> None:
        self.job_queue = queue
        self.commits = 0

    async def __aenter__(self) -> "FakeUnitOfWork":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1


def make_worker(
    queue: FakeQueue,
    clock: FakeClock,
    handler: JobHandler,
    *,
    heartbeat_interval: timedelta = timedelta(seconds=30),
) -> JobWorker:
    handlers = {kind: handler for kind in JobKind}
    return JobWorker(
        cast(UnitOfWorkFactory, lambda: FakeUnitOfWork(queue)),
        clock,
        handlers,
        heartbeat_interval=heartbeat_interval,
        poll_interval=0.01,
    )


def make_job(
    kind: JobKind = JobKind.FEATURE_PROCESS_EVENT,
    *,
    max_attempts: int = 3,
) -> DurableJob:
    return DurableJob.enqueue(
        subject=SUBJECT,
        kind=kind,
        payload={},
        pipeline_name="legacy",
        pipeline_version="0.2.0",
        now=NOW,
        max_attempts=max_attempts,
        job_id=uuid4(),
    )


def test_handler_map_covers_each_job_kind_once() -> None:
    handlers = InferenceJobHandlers(
        feature_service=cast(FeatureService, object()),
        profile_service=cast(ProfileService, object()),
        memory_consolidation_service=cast(MemoryConsolidationService, object()),
    )

    assert set(handlers.handlers) == set(JobKind)
    assert len({id(handler) for handler in handlers.handlers.values()}) == 4


@pytest.mark.asyncio
async def test_run_once_completes_success_and_isolates_batch_failure() -> None:
    queue = FakeQueue()
    clock = FakeClock()
    successful = make_job(JobKind.FEATURE_PROCESS_EVENT)
    retrying = make_job(JobKind.PROFILE_REBUILD)
    permanent = make_job(JobKind.MEMORY_CONSOLIDATE)
    queue.add(successful)
    queue.add(retrying)
    queue.add(permanent)

    async def handler(job: DurableJob) -> None:
        if job.id == retrying.id:
            raise RetryableJobError("UPSTREAM_BUSY")
        if job.id == permanent.id:
            raise PermanentJobError("INVALID_JOB_PAYLOAD")

    worker = make_worker(queue, clock, handler)
    result = await worker.run_once("worker-1", limit=3)

    assert result.claimed == 3
    assert result.succeeded == 1
    assert result.retried == 1
    assert result.dead_lettered == 1
    assert queue.jobs[successful.id].status is JobStatus.SUCCEEDED
    assert queue.jobs[retrying.id].status is JobStatus.RETRY_SCHEDULED
    assert queue.jobs[permanent.id].status is JobStatus.DEAD_LETTER
    assert queue.jobs[permanent.id].last_error_code == "INVALID_JOB_PAYLOAD"


@pytest.mark.asyncio
async def test_retry_reaches_dead_letter_after_attempt_limit() -> None:
    queue = FakeQueue()
    clock = FakeClock()
    job = make_job(max_attempts=1)
    queue.add(job)

    async def handler(job: DurableJob) -> None:
        raise RetryableJobError("TEMPORARY_FAILURE")

    worker = make_worker(queue, clock, handler)
    result = await worker.run_once("worker-1")

    assert result.dead_lettered == 0
    assert result.retried == 1
    assert queue.jobs[job.id].status is JobStatus.DEAD_LETTER


@pytest.mark.asyncio
async def test_cancellation_does_not_complete_claimed_job() -> None:
    queue = FakeQueue()
    clock = FakeClock()
    job = make_job()
    queue.add(job)
    started = asyncio.Event()
    release = asyncio.Event()

    async def handler(job: DurableJob) -> None:
        started.set()
        await release.wait()

    worker = make_worker(queue, clock, handler)
    task = asyncio.create_task(worker.run_once("worker-1"))
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    assert queue.jobs[job.id].status is JobStatus.RUNNING


@pytest.mark.asyncio
async def test_heartbeat_lease_loss_cancels_handler_without_completion() -> None:
    queue = FakeQueue()
    queue.heartbeat_error = JobLeaseError("lease was fenced")
    clock = FakeClock()
    job = make_job()
    queue.add(job)
    handler_cancelled = asyncio.Event()

    async def handler(job: DurableJob) -> None:
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            handler_cancelled.set()
            raise

    worker = make_worker(
        queue,
        clock,
        handler,
        heartbeat_interval=timedelta(milliseconds=1),
    )
    result = await worker.run_once("worker-1")

    assert result.lease_lost == 1
    assert handler_cancelled.is_set()
    assert queue.jobs[job.id].status is JobStatus.RUNNING


@pytest.mark.asyncio
async def test_run_forever_stop_does_not_claim_new_work() -> None:
    queue = FakeQueue()
    worker = make_worker(queue, FakeClock(), lambda job: _never_called())
    task = asyncio.create_task(worker.run_forever("worker-1"))
    await asyncio.sleep(0.02)
    worker.stop()
    await task

    assert queue.jobs == {}


async def _never_called() -> None:
    raise AssertionError("worker claimed work after stop")
