import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.sdk import PersonalizationEngine
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract


def _app() -> tuple[PersonalizationEngine, FastAPI]:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    return engine, app


def _body(key: str = "event-1", *, topic: str = "python") -> dict[str, object]:
    return {
        "event": {
            "event_type": "content.viewed",
            "source": "contract",
            "idempotency_key": key,
            "occurred_at": "2026-09-22T00:00:00Z",
            "schema_version": "1",
            "properties": {"topic": topic},
        },
        "evidence": {
            "source_type": "event",
            "source_ref": "contract:event-1",
            "excerpt": "generic event",
            "occurred_at": "2026-09-22T00:00:00Z",
        },
    }


def test_minimal_event_replay_conflict_and_context_contract() -> None:
    asyncio.run(_test_minimal_event_replay_conflict_and_context_contract())


async def _test_minimal_event_replay_conflict_and_context_contract() -> None:
    _engine, app = _app()
    headers = {"Authorization": "Bearer token", "X-Namespace": "demo"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        first = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={**headers, "Idempotency-Key": "event-1"},
                json=_body(),
            ),
            timeout=5,
        )
        replay = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={**headers, "Idempotency-Key": "event-1"},
                json=_body(),
            ),
            timeout=5,
        )
        conflict = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={**headers, "Idempotency-Key": "event-1"},
                json=_body(topic="different"),
            ),
            timeout=5,
        )
        context = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/context:resolve",
                headers=headers,
                json={"query": "python"},
            ),
            timeout=5,
        )

    assert first.status_code == 201
    assert first.json()["data"]["status"] == "created"
    assert replay.status_code == 200
    assert replay.json()["data"]["status"] == "replayed"
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    assert context.status_code == 200
    assert context.json()["data"]["subject"]["namespace"] == "demo"


def test_header_body_scope_and_validation_errors_are_structured() -> None:
    asyncio.run(_test_header_body_scope_and_validation_errors_are_structured())


async def _test_header_body_scope_and_validation_errors_are_structured() -> None:
    _engine, app = _app()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        mismatch = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={
                    "Authorization": "Bearer token",
                    "Idempotency-Key": "header",
                },
                json=_body(),
            ),
            timeout=5,
        )
        cross_tenant = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={
                    "Authorization": "Bearer token",
                    "X-Tenant-Id": "tenant-b",
                    "Idempotency-Key": "event-2",
                },
                json=_body("event-2"),
            ),
            timeout=5,
        )
        malformed = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={
                    "Authorization": "Bearer token",
                    "Idempotency-Key": "event-3",
                },
                json={"event": {"event_type": ""}},
            ),
            timeout=5,
        )

    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["code"] == "INVALID_ARGUMENT"
    assert cross_tenant.status_code == 403
    assert cross_tenant.json()["error"]["code"] == "TENANT_SCOPE_VIOLATION"
    assert malformed.status_code == 400
    assert malformed.json()["error"]["code"] == "INVALID_ARGUMENT"
