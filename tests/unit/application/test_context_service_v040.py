"""Service 层的 v0.4 ContextBundle 组装回归（Step 3.4）。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from personalization_core.application.context_service import (
    CONTEXT_ALGORITHM_VERSION,
    ContextService,
)
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextRequest,
    ContextSection,
    ContextSource,
    ContextTruncationReason,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryKind,
    Polarity,
    ProfileStatus,
)
from personalization_core.domain.errors import (
    InvalidArgumentError,
    ProviderInvalidResponseError,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import MemoryRecord, create_explicit_memory
from personalization_core.domain.profile import ProfileCoverage, ProfileSnapshot
from personalization_core.domain.subjects import Subject
from personalization_core.infrastructure.context import Utf8CharEstimator
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.infrastructure.indexes.in_memory import InMemoryVectorIndex
from personalization_core.ports.embedder import Embedder
from personalization_core.ports.reranker import Reranker
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("context-v040"),
)
EVIDENCE = UUID(int=801)
ESTIMATOR = Utf8CharEstimator()


def make_memory(
    number: int,
    *,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    content: str = "prefers the Python programming language for data work",
) -> MemoryRecord:
    return create_explicit_memory(
        subject=SUBJECT,
        key=f"memory.{number}",
        kind=kind,
        content=content,
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=number),
    )


def feature_state(value_key: str = "python") -> FeatureState:
    return FeatureState(
        subject=SUBJECT,
        dimension="topic",
        value_key=value_key,
        long_term_score=0.7,
        short_term_score=0.5,
        confidence=0.8,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=0.7,
            evidence_sufficiency=0.5,
            temporal_freshness=1.0,
            model_confidence=0.8,
            consistency=1.0,
            overall=0.8,
        ),
        status=FeatureStateStatus.ESTABLISHED,
        as_of=NOW,
        pipeline_name="test",
        pipeline_version="1.0",
        positive_evidence_count=1,
        negative_evidence_count=0,
        neutral_evidence_count=0,
        first_evidence_at=NOW - timedelta(days=1),
        last_evidence_at=NOW - timedelta(hours=1),
        evidence_ids=[EVIDENCE],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW - timedelta(hours=1),
    )


async def seed(factory: InMemoryUnitOfWorkFactory) -> None:
    async with factory() as uow:
        await uow.subjects.add(
            Subject(
                id=UUID(int=1),
                ref=SUBJECT,
                metadata={},
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
        )
        await uow.evidence.add(
            SUBJECT,
            Evidence(
                id=EVIDENCE,
                subject=SUBJECT,
                source_type=EvidenceSourceType.EVENT,
                source_ref="fixture",
                event_id=None,
                excerpt="excerpt",
                metadata={},
                occurred_at=NOW,
                created_at=NOW,
            ),
        )
        await uow.memories.add(SUBJECT, make_memory(1, kind=MemoryKind.CONSTRAINT))
        await uow.memories.add(SUBJECT, make_memory(2))
        await uow.memories.add(SUBJECT, make_memory(3))
        await uow.memories.bind_evidence(SUBJECT, UUID(int=1), EVIDENCE)
        await uow.memories.bind_evidence(SUBJECT, UUID(int=2), EVIDENCE)
        await uow.features.upsert_state(SUBJECT, feature_state())
        await uow.commit()


def service(factory: InMemoryUnitOfWorkFactory, **kwargs: Any) -> ContextService:
    clock = FakeClock(NOW)
    return ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        token_estimator=ESTIMATOR,
        **kwargs,
    )


class BrokenReranker:
    name = "broken-reranker"

    async def rerank(self, query: str, candidates: Sequence[Any], limit: int) -> Any:
        raise RuntimeError("unavailable")


class BadEmbedder:
    name = "bad-embedder"
    model = "bad-1"

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [["x"]]  # type: ignore[list-item]

    async def embed_query(self, text: str) -> list[float]:
        return ["not-a-number"]  # type: ignore[list-item]


async def test_the_service_emits_every_v04_section_next_to_the_legacy_views() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    bundle = await service(factory).resolve_context(ContextRequest(subject=SUBJECT))

    assert [memory.id for memory in bundle.hard_constraints] == [UUID(int=1)]
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=2), UUID(int=3)]
    assert [item.memory_id for item in bundle.structured_constraints] == [UUID(int=1)]
    assert [state.value_key for state in bundle.recent_interests] == ["python"]
    assert [item.horizon.value for item in bundle.structured_interests] == [
        "recent",
        "long_term",
    ]
    assert bundle.explicit_preferences == []
    assert bundle.inferred_preferences == []
    assert bundle.conflicts == []
    assert bundle.structured_conflicts == []
    assert bundle.metadata is not None
    assert bundle.truncation is not None
    assert bundle.algorithm_version == CONTEXT_ALGORITHM_VERSION
    assert bundle.metadata.context_policy_version == CONTEXT_POLICY_VERSION


async def test_an_unsupported_policy_version_is_rejected() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    with pytest.raises(InvalidArgumentError, match="policy version"):
        await service(factory).resolve_context(
            ContextRequest(subject=SUBJECT, policy_version="unknown-policy")
        )


async def test_past_as_of_uses_the_latest_profile_available_then() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    async with factory() as uow:
        for version, generated_at in (
            (1, NOW - timedelta(days=2)),
            (2, NOW),
        ):
            await uow.profiles.add(
                SUBJECT,
                ProfileSnapshot(
                    id=UUID(int=900 + version),
                    subject=SUBJECT,
                    version=version,
                    status=ProfileStatus.EMPTY,
                    generated_at=generated_at,
                    algorithm_version="test-profile-1",
                    source_watermark=generated_at,
                    coverage=ProfileCoverage(
                        total_events=0, processed_events=0, failed_events=0
                    ),
                    preferences=[],
                ),
            )
        await uow.commit()
    bundle = await service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, as_of=NOW - timedelta(days=1))
    )
    assert bundle.metadata is not None
    assert bundle.metadata.profile_version == 1
    assert bundle.recent_interests == []


async def test_budget_estimate_includes_the_emitted_bundle_envelope() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    bundle = await service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert bundle.truncation is not None
    assert bundle.estimated_tokens == ESTIMATOR.estimate_bundle(bundle)
    assert bundle.truncation.mandatory_tokens > 1


async def test_empty_bundle_still_has_a_budget_cost() -> None:
    factory = InMemoryUnitOfWorkFactory()
    async with factory() as uow:
        await uow.subjects.add(
            Subject(
                id=UUID(int=999),
                ref=SUBJECT,
                metadata={},
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
        )
        await uow.commit()
    bundle = await service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert bundle.truncation is not None
    assert bundle.estimated_tokens == ESTIMATOR.estimate_bundle(bundle)
    assert (
        bundle.truncation.reason
        is ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
    )


async def test_the_budget_accounts_for_the_whole_structured_bundle() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    unlimited = await service(factory).resolve_context(ContextRequest(subject=SUBJECT))
    truncation = unlimited.truncation
    assert truncation is not None
    assert truncation.reason is ContextTruncationReason.NO_BUDGET_REQUESTED
    assert truncation.truncated is unlimited.truncated is False
    assert truncation.estimated_tokens == unlimited.estimated_tokens
    assert (
        truncation.mandatory_tokens + truncation.optional_tokens
        == truncation.estimated_tokens
    )
    # v0.3 only charged memory text, so a full-structure estimate is strictly larger
    # than the legacy per-memory estimate of the same bundle.
    legacy = sum(
        max(1, -(-len(memory.content) // 4) + 4)
        for memory in [
            unlimited.hard_constraints[0],
            *[hit.memory for hit in unlimited.memories],
        ]
    )
    assert unlimited.estimated_tokens > legacy

    exact = await service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=truncation.mandatory_tokens)
    )
    assert exact.truncation is not None
    assert exact.truncated is True
    assert exact.memories == []
    assert [memory.id for memory in exact.hard_constraints] == [UUID(int=1)]
    assert len(exact.structured_constraints) == 1
    assert exact.truncation.sections[ContextSection.HARD_CONSTRAINTS].omitted == 0
    assert exact.truncation.estimated_tokens == ESTIMATOR.estimate_bundle(exact)
    assert exact.truncation.mandatory_tokens <= truncation.mandatory_tokens

    impossible = await service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert impossible.truncation is not None
    assert (
        impossible.truncation.reason
        is ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
    )
    assert [memory.id for memory in impossible.hard_constraints] == [UUID(int=1)]
    assert impossible.estimated_tokens > 1


async def test_without_an_estimator_the_v03_wire_shape_is_kept() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    clock = FakeClock(NOW)
    legacy = ContextService(factory, clock, SubjectService(factory, clock))
    bundle = await legacy.resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert bundle.truncation is None
    assert bundle.truncated is True
    assert [memory.id for memory in bundle.hard_constraints] == [UUID(int=1)]
    assert bundle.memories == []
    assert bundle.metadata is not None
    assert bundle.metadata.token_estimator_name == "none"


async def test_evidence_and_source_summary_match_the_emitted_items() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    bundle = await service(factory).resolve_context(ContextRequest(subject=SUBJECT))
    summary = bundle.source_summary
    assert summary is not None
    assert (
        summary.structured,
        summary.full_text,
        summary.vector,
        summary.reranked,
    ) == (
        2,
        0,
        0,
        0,
    )
    assert bundle.evidence_ids == [EVIDENCE]

    with_index = await service(
        factory, full_text_index=SimpleFullTextIndex()
    ).resolve_context(ContextRequest(subject=SUBJECT, query="python"))
    assert with_index.source_summary is not None
    assert with_index.source_summary.full_text == len(with_index.memories)
    assert all(ContextSource.FULL_TEXT in hit.sources for hit in with_index.memories)


async def test_a_failing_reranker_keeps_structured_and_full_text_results() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    bundle = await service(
        factory,
        full_text_index=SimpleFullTextIndex(),
        reranker=cast_reranker(BrokenReranker()),
    ).resolve_context(ContextRequest(subject=SUBJECT, query="python"))
    assert [hit.memory.id for hit in bundle.memories] == [UUID(int=2), UUID(int=3)]
    assert bundle.memories[0].sources == ["full_text", "structured"]
    assert bundle.metadata is not None
    assert bundle.metadata.reranker_version == "broken-reranker"


async def test_provider_failures_surface_and_no_natural_language_is_produced() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory)
    with pytest.raises(ProviderInvalidResponseError):
        await service(
            factory,
            embedder=cast_embedder(BadEmbedder()),
            vector_index=InMemoryVectorIndex(),
        ).resolve_context(ContextRequest(subject=SUBJECT, query="python"))

    bundle = await service(factory).resolve_context(ContextRequest(subject=SUBJECT))
    serialized = bundle.model_dump_json()
    for forbidden in ("answer", "recommendation", "prompt", "explanation_text"):
        assert forbidden not in serialized


def cast_reranker(provider: object) -> Reranker:
    return provider  # type: ignore[return-value]


def cast_embedder(provider: object) -> Embedder:
    return provider  # type: ignore[return-value]
