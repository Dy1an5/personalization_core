from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.application.dto import MemoryCreateInput
from personalization_core.application.memory_projection_service import (
    MemoryConsolidationService,
)
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryAuthority,
    MemoryKind,
    MemoryState,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.ports.repositories import MemoryFilter, Page
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("consolidation-user"),
)


async def test_consolidation_is_candidate_provenanced_and_idempotent() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    async with factory() as uow:
        await subjects.ensure_in_uow(uow, SUBJECT)
        evidence_ids = [UUID(int=1), UUID(int=2)]
        for index, evidence_id in enumerate(evidence_ids):
            await uow.evidence.add(
                SUBJECT,
                Evidence(
                    id=evidence_id,
                    subject=SUBJECT,
                    source_type=EvidenceSourceType.EVENT,
                    source_ref=f"event:{index}",
                    event_id=None,
                    excerpt=None,
                    metadata={},
                    occurred_at=NOW,
                    created_at=NOW,
                ),
            )
        state = FeatureState(
            subject=SUBJECT,
            dimension="topic",
            value_key="python",
            value={"label": "Python"},
            long_term_score=0.8,
            short_term_score=0.7,
            confidence=0.8,
            confidence_factors=FeatureConfidence(
                source_reliability=1.0,
                behavior_strength=0.8,
                evidence_sufficiency=0.4,
                temporal_freshness=1.0,
                model_confidence=0.8,
                consistency=1.0,
                overall=0.8,
            ),
            positive_evidence_count=2,
            negative_evidence_count=0,
            neutral_evidence_count=0,
            first_evidence_at=NOW,
            last_evidence_at=NOW,
            evidence_ids=evidence_ids,
            status=FeatureStateStatus.ESTABLISHED,
            as_of=NOW,
            valid_from=NOW,
            valid_until=None,
            pipeline_name="test",
            pipeline_version="1.0",
            aggregator_name="frequency",
            algorithm_version="2.0",
            updated_at=NOW,
        )
        await uow.features.upsert_state(SUBJECT, state)
        await uow.commit()

    service = MemoryConsolidationService(factory, clock, subjects)
    first = await service.consolidate(
        SUBJECT, pipeline_name="test", pipeline_version="1.0"
    )
    second = await service.consolidate(
        SUBJECT, pipeline_name="test", pipeline_version="1.0"
    )
    assert first.created_count == 1
    assert second.skipped_count == 1

    async with factory() as uow:
        memories = list(await uow.memories.list(SUBJECT, MemoryFilter(), Page(200)))
        inferred = [
            item for item in memories if item.authority is MemoryAuthority.INFERRED
        ]
        evidence = await uow.memories.list_evidence_ids(SUBJECT, inferred[0].id)
    assert inferred[0].state is MemoryState.CANDIDATE
    assert inferred[0].producer_name == "feature-consolidation:test"
    assert inferred[0].source_feature_keys == ["test@1.0:topic:python"]
    assert set(UUID(str(item)) for item in evidence) >= {UUID(int=1), UUID(int=2)}


async def test_consolidation_does_not_change_explicit_memory() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    service = MemoryService(factory, clock, subjects)
    explicit = await service.add_memory(
        SUBJECT,
        MemoryCreateInput(
            key="feature:topic:python",
            kind=MemoryKind.PREFERENCE,
            content="user says Python",
        ),
    )
    assert explicit.authority is MemoryAuthority.EXPLICIT
    # No established state is supplied; the consolidation service must not
    # infer over an existing explicit slot as a side effect.
    result = await MemoryConsolidationService(factory, clock, subjects).consolidate(
        SUBJECT, pipeline_name="test", pipeline_version="1.0"
    )
    assert result.created_count == 0
