from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.application.dto import (
    MemoryCreateInput,
    ProfileRefreshOptions,
)
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryKind,
    Polarity,
)
from personalization_core.domain.evidence import EvidenceCreate
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import PreferenceTarget
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]
NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("profile-v030"),
)


def state(value_key: str, status: FeatureStateStatus, score: float) -> FeatureState:
    confidence = 0.8
    return FeatureState(
        subject=SUBJECT,
        dimension="topic",
        value_key=value_key,
        value={},
        long_term_score=score,
        short_term_score=score / 2,
        confidence=confidence,
        confidence_factors=FeatureConfidence(
            source_reliability=0.9,
            behavior_strength=abs(score),
            evidence_sufficiency=0.6,
            temporal_freshness=1.0,
            model_confidence=confidence,
            consistency=1.0,
            overall=confidence,
        ),
        positive_evidence_count=1 if score > 0 else 0,
        negative_evidence_count=1 if score < 0 else 0,
        neutral_evidence_count=0,
        first_evidence_at=NOW,
        last_evidence_at=NOW,
        evidence_ids=[UUID(int=300 + len(value_key))],
        status=status,
        as_of=NOW,
        valid_from=NOW,
        valid_until=None,
        pipeline_name="test",
        pipeline_version="1.0",
        aggregator_name="frequency",
        algorithm_version="2.0",
        updated_at=NOW,
    )


async def test_profile_separates_candidate_and_preserves_conflict_provenance() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    memory_service = MemoryService(factory, clock, subjects)
    await memory_service.add_memory(
        SUBJECT,
        MemoryCreateInput(
            key="topic.python",
            kind=MemoryKind.PREFERENCE,
            content="I prefer Python",
            target=PreferenceTarget(dimension="topic", value_key="python"),
            polarity=Polarity.POSITIVE,
            evidence=EvidenceCreate(
                source_type=EvidenceSourceType.USER,
                source_ref="profile:user:1",
                occurred_at=NOW,
            ),
        ),
    )
    async with factory() as uow:
        await uow.features.upsert_state(
            SUBJECT, state("python", FeatureStateStatus.ESTABLISHED, -0.8)
        )
        await uow.features.upsert_state(
            SUBJECT, state("rust", FeatureStateStatus.CANDIDATE, 0.7)
        )
        await uow.commit()

    service = ProfileService(factory, clock, subjects)
    snapshot = await service.refresh_profile(SUBJECT)
    assert [item.value_key for item in snapshot.preferences] == ["python"]
    assert [item.value_key for item in snapshot.candidates] == ["rust"]
    conflict = snapshot.preferences[0].conflicts[0]
    assert conflict.pipeline_name == "test"
    assert conflict.confidence_factors is not None
    assert conflict.evidence_refs

    short = await service.refresh_profile(
        SUBJECT,
        ProfileRefreshOptions(horizon="short_term", force_new_snapshot=True),
    )
    assert short.preferences[0].conflicts[0].behavior_score == -0.4

    same = await service.refresh_profile(
        SUBJECT, ProfileRefreshOptions(horizon="short_term")
    )
    assert same.id == short.id
    assert same.version == short.version
