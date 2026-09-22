"""跨入口一致的 scope 与 as_of 契约（Step 3.2）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import pytest

from personalization_core.application.context_service import ContextService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.enums import (
    EvidenceSourceType,
    MemoryKind,
    MemoryScope,
    Polarity,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import MemoryRecord, create_explicit_memory
from personalization_core.ports.full_text_search import FullTextIndex, TextDocument
from personalization_core.ports.repositories import SubjectRepository
from personalization_core.ports.unit_of_work import UnitOfWork
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.contract, pytest.mark.asyncio]

NOW = datetime(2026, 9, 19, tzinfo=UTC)
REQUESTED = SubjectRef(
    tenant_id=TenantId("tenant-a"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)
OTHER = SubjectRef(
    tenant_id=TenantId("tenant-b"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)
SECRET_EVIDENCE = UUID(int=777)


def fixture_evidence(index: int) -> UUID:
    return UUID(int=777 + index)


def memory(
    subject: SubjectRef,
    number: int,
    *,
    content: str = "prefers Python",
    kind: MemoryKind = MemoryKind.PREFERENCE,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    valid_from: datetime | None = None,
    updated_at: datetime = NOW,
) -> MemoryRecord:
    return create_explicit_memory(
        subject=subject,
        key=f"memory.{number}",
        kind=kind,
        content=content,
        polarity=Polarity.POSITIVE,
        scope=scope,
        scope_value=scope_value,
        valid_from=valid_from,
        now=updated_at,
        memory_id=UUID(int=number),
    )


async def seed(factory: InMemoryUnitOfWorkFactory) -> None:
    async with factory() as uow:
        for index, subject in enumerate((REQUESTED, OTHER), start=1):
            await uow.subjects.add(
                _subject(subject, index),
            )
            await uow.evidence.add(
                subject,
                Evidence(
                    id=fixture_evidence(index),
                    subject=subject,
                    source_type=EvidenceSourceType.EVENT,
                    source_ref=f"fixture:{index}",
                    event_id=None,
                    excerpt="excerpt",
                    metadata={},
                    occurred_at=NOW,
                    created_at=NOW,
                ),
            )
        for number in (1, 2, 3):
            await uow.memories.add(REQUESTED, memory(REQUESTED, number))
        await uow.memories.bind_evidence(REQUESTED, UUID(int=1), fixture_evidence(1))
        await uow.memories.add(OTHER, memory(OTHER, 10))
        await uow.memories.add(OTHER, memory(OTHER, 11, content="foreign only"))
        await uow.commit()


def _subject(ref: SubjectRef, number: int) -> Any:
    from personalization_core.domain.subjects import Subject

    return Subject(
        id=UUID(int=8000 + number),
        ref=ref,
        metadata={},
        created_at=NOW,
        updated_at=NOW,
        deleted_at=None,
    )


class ForeignSubjectIndex(FullTextIndex):
    """An index that happily returns another subject's ids (stale or poisoned)."""

    name = "foreign-index"
    index_version = "foreign-1"

    def __init__(self, foreign_id: UUID) -> None:
        self.foreign_id = foreign_id
        self._documents: list[TextDocument] = []

    async def upsert(self, documents: Sequence[TextDocument]) -> None:
        self._documents.extend(documents)

    async def search(self, subject: SubjectRef, query: str, limit: int) -> list[Any]:
        from personalization_core.ports.full_text_search import TextSearchHit

        return [
            TextSearchHit(id=self.foreign_id, score=1.0, matched_terms=[query]),
            *[
                TextSearchHit(id=document.id, score=0.5, matched_terms=[query])
                for document in self._documents
                if document.subject == subject
            ],
        ][:limit]

    async def delete_subject(self, subject: SubjectRef) -> None:
        self._documents = [
            document for document in self._documents if document.subject != subject
        ]


class _RecordingRepository:
    def __init__(self, target: object, expected: SubjectRef, calls: list[str]) -> None:
        self._target = target
        self._expected = expected
        self._calls = calls

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._target, name)
        if not callable(attribute):
            return attribute
        method = cast("Callable[..., Awaitable[Any]]", attribute)

        async def invoke(*args: Any, **kwargs: Any) -> Any:
            if args and isinstance(args[0], SubjectRef):
                assert args[0] == self._expected, (
                    f"{name} escaped the requested subject scope"
                )
                self._calls.append(f"{type(self._target).__name__}.{name}")
            return await method(*args, **kwargs)

        return invoke


class _RecordingUnitOfWork:
    def __init__(
        self, inner: UnitOfWork, expected: SubjectRef, calls: list[str]
    ) -> None:
        self._inner = inner
        self._calls = calls
        self._expected = expected
        self._wrapped: dict[str, _RecordingRepository] = {}

    def _repo(self, attribute: str) -> _RecordingRepository:
        if attribute not in self._wrapped:
            self._wrapped[attribute] = _RecordingRepository(
                getattr(self._inner, attribute), self._expected, self._calls
            )
        return self._wrapped[attribute]

    @property
    def subjects(self) -> SubjectRepository:  # type: ignore[valid-type]
        return self._repo("subjects")  # type: ignore[return-value]

    @property
    def memories(self) -> Any:
        return self._repo("memories")

    @property
    def features(self) -> Any:
        return self._repo("features")

    @property
    def profiles(self) -> Any:
        return self._repo("profiles")

    @property
    def evidence(self) -> Any:
        return self._repo("evidence")

    async def __aenter__(self) -> _RecordingUnitOfWork:
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._inner.__aexit__(*exc)

    async def commit(self) -> None:
        await self._inner.commit()

    async def rollback(self) -> None:
        await self._inner.rollback()


