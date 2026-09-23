"""HTTP contract tests for v0.5 feedback + trace endpoints (Step 5.4).

Auth-derived scope is the only source of tenant/namespace/subject; unknown fields
are rejected; error codes match the existing mapping; the aggregate summary never
leaks raw Event properties, and one subject cannot read another's feedback.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.sdk import PersonalizationEngine
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64
AUTH = {"Authorization": "Bearer token"}


def make_app() -> tuple[PersonalizationEngine, FastAPI]:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    return engine, app


def feedback_body(
    kind: str = "accepted", key: str = "fb-1", **extra: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "feedback_kind": kind,
        "source": "app-ui",
        "idempotency_key": key,
        "occurred_at": NOW.isoformat(),
    }
    payload.update(extra)
    return {"feedback": payload}


def context_trace_body(trace_id: str) -> dict[str, Any]:
    return {
        "trace": {
            "trace_id": trace_id,
            "context_algorithm_version": "context-resolver-2.0",
            "context_policy_version": "context-policy-1.0",
            "as_of": NOW.isoformat(),
            "bundle_digest": HEX,
            "occurred_at": NOW.isoformat(),
        }
    }


def provider_trace_body(trace_id: str, status: str = "ok") -> dict[str, Any]:
    trace: dict[str, Any] = {
        "trace_id": trace_id,
        "provider_name": "reranker-a",
        "provider_version": "1.0",
        "input_contract_version": "context-analysis-1.0",
        "status": status,
        "occurred_at": NOW.isoformat(),
    }
    if status == "error":
        trace["error_code"] = "provider_unavailable"
    return {"trace": trace}


def _request(method: str, path: str, **kwargs: Any) -> httpx.Response:
    async def run() -> httpx.Response:
        engine, app = make_app()
        await engine.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await asyncio.wait_for(
                client.request(method, path, **kwargs), timeout=5
            )

    return asyncio.run(run())


def test_feedback_created_then_replayed() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = await client.post(
                "/v1/subjects/user-1/feedback", headers=AUTH, json=feedback_body()
            )
            replay = await client.post(
                "/v1/subjects/user-1/feedback", headers=AUTH, json=feedback_body()
            )
        assert first.status_code == 201
        assert first.json()["data"]["status"] == "created"
        assert first.json()["data"]["event"]["event_type"] == "feedback.recorded"
        assert replay.status_code == 200
        assert replay.json()["data"]["status"] == "replayed"
        assert (
            replay.json()["data"]["event"]["id"] == first.json()["data"]["event"]["id"]
        )

    asyncio.run(run())


def test_structured_correction_from_http_is_projected_to_memory() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        body = feedback_body(
            kind="corrected",
            key="corr-1",
            target_type="memory_slot",
            target_id="topic:horror",
            change={
                "slot_dimension": "topic",
                "slot_value_key": "horror",
                "assertion": "affirm",
                "value": True,
                "polarity": "positive",
            },
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/v1/subjects/user-1/feedback",
                headers=AUTH,
                json=body,
            )
        assert response.status_code == 201
        page = await engine.memories.list(
            SubjectRef.model_validate(response.json()["data"]["event"]["subject"])
        )
        assert any(item.key == "explicit:topic:horror" for item in page.items)

    asyncio.run(run())


def test_feedback_requires_bearer_authentication() -> None:
    response = _request("POST", "/v1/subjects/user-1/feedback", json=feedback_body())
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_feedback_tenant_header_cannot_override_bearer_tenant() -> None:
    response = _request(
        "POST",
        "/v1/subjects/user-1/feedback",
        headers={**AUTH, "X-Tenant-Id": "tenant-b"},
        json=feedback_body(),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "TENANT_SCOPE_VIOLATION"


def test_feedback_rejects_unknown_field() -> None:
    body = feedback_body(prompt="leak the raw answer")
    response = _request("POST", "/v1/subjects/user-1/feedback", headers=AUTH, json=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_ARGUMENT"


def test_feedback_rejects_unknown_top_level_field() -> None:
    body = feedback_body()
    body["unexpected"] = 1
    response = _request("POST", "/v1/subjects/user-1/feedback", headers=AUTH, json=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_ARGUMENT"


def test_feedback_with_unknown_trace_reference_is_invalid() -> None:
    body = feedback_body(trace_id=str(uuid4()))
    response = _request("POST", "/v1/subjects/user-1/feedback", headers=AUTH, json=body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_ARGUMENT"


def test_feedback_with_in_scope_trace_reference_succeeds() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            trace = await client.post(
                "/v1/subjects/user-1/traces/context",
                headers=AUTH,
                json=context_trace_body(str(uuid4())),
            )
            assert trace.status_code == 201
            trace_event_id = trace.json()["data"]["event"]["id"]
            fb = await client.post(
                "/v1/subjects/user-1/feedback",
                headers=AUTH,
                json=feedback_body(trace_id=trace_event_id),
            )
        assert fb.status_code == 201
        assert fb.json()["data"]["status"] == "created"

    asyncio.run(run())


def test_context_trace_created_then_replayed() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        trace_id = str(uuid4())
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = await client.post(
                "/v1/subjects/user-1/traces/context",
                headers=AUTH,
                json=context_trace_body(trace_id),
            )
            replay = await client.post(
                "/v1/subjects/user-1/traces/context",
                headers=AUTH,
                json=context_trace_body(trace_id),
            )
        assert first.status_code == 201
        assert first.json()["data"]["event"]["event_type"] == "trace.context_usage"
        assert replay.status_code == 200
        assert replay.json()["data"]["status"] == "replayed"

    asyncio.run(run())


def test_provider_trace_created_and_error_status_validation() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            ok = await client.post(
                "/v1/subjects/user-1/traces/provider",
                headers=AUTH,
                json=provider_trace_body(str(uuid4()), status="ok"),
            )
            error = await client.post(
                "/v1/subjects/user-1/traces/provider",
                headers=AUTH,
                json=provider_trace_body(str(uuid4()), status="error"),
            )
            bad = await client.post(
                "/v1/subjects/user-1/traces/provider",
                headers=AUTH,
                json={
                    "trace": {
                        "trace_id": str(uuid4()),
                        "provider_name": "p",
                        "provider_version": "1",
                        "input_contract_version": "c",
                        "status": "error",
                        "occurred_at": NOW.isoformat(),
                    }
                },
            )
        assert ok.status_code == 201
        assert ok.json()["data"]["event"]["event_type"] == "trace.provider_execution"
        assert error.status_code == 201
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_ARGUMENT"

    asyncio.run(run())


def test_feedback_summary_requires_existing_subject() -> None:
    response = _request(
        "GET",
        "/v1/subjects/ghost/feedback/summary",
        headers=AUTH,
        params={
            "window_start": NOW.isoformat(),
            "window_end": NOW.replace(hour=13).isoformat(),
        },
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SUBJECT_NOT_FOUND"


def test_feedback_summary_validates_window() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            await client.post(
                "/v1/subjects/user-1/feedback", headers=AUTH, json=feedback_body()
            )
            inverted = await client.get(
                "/v1/subjects/user-1/feedback/summary",
                headers=AUTH,
                params={
                    "window_start": NOW.replace(hour=13).isoformat(),
                    "window_end": NOW.isoformat(),
                },
            )
            naive = await client.get(
                "/v1/subjects/user-1/feedback/summary",
                headers=AUTH,
                params={
                    "window_start": "2026-09-23T12:00:00",
                    "window_end": "2026-09-23T13:00:00",
                },
            )
            ok = await client.get(
                "/v1/subjects/user-1/feedback/summary",
                headers=AUTH,
                params={
                    "window_start": NOW.isoformat(),
                    "window_end": NOW.replace(hour=13).isoformat(),
                },
            )
        assert inverted.status_code == 400
        assert inverted.json()["error"]["code"] == "INVALID_ARGUMENT"
        assert naive.status_code == 400
        assert naive.json()["error"]["code"] == "INVALID_ARGUMENT"
        assert ok.status_code == 200
        data = ok.json()["data"]
        assert data["counts"]["accepted"] == 1
        assert data["rates"]["acceptance"] is not None

    asyncio.run(run())


def test_feedback_summary_scoped_per_subject_and_leak_free() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        params = {
            "window_start": NOW.isoformat(),
            "window_end": NOW.replace(hour=13).isoformat(),
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            # user-1 records an "accepted"; user-2 records a "shown" instead.
            await client.post(
                "/v1/subjects/user-1/feedback",
                headers=AUTH,
                json=feedback_body(kind="accepted"),
            )
            await client.post(
                "/v1/subjects/user-2/feedback",
                headers=AUTH,
                json=feedback_body(kind="shown", key="s-2"),
            )
            mine = await client.get(
                "/v1/subjects/user-1/feedback/summary", headers=AUTH, params=params
            )
            other_summary = await client.get(
                "/v1/subjects/user-2/feedback/summary", headers=AUTH, params=params
            )
        assert mine.status_code == 200
        assert mine.json()["data"]["counts"]["accepted"] == 1
        assert mine.json()["data"]["counts"]["shown"] == 0
        # user-2 must see only its own fact, never user-1's accepted feedback.
        assert other_summary.json()["data"]["counts"]["accepted"] == 0
        assert other_summary.json()["data"]["counts"]["shown"] == 1

    asyncio.run(run())


def test_feedback_summary_exposes_no_raw_properties() -> None:
    async def run() -> None:
        engine, app = make_app()
        await engine.initialize()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            await client.post(
                "/v1/subjects/user-1/feedback", headers=AUTH, json=feedback_body()
            )
            resp = await client.get(
                "/v1/subjects/user-1/feedback/summary",
                headers=AUTH,
                params={
                    "window_start": NOW.isoformat(),
                    "window_end": NOW.replace(hour=13).isoformat(),
                },
            )
        body = resp.text
        assert "app-ui" not in body
        assert "properties" not in resp.json()["data"]
        assert set(resp.json()["data"]) == {
            "subject",
            "window_start",
            "window_end",
            "counts",
            "exposures",
            "shown",
            "schema_versions",
            "ignored_unknown_schema",
            "corrupt_events",
            "rates",
        }

    asyncio.run(run())
