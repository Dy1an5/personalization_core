from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from .base import StrictFrozenDomainModel
from .errors import JobLeaseError, JobNotReadyError, JobPayloadError, JobTransitionError
from .identifiers import SubjectRef
from .types import JsonValue, NonEmptyString, UtcDatetime

MAX_JOB_PAYLOAD_BYTES = 16 * 1024
DEFAULT_MAX_ATTEMPTS = 3


class JobKind(StrEnum):
    FEATURE_PROCESS_EVENT = "feature.process_event"
    FEATURE_REBUILD_SUBJECT = "feature.rebuild_subject"
    PROFILE_REBUILD = "profile.rebuild"
    MEMORY_CONSOLIDATE = "memory.consolidate"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    RETRY_SCHEDULED = "retry_scheduled"
    SUCCEEDED = "succeeded"
    DEAD_LETTER = "dead_letter"


def canonical_job_payload(payload: dict[str, JsonValue]) -> bytes:
    """Return the stable JSON representation used by job dedupe."""

    try:
        canonical = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise JobPayloadError("job payload must contain JSON values") from exc
    if len(canonical) > MAX_JOB_PAYLOAD_BYTES:
        raise JobPayloadError(
            "job payload exceeds the maximum size",
            details={"max_bytes": MAX_JOB_PAYLOAD_BYTES},
        )
    return canonical


def job_payload_digest(payload: dict[str, JsonValue]) -> str:
    return hashlib.sha256(canonical_job_payload(payload)).hexdigest()


def _utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise JobTransitionError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


