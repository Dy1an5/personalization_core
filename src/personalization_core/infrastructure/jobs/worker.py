"""At-least-once DurableJob worker with fencing-aware heartbeat handling."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from uuid import UUID

from personalization_core.domain.errors import JobLeaseError
from personalization_core.domain.jobs import DurableJob, JobKind
from personalization_core.ports.clock import Clock
from personalization_core.ports.metrics import MetricsSink
from personalization_core.ports.unit_of_work import UnitOfWorkFactory

from .handlers import JobHandler, classify_handler_error


@dataclass(frozen=True, slots=True)
class JobExecutionResult:
    claimed: int = 0
    succeeded: int = 0
    retried: int = 0
    dead_lettered: int = 0
    lease_lost: int = 0


class JobWorker:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        handlers: Mapping[JobKind, JobHandler],
        *,
        metrics: MetricsSink | None = None,
        lease_duration: timedelta = timedelta(minutes=5),
        heartbeat_interval: timedelta = timedelta(seconds=30),
        poll_interval: float = 1.0,
    ) -> None:
        if not handlers or set(handlers) != set(JobKind):
            raise ValueError("worker requires exactly one handler for every JobKind")
        if lease_duration <= timedelta(0) or heartbeat_interval <= timedelta(0):
            raise ValueError("lease and heartbeat durations must be positive")
        if heartbeat_interval >= lease_duration:
            raise ValueError("heartbeat interval must be shorter than lease duration")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self._uow_factory = uow_factory
        self._clock = clock
        self._handlers = dict(handlers)
        self._metrics = metrics
        self._lease_duration = lease_duration
        self._heartbeat_interval = heartbeat_interval
        self._poll_interval = poll_interval
        self._stop_event = asyncio.Event()

    async def run_once(self, worker_id: str, limit: int = 1) -> JobExecutionResult:
        if not worker_id.strip():
            raise ValueError("worker_id must not be blank")
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        now = self._clock.now()
        async with self._uow_factory() as uow:
            jobs = await uow.job_queue.claim_ready(
                worker_id,
                now=now,
                lease_duration=self._lease_duration,
                limit=limit,
            )
            await uow.commit()
        result = JobExecutionResult(claimed=len(jobs))
        for job in jobs:
            status = await self._execute(job)
            result = JobExecutionResult(
                claimed=result.claimed,
                succeeded=result.succeeded + (status == "succeeded"),
                retried=result.retried + (status == "retried"),
                dead_lettered=result.dead_lettered + (status == "dead_letter"),
                lease_lost=result.lease_lost + (status == "lease_lost"),
            )
        return result

    async def run_forever(
        self,
        worker_id: str,
        *,
        limit: int = 1,
        poll_interval: float | None = None,
    ) -> None:
        effective_poll_interval = (
            self._poll_interval if poll_interval is None else poll_interval
        )
        if effective_poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self._stop_event.clear()
        while not self._stop_event.is_set():
            result = await self.run_once(worker_id, limit)
            if result.claimed:
                continue
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=effective_poll_interval
                )
            except TimeoutError:
                continue

    def stop(self) -> None:
        self._stop_event.set()

    async def _execute(self, job: DurableJob) -> str:
        started = monotonic()
        try:
            await self._run_with_heartbeat(job)
        except asyncio.CancelledError:
            raise
        except JobLeaseError:
            self._record_metric(job, "lease_lost", started)
            return "lease_lost"
        except Exception as error:
            error_code, retry = classify_handler_error(error)
            if retry:
                try:
                    async with self._uow_factory() as uow:
                        await uow.job_queue.fail(
                            job.subject,
                            job.id,
                            job.lease_owner or "",
                            self._lease_token(job),
                            error_code,
                            now=self._clock.now(),
                        )
                        await uow.commit()
                    self._record_metric(job, "retry", started)
                    return "retried"
                except JobLeaseError:
                    self._record_metric(job, "lease_lost", started)
                    return "lease_lost"
            await self._dead_letter(job, error_code)
            self._record_metric(job, "dead_letter", started)
            return "dead_letter"

        try:
            async with self._uow_factory() as uow:
                await uow.job_queue.complete(
                    job.subject,
                    job.id,
                    job.lease_owner or "",
                    self._lease_token(job),
                    now=self._clock.now(),
                )
                await uow.commit()
        except JobLeaseError:
            self._record_metric(job, "lease_lost", started)
            return "lease_lost"
        self._record_metric(job, "succeeded", started)
        return "succeeded"

    async def _run_with_heartbeat(self, job: DurableJob) -> object:
        handler = self._handlers[job.kind]

        async def invoke() -> object:
            return await handler(job)

        task: asyncio.Task[object] = asyncio.create_task(invoke())
        try:
            while True:
                done, _ = await asyncio.wait(
                    {task}, timeout=self._heartbeat_interval.total_seconds()
                )
                if done:
                    return await task
                async with self._uow_factory() as uow:
                    await uow.job_queue.heartbeat(
                        job.subject,
                        job.id,
                        job.lease_owner or "",
                        self._lease_token(job),
                        now=self._clock.now(),
                        lease_duration=self._lease_duration,
                    )
                    await uow.commit()
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise
        except Exception:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            raise

    async def _dead_letter(self, job: DurableJob, error_code: str) -> None:
        async with self._uow_factory() as uow:
            dead_letter = getattr(uow.job_queue, "dead_letter", None)
            if dead_letter is None:
                await uow.job_queue.fail(
                    job.subject,
                    job.id,
                    job.lease_owner or "",
                    self._lease_token(job),
                    error_code,
                    now=self._clock.now(),
                    retry_at=self._clock.now(),
                )
            else:
                await dead_letter(
                    job.subject,
                    job.id,
                    job.lease_owner or "",
                    self._lease_token(job),
                    error_code,
                    now=self._clock.now(),
                )
            await uow.commit()

    def _record_metric(self, job: DurableJob, status: str, started: float) -> None:
        if self._metrics is None:
            return
        job_event = getattr(self._metrics, "job_event", None)
        if callable(job_event):
            job_event(job.kind.value, status, (monotonic() - started) * 1000)

    @staticmethod
    def _lease_token(job: DurableJob) -> UUID:
        if job.lease_token is None:
            raise JobLeaseError("claimed job is missing a lease token")
        return job.lease_token
