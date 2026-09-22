from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.feature_governance import (
    GovernanceReason,
    evaluate_feature_state,
    govern_feature_state,
)
from personalization_core.application.inference_policy import CandidatePromotionPolicy
from personalization_core.domain.enums import FeatureStateStatus
from personalization_core.domain.features import FeatureConfidence, FeatureState
from tests.contract.repositories.suite import subject_ref

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)


def make_state(
    *,
    positive_count: int = 3,
    negative_count: int = 0,
    neutral_count: int = 0,
    overall: float = 0.8,
    consistency: float = 1.0,
    valid_until: datetime | None = None,
) -> FeatureState:
    evidence_count = positive_count + negative_count + neutral_count
    factors = FeatureConfidence(
        source_reliability=0.9,
        behavior_strength=0.8,
        evidence_sufficiency=min(1.0, evidence_count / 5),
        temporal_freshness=0.9,
        model_confidence=0.8,
        consistency=consistency,
        overall=overall,
    )
    return FeatureState(
        subject=subject_ref(),
        dimension="topic",
        value_key="python",
        value={"label": "Python"},
        long_term_score=0.8,
        short_term_score=0.7,
        confidence=overall,
        confidence_factors=factors,
        positive_evidence_count=positive_count,
        negative_evidence_count=negative_count,
        neutral_evidence_count=neutral_count,
        first_evidence_at=NOW - timedelta(days=3),
        last_evidence_at=NOW,
        evidence_ids=[UUID(int=index + 1) for index in range(evidence_count)],
        as_of=NOW,
        valid_until=valid_until,
        pipeline_name="test",
        pipeline_version="1.0",
        aggregator_name="frequency",
        algorithm_version="2.0",
        updated_at=NOW,
    )


def test_all_promotion_gates_are_required_for_established() -> None:
    policy = CandidatePromotionPolicy()
    established = evaluate_feature_state(make_state(), policy)

    assert established.status is FeatureStateStatus.ESTABLISHED
    assert established.reason_codes == ()

    insufficient = evaluate_feature_state(
        make_state(positive_count=2),
        policy.model_copy(update={"min_evidence_count": 3}),
    )
    assert insufficient.status is FeatureStateStatus.CANDIDATE
    assert insufficient.reason_codes == (GovernanceReason.INSUFFICIENT_EVIDENCE,)

    low_confidence = evaluate_feature_state(
        make_state(overall=0.5),
        policy.model_copy(update={"min_overall_confidence": 0.6}),
    )
    assert low_confidence.reason_codes == (GovernanceReason.LOW_OVERALL_CONFIDENCE,)

    inconsistent = evaluate_feature_state(
        make_state(positive_count=1, negative_count=1, consistency=0.5),
        policy.model_copy(update={"min_evidence_count": 1}),
    )
    assert inconsistent.reason_codes == (GovernanceReason.INCONSISTENT_EVIDENCE,)


def test_established_state_can_downgrade_and_expire_deterministically() -> None:
    state = make_state(valid_until=NOW + timedelta(days=1))
    downgraded = govern_feature_state(
        state,
        CandidatePromotionPolicy(min_overall_confidence=0.9),
    )
    assert downgraded.status is FeatureStateStatus.CANDIDATE
    assert state.status is FeatureStateStatus.CANDIDATE

    future = NOW + timedelta(days=2)
    decision = evaluate_feature_state(state, CandidatePromotionPolicy(), as_of=future)
    expired = govern_feature_state(state, CandidatePromotionPolicy(), as_of=future)
    assert decision.status is FeatureStateStatus.EXPIRED
    assert decision.reason_codes == (GovernanceReason.EXPIRED,)
    assert expired.status is FeatureStateStatus.EXPIRED
    assert expired.as_of == future


def test_multiple_failed_gates_return_stable_machine_readable_reasons() -> None:
    decision = evaluate_feature_state(
        make_state(
            positive_count=1,
            negative_count=1,
            overall=0.2,
            consistency=0.5,
        ),
        CandidatePromotionPolicy(),
    )

    assert decision.status is FeatureStateStatus.CANDIDATE
    assert decision.reason_codes == (
        GovernanceReason.INSUFFICIENT_EVIDENCE,
        GovernanceReason.LOW_OVERALL_CONFIDENCE,
        GovernanceReason.INCONSISTENT_EVIDENCE,
    )
