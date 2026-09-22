from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.domain.errors import (
    JobLeaseError,
    JobNotReadyError,
    JobPayloadError,
    JobTransitionError,
)
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import (
    DurableJob,
    JobKind,
    JobStatus,
    job_payload_digest,
)
from personalization_core.domain.types import JsonValue

pytestmark = pytest.mark.unit
NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("subject"),
)
TOKEN = UUID(int=1)


def queued(
    *, max_attempts: int = 3, payload: dict[str, JsonValue] | None = None
) -> DurableJob:
    return DurableJob.enqueue(
        subject=SUBJECT,
        kind=JobKind.FEATURE_PROCESS_EVENT,
        payload=payload or {"event_id": "event-1", "nested": {"version": 1}},
        pipeline_name="default",
        pipeline_version="0.3.0",
        now=NOW,
        max_attempts=max_attempts,
        job_id=UUID(int=10),
    )


def test_enqueue_digest_is_stable_and_payload_is_bounded() -> None:
    first = queued(payload={"a": 1, "nested": {"b": True, "c": [1, 2]}})
    second = queued(payload={"nested": {"c": [1, 2], "b": True}, "a": 1})
    assert first.payload_digest == second.payload_digest
    assert first.payload_digest == job_payload_digest(first.payload)
    assert first.status == JobStatus.PENDING
    assert first.attempts == 0
    bad_payload = {"callback": lambda: None}
    with pytest.raises(JobPayloadError):
        queued(payload=bad_payload)  # type: ignore[arg-type]


def test_claim_requires_ready_job_and_increments_attempts() -> None:
    job = queued().claim("worker-a", NOW, NOW + timedelta(minutes=1), lease_token=TOKEN)
    assert job.status == JobStatus.RUNNING
    assert job.attempts == 1
    assert job.lease_owner == "worker-a"
    assert job.lease_token == TOKEN

    delayed = queued().model_copy(update={"available_at": NOW + timedelta(seconds=1)})
    with pytest.raises(JobNotReadyError):
        delayed.claim("worker-a", NOW, NOW + timedelta(minutes=1))


def test_heartbeat_and_completion_are_fenced() -> None:
    running = queued().claim(
        "worker-a", NOW, NOW + timedelta(minutes=1), lease_token=TOKEN
    )
    extended = running.heartbeat(
        "worker-a", TOKEN, NOW + timedelta(seconds=10), NOW + timedelta(minutes=2)
    )
    assert extended.lease_expires_at == NOW + timedelta(minutes=2)
    with pytest.raises(JobLeaseError):
        extended.complete("worker-b", TOKEN, NOW + timedelta(seconds=20))
    with pytest.raises(JobLeaseError):
        extended.complete("worker-a", UUID(int=2), NOW + timedelta(seconds=20))

    completed = extended.complete("worker-a", TOKEN, NOW + timedelta(seconds=20))
    assert completed.status == JobStatus.SUCCEEDED
    assert completed.finished_at == NOW + timedelta(seconds=20)
    with pytest.raises(JobTransitionError):
        completed.claim(
            "worker-a", NOW + timedelta(seconds=21), NOW + timedelta(minutes=3)
        )


def test_fail_retries_then_dead_letters_after_max_attempts() -> None:
    first = queued(max_attempts=2).claim(
        "worker-a", NOW, NOW + timedelta(minutes=1), lease_token=TOKEN
    )
    retry = first.fail("worker-a", TOKEN, NOW + timedelta(seconds=1), "TEMPORARY")
    assert retry.status == JobStatus.RETRY_SCHEDULED
    assert retry.available_at == NOW + timedelta(seconds=2)
    assert retry.last_error_code == "TEMPORARY"

    second = retry.claim(
        "worker-b", NOW + timedelta(seconds=2), NOW + timedelta(minutes=3)
    )
    assert second.lease_token is not None
    dead = second.fail(
        "worker-b", second.lease_token, NOW + timedelta(seconds=3), "FINAL"
    )
    assert dead.status == JobStatus.DEAD_LETTER
    assert dead.finished_at == NOW + timedelta(seconds=3)
    assert dead.last_error_code == "FINAL"


def test_expired_lease_reclaims_or_dead_letters() -> None:
    running = queued().claim(
        "worker-a", NOW, NOW + timedelta(seconds=10), lease_token=TOKEN
    )
    reclaimed = running.reclaim_expired(NOW + timedelta(seconds=10))
    assert reclaimed.status == JobStatus.RETRY_SCHEDULED
    assert reclaimed.available_at == NOW + timedelta(seconds=10)
    assert reclaimed.lease_token is None

    exhausted = queued(max_attempts=1).claim(
        "worker-a", NOW, NOW + timedelta(seconds=10), lease_token=TOKEN
    )
    dead = exhausted.reclaim_expired(NOW + timedelta(seconds=10))
    assert dead.status == JobStatus.DEAD_LETTER
    assert dead.last_error_code == "LEASE_EXPIRED"


@pytest.mark.parametrize(
    "payload",
    [
        {"bad": float("nan")},
        {"bad": float("inf")},
    ],
)
def test_non_finite_payload_is_rejected(payload: dict[str, JsonValue]) -> None:
    with pytest.raises((JobPayloadError, ValidationError)):
        queued(payload=payload)
