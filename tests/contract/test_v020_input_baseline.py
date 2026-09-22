from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.application.dto import (
    EventIngestionInput,
    EventIngestionStatus,
)
from personalization_core.application.event_service import EventService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.entities import EntityCreate
from personalization_core.domain.enums import EvidenceSourceType, Polarity
from personalization_core.domain.errors import (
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
    key: str = "view-1",
    event_type: str = "content.viewed",
    entity: EntityRef | None = None,
    evidence: EvidenceCreate | None = None,
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type=event_type,
            entity=entity,
            source="contract-audit",
            idempotency_key=key,
            occurred_at=NOW,
            schema_version="1",
        ),
        evidence=evidence,
    )


def make_service() -> tuple[EventService, InMemoryUnitOfWorkFactory]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    return EventService(factory, clock, SubjectService(factory, clock)), factory


def test_minimal_input_required_fields_and_defaults_are_frozen() -> None:
    assert {
        name for name, field in SubjectRef.model_fields.items() if field.is_required()
    } == {"tenant_id", "namespace", "subject_id"}
    assert {
        name for name, field in EventCreate.model_fields.items() if field.is_required()
    } == {
        "event_type",
        "source",
        "idempotency_key",
        "occurred_at",
        "schema_version",
    }
    assert {
        name
        for name, field in EventIngestionInput.model_fields.items()
        if field.is_required()
    } == {"event"}

    event = event_input().event
    assert event.entity is None
    assert event.value is None
    assert event.polarity is Polarity.UNKNOWN
    assert event.properties == {}
    assert event.occurred_at == NOW


@pytest.mark.asyncio
async def test_minimal_event_creates_default_evidence() -> None:
    service, factory = make_service()
    subject = subject_ref()

    result = await service.ingest_event(subject, event_input())

    assert result.status is EventIngestionStatus.CREATED
    assert result.event.subject == subject
    assert result.evidence is not None
    assert result.evidence.subject == subject
    assert result.evidence.event_id == result.event.id
    assert result.evidence.source_type is EvidenceSourceType.EVENT
    assert len(factory.store.events) == 1
    assert len(factory.store.evidence) == 1


@pytest.mark.asyncio
async def test_optional_entity_and_explicit_evidence_are_bound_to_event_scope() -> None:
    service, _ = make_service()
    subject = subject_ref()
    entity = await service.upsert_entity(
        subject,
        EntityCreate(
            entity_type="content",
            external_id="content-1",
            attributes={"topic": "rag"},
            content_text="Retrieval augmented generation",
            schema_version="1",
        ),
    )
    entity_ref = EntityRef(
        subject=subject,
        entity_type=entity.entity_type,
        external_id=entity.external_id,
    )
    evidence = EvidenceCreate(
        source_type=EvidenceSourceType.IMPORT,
        source_ref="document:content-1",
        event_id=UUID(int=999),
        excerpt="A caller-controlled excerpt.",
        metadata={"section": "intro"},
        occurred_at=NOW,
    )

    result = await service.ingest_event(
        subject,
        event_input(entity=entity_ref, evidence=evidence),
    )

    assert result.event.entity == entity_ref
    assert result.evidence is not None
    assert result.evidence.subject == subject
    assert result.evidence.event_id == result.event.id
    assert result.evidence.source_ref == evidence.source_ref
    assert result.evidence.metadata == evidence.metadata


@pytest.mark.asyncio
async def test_replay_returns_existing_fact_and_changed_content_conflicts() -> None:
    service, factory = make_service()
    subject = subject_ref()

    created = await service.ingest_event(subject, event_input())
    replayed = await service.ingest_event(subject, event_input())

    assert replayed.status is EventIngestionStatus.REPLAYED
    assert replayed.event.id == created.event.id
    assert replayed.evidence == created.evidence
    assert len(factory.store.events) == 1
    assert len(factory.store.evidence) == 1

    with pytest.raises(IdempotencyConflictError):
        await service.ingest_event(
            subject,
            event_input(event_type="content.liked"),
        )

    assert len(factory.store.events) == 1
    assert len(factory.store.evidence) == 1


@pytest.mark.parametrize(
    "other",
    [
        subject_ref(tenant_id="tenant-b"),
        subject_ref(namespace="app-b"),
        subject_ref(subject_id="user-2"),
    ],
    ids=["tenant", "namespace", "subject"],
)
@pytest.mark.asyncio
async def test_idempotency_is_isolated_by_full_subject_ref(other: SubjectRef) -> None:
    service, factory = make_service()
    original = subject_ref()

    first = await service.ingest_event(original, event_input())
    second = await service.ingest_event(other, event_input())

    assert second.status is EventIngestionStatus.CREATED
    assert second.event.id != first.event.id
    assert len(factory.store.events) == 2


@pytest.mark.asyncio
async def test_entity_reference_cannot_cross_subject_scope() -> None:
    service, _ = make_service()
    subject = subject_ref()
    cross_scope_ref = EntityRef(
        subject=subject_ref(tenant_id="tenant-b"),
        entity_type="content",
        external_id="content-1",
    )

    with pytest.raises(TenantScopeViolationError):
        await service.ingest_event(subject, event_input(entity=cross_scope_ref))
