"""冻结 v0.3 Context 的实际可观察行为，作为 v0.4 的兼容基线。

每条断言都对应 docs/context-baseline-v0.4.md 中记录的一条现状；这些断言只证明
“今天就是这样”，不引入 v0.4 的新语义。
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.api.models import ContextResolveRequest
from personalization_core.application.context_service import (
    CONTEXT_ALGORITHM_VERSION,
    ContextService,
)
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    ContextBundle,
    ContextRequest,
    ContextSource,
    MemorySearchHit,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    Polarity,
    ProfileStatus,
    ResolutionType,
)
from personalization_core.domain.errors import (
    SubjectDeletedError,
    SubjectNotFoundError,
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
from personalization_core.domain.profile import (
    PreferenceConflict,
    ProfileCoverage,
    ProfileSnapshot,
    ResolvedPreference,
    feature_state_key,
)
from personalization_core.domain.subjects import Subject
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.infrastructure.indexes.in_memory import InMemoryVectorIndex
from personalization_core.ports.audit_sink import AuditEvent
from personalization_core.ports.embedder import Embedder
from personalization_core.ports.full_text_search import FullTextIndex
from personalization_core.ports.reranker import RerankCandidate, Reranker, RerankResult
from personalization_core.ports.vector_index import VectorIndex
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.contract, pytest.mark.asyncio]

NOW = datetime(2026, 9, 19, tzinfo=UTC)
EVIDENCE = UUID(int=900)
OTHER_EVIDENCE = UUID(int=901)
CONTENT = "prefers Python"
CONTENT_COST = max(1, math.ceil(len(CONTENT) / 4) + 4)


def subject_ref(name: str = "user", tenant: str = "tenant") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace("default"),
        subject_id=SubjectId(name),
    )


SUBJECT = subject_ref()


def make_memory(
    number: int,
    *,
    subject: SubjectRef = SUBJECT,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    authority: MemoryAuthority = MemoryAuthority.EXPLICIT,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    content: str = CONTENT,
    target: PreferenceTarget | None = None,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
) -> MemoryRecord:
    memory = create_explicit_memory(
        subject=subject,
        key=f"memory.{number}",
        kind=kind,
        content=content,
        target=target,
        polarity=Polarity.POSITIVE,
        scope=scope,
        scope_value=scope_value,
        valid_from=valid_from,
        valid_until=valid_until,
        now=NOW,
        memory_id=UUID(int=number),
    )
    if authority is not MemoryAuthority.EXPLICIT:
        memory = memory.model_copy(update={"authority": authority})
    return memory


def make_state(
    *,
    subject: SubjectRef = SUBJECT,
    dimension: str = "topic",
    value_key: str = "python",
    long_term_score: float = 0.5,
    short_term_score: float = 0.5,
    confidence: float = 0.8,
    status: FeatureStateStatus = FeatureStateStatus.ESTABLISHED,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
    evidence_ids: list[UUID] | None = None,
) -> FeatureState:
    return FeatureState(
        subject=subject,
        dimension=dimension,
        value_key=value_key,
        long_term_score=long_term_score,
        short_term_score=short_term_score,
        confidence=confidence,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=abs(long_term_score),
            evidence_sufficiency=0.5,
            temporal_freshness=1.0,
            model_confidence=confidence,
            consistency=1.0,
            overall=confidence,
        ),
        status=status,
        as_of=NOW,
        valid_from=valid_from,
        valid_until=valid_until,
        pipeline_name="test-pipeline",
        pipeline_version="1.0",
        positive_evidence_count=1,
        negative_evidence_count=0,
        neutral_evidence_count=0,
        first_evidence_at=NOW - timedelta(days=2),
        last_evidence_at=NOW - timedelta(days=2),
        evidence_ids=evidence_ids or [EVIDENCE],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW,
    )


def make_conflict(
    feature: FeatureState, memory_ids: list[UUID], evidence_refs: list[str]
) -> PreferenceConflict:
    return PreferenceConflict(
        dimension=feature.dimension,
        value_key=feature.value_key,
        memory_ids=memory_ids,
        feature_state_key=feature_state_key(feature),
        memory_polarity=Polarity.POSITIVE,
        behavior_polarity=Polarity.NEGATIVE,
        behavior_score=feature.long_term_score,
        reason="explicit_or_confirmed_memory_overrides_behavior",
        evidence_refs=evidence_refs,
    )


def make_snapshot(
    memory_ids: list[UUID],
    *,
    state: FeatureState | None = None,
    version: int = 1,
) -> ProfileSnapshot:
    feature = state or make_state(long_term_score=-0.8, short_term_score=-0.8)
    evidence_refs = sorted(
        {f"evidence:{EVIDENCE}", f"evidence:{OTHER_EVIDENCE}"},
    )
    preference = ResolvedPreference(
        dimension=feature.dimension,
        value_key=feature.value_key,
        explicit_memory_ids=memory_ids,
        feature_state_key=feature_state_key(feature),
        effective_polarity=Polarity.POSITIVE,
        effective_score=1.0,
        confidence=0.9,
        resolution=ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
        conflicts=[make_conflict(feature, memory_ids, evidence_refs)],
        evidence_refs=evidence_refs,
    )
    return ProfileSnapshot(
        id=UUID(int=700),
        subject=SUBJECT,
        version=version,
        status=ProfileStatus.COMPLETE,
        generated_at=NOW,
        algorithm_version="profile-1.0",
        source_watermark=NOW,
        coverage=ProfileCoverage(total_events=1, processed_events=1, failed_events=0),
        preferences=[preference],
    )


class DeterministicEmbedder:
    name = "test-embedder"
    model = "test-embedder-v1"

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0, 0.0] if "semantic" in text else [0.0, 1.0] for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        del text
        return [1.0, 0.0]


class RefusingReranker:
    name = "refusing-reranker"

    async def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        limit: int,
    ) -> list[RerankResult]:
        del query, candidates, limit
        raise RuntimeError("reranker unavailable")


class FixedScoreReranker:
    name = "fixed-reranker"

    def __init__(self, score: float = 0.25) -> None:
        self.score = score

    async def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        limit: int,
    ) -> list[RerankResult]:
        del query, limit
        return [RerankResult(id=value.id, score=self.score) for value in candidates]


class AuditRecorder:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def emit(self, event: AuditEvent) -> None:
        self.events.append(event)


async def seed(
    factory: InMemoryUnitOfWorkFactory,
    *,
    subject: SubjectRef = SUBJECT,
    memories: Sequence[MemoryRecord] = (),
    states: Sequence[FeatureState] = (),
    snapshots: Sequence[ProfileSnapshot] = (),
    number: int = 1,
    deleted: bool = False,
) -> None:
    async with factory() as uow:
        await uow.subjects.add(
            Subject(
                id=UUID(int=number),
                ref=subject,
                metadata={},
                created_at=NOW,
                updated_at=NOW,
                deleted_at=NOW if deleted else None,
            )
        )
        for index, evidence_id in enumerate((EVIDENCE, OTHER_EVIDENCE)):
            await uow.evidence.add(
                subject,
                Evidence(
                    id=evidence_id,
                    subject=subject,
                    source_type=EvidenceSourceType.USER,
                    source_ref=f"fixture:{index}",
                    event_id=None,
                    excerpt="fixture",
                    metadata={},
                    occurred_at=NOW,
                    created_at=NOW,
                ),
            )
        for memory in memories:
            await uow.memories.add(subject, memory)
            await uow.memories.bind_evidence(subject, memory.id, EVIDENCE)
        for state in states:
            await uow.features.upsert_state(subject, state)
        for snapshot in snapshots:
            await uow.profiles.add(subject, snapshot)
        await uow.commit()


def build_service(
    factory: InMemoryUnitOfWorkFactory,
    *,
    audit: AuditRecorder | None = None,
    full_text_index: FullTextIndex | None = None,
    vector_index: VectorIndex | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
) -> ContextService:
    clock = FakeClock(NOW)
    return ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        full_text_index=full_text_index,
        vector_index=vector_index,
        embedder=embedder,
        reranker=reranker,
        audit_sink=audit,
    )


async def test_context_request_defaults_are_frozen() -> None:
    request = ContextRequest(subject=SUBJECT)
    assert request.query is None
    assert request.use_case is None
    assert request.topic is None
    assert request.entity is None
    assert request.as_of is None
    assert request.token_budget is None
    assert request.recent_limit == 5
    assert request.long_term_limit == 10
    assert request.include_inferred is False
    assert request.policy_version == "context-policy-2.0"
    assert not hasattr(request, "include_candidates")
    assert not hasattr(request, "preference_limit")
    assert request.model_dump(mode="json")["subject"] == {
        "tenant_id": "tenant",
        "namespace": "default",
        "subject_id": "user",
    }


V04_ADDITIVE_BUNDLE_KEYS = {
    "structured_constraints",
    "explicit_preferences",
    "inferred_preferences",
    "structured_interests",
    "structured_conflicts",
    "metadata",
    "truncation",
    "source_summary",
}


async def test_v03_bundle_json_shape_is_frozen() -> None:
    bundle = ContextBundle(subject=SUBJECT, query_hash="0" * 64, generated_at=NOW)
    assert {
        "subject",
        "query_hash",
        "generated_at",
        "hard_constraints",
        "memories",
        "recent_interests",
        "long_term_interests",
        "conflicts",
        "evidence_ids",
        "estimated_tokens",
        "truncated",
        "algorithm_version",
        "full_text_index_version",
        "vector_index_version",
    } <= set(bundle.model_dump(mode="json"))
    assert set(bundle.model_dump(mode="json")) - V04_ADDITIVE_BUNDLE_KEYS == {
        "subject",
        "query_hash",
        "generated_at",
        "hard_constraints",
        "memories",
        "recent_interests",
        "long_term_interests",
        "conflicts",
        "evidence_ids",
        "estimated_tokens",
        "truncated",
        "algorithm_version",
        "full_text_index_version",
        "vector_index_version",
    }
    assert bundle.model_dump(mode="json")["generated_at"] == "2026-09-19T00:00:00Z"
    assert bundle.algorithm_version == "context-resolver-1.0"
    assert bundle.full_text_index_version == "none"
    assert bundle.vector_index_version == "none"
    assert bundle.estimated_tokens == 0
    assert bundle.truncated is False
    with pytest.raises(ValidationError, match="query_hash"):
        ContextBundle(subject=SUBJECT, query_hash="nope", generated_at=NOW)

    hit_shape = set(
        ContextBundle(
            subject=SUBJECT,
            query_hash="0" * 64,
            generated_at=NOW,
            memories=[
                MemorySearchHit(
                    memory=make_memory(1),
                    score=1.0,
                    sources=[ContextSource.STRUCTURED],
                    evidence_ids=[EVIDENCE],
                )
            ],
            evidence_ids=[EVIDENCE],
        )
        .model_dump(mode="json")
        .get("memories", [])[0]
    )
    assert hit_shape == {"memory", "score", "sources", "evidence_ids", "matched_terms"}


async def test_resolve_without_query_returns_all_effective_structured_memories() -> (
    None
):
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            make_memory(1),
            make_memory(2, scope=MemoryScope.TOPIC, scope_value="python"),
            make_memory(3, scope=MemoryScope.TOPIC, scope_value="news"),
            make_memory(4, scope=MemoryScope.USE_CASE, scope_value="chat"),
            make_memory(5, scope=MemoryScope.ENTITY, scope_value="article:1"),
            make_memory(6, valid_until=NOW - timedelta(seconds=1)),
            make_memory(7, valid_from=NOW + timedelta(days=1)),
        ],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, topic="python")
    )
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=2), UUID(int=1)]
    assert [hit.sources for hit in bundle.memories] == [["structured"], ["structured"]]
    assert [hit.score for hit in bundle.memories] == [1.0, 1.0]
    assert bundle.memories[0].matched_terms == []
    assert bundle.memories[0].evidence_ids == [EVIDENCE]
    assert bundle.evidence_ids == [EVIDENCE]
    assert bundle.estimated_tokens == CONTENT_COST * 2
    assert bundle.truncated is False
    assert bundle.query_hash == hashlib.sha256(b"").hexdigest()


async def test_global_memory_always_visible_and_narrower_scope_ranks_first() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            make_memory(1),
            make_memory(2, scope=MemoryScope.USE_CASE, scope_value="chat"),
            make_memory(3, scope=MemoryScope.TOPIC, scope_value="python"),
            make_memory(4, scope=MemoryScope.ENTITY, scope_value="article:1"),
        ],
    )
    without = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert [hit.memory.id for hit in without.memories] == [UUID(int=1)]

    with_use_case = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, use_case="chat")
    )
    assert [hit.memory.id for hit in with_use_case.memories] == [
        UUID(int=2),
        UUID(int=1),
    ]

    everything = await build_service(factory).resolve_context(
        ContextRequest(
            subject=SUBJECT, use_case="chat", topic="python", entity="article:1"
        )
    )
    assert [hit.memory.id for hit in everything.memories] == [
        UUID(int=4),
        UUID(int=3),
        UUID(int=2),
        UUID(int=1),
    ]


async def test_include_inferred_controls_inferred_memories_only() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            make_memory(1),
            make_memory(2, authority=MemoryAuthority.INFERRED),
            make_memory(
                3,
                kind=MemoryKind.CONSTRAINT,
                authority=MemoryAuthority.INFERRED,
            ),
        ],
    )
    strict = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert [hit.memory.id for hit in strict.memories] == [UUID(int=1)]
    assert strict.hard_constraints == []

    lenient = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, include_inferred=True)
    )
    assert {hit.memory.id for hit in lenient.memories} == {
        UUID(int=1),
        UUID(int=2),
        UUID(int=3),
    }
    # v0.3 only treats explicit/confirmed constraint and instruction as hard, so an
    # inferred constraint lands in the ordinary memory list instead.
    assert lenient.hard_constraints == []


async def test_hard_constraints_survive_tiny_budget() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            make_memory(1, kind=MemoryKind.CONSTRAINT, content="never reveal secrets"),
            make_memory(2, kind=MemoryKind.INSTRUCTION, content="answer in English"),
            make_memory(3),
        ],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert [memory.id for memory in bundle.hard_constraints] == [
        UUID(int=1),
        UUID(int=2),
    ]
    assert bundle.memories == []
    assert bundle.truncated is True
    assert bundle.estimated_tokens > 1
    # Truncation accounting still belongs to the v0.3 shape until Step 3.4.
    assert bundle.truncation is None


async def test_budget_selection_is_greedy_over_the_memory_sort_order() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1), make_memory(2)])
    exact = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=CONTENT_COST * 2)
    )
    assert [hit.memory.id for hit in exact.memories] == [UUID(int=1), UUID(int=2)]
    assert exact.truncated is False
    assert exact.estimated_tokens == CONTENT_COST * 2

    short = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=CONTENT_COST)
    )
    assert [hit.memory.id for hit in short.memories] == [UUID(int=1)]
    assert short.truncated is True
    assert short.estimated_tokens == CONTENT_COST


async def test_estimated_tokens_cover_memory_content_only() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[make_memory(1)],
        states=[
            make_state(
                value_key="music",
                long_term_score=0.9,
                short_term_score=0.9,
                evidence_ids=[OTHER_EVIDENCE],
            )
        ],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert bundle.estimated_tokens == CONTENT_COST
    assert [state.value_key for state in bundle.recent_interests] == ["music"]
    assert OTHER_EVIDENCE in bundle.evidence_ids


async def test_interests_rank_by_confidence_weighted_score_and_drop_expired_states() -> (
    None
):
    # Declared v0.4 change (contract §10): FeatureState sections are now filtered by
    # lifecycle and validity, so an expired state no longer leaks into the output.
    # A not-yet-valid FeatureState cannot be constructed at all (valid_from <= as_of).
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        states=[
            make_state(
                value_key="alpha",
                long_term_score=0.1,
                short_term_score=0.9,
                confidence=1.0,
            ),
            make_state(
                value_key="beta",
                long_term_score=0.9,
                short_term_score=0.1,
                confidence=1.0,
            ),
            make_state(
                value_key="gamma",
                long_term_score=0.95,
                short_term_score=0.95,
                confidence=1.0,
                status=FeatureStateStatus.EXPIRED,
                valid_until=NOW - timedelta(days=1),
            ),
        ],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, recent_limit=2, long_term_limit=2)
    )
    assert [state.value_key for state in bundle.recent_interests] == ["alpha", "beta"]
    assert [state.value_key for state in bundle.long_term_interests] == [
        "beta",
        "alpha",
    ]


async def test_full_text_and_vector_sources_are_tagged_and_unmatched_hits_drop() -> (
    None
):
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            make_memory(1, content="prefers Python"),
            make_memory(2, content="semantic match"),
            make_memory(3, content="prefers gardening"),
        ],
    )
    bundle = await build_service(
        factory,
        full_text_index=SimpleFullTextIndex(),
        embedder=DeterministicEmbedder(),
        vector_index=InMemoryVectorIndex(),
    ).resolve_context(ContextRequest(subject=SUBJECT, query="python"))
    hits = {hit.memory.id: hit for hit in bundle.memories}
    assert UUID(int=3) not in hits
    assert hits[UUID(int=1)].sources == ["full_text", "structured"]
    assert hits[UUID(int=1)].score == 1.0
    assert hits[UUID(int=1)].matched_terms == ["python"]
    assert hits[UUID(int=2)].sources == ["structured", "vector"]
    # Vector cosine is shifted from [-1, 1] into [0, 1].
    assert hits[UUID(int=2)].score == pytest.approx(1.0)
    assert bundle.full_text_index_version == "simple-full-text-1"
    assert bundle.vector_index_version == "in-memory-vector-1"
    assert bundle.algorithm_version == CONTEXT_ALGORITHM_VERSION


async def test_reranker_overrides_score_and_failures_keep_existing_hits() -> None:
    async def resolve(reranker: Reranker) -> ContextBundle:
        factory = InMemoryUnitOfWorkFactory()
        await seed(factory, memories=[make_memory(1)])
        return await build_service(
            factory,
            full_text_index=SimpleFullTextIndex(),
            reranker=reranker,
        ).resolve_context(ContextRequest(subject=SUBJECT, query="python"))

    scored = await resolve(FixedScoreReranker())
    assert scored.memories[0].score == 0.25
    assert scored.memories[0].sources == ["full_text", "reranked", "structured"]

    failed = await resolve(RefusingReranker())
    assert failed.memories[0].score == 1.0
    assert failed.memories[0].sources == ["full_text", "structured"]


async def test_conflicts_are_selected_before_the_budget_truncates_memories() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[make_memory(1), make_memory(2)],
        states=[make_state(long_term_score=-0.8, short_term_score=-0.8)],
        snapshots=[make_snapshot([UUID(int=1)])],
    )
    context = build_service(factory)
    bundle = await context.resolve_context(ContextRequest(subject=SUBJECT))
    assert [conflict.memory_ids for conflict in bundle.conflicts] == [[UUID(int=1)]]
    truncated = await context.resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert truncated.memories == []
    # A Memory dropped by the budget still contributes its conflict.
    assert [conflict.memory_ids for conflict in truncated.conflicts] == [[UUID(int=1)]]


async def test_conflicts_are_dropped_when_a_side_is_not_valid_at_as_of() -> None:
    # Declared v0.4 change (contract §3): both sides of a conflict are time-checked,
    # so a historical as_of that predates the FeatureState yields no conflict.
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[make_memory(1), make_memory(2)],
        states=[make_state(long_term_score=-0.8, short_term_score=-0.8)],
        snapshots=[make_snapshot([UUID(int=1)])],
    )
    historical = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, as_of=NOW - timedelta(days=365))
    )
    assert historical.conflicts == []

    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[make_memory(1), make_memory(2)],
        states=[
            make_state(
                long_term_score=-0.8,
                short_term_score=-0.8,
                status=FeatureStateStatus.EXPIRED,
                valid_until=NOW - timedelta(days=1),
            )
        ],
        snapshots=[make_snapshot([UUID(int=1)])],
    )
    expired = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert expired.conflicts == []


async def test_conflicts_are_dropped_when_their_memory_is_not_a_candidate() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[make_memory(1)],
        snapshots=[make_snapshot([UUID(int=4)])],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert bundle.memories != []
    assert bundle.conflicts == []


async def test_evidence_ids_are_deduplicated_sorted_and_include_conflict_refs() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[make_memory(1)],
        states=[make_state(evidence_ids=[OTHER_EVIDENCE])],
        snapshots=[make_snapshot([UUID(int=1)])],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert bundle.evidence_ids == sorted({EVIDENCE, OTHER_EVIDENCE}, key=str)


async def test_subject_and_tenant_scope_isolation() -> None:
    factory = InMemoryUnitOfWorkFactory()
    other = subject_ref("user", "other-tenant")
    await seed(factory, memories=[make_memory(1)])
    await seed(
        factory, subject=other, memories=[make_memory(2, subject=other)], number=2
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=1)]
    assert bundle.subject == SUBJECT


async def test_deleted_or_unknown_subject_errors_before_any_bundle() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, deleted=True)
    with pytest.raises(SubjectDeletedError):
        await build_service(factory).resolve_context(ContextRequest(subject=SUBJECT))

    with pytest.raises(SubjectNotFoundError):
        await build_service(factory).resolve_context(
            ContextRequest(subject=subject_ref("nobody"))
        )


async def test_audit_records_only_summary_fields() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1, content="prefers banana")])
    audit = AuditRecorder()
    bundle = await build_service(factory, audit=audit).resolve_context(
        ContextRequest(subject=SUBJECT, query="banana", token_budget=3)
    )
    event = audit.events[-1]
    assert event.action == "context.resolve"
    assert event.metadata["query_hash"] == hashlib.sha256(b"banana").hexdigest()
    assert event.metadata["query_length"] == 6
    assert event.metadata["algorithm_version"] == CONTEXT_ALGORITHM_VERSION
    assert event.metadata["truncated"] == bundle.truncated
    assert event.metadata["candidate_count"] == 1
    assert event.metadata["memory_count"] == 0
    assert event.metadata["hard_constraint_count"] == 0
    serialized = str(event.metadata)
    assert "banana" not in serialized
    assert "prefers" not in serialized


async def test_http_context_request_maps_to_the_same_domain_request() -> None:
    body = ContextResolveRequest(
        query="python",
        use_case="chat",
        topic="python",
        entity="article:1",
        as_of=NOW,
        token_budget=100,
        recent_limit=2,
        long_term_limit=3,
        include_inferred=True,
    )
    request = body.to_domain(SUBJECT)
    assert isinstance(request, ContextRequest)
    assert request.query == "python"
    assert request.recent_limit == 2
    assert request.include_inferred is True
    with pytest.raises(ValidationError):
        ContextResolveRequest.model_validate({"query": "python", "unknown_field": "x"})
    with pytest.raises(ValidationError):
        ContextResolveRequest(token_budget=0)
    with pytest.raises(ValidationError):
        ContextResolveRequest(query="x" * 4001)
