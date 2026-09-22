"""用真实 v0.3 Profile/Memory/FeatureState 验证 Context 分栏映射（Step 3.1）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.context_service import ContextService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    ContextBundle,
    ContextRequest,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryKind,
    MemoryScope,
    Polarity,
    ResolutionType,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureConfidence, FeatureState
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
from personalization_core.domain.subjects import Subject
from personalization_core.infrastructure.indexes.full_text import (
    SimpleFullTextIndex,
)
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("context-mapping"),
)
EVIDENCE_A = UUID(int=401)
EVIDENCE_B = UUID(int=402)
EVIDENCE_C = UUID(int=403)


def explicit_memory(
    number: int,
    *,
    dimension: str,
    value_key: str,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    polarity: Polarity = Polarity.POSITIVE,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    valid_until: datetime | None = None,
) -> MemoryRecord:
    return create_explicit_memory(
        subject=SUBJECT,
        key=f"{dimension}.{value_key}",
        kind=kind,
        content=f"explicit {dimension}/{value_key}",
        target=PreferenceTarget(dimension=dimension, value_key=value_key),
        polarity=polarity,
        scope=scope,
        scope_value=scope_value,
        valid_until=valid_until,
        now=NOW,
        memory_id=UUID(int=number),
    )


def feature_state(
    value_key: str,
    *,
    dimension: str = "topic",
    long_term_score: float = 0.6,
    short_term_score: float = 0.3,
    status: FeatureStateStatus = FeatureStateStatus.ESTABLISHED,
    confidence: float = 0.8,
    evidence_ids: list[UUID] | None = None,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
) -> FeatureState:
    return FeatureState(
        subject=SUBJECT,
        dimension=dimension,
        value_key=value_key,
        long_term_score=long_term_score,
        short_term_score=short_term_score,
        confidence=confidence,
        confidence_factors=FeatureConfidence(
            source_reliability=0.9,
            behavior_strength=abs(long_term_score),
            evidence_sufficiency=0.6,
            temporal_freshness=1.0,
            model_confidence=confidence,
            consistency=1.0,
            overall=confidence,
        ),
        status=status,
        as_of=NOW,
        valid_from=NOW - timedelta(days=1) if valid_from is None else valid_from,
        valid_until=valid_until,
        pipeline_name="test",
        pipeline_version="1.0",
        positive_evidence_count=1 if long_term_score >= 0 else 0,
        negative_evidence_count=0 if long_term_score >= 0 else 1,
        neutral_evidence_count=0,
        first_evidence_at=NOW - timedelta(days=1),
        last_evidence_at=NOW - timedelta(hours=1),
        evidence_ids=evidence_ids or [EVIDENCE_C],
        aggregator_name="frequency",
        algorithm_version="2.0",
        updated_at=NOW - timedelta(hours=1),
    )


async def seed(
    factory: InMemoryUnitOfWorkFactory,
    *,
    memories: list[MemoryRecord] | None = None,
    states: list[FeatureState] | None = None,
    evidence_for: dict[int, UUID] | None = None,
) -> None:
    async with factory() as uow:
        await uow.subjects.add(
            Subject(
                id=UUID(int=9000),
                ref=SUBJECT,
                metadata={},
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
        )
        rows = {
            EVIDENCE_A: "memory:1",
            EVIDENCE_B: "memory:2",
            EVIDENCE_C: "feature:1",
        }
        for evidence_id, source_ref in rows.items():
            await uow.evidence.add(
                SUBJECT,
                Evidence(
                    id=evidence_id,
                    subject=SUBJECT,
                    source_type=EvidenceSourceType.EVENT,
                    source_ref=source_ref,
                    event_id=None,
                    excerpt="excerpt",
                    metadata={},
                    occurred_at=NOW,
                    created_at=NOW,
                ),
            )
        for index, memory in enumerate(memories or []):
            await uow.memories.add(SUBJECT, memory)
            reference = (evidence_for or {}).get(index, EVIDENCE_A)
            await uow.memories.bind_evidence(SUBJECT, memory.id, reference)
        for state in states or []:
            await uow.features.upsert_state(SUBJECT, state)
        await uow.commit()


async def build(factory: InMemoryUnitOfWorkFactory) -> ContextService:
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    return ContextService(factory, clock, subjects)


async def resolve(
    factory: InMemoryUnitOfWorkFactory, **kwargs: object
) -> ContextBundle:
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    await ProfileService(factory, clock, subjects).refresh_profile(SUBJECT)
    bundle = await ContextService(factory, clock, subjects).resolve_context(
        ContextRequest(subject=SUBJECT, **kwargs)  # type: ignore[arg-type]
    )
    return bundle


async def test_explicit_memory_only_preference_is_mapped_with_its_evidence() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[explicit_memory(1, dimension="language", value_key="python")],
    )
    bundle = await resolve(factory)
    explicit = bundle.explicit_preferences
    assert [(item.dimension, item.value_key) for item in explicit] == [
        ("language", "python")
    ]
    item = explicit[0]
    assert item.source.value == "explicit"
    assert item.memory_ids == [UUID(int=1)]
    assert item.resolution is ResolutionType.EXPLICIT_ONLY
    assert item.score == 1.0
    assert item.confidence == 1.0
    assert item.provenance.evidence_refs == [f"evidence:{EVIDENCE_A}"]
    assert item.provenance.source.value == "explicit"
    assert item.provenance.producer_version == "context-policy-2.0"
    assert bundle.inferred_preferences == []
    assert {hit.memory.id for hit in bundle.memories} == {UUID(int=1)}


async def test_established_behaviour_only_becomes_an_inferred_preference() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, states=[feature_state("rust", long_term_score=0.55)])
    bundle = await resolve(factory)
    inferred = bundle.inferred_preferences
    assert [(item.dimension, item.value_key) for item in inferred] == [
        ("topic", "rust")
    ]
    item = inferred[0]
    assert item.source.value == "inferred"
    assert item.memory_ids == []
    assert item.resolution is ResolutionType.BEHAVIOR_ONLY
    assert item.score == 0.55
    assert item.confidence == 0.8
    assert item.provenance.pipeline_name == "test"
    assert item.provenance.algorithm_version == "2.0"
    assert item.provenance.evidence_refs == [f"evidence:{EVIDENCE_C}"]
    assert bundle.explicit_preferences == []


async def test_candidate_signal_never_becomes_an_inferred_preference() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        states=[feature_state("golang", status=FeatureStateStatus.CANDIDATE)],
    )
    bundle = await resolve(factory)
    assert bundle.inferred_preferences == []
    assert bundle.explicit_preferences == []
    # The candidate FeatureState is still an interest source, never a preference.
    assert [state.value_key for state in bundle.long_term_interests] == ["golang"]


async def test_aligned_explicit_and_behaviour_stay_one_explicit_preference() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[explicit_memory(1, dimension="topic", value_key="python")],
        states=[feature_state("python", long_term_score=0.7, short_term_score=0.7)],
        evidence_for={0: EVIDENCE_A},
    )
    bundle = await resolve(factory)
    assert [item.value_key for item in bundle.explicit_preferences] == ["python"]
    assert bundle.explicit_preferences[0].resolution is ResolutionType.ALIGNED
    assert bundle.inferred_preferences == []
    assert bundle.explicit_preferences[0].feature_state_key is not None


async def test_explicit_override_keeps_the_conflict_on_both_sides() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            explicit_memory(
                1, dimension="topic", value_key="python", polarity=Polarity.POSITIVE
            )
        ],
        states=[feature_state("python", long_term_score=-0.75, short_term_score=-0.5)],
    )
    bundle = await resolve(factory)
    assert [item.value_key for item in bundle.explicit_preferences] == ["python"]
    assert bundle.inferred_preferences == []
    assert [conflict.memory_ids for conflict in bundle.conflicts] == [[UUID(int=1)]]
    assert len(bundle.structured_conflicts) == 1
    item = bundle.structured_conflicts[0]
    assert item.memory_polarity.value == "positive"
    assert item.behavior_polarity.value == "negative"
    assert item.behavior_score == -0.75
    assert item.memory_evidence_refs == [f"evidence:{EVIDENCE_A}"]
    assert item.behavior_evidence_refs == [f"evidence:{EVIDENCE_C}"]
    assert item.provenance.evidence_refs == sorted(
        [f"evidence:{EVIDENCE_A}", f"evidence:{EVIDENCE_C}"], key=str
    )


async def test_expired_explicit_memory_drops_its_preference() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            explicit_memory(
                1,
                dimension="topic",
                value_key="python",
                valid_until=NOW - timedelta(days=1),
            )
        ],
    )
    bundle = await resolve(factory, as_of=NOW + timedelta(days=2))
    assert bundle.explicit_preferences == []
    assert bundle.memories == []


async def test_interests_use_their_own_horizon_score_and_confidence() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        states=[
            feature_state(
                "short",
                long_term_score=0.1,
                short_term_score=0.9,
                evidence_ids=[EVIDENCE_C],
            ),
            feature_state(
                "long",
                long_term_score=0.9,
                short_term_score=0.1,
                evidence_ids=[EVIDENCE_C],
            ),
        ],
    )
    bundle = await resolve(factory, recent_limit=1, long_term_limit=1)
    assert [state.value_key for state in bundle.recent_interests] == ["short"]
    assert [state.value_key for state in bundle.long_term_interests] == ["long"]
    by_key = {item.value_key: item for item in bundle.structured_interests}
    assert by_key["short"].horizon.value == "recent"
    assert by_key["short"].horizon_score == 0.9
    assert by_key["long"].horizon.value == "long_term"
    assert by_key["long"].horizon_score == 0.9
    assert by_key["short"].aggregator_name == "frequency"
    assert by_key["short"].feature_state_key.startswith('["topic","short"')


async def test_constraints_come_only_from_valid_explicit_or_confirmed_rows() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            explicit_memory(
                1,
                dimension="safety",
                value_key="no_secrets",
                kind=MemoryKind.CONSTRAINT,
                polarity=Polarity.NEGATIVE,
            ),
            explicit_memory(
                2,
                dimension="style",
                value_key="terse",
                kind=MemoryKind.INSTRUCTION,
                scope=MemoryScope.TOPIC,
                scope_value="python",
            ),
            explicit_memory(3, dimension="topic", value_key="python"),
        ],
        evidence_for={0: EVIDENCE_A, 1: EVIDENCE_B},
    )
    bundle = await resolve(factory, topic="python")
    assert sorted(memory.id for memory in bundle.hard_constraints) == [
        UUID(int=1),
        UUID(int=2),
    ]
    assert sorted(item.memory_id for item in bundle.structured_constraints) == [
        UUID(int=1),
        UUID(int=2),
    ]
    second, first = bundle.structured_constraints
    assert first.kind is MemoryKind.CONSTRAINT
    assert first.authority.value == "explicit"
    assert first.score == -1.0
    assert first.polarity.value == "negative"
    assert first.provenance.evidence_refs == [f"evidence:{EVIDENCE_A}"]
    assert first.provenance.source.value == "constraint"
    assert second.scope is MemoryScope.TOPIC and second.scope_value == "python"
    assert first.provenance.evidence_refs == [f"evidence:{EVIDENCE_A}"]
    assert second.kind is MemoryKind.INSTRUCTION
    assert second.provenance.pipeline_version == "context-policy-2.0"
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=3)]


async def test_a_subject_without_any_profile_still_yields_interests() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, states=[feature_state("hobby")])
    clock = FakeClock(NOW)
    bundle = await ContextService(
        factory, clock, SubjectService(factory, clock)
    ).resolve_context(ContextRequest(subject=SUBJECT))
    assert bundle.explicit_preferences == []
    assert bundle.inferred_preferences == []
    assert bundle.conflicts == []
    assert [state.value_key for state in bundle.recent_interests] == ["hobby"]
    assert len(bundle.structured_interests) == 2


async def test_evidence_ids_cover_every_emitted_item_and_nothing_else() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            explicit_memory(
                1,
                dimension="safety",
                value_key="no_secrets",
                kind=MemoryKind.CONSTRAINT,
            ),
            explicit_memory(2, dimension="topic", value_key="python"),
        ],
        states=[feature_state("python", long_term_score=0.4)],
        evidence_for={0: EVIDENCE_A, 1: EVIDENCE_B},
    )
    bundle = await resolve(factory)
    declared = set(bundle.evidence_ids)
    required: set[UUID] = set()
    for item in [
        *bundle.structured_constraints,
        *bundle.explicit_preferences,
        *bundle.inferred_preferences,
        *bundle.structured_interests,
        *bundle.structured_conflicts,
    ]:
        required.update(
            UUID(str(reference).split(":", 1)[1])
            for reference in item.provenance.evidence_refs
        )
    for hit in bundle.memories:
        required.update(hit.evidence_ids)
    for state in [*bundle.recent_interests, *bundle.long_term_interests]:
        required.update(state.evidence_ids)
    assert declared == required


async def test_query_retrieval_does_not_hide_profile_sections() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            explicit_memory(1, dimension="topic", value_key="python"),
            explicit_memory(2, dimension="topic", value_key="gardening"),
        ],
        evidence_for={0: EVIDENCE_A, 1: EVIDENCE_B},
    )
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    await ProfileService(factory, clock, subjects).refresh_profile(SUBJECT)
    service = ContextService(
        factory, clock, subjects, full_text_index=SimpleFullTextIndex()
    )
    bundle = await service.resolve_context(
        ContextRequest(subject=SUBJECT, query="python")
    )
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=1)]
    assert sorted(item.value_key for item in bundle.explicit_preferences) == [
        "gardening",
        "python",
    ]
    assert [source.value for source in bundle.memories[0].sources] == [
        "full_text",
        "structured",
    ]
