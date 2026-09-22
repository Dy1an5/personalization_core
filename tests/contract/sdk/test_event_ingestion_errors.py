from datetime import UTC, datetime

import httpx
import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.events import EventCreate
from personalization_core.sdk import (
    AsyncPersonalizationClient,
    SDKIdempotencyConflictError,
    SDKInvalidArgumentError,
    SDKNotFoundError,
    SDKSubjectDeletedError,
    SDKTenantScopeViolationError,
)

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, 10, tzinfo=UTC)


def event_input() -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="content.viewed",
            source="sdk-errors",
            idempotency_key="event-1",
            occurred_at=NOW,
            schema_version="1",
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "status", "error_type"),
    [
        ("INVALID_ARGUMENT", 400, SDKInvalidArgumentError),
        ("ENTITY_NOT_FOUND", 404, SDKNotFoundError),
        ("TENANT_SCOPE_VIOLATION", 403, SDKTenantScopeViolationError),
        ("IDEMPOTENCY_CONFLICT", 409, SDKIdempotencyConflictError),
        ("SUBJECT_DELETED", 410, SDKSubjectDeletedError),
    ],
)
async def test_remote_event_errors_map_to_stable_sdk_types(
    code: str,
    status: int,
    error_type: type[Exception],
) -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={
                "error": {
                    "code": code,
                    "message": "safe event ingestion error",
                    "details": {"operation": "event.ingest"},
                },
                "request_id": "error-request",
            },
        )

    async with AsyncPersonalizationClient(
        base_url="http://example.test",
        api_key="token",
        tenant_id="tenant-a",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    ) as client:
        with pytest.raises(error_type) as raised:
            await client.events.ingest_event("user-1", event_input())

    assert raised.value.code == code  # type: ignore[attr-defined]
    assert raised.value.status_code == status  # type: ignore[attr-defined]
    assert raised.value.request_id == "error-request"  # type: ignore[attr-defined]
