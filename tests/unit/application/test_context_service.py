from datetime import UTC, datetime, timedelta
from typing import cast
from uuid import UUID

import pytest

from personalization_core.application.context_service import ContextService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import ContextRequest, ContextSource
from personalization_core.domain.enums import (
    EvidenceSourceType,
    MemoryKind,
    MemoryScope,
    Polarity,
)
from personalization_core.domain.errors import ProviderInvalidResponseError
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import (
    MemoryRecord,
    PreferenceTarget,
    create_explicit_memory,
)
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.infrastructure.indexes.null_index import NullVectorIndex
from personalization_core.ports.audit_sink import AuditEvent
from personalization_core.ports.embedder import Embedder
from tests.contract.repositories.suite import make_subject
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]
NOW = datetime(2026, 9, 19, tzinfo=UTC)


def subject_ref(name: str = "user") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant"),
        namespace=Namespace("default"),
        subject_id=SubjectId(name),
    )


def make_memory(
    subject: SubjectRef,
    number: int,
    *,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    content: str = "prefers Python",
    valid_until: datetime | None = None,
):
    return create_explicit_memory(
        subject=subject,
        key=f"memory.{number}",
        kind=kind,
        content=content,
        polarity=Polarity.POSITIVE,
        scope=scope,
        scope_value=scope_value,
        valid_until=valid_until,
        now=NOW,
        memory_id=UUID(int=number),
    )


async def seed_subject(factory: InMemoryUnitOfWorkFactory, subject: SubjectRef) -> None:
    async with factory() as uow:
        await uow.subjects.add(make_subject(subject))
        await uow.commit()


async def seed_memory(factory: InMemoryUnitOfWorkFactory, memory: MemoryRecord) -> None:
    async with factory() as uow:
        await uow.memories.add(memory.subject, memory)
        await uow.commit()


class AuditRecorder:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def emit(self, event: AuditEvent) -> None:
        self.events.append(event)


class InvalidEmbedder:
    name = "invalid"
    model = "invalid"

    def __init__(self, value: object) -> None:
        self.value = value

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return []

    async def embed_query(self, text: str) -> list[float]:
        return cast(list[float], self.value)


@pytest.mark.parametrize(
    "value", [None, [], ["not-a-number"], [float("nan")], [float("inf")]]
)
async def test_invalid_query_embedding_maps_to_provider_error(value: object) -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    service = ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        embedder=cast(Embedder, InvalidEmbedder(value)),
        vector_index=NullVectorIndex(),
    )
    with pytest.raises(ProviderInvalidResponseError):
        await service.resolve_context(ContextRequest(subject=subject, query="python"))


async def test_context_filters_scope_and_time_and_keeps_hard_constraint_under_budget():
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    await seed_memory(
        factory,
        make_memory(
            subject,
            1,
            kind=MemoryKind.CONSTRAINT,
            content="Never reveal secrets",
        ),
    )
    await seed_memory(
        factory,
        make_memory(
            subject,
            2,
            content="prefers Python",
            scope=MemoryScope.TOPIC,
            scope_value="python",
        ),
    )
    await seed_memory(
        factory,
        make_memory(
            subject,
            3,
            content="expired",
            valid_until=NOW - timedelta(seconds=1),
        ),
    )
    await seed_memory(
        factory,
        make_memory(
            subject,
            4,
            content="wrong scope",
            scope=MemoryScope.TOPIC,
            scope_value="news",
        ),
    )
    audit = AuditRecorder()
    service = ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        full_text_index=SimpleFullTextIndex(),
        audit_sink=audit,
    )

    bundle = await service.resolve_context(
        ContextRequest(subject=subject, query="python", topic="python", token_budget=1)
    )
    assert [memory.id for memory in bundle.hard_constraints] == [UUID(int=1)]
    assert bundle.memories == []
    assert bundle.truncated
    assert bundle.query_hash != "python"
    assert "python" not in str(audit.events[0].metadata)


