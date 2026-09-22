import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application import (
    InputMappingConfig,
    InputMappingRule,
    InputValueType,
    ScopeBinding,
    ScopeSource,
    SubjectScopeMapping,
    map_input,
)
from personalization_core.application.dto import (
    BatchMode,
    EventIngestionInput,
    EventIngestionStatus,
)
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.entities import EntityCreate
from personalization_core.domain.enums import EvidenceSourceType, Polarity
from personalization_core.domain.errors import IdempotencyConflictError
from personalization_core.domain.events import EventCreate
from personalization_core.domain.evidence import EvidenceCreate
from personalization_core.domain.identifiers import (
    EntityRef,
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.sdk import PersonalizationEngine
from tests.fixtures.fakes import FakeClock, FakeHttpCall
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.e2e

NOW = datetime(2026, 9, 22, 12, tzinfo=UTC)


def _subject(subject_id: str = "user-1", tenant: str = "tenant-a") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace("demo"),
        subject_id=SubjectId(subject_id),
    )


def _event(
    key: str = "matrix-1",
    *,
    topic: str = "python",
    entity: EntityRef | None = None,
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="content.viewed",
            entity=entity,
            source="matrix",
            idempotency_key=key,
            occurred_at=NOW,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": topic},
        ),
        evidence=EvidenceCreate(
            source_type=EvidenceSourceType.EVENT,
            source_ref=f"matrix:{key}",
            excerpt="matrix event",
            occurred_at=NOW,
        ),
    )


async def _embedded_matrix() -> None:
    factory = InMemoryUnitOfWorkFactory()
    engine = PersonalizationEngine.from_components(
        uow_factory=factory,
        clock=FakeClock(NOW),
    )
    subject = _subject()
    created = await engine.events.ingest_event(subject, _event())
    replayed = await engine.events.ingest_event(subject, _event())
    assert created.status is EventIngestionStatus.CREATED
    assert replayed.status is EventIngestionStatus.REPLAYED
    with pytest.raises(IdempotencyConflictError):
        await engine.events.ingest_event(subject, _event(topic="different"))

    other_scope = await engine.events.ingest_event(
        _subject(tenant="tenant-b"), _event()
    )
    assert other_scope.status is EventIngestionStatus.CREATED
    await engine.events.ingest_batch(
        subject,
        [_event("matrix-batch")],
        mode=BatchMode.ATOMIC,
    )
    await engine.events.upsert_entity(
        subject,
        EntityCreate(
            entity_type="article",
            external_id="article-1",
            schema_version="1",
        ),
    )
    entity_ref = EntityRef(
        subject=subject,
        entity_type="article",
        external_id="article-1",
    )
    entity_event = await engine.events.ingest_event(
        subject, _event("matrix-entity", entity=entity_ref)
    )
    context = await engine.context.resolve(
        ContextRequest(subject=subject, query="python")
    )
    await engine.close()
    assert entity_event.status is EventIngestionStatus.CREATED
    assert context.subject == subject
    assert len(factory.store.evidence) >= 2


async def _http_matrix() -> None:
    engine = PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory(),
        clock=FakeClock(NOW),
    )
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token": "tenant-a"}),
        initialize_engine=False,
    )
    calls: list[FakeHttpCall] = []
    headers = {"Authorization": "Bearer token", "X-Namespace": "demo"}
    body = {
        "event": {
            "event_type": "content.viewed",
            "source": "matrix",
            "idempotency_key": "matrix-http",
            "occurred_at": NOW.isoformat(),
            "schema_version": "1",
            "properties": {"topic": "python"},
        },
        "evidence": {
            "source_type": "event",
            "source_ref": "matrix:http",
            "occurred_at": NOW.isoformat(),
        },
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:

        async def post(
            path: str, *, request_headers: dict[str, str], json: object
        ) -> httpx.Response:
            calls.append(FakeHttpCall("POST", path, request_headers))
            return await asyncio.wait_for(
                client.post(path, headers=request_headers, json=json), timeout=5
            )

        first = await post(
            "/v1/subjects/user-1/events",
            request_headers={**headers, "Idempotency-Key": "matrix-http"},
            json=body,
        )
        replay = await post(
            "/v1/subjects/user-1/events",
            request_headers={**headers, "Idempotency-Key": "matrix-http"},
            json=body,
        )
        conflict_body = {
            **body,
            "event": {**body["event"], "properties": {"topic": "other"}},
        }
        conflict = await post(
            "/v1/subjects/user-1/events",
            request_headers={**headers, "Idempotency-Key": "matrix-http"},
            json=conflict_body,
        )
        context = await post(
            "/v1/subjects/user-1/context:resolve",
            request_headers=headers,
            json={"query": "python"},
        )
    assert first.status_code == 201
    assert replay.status_code == 200
    assert conflict.status_code == 409
    assert context.status_code == 200
    assert all(call.headers["X-Namespace"] == "demo" for call in calls)


def test_embedded_and_http_matrix_have_consistent_core_semantics() -> None:
    asyncio.run(_embedded_matrix())
    asyncio.run(_http_matrix())


def test_mapper_chain_produces_input_only_and_no_derived_preference() -> None:
    config = InputMappingConfig(
        name="matrix",
        version="1",
        scope=SubjectScopeMapping(
            tenant_id=ScopeBinding(source=ScopeSource.CALLER),
            namespace=ScopeBinding(source=ScopeSource.CALLER),
            subject_id=ScopeBinding(source=ScopeSource.CALLER),
        ),
        fields=(
            InputMappingRule(target="event.event_type", constant="content.viewed"),
            InputMappingRule(target="event.source", constant="matrix"),
            InputMappingRule(target="event.idempotency_key", path="id", required=True),
            InputMappingRule(
                target="event.occurred_at",
                path="occurred_at",
                required=True,
                value_type=InputValueType.DATETIME,
            ),
            InputMappingRule(target="event.schema_version", constant="1"),
        ),
    )
    result = map_input(
        _subject(),
        {"id": "mapped-1", "occurred_at": NOW.isoformat()},
        config,
    )
    assert result.event.idempotency_key == "mapped-1"
    assert result.event.properties == {}
    assert not hasattr(result, "preference")
