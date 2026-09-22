from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.domain.enums import ProfileStatus
from personalization_core.domain.features import FeatureConfidence
from personalization_core.domain.profile import (
    ProfileCandidate,
    ProfileCoverage,
    ProfileSnapshot,
)
from tests.contract.repositories.suite import subject_ref

pytestmark = pytest.mark.unit


def test_profile_candidate_is_separate_from_formal_preferences() -> None:
    candidate = ProfileCandidate(
        dimension="topic",
        value_key="python",
        pipeline_name="default",
        pipeline_version="0.3.0",
        feature_state_key='["topic","python"]',
        confidence=0.6,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=0.8,
            evidence_sufficiency=0.2,
            temporal_freshness=1.0,
            model_confidence=0.7,
            consistency=1.0,
            overall=0.6,
        ),
        evidence_refs=["evidence:00000000-0000-0000-0000-000000000001"],
    )
    assert candidate.resolution == "candidate_behavior"
    assert (
        ProfileCandidate.model_validate_json(candidate.model_dump_json()) == candidate
    )

    snapshot = ProfileSnapshot(
        id=UUID(int=1),
        subject=subject_ref(),
        version=1,
        status=ProfileStatus.COMPLETE,
        generated_at=datetime.now(UTC),
        algorithm_version="profile-resolver-1.0",
        source_watermark=None,
        coverage=ProfileCoverage(total_events=0, processed_events=0, failed_events=0),
        preferences=[],
        candidates=[candidate],
    )
    assert snapshot.preferences == []
    assert snapshot.candidates == [candidate]


def test_profile_snapshot_rejects_duplicate_candidate_coordinates() -> None:
    candidate = ProfileCandidate(
        dimension="topic",
        value_key="python",
        pipeline_name="default",
        pipeline_version="0.3.0",
        feature_state_key='["topic","python"]',
        evidence_refs=["evidence:00000000-0000-0000-0000-000000000001"],
    )
    with pytest.raises(ValueError, match="candidate coordinates"):
        ProfileSnapshot(
            id=UUID(int=2),
            subject=subject_ref(),
            version=1,
            status=ProfileStatus.COMPLETE,
            generated_at=datetime.now(UTC),
            algorithm_version="profile-resolver-1.0",
            source_watermark=None,
            coverage=ProfileCoverage(
                total_events=0, processed_events=0, failed_events=0
            ),
            preferences=[],
            candidates=[candidate, candidate],
        )
