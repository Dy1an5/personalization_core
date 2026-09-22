from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.api.models import EventRequest
from personalization_core.application.dto import (
    EventIngestionInput,
    EventIngestionStatus,
)
from personalization_core.application.event_service import EventService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.entities import EntityCreate
from personalization_core.domain.enums import EvidenceSourceType, Polarity
from personalization_core.domain.errors import (
    EntityNotFoundError,
    IdempotencyConflictError,
    TenantScopeViolationError,
)
from personalization_core.domain.events import EventCreate
from personalization_core.domain.evidence import EvidenceCreate
from personalization_core.domain.identifiers import (
    EntityRef,
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, 10, tzinfo=UTC)


def subject_ref(
    *,
    tenant_id: str = "tenant-a",
    namespace: str = "app-a",
    subject_id: str = "user-1",
) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant_id),
        namespace=Namespace(namespace),
        subject_id=SubjectId(subject_id),
    )


def event_input(
    *,
    key: str = "event-1",
    event_type: str = "content.viewed",
    entity: EntityRef | None = None,
    evidence: EvidenceCreate | None = None,
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type=event_type,
            entity=entity,
            source="extensions-contract",
            idempotency_key=key,
            occurred_at=NOW,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": "rag"},
        ),
        evidence=evidence,
    )


def make_service() -> tuple[EventService, InMemoryUnitOfWorkFactory]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    return EventService(factory, clock, SubjectService(factory, clock)), factory


@pytest.mark.asyncio
async def test_event_without_entity_gets_one_default_evidence() -> None:
    service, factory = make_service()
    subject = subject_ref()

    result = await service.ingest_event(subject, event_input())

    assert result.status is EventIngestionStatus.CREATED
    assert result.event.entity is None
    assert result.evidence is not None
    assert result.evidence.source_type is EvidenceSourceType.EVENT
    assert result.evidence.event_id == result.event.id
    assert len(factory.store.events) == 1
    assert len(factory.store.evidence) == 1


@pytest.mark.asyncio
async def test_event_can_reference_upserted_entity_and_explicit_evidence() -> None:
    service, factory = make_service()
    subject = subject_ref()
    entity = await service.upsert_entity(
        subject,
        EntityCreate(
            entity_type="content",
            external_id="content-1",
            attributes={},
            content_text=None,
            schema_version="1",
        ),
    )
    ref = EntityRef(
        subject=subject,
        entity_type=entity.entity_type,
        external_id=entity.external_id,
    )
    evidence = EvidenceCreate(
        source_type=EvidenceSourceType.IMPORT,
        source_ref="import:content-1",
        event_id=UUID(int=999),
        metadata={},
        excerpt="x" * 2_000,
        occurred_at=NOW,
    )

    result = await service.ingest_event(
        subject,
        event_input(entity=ref, evidence=evidence),
    )

    assert result.event.entity == ref
    assert result.evidence is not None
    assert result.evidence.source_type is EvidenceSourceType.IMPORT
    assert result.evidence.source_ref == "import:content-1"
    assert result.evidence.event_id == result.event.id
    assert result.evidence.subject == subject
    assert len(factory.store.entities) == 1
    assert len(factory.store.evidence) == 1


@pytest.mark.asyncio
async def test_replaying_extended_event_is_stable_and_does_not_duplicate_evidence() -> (
    None
):
    service, factory = make_service()
    subject = subject_ref()
    evidence = EvidenceCreate(
        source_type=EvidenceSourceType.USER,
        source_ref="user:confirmation-1",
        metadata={"confirmed": True},
        occurred_at=NOW,
    )

    created = await service.ingest_event(
        subject,
        event_input(evidence=evidence),
    )
    replayed = await service.ingest_event(
        subject,
        event_input(evidence=evidence),
    )

    assert replayed.status is EventIngestionStatus.REPLAYED
    assert replayed.event == created.event
    assert replayed.evidence == created.evidence
    assert len(factory.store.events) == 1
    assert len(factory.store.evidence) == 1

    with pytest.raises(IdempotencyConflictError):
        await service.ingest_event(
            subject,
            event_input(event_type="content.liked", evidence=evidence),
        )
    assert len(factory.store.events) == 1
    assert len(factory.store.evidence) == 1


@pytest.mark.asyncio
async def test_missing_and_cross_scope_entities_are_rejected() -> None:
    service, _ = make_service()
    subject = subject_ref()
    missing = EntityRef(
        subject=subject,
        entity_type="content",
        external_id="missing",
    )
    with pytest.raises(EntityNotFoundError):
        await service.ingest_event(subject, event_input(entity=missing))

    cross_scope = EntityRef(
        subject=subject_ref(tenant_id="tenant-b"),
        entity_type="content",
        external_id="content-1",
    )
    with pytest.raises(TenantScopeViolationError):
        await service.ingest_event(subject, event_input(entity=cross_scope))


def test_entity_and_evidence_boundary_validation_is_explicit() -> None:
    with pytest.raises(ValidationError):
        EntityCreate(
            entity_type=" ",
            external_id="content-1",
            schema_version="1",
        )
    with pytest.raises(ValidationError):
        EvidenceCreate(
            source_type=EvidenceSourceType.IMPORT,
            source_ref=" ",
            occurred_at=NOW,
        )
    with pytest.raises(ValidationError):
        EvidenceCreate(
            source_type=EvidenceSourceType.IMPORT,
            source_ref="import:1",
            occurred_at=datetime(2026, 9, 22, 10),
        )
    with pytest.raises(ValidationError):
        EvidenceCreate(
            source_type=EvidenceSourceType.IMPORT,
            source_ref="import:1",
            excerpt="x" * 2_001,
            occurred_at=NOW,
        )


def test_http_event_request_uses_the_same_domain_extension_models() -> None:
    request = EventRequest.model_validate(
        {
            "event": event_input().event.model_dump(mode="json"),
            "evidence": EvidenceCreate(
                source_type=EvidenceSourceType.IMPORT,
                source_ref="import:1",
                occurred_at=NOW,
            ).model_dump(mode="json"),
        }
    )

    converted = request.to_domain()

    assert isinstance(converted, EventIngestionInput)
    assert converted.event == event_input().event
    assert converted.evidence is not None
    assert converted.evidence.source_ref == "import:1"
