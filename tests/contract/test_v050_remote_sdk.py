"""Remote SDK + HTTP wiring for v0.5 feedback + trace boundaries (Step 5.4).

Proves the Remote client serializes the same strict domain DTOs the Embedded path
uses (round-trip equivalence), targets the OpenAPI feedback/trace paths, sends a
scoped Idempotency-Key, decodes EventIngestionResult, and exposes the sync wrapper.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application.dto import (
    EventIngestionResult,
    EventIngestionStatus,
)
from personalization_core.domain.enums import FeedbackKind, Polarity, TraceStatus
from personalization_core.domain.events import Event
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.traces import (
    ContextUsageTrace,
    ProviderExecutionTrace,
)
from personalization_core.sdk import (
    AsyncPersonalizationClient,
    PersonalizationClient,
    PersonalizationEngine,
)
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64


def _subject(tenant: str = "tenant-a") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace("app"),
        subject_id=SubjectId("user-1"),
    )


def _feedback_event(key: str = "fb-1") -> Event:
    return Event(
        id=uuid4(),
        subject=_subject(),
        event_type="feedback.recorded",
        entity=None,
        source="app-ui",
        idempotency_key=key,
        value=None,
        polarity=Polarity.UNKNOWN,
        properties={"feedback_kind": "accepted"},
        occurred_at=NOW,
        observed_at=NOW,
        schema_version="feedback-1.0",
    )


def _result_json(event: Event, status: str = "created") -> dict[str, Any]:
    return {
        "data": {
            "status": status,
            "event": event.model_dump(mode="json"),
            "evidence": None,
        },
        "request_id": "server-request",
    }


def _feedback_payload(key: str | None = "fb-1") -> FeedbackEventPayload:
    return FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key=key,
        occurred_at=NOW,
    )


def _context_trace() -> ContextUsageTrace:
    return ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-1.0",
        as_of=NOW,
        bundle_digest=HEX,
        occurred_at=NOW,
    )


def _provider_trace() -> ProviderExecutionTrace:
    return ProviderExecutionTrace(
        trace_id=str(uuid4()),
        provider_name="reranker-a",
        provider_version="1.0",
        input_contract_version="context-analysis-1.0",
        status=TraceStatus.OK,
        occurred_at=NOW,
    )


@pytest.mark.asyncio
async def test_record_feedback_matches_embedded_dto_and_path() -> None:
    seen: list[httpx.Request] = []
    event = _feedback_event()

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=_result_json(event))

    payload = _feedback_payload()
    async with AsyncPersonalizationClient(
        base_url="http://example.test/v1/",
        api_key="secret-token",
        tenant_id="tenant-a",
        namespace="app",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = await client.feedback.record_feedback("user-1", payload)

    assert isinstance(result, EventIngestionResult)
    assert result.status is EventIngestionStatus.CREATED
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/subjects/user-1/feedback"
    assert request.headers["Authorization"] == "Bearer secret-token"
    assert request.headers["X-Tenant-Id"] == "tenant-a"
    assert request.headers["X-Namespace"] == "app"
    assert request.headers["Idempotency-Key"] == "fb-1"
    body = json.loads(request.content)
    assert set(body) == {"feedback"}
    # Serialization equivalence: the wire body reconstructs the exact Embedded DTO.
    assert FeedbackEventPayload.model_validate(body["feedback"]) == payload


@pytest.mark.asyncio
async def test_record_feedback_without_key_omits_idempotency_header() -> None:
    seen: list[httpx.Request] = []
    event = _feedback_event(key="derived")

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=_result_json(event))

    async with AsyncPersonalizationClient(
        base_url="http://example.test/v1/",
        api_key="token",
        tenant_id="tenant-a",
        namespace="app",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    ) as client:
        await client.feedback.record_feedback("user-1", _feedback_payload(key=None))

    assert "idempotency-key" not in {k.lower() for k in seen[0].headers}


@pytest.mark.asyncio
async def test_feedback_summary_is_get_with_window_params() -> None:
    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"data": {"counts": {"accepted": 2}, "shown": 2}, "request_id": "r"},
        )

    async with AsyncPersonalizationClient(
        base_url="http://example.test/v1/",
        api_key="token",
        tenant_id="tenant-a",
        namespace="app",
        transport=httpx.MockTransport(handler),
    ) as client:
        summary = await client.feedback.feedback_summary(
            "user-1", window_start=NOW, window_end=NOW.replace(hour=13)
        )

    request = seen[0]
    assert request.method == "GET"
    assert request.url.path == "/v1/subjects/user-1/feedback/summary"
    assert request.url.params["window_start"] == NOW.isoformat()
    assert request.url.params["window_end"] == NOW.replace(hour=13).isoformat()
    assert summary["counts"]["accepted"] == 2


@pytest.mark.asyncio
async def test_record_context_trace_uses_scoped_idempotency_key() -> None:
    seen: list[httpx.Request] = []
    event = _feedback_event()

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=_result_json(event))

    trace = _context_trace()
    async with AsyncPersonalizationClient(
        base_url="http://example.test/v1/",
        api_key="token",
        tenant_id="tenant-a",
        namespace="app",
        transport=httpx.MockTransport(handler),
    ) as client:
        await client.traces.record_context_trace("user-1", trace)

    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/v1/subjects/user-1/traces/context"
    assert request.headers["Idempotency-Key"] == f"trace.context_usage:{trace.trace_id}"
    body = json.loads(request.content)
    assert ContextUsageTrace.model_validate(body["trace"]) == trace


@pytest.mark.asyncio
async def test_record_provider_trace_targets_provider_path() -> None:
    seen: list[httpx.Request] = []
    event = _feedback_event()

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=_result_json(event))

    trace = _provider_trace()
    async with AsyncPersonalizationClient(
        base_url="http://example.test/v1/",
        api_key="token",
        tenant_id="tenant-a",
        namespace="app",
        transport=httpx.MockTransport(handler),
    ) as client:
        await client.traces.record_provider_trace("user-1", trace)

    request = seen[0]
    assert request.url.path == "/v1/subjects/user-1/traces/provider"
    assert (
        request.headers["Idempotency-Key"]
        == f"trace.provider_execution:{trace.trace_id}"
    )


def test_feedback_and_trace_paths_present_in_openapi() -> None:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    paths = set(app.openapi()["paths"])
    assert {
        "/v1/subjects/{subject_id}/feedback",
        "/v1/subjects/{subject_id}/feedback/summary",
        "/v1/subjects/{subject_id}/traces/context",
        "/v1/subjects/{subject_id}/traces/provider",
    } <= paths


def test_sync_remote_feedback_and_trace_wrappers() -> None:
    event = _feedback_event()

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json=_result_json(event))

    client = PersonalizationClient(
        base_url="http://example.test/v1/",
        api_key="token",
        tenant_id="tenant-a",
        namespace="app",
        transport=httpx.MockTransport(handler),
    )
    try:
        # Remote mode proxies through _SyncRemoteGroup.__getattr__ (dynamic).
        feedback: Any = client.feedback
        traces: Any = client.traces
        result = feedback.record_feedback("user-1", _feedback_payload())
        assert isinstance(result, EventIngestionResult)
        trace = traces.record_context_trace("user-1", _context_trace())
        assert isinstance(trace, EventIngestionResult)
    finally:
        client.close()