def _owner(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise JobLeaseError("lease owner must not be blank")
    return normalized


def retry_delay(attempts: int) -> timedelta:
    """Return deterministic exponential backoff for the next retry."""

    if attempts < 1:
        raise ValueError("attempts must be positive")
    return timedelta(seconds=min(300, 2 ** min(attempts - 1, 8)))


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ProcessingRun(StrictFrozenDomainModel):
    id: UUID
    subject: SubjectRef
    operation: NonEmptyString
    status: ProcessingStatus
    algorithm_version: NonEmptyString
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    processed_count: int = Field(default=0, ge=0, strict=True)
    failed_count: int = Field(default=0, ge=0, strict=True)
    error_code: NonEmptyString | None = None

    @model_validator(mode="after")
    def validate_lifecycle(self) -> ProcessingRun:
        terminal = self.status in {
            ProcessingStatus.SUCCEEDED,
            ProcessingStatus.FAILED,
        }
        if terminal != (self.finished_at is not None):
            raise ValueError("terminal status and finished_at must be set together")
        if self.finished_at is not None and self.finished_at < self.started_at:
            raise ValueError("finished_at cannot precede started_at")
        if self.status == ProcessingStatus.FAILED and self.error_code is None:
            raise ValueError("failed run requires error_code")
        if self.status != ProcessingStatus.FAILED and self.error_code is not None:
            raise ValueError("only failed run can have error_code")
        return self


class DurableJob(StrictFrozenDomainModel):
    id: UUID
    subject: SubjectRef
    kind: JobKind
    status: JobStatus
    payload: dict[str, JsonValue]
    payload_digest: str
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    attempts: int = Field(ge=0, strict=True)
    max_attempts: int = Field(ge=1, strict=True)
    available_at: UtcDatetime
    lease_owner: NonEmptyString | None = None
    lease_token: UUID | None = None
    lease_expires_at: UtcDatetime | None = None
    last_error_code: NonEmptyString | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    finished_at: UtcDatetime | None = None

    @classmethod
    def enqueue(
        cls,
        *,
        subject: SubjectRef,
        kind: JobKind,
        payload: Mapping[str, JsonValue],
        pipeline_name: str,
        pipeline_version: str,
        now: datetime,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        available_at: datetime | None = None,
        job_id: UUID | None = None,
    ) -> DurableJob:
        normalized_payload = dict(payload)
        digest = job_payload_digest(normalized_payload)
        now_utc = _utc(now, name="now")
        ready_at = (
            now_utc if available_at is None else _utc(available_at, name="available_at")
        )
        if max_attempts < 1:
            raise JobTransitionError("max_attempts must be positive")
        try:
            return cls.model_validate(
                {
                    "id": job_id or uuid4(),
                    "subject": subject,
                    "kind": kind,
                    "status": JobStatus.PENDING,
                    "payload": normalized_payload,
                    "payload_digest": digest,
                    "pipeline_name": pipeline_name,
                    "pipeline_version": pipeline_version,
                    "attempts": 0,
                    "max_attempts": max_attempts,
                    "available_at": ready_at,
                    "created_at": now_utc,
                    "updated_at": now_utc,
                }
            )
        except ValueError as exc:
            raise JobPayloadError("invalid durable job enqueue arguments") from exc

    @model_validator(mode="after")
    def validate_invariants(self) -> DurableJob:
        try:
            expected_digest = job_payload_digest(self.payload)
        except JobPayloadError as exc:
            raise ValueError(str(exc)) from exc
        if self.payload_digest != expected_digest:
            raise ValueError("payload_digest does not match canonical payload")
        if self.attempts > self.max_attempts:
            raise ValueError("attempts cannot exceed max_attempts")

        has_lease = (
            self.lease_owner is not None
            or self.lease_token is not None
            or self.lease_expires_at is not None
        )
        terminal = self.status in {JobStatus.SUCCEEDED, JobStatus.DEAD_LETTER}
        if self.status == JobStatus.RUNNING:
            if not (
                self.lease_owner is not None
                and self.lease_token is not None
                and self.lease_expires_at is not None
            ):
                raise ValueError("running job requires a complete lease")
            if self.finished_at is not None:
                raise ValueError("running job cannot be finished")
        elif has_lease:
            raise ValueError("only running job can hold a lease")

        if terminal != (self.finished_at is not None):
            raise ValueError("terminal job must have finished_at")
        if self.status == JobStatus.DEAD_LETTER and self.last_error_code is None:
            raise ValueError("dead-letter job requires last_error_code")
        if self.status == JobStatus.SUCCEEDED and self.last_error_code is not None:
            raise ValueError("succeeded job cannot have last_error_code")
        return self

    def claim(
        self,
        lease_owner: str,
        now: datetime,
        lease_expires_at: datetime,
        *,
        lease_token: UUID | None = None,
    ) -> DurableJob:
        now_utc = _utc(now, name="now")
        expires_utc = _utc(lease_expires_at, name="lease_expires_at")
        if self.status not in {JobStatus.PENDING, JobStatus.RETRY_SCHEDULED}:
            raise JobTransitionError(f"cannot claim job in {self.status.value} state")
        if self.available_at > now_utc:
            raise JobNotReadyError("job is not available yet")
        if expires_utc <= now_utc:
            raise JobLeaseError("lease must expire in the future")
        if self.attempts >= self.max_attempts:
            raise JobTransitionError("job has exhausted its attempts")
        return self.model_copy(
            update={
                "status": JobStatus.RUNNING,
                "attempts": self.attempts + 1,
                "lease_owner": _owner(lease_owner),
                "lease_token": lease_token or uuid4(),
                "lease_expires_at": expires_utc,
                "updated_at": now_utc,
            }
        )

    def heartbeat(
        self,
        lease_owner: str,
        lease_token: UUID,
        now: datetime,
        lease_expires_at: datetime,
    ) -> DurableJob:
        now_utc = _utc(now, name="now")
        expires_utc = _utc(lease_expires_at, name="lease_expires_at")
        self._require_lease(lease_owner, lease_token)
        if expires_utc <= now_utc:
            raise JobLeaseError("lease must expire in the future")
        if self.lease_expires_at is not None and expires_utc <= self.lease_expires_at:
            raise JobLeaseError("heartbeat must extend the lease")
        return self.model_copy(
            update={"lease_expires_at": expires_utc, "updated_at": now_utc}
        )

    def complete(
        self, lease_owner: str, lease_token: UUID, now: datetime
    ) -> DurableJob:
        now_utc = _utc(now, name="now")
        self._require_lease(lease_owner, lease_token)
        return self.model_copy(
            update={
                "status": JobStatus.SUCCEEDED,
                "lease_owner": None,
                "lease_token": None,
                "lease_expires_at": None,
                "last_error_code": None,
                "finished_at": now_utc,
                "updated_at": now_utc,
            }
        )

    def fail(
        self,
        lease_owner: str,
        lease_token: UUID,
        now: datetime,
        error_code: str,
        *,
        retry_at: datetime | None = None,
    ) -> DurableJob:
        now_utc = _utc(now, name="now")
        self._require_lease(lease_owner, lease_token)
        normalized_error = error_code.strip()
        if not normalized_error:
            raise JobTransitionError("error_code must not be blank")
        if self.attempts >= self.max_attempts:
            return self.model_copy(
                update={
                    "status": JobStatus.DEAD_LETTER,
                    "lease_owner": None,
                    "lease_token": None,
                    "lease_expires_at": None,
                    "last_error_code": normalized_error,
                    "finished_at": now_utc,
                    "updated_at": now_utc,
                }
            )
        next_at = (
            _utc(retry_at, name="retry_at")
            if retry_at is not None
            else now_utc + retry_delay(self.attempts)
        )
        if next_at < now_utc:
            raise JobTransitionError("retry_at cannot precede now")
        return self.model_copy(
            update={
                "status": JobStatus.RETRY_SCHEDULED,
                "available_at": next_at,
                "lease_owner": None,
                "lease_token": None,
                "lease_expires_at": None,
                "last_error_code": normalized_error,
                "updated_at": now_utc,
            }
        )

    def dead_letter(
        self, lease_owner: str, lease_token: UUID, now: datetime, error_code: str
    ) -> DurableJob:
        self._require_lease(lease_owner, lease_token)
        now_utc = _utc(now, name="now")
        normalized_error = error_code.strip()
        if not normalized_error:
            raise JobTransitionError("error_code must not be blank")
        return self.model_copy(
            update={
                "status": JobStatus.DEAD_LETTER,
                "lease_owner": None,
                "lease_token": None,
                "lease_expires_at": None,
                "last_error_code": normalized_error,
                "finished_at": now_utc,
                "updated_at": now_utc,
            }
        )

    def reclaim_expired(self, now: datetime) -> DurableJob:
        now_utc = _utc(now, name="now")
        if self.status != JobStatus.RUNNING:
            raise JobTransitionError("only running jobs can be reclaimed")
        if self.lease_expires_at is None or self.lease_expires_at > now_utc:
            raise JobNotReadyError("job lease has not expired")
        if self.attempts >= self.max_attempts:
            return self.model_copy(
                update={
                    "status": JobStatus.DEAD_LETTER,
                    "lease_owner": None,
                    "lease_token": None,
                    "lease_expires_at": None,
                    "last_error_code": "LEASE_EXPIRED",
                    "finished_at": now_utc,
                    "updated_at": now_utc,
                }
            )
        return self.model_copy(
            update={
                "status": JobStatus.RETRY_SCHEDULED,
                "available_at": now_utc,
                "lease_owner": None,
                "lease_token": None,
                "lease_expires_at": None,
                "last_error_code": "LEASE_EXPIRED",
                "updated_at": now_utc,
            }
        )

    def _require_lease(self, lease_owner: str, lease_token: UUID) -> DurableJob:
        if self.status != JobStatus.RUNNING:
            raise JobTransitionError(f"job is not running: {self.status.value}")
        if self.lease_owner != _owner(lease_owner) or self.lease_token != lease_token:
            raise JobLeaseError("lease owner or fencing token does not match")
        return self
