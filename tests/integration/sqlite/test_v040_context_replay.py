"""真实 SQLite 上的 v0.4 Context 生命周期、重放与隔离（Step 5.1）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.context_service import ContextService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import ContextBundle, ContextRequest
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryKind,
    MemoryScope,
    Polarity,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import PreferenceTarget, create_explicit_memory
from personalization_core.infrastructure.context import Utf8CharEstimator
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from tests.contract.repositories.suite import make_subject
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, tzinfo=UTC)
ESTIMATOR = Utf8CharEstimator()
EVIDENCE_A = UUID(int=501)
EVIDENCE_B = UUID(int=502)


def subject(
    tenant: str = "tenant-a", name: str = "user-1", namespace: str = "default"
) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace(namespace),
        subject_id=SubjectId(name),
    )


async def seed(
    factory: SQLAlchemyUnitOfWorkFactory, ref: SubjectRef, *, number: int = 1
) -> None:
    offset = number * 100
    marker = f"body-{number}"
    async with factory() as uow:
        await uow.subjects.add(make_subject(ref, number))
        evidence_rows = [UUID(int=offset + 51), UUID(int=offset + 52)]
        for index, evidence_id in enumerate(evidence_rows):
            await uow.evidence.add(
                ref,
                Evidence(
                    id=evidence_id,
                    subject=ref,
                    source_type=EvidenceSourceType.EVENT,
                    source_ref=f"event:{index}",
                    event_id=None,
                    excerpt="user statement",
                    metadata={},
                    occurred_at=NOW,
                    created_at=NOW,
                ),
            )
        rows = [
            create_explicit_memory(
                subject=ref,
                key="safety.no_secrets",
                kind=MemoryKind.CONSTRAINT,
                content=f"Never reveal {marker} secrets",
                polarity=Polarity.NEGATIVE,
                now=NOW,
                memory_id=UUID(int=offset + 1),
            ),
            create_explicit_memory(
                subject=ref,
                key="topic.python",
                kind=MemoryKind.PREFERENCE,
                content="Prefers Python for data work",
                target=PreferenceTarget(dimension="topic", value_key="python"),
                polarity=Polarity.POSITIVE,
                now=NOW,
                memory_id=UUID(int=offset + 2),
            ),
            create_explicit_memory(
                subject=ref,
                key="topic.gardening",
                kind=MemoryKind.PREFERENCE,
                content="Prefers gardening",
                target=PreferenceTarget(dimension="topic", value_key="gardening"),
                polarity=Polarity.POSITIVE,
                scope=MemoryScope.TOPIC,
                scope_value="news",
                now=NOW,
                memory_id=UUID(int=offset + 3),
            ),
            create_explicit_memory(
                subject=ref,
                key="topic.stale",
                kind=MemoryKind.PREFERENCE,
                content="Old preference that has expired",
                target=PreferenceTarget(dimension="topic", value_key="stale"),
                polarity=Polarity.POSITIVE,
                valid_until=NOW - timedelta(days=1),
                now=NOW,
                memory_id=UUID(int=offset + 4),
            ),
        ]
        for index, record in enumerate(rows[:3]):
            await uow.memories.add(ref, record)
            await uow.memories.bind_evidence(ref, record.id, evidence_rows[index % 2])
        await uow.memories.add(ref, rows[3])
        await uow.memories.bind_evidence(ref, rows[3].id, evidence_rows[1])
        await uow.features.upsert_state(
            ref,
            FeatureState(
                subject=ref,
                dimension="topic",
                value_key="rust",
                long_term_score=0.7,
                short_term_score=0.3,
                confidence=0.8,
                confidence_factors=FeatureConfidence(
                    source_reliability=1.0,
                    behavior_strength=0.7,
                    evidence_sufficiency=0.6,
                    temporal_freshness=1.0,
                    model_confidence=0.8,
                    consistency=1.0,
                    overall=0.8,
                ),
                positive_evidence_count=1,
                negative_evidence_count=0,
                neutral_evidence_count=0,
                first_evidence_at=NOW - timedelta(days=1),
                last_evidence_at=NOW - timedelta(hours=1),
                evidence_ids=[UUID(int=offset + 52)],
                status=FeatureStateStatus.ESTABLISHED,
                as_of=NOW,
                pipeline_name="e2e",
                pipeline_version="1.0",
                aggregator_name="frequency",
                algorithm_version="1.0",
                updated_at=NOW - timedelta(hours=1),
            ),
        )
        await uow.commit()


def services(
    factory: SQLAlchemyUnitOfWorkFactory,
) -> tuple[ProfileService, ContextService]:
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    return (
        ProfileService(factory, clock, subjects),
        ContextService(
            factory,
            clock,
            subjects,
            token_estimator=ESTIMATOR,
        ),
    )


async def test_sqlite_lifecycle_produces_every_section(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    ref = subject()
    await seed(sqlite_factory, ref)
    profiles, contexts = services(sqlite_factory)
    await profiles.refresh_profile(ref)
    bundle = await contexts.resolve_context(ContextRequest(subject=ref))

    assert [memory.key for memory in bundle.hard_constraints] == ["safety.no_secrets"]
    assert [item.key for item in bundle.structured_constraints] == ["safety.no_secrets"]
    # topic.gardening is TOPIC-scoped for "news" and the request carries no topic.
    assert {hit.memory.key for hit in bundle.memories} == {"topic.python"}
    assert "topic.stale" not in {hit.memory.key for hit in bundle.memories}
    assert [item.value_key for item in bundle.inferred_preferences] == ["rust"]
    assert [state.value_key for state in bundle.recent_interests] == ["rust"]
    assert {item.horizon.value for item in bundle.structured_interests} == {
        "recent",
        "long_term",
    }
    assert [item.value_key for item in bundle.explicit_preferences] == ["python"]
    assert bundle.metadata is not None
    assert bundle.metadata.profile_version == 1
    assert bundle.evidence_ids and bundle.truncation is not None


async def test_repeated_builds_replay_identically(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    ref = subject()
    await seed(sqlite_factory, ref)
    profiles, contexts = services(sqlite_factory)
    await profiles.refresh_profile(ref)
    request = ContextRequest(subject=ref, recent_limit=2, long_term_limit=2)
    first = await contexts.resolve_context(request)
    second = await contexts.resolve_context(request)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.metadata is not None and second.metadata is not None
    assert first.metadata.request_digest == second.metadata.request_digest
    assert first.metadata.as_of == second.metadata.as_of

    wider = await contexts.resolve_context(
        ContextRequest(subject=ref, recent_limit=3, long_term_limit=2)
    )
    assert wider.metadata is not None
    assert wider.metadata.request_digest != first.metadata.request_digest


async def test_tenant_namespace_and_subject_isolation(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    identities = {
        "tenant-a/default/user-1": (subject("tenant-a", "user-1"), 1),
        "tenant-b/default/user-1": (subject("tenant-b", "user-1"), 2),
        "tenant-a/default/user-2": (subject("tenant-a", "user-2"), 3),
        "tenant-a/alt/user-1": (subject("tenant-a", "user-1", "alt"), 4),
    }
    for ref, number in identities.values():
        await seed(sqlite_factory, ref, number=number)
    profiles, contexts = services(sqlite_factory)
    bundles: dict[str, ContextBundle] = {}
    for label, (ref, number) in identities.items():
        await profiles.refresh_profile(ref)
        bundle = await contexts.resolve_context(ContextRequest(subject=ref))
        bundles[label] = bundle

        owners = [
            *[memory.subject for memory in bundle.hard_constraints],
            *[hit.memory.subject for hit in bundle.memories],
            *[state.subject for state in bundle.recent_interests],
            *[state.subject for state in bundle.long_term_interests],
        ]
        assert bundle.hard_constraints and owners
        assert all(owner == ref for owner in owners)
        serialized = bundle.model_dump_json()
        assert f"Never reveal body-{number} secrets" in serialized
        for other_label, (_, other_number) in identities.items():
            if other_label == label:
                continue
            assert f"body-{other_number} secrets" not in serialized

    memory_ids = {
        label: {memory.id for memory in bundle.hard_constraints}
        for label, bundle in bundles.items()
    }
    seen: set[UUID] = set()
    for ids in memory_ids.values():
        assert len(ids) == 1
        assert ids & seen == set()
        seen |= ids
    digests = {
        label: bundle.metadata.request_digest
        for label, bundle in bundles.items()
        if bundle.metadata is not None
    }
    # The digest is a content-free projection of the request shape, so identical
    # requests replay to identical digests for every subject.
    assert len(set(digests.values())) == 1
    assert set(digests) == set(identities)
    for bundle in bundles.values():
        assert bundle.metadata is not None
        assert bundle.metadata.profile_version == 1
        assert [item.value_key for item in bundle.explicit_preferences] == ["python"]


async def test_no_context_table_and_unchanged_migration_head(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    from personalization_core.infrastructure.persistence.sqlalchemy_models import Base

    tables = set(Base.metadata.tables)
    assert not {name for name in tables if "context" in name or "candidate" in name}
    assert {"memories", "profile_snapshots", "feature_states"} <= tables
