import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.sdk import PersonalizationEngine
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.integration


def test_http_minimal_event_uses_application_service_and_returns_envelope() -> None:
    asyncio.run(
        _test_http_minimal_event_uses_application_service_and_returns_envelope()
    )


async def _test_http_minimal_event_uses_application_service_and_returns_envelope() -> (
    None
):
    _engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=_engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    body = {
        "event": {
            "event_type": "content.viewed",
            "source": "integration",
            "idempotency_key": "http-1",
            "occurred_at": "2026-09-22T00:00:00Z",
            "schema_version": "1",
        }
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await asyncio.wait_for(
            client.post(
                "/v1/subjects/user-1/events",
                headers={
                    "Authorization": "Bearer token",
                    "X-Namespace": "demo",
                    "Idempotency-Key": "http-1",
                },
                json=body,
            ),
            timeout=5,
        )
    assert response.status_code == 201
    assert response.json()["data"]["status"] == "created"
    assert response.json()["request_id"]
