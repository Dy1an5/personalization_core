from collections.abc import Mapping
from datetime import UTC, datetime

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.errors import (
    EntityNotFoundError,
    IdempotencyConflictError,
    InvalidArgumentError,
    SubjectDeletedError,
    TenantScopeViolationError,
)
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.sdk import PersonalizationEngine
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, 10, tzinfo=UTC)


def event_body(
    key: str,
    *,
    event_type: str = "content.viewed",
    entity: Mapping[str, object] | None = None,
) -> dict[str, object]:
    return {
        "event": {
            "event_type": event_type,
            "source": "error-contract",
            "idempotency_key": key,
            "occurred_at": NOW.isoformat(),
            "schema_version": "1",
            "entity": entity,
        }
    }


def headers(*, key: str | None = None) -> dict[str, str]:
    result = {"Authorization": "Bearer token"}
    if key is not None:
        result["Idempotency-Key"] = key
    return result


def subject_ref() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("default"),
        subject_id=SubjectId("user-1"),
    )


def input_value(
    key: str = "event-1", event_type: str = "content.viewed"
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type=event_type,
            source="error-contract",
            idempotency_key=key,
            occurred_at=NOW,
            schema_version="1",
        )
    )


def test_application_errors_expose_stable_codes() -> None:
    assert InvalidArgumentError("bad").code.value == "INVALID_ARGUMENT"
    assert EntityNotFoundError("missing").code.value == "ENTITY_NOT_FOUND"
    assert TenantScopeViolationError("scope").code.value == "TENANT_SCOPE_VIOLATION"
    assert IdempotencyConflictError("conflict").code.value == "IDEMPOTENCY_CONFLICT"
    assert SubjectDeletedError("deleted").code.value == "SUBJECT_DELETED"


@pytest.mark.asyncio
async def test_http_replay_conflict_scope_entity_and_deleted_subject_errors() -> None:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory()
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    await engine.initialize()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        invalid = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(),
            json=event_body("missing-header"),
        )
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "INVALID_ARGUMENT"

        missing_entity = {
            "subject": {
                "tenant_id": "tenant-a",
                "namespace": "default",
                "subject_id": "user-1",
            },
            "entity_type": "content",
            "external_id": "missing",
        }
        missing = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(key="missing-entity"),
            json=event_body("missing-entity", entity=missing_entity),
        )
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "ENTITY_NOT_FOUND"
        assert "tenant-a" not in missing.text

        created = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(key="same-event"),
            json=event_body("same-event"),
        )
        replay = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(key="same-event"),
            json=event_body("same-event"),
        )
        conflict = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(key="same-event"),
            json=event_body("same-event", event_type="content.liked"),
        )
        assert created.status_code == 201
        assert replay.status_code == 200
        assert replay.json()["data"]["status"] == "replayed"
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        cross_scope_entity = {
            "subject": {
                "tenant_id": "tenant-b",
                "namespace": "default",
                "subject_id": "user-1",
            },
            "entity_type": "content",
            "external_id": "content-1",
        }
        cross_scope = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(key="cross-scope"),
            json=event_body("cross-scope", entity=cross_scope_entity),
        )
        assert cross_scope.status_code == 403
        assert cross_scope.json()["error"]["code"] == "TENANT_SCOPE_VIOLATION"
        assert "tenant-b" not in cross_scope.text

        deleted = await client.delete("/v1/subjects/user-1", headers=headers())
        after_delete = await client.post(
            "/v1/subjects/user-1/events",
            headers=headers(key="after-delete"),
            json=event_body("after-delete"),
        )
        assert deleted.status_code == 200
        assert after_delete.status_code == 410
        assert after_delete.json()["error"]["code"] == "SUBJECT_DELETED"

    await engine.close()