async def test_context_without_query_returns_structured_memories() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    await seed_memory(factory, make_memory(subject, 10))
    service = ContextService(factory, clock, SubjectService(factory, clock))
    bundle = await service.resolve_context(ContextRequest(subject=subject))
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=10)]
    assert bundle.memories[0].sources == [ContextSource.STRUCTURED]


async def test_query_does_not_return_unmatched_ordinary_memories() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    await seed_memory(factory, make_memory(subject, 20, content="prefers Python"))
    await seed_memory(factory, make_memory(subject, 21, content="prefers gardening"))
    service = ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        full_text_index=SimpleFullTextIndex(),
    )
    bundle = await service.resolve_context(
        ContextRequest(subject=subject, query="python")
    )
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=20)]


async def test_explain_preference_returns_profile_sources_and_audit() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    memory = create_explicit_memory(
        subject=subject,
        key="language",
        kind=MemoryKind.PREFERENCE,
        content="prefers Python",
        target=PreferenceTarget(dimension="language", value_key="python"),
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=30),
    )
    async with factory() as uow:
        await uow.memories.add(subject, memory)
        await uow.commit()
    audit = AuditRecorder()
    service = ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        audit_sink=audit,
    )

    explanation = await service.explain_preference(subject, "language", "python")

    assert explanation.preference is None
    assert [item.id for item in explanation.memories] == [UUID(int=30)]
    assert explanation.evidence_ids == []
    assert audit.events[-1].action == "preference.explain"
    assert "content" not in audit.events[-1].metadata


async def test_v04_sections_are_returned_alongside_the_legacy_views() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    await seed_memory(
        factory,
        make_memory(
            subject,
            40,
            kind=MemoryKind.CONSTRAINT,
            content="Never reveal secrets",
        ),
    )
    await seed_memory(factory, make_memory(subject, 41, content="prefers Python"))
    async with factory() as uow:
        await uow.evidence.add(
            subject,
            Evidence(
                id=UUID(int=555),
                subject=subject,
                source_type=EvidenceSourceType.EVENT,
                source_ref="fixture",
                event_id=None,
                excerpt="fixture",
                metadata={},
                occurred_at=NOW,
                created_at=NOW,
            ),
        )
        await uow.memories.bind_evidence(subject, UUID(int=40), UUID(int=555))
        await uow.commit()

    bundle = await ContextService(
        factory, clock, SubjectService(factory, clock)
    ).resolve_context(ContextRequest(subject=subject))

    assert [memory.id for memory in bundle.hard_constraints] == [UUID(int=40)]
    assert [item.memory_id for item in bundle.structured_constraints] == [UUID(int=40)]
    assert bundle.structured_constraints[0].provenance.evidence_refs == [
        "evidence:00000000-0000-0000-0000-00000000022b"
    ]
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=41)]
    assert bundle.explicit_preferences == []
    assert bundle.inferred_preferences == []
    assert bundle.structured_interests == []
    assert bundle.metadata is None
    assert bundle.truncation is None
    assert UUID(int=555) in bundle.evidence_ids


async def test_query_retrieval_only_limits_the_memory_hits_not_the_constraint_set() -> (
    None
):
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subject = subject_ref()
    await seed_subject(factory, subject)
    await seed_memory(
        factory,
        make_memory(
            subject, 50, kind=MemoryKind.CONSTRAINT, content="Never reveal secrets"
        ),
    )
    await seed_memory(factory, make_memory(subject, 51, content="prefers gardening"))
    service = ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        full_text_index=SimpleFullTextIndex(),
    )
    bundle = await service.resolve_context(
        ContextRequest(subject=subject, query="python")
    )
    assert bundle.memories == []
    assert [memory.id for memory in bundle.hard_constraints] == [UUID(int=50)]
    # Without a bound Evidence row the compact view is omitted rather than given a
    # fabricated evidence reference; the mandatory raw constraint still survives.
    assert bundle.structured_constraints == []