def recording_factory(inner: InMemoryUnitOfWorkFactory, calls: list[str]) -> Any:
    def build() -> _RecordingUnitOfWork:
        return _RecordingUnitOfWork(inner(), REQUESTED, calls)

    return build


async def test_foreign_index_hits_are_dropped_without_revealing_anything() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    service = ContextService(
        factory, clock, subjects, full_text_index=ForeignSubjectIndex(UUID(int=10))
    )
    bundle = await service.resolve_context(
        ContextRequest(subject=REQUESTED, query="python")
    )
    serialized = bundle.model_dump_json()
    assert "foreign only" not in serialized
    assert UUID(int=10) not in {hit.memory.id for hit in bundle.memories}
    assert UUID(int=11) not in {hit.memory.id for hit in bundle.memories}
    assert {hit.memory.id for hit in bundle.memories} <= {
        UUID(int=1),
        UUID(int=2),
        UUID(int=3),
    }
    assert fixture_evidence(2) not in set(bundle.evidence_ids)


async def test_every_repository_read_stays_inside_the_requested_subject_scope() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    calls: list[str] = []
    clock = FakeClock(NOW)
    service = ContextService(
        recording_factory(factory, calls), clock, SubjectService(factory, clock)
    )
    bundle = await service.resolve_context(ContextRequest(subject=REQUESTED))
    assert {hit.memory.id for hit in bundle.memories} == {
        UUID(int=1),
        UUID(int=2),
        UUID(int=3),
    }
    assert any(call.endswith("MemoryRepository.list") for call in calls)
    assert any(call.endswith("MemoryRepository.list_evidence_ids") for call in calls)
    assert any(call.endswith("FeatureRepository.list_states") for call in calls)
    assert any(call.endswith("ProfileRepository.get_latest") for call in calls)


async def test_as_of_is_resolved_once_and_drives_memory_conflict_and_interest_cutoffs() -> (
    None
):
    factory = InMemoryUnitOfWorkFactory()
    async with factory() as uow:
        await uow.subjects.add(_subject(REQUESTED, 1))
        await uow.memories.add(
            REQUESTED, memory(REQUESTED, 1, valid_from=NOW + timedelta(days=1))
        )
        await uow.memories.add(
            REQUESTED, memory(REQUESTED, 2, kind=MemoryKind.CONSTRAINT)
        )
        await uow.commit()
    clock = FakeClock(NOW)
    service = ContextService(factory, clock, SubjectService(factory, clock))
    before = await service.resolve_context(
        ContextRequest(subject=REQUESTED, as_of=NOW + timedelta(days=2))
    )
    assert {hit.memory.id for hit in before.memories} == {UUID(int=1)}
    assert [item.id for item in before.hard_constraints] == [UUID(int=2)]
    assert before.metadata is not None
    assert before.metadata.as_of == NOW + timedelta(days=2)
    at_boundary = await service.resolve_context(ContextRequest(subject=REQUESTED))
    assert at_boundary.memories == []
    assert [item.id for item in at_boundary.hard_constraints] == [UUID(int=2)]


async def test_scope_selectors_also_gate_memory_backed_profile_sections() -> None:
    from personalization_core.application.dto import ProfileRefreshOptions
    from personalization_core.application.profile_service import ProfileService
    from personalization_core.domain.memory import PreferenceTarget

    factory = InMemoryUnitOfWorkFactory()
    async with factory() as uow:
        await uow.subjects.add(_subject(REQUESTED, 1))
        await uow.evidence.add(
            REQUESTED,
            Evidence(
                id=SECRET_EVIDENCE,
                subject=REQUESTED,
                source_type=EvidenceSourceType.EVENT,
                source_ref="fixture",
                event_id=None,
                excerpt="excerpt",
                metadata={},
                occurred_at=NOW,
                created_at=NOW,
            ),
        )
        topic_python = create_explicit_memory(
            subject=REQUESTED,
            key="topic.python",
            kind=MemoryKind.PREFERENCE,
            content="prefers Python",
            target=PreferenceTarget(dimension="topic", value_key="python"),
            polarity=Polarity.POSITIVE,
            scope=MemoryScope.TOPIC,
            scope_value="python",
            now=NOW,
            memory_id=UUID(int=1),
        )
        topic_news = topic_python.model_copy(
            update={
                "id": UUID(int=2),
                "key": "topic.news",
                "scope_value": "news",
                "content": "prefers news",
                "target": PreferenceTarget(dimension="topic", value_key="news"),
            }
        )
        await uow.memories.add(REQUESTED, topic_python)
        await uow.memories.add(REQUESTED, topic_news)
        await uow.memories.bind_evidence(REQUESTED, UUID(int=1), SECRET_EVIDENCE)
        await uow.memories.bind_evidence(REQUESTED, UUID(int=2), SECRET_EVIDENCE)
        await uow.commit()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    await ProfileService(factory, clock, subjects).refresh_profile(
        REQUESTED, ProfileRefreshOptions(topic="python")
    )
    service = ContextService(factory, clock, subjects)

    python = await service.resolve_context(
        ContextRequest(subject=REQUESTED, topic="python")
    )
    assert [item.value_key for item in python.explicit_preferences] == ["python"]
    assert {hit.memory.id for hit in python.memories} == {UUID(int=1)}

    news = await service.resolve_context(
        ContextRequest(subject=REQUESTED, topic="news")
    )
    # The "news" Memory is now the visible one, but no Profile preference was ever
    # resolved for it, so no preference may be invented for this selector.
    assert news.explicit_preferences == []
    assert {hit.memory.id for hit in news.memories} == {UUID(int=2)}

    untargeted = await service.resolve_context(ContextRequest(subject=REQUESTED))
    assert untargeted.explicit_preferences == []
    assert untargeted.memories == []
