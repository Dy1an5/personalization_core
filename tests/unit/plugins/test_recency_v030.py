from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.domain.enums import Polarity
from personalization_core.domain.features import FeatureObservation
from personalization_core.plugins.builtins import RecencyDecayAggregator
from tests.contract.repositories.suite import subject_ref

pytestmark = [pytest.mark.unit]

AS_OF = datetime(2026, 9, 18, tzinfo=UTC)


def make_observation(
    number: int,
    occurred_at: datetime,
    polarity: Polarity,
    score: float,
    *,
    source_reliability: float = 1.0,
    confidence: float = 1.0,
    dimension: str = "topic",
    value_key: str = "python",
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
    evidence_number: int | None = None,
) -> FeatureObservation:
    return FeatureObservation(
        id=UUID(int=number),
        subject=subject_ref(),
        dimension=dimension,
        value_key=value_key,
        value={"label": value_key},
        score=score,
        polarity=polarity,
        confidence=confidence,
        source_reliability=source_reliability,
        occurred_at=occurred_at,
        valid_from=valid_from,
        valid_until=valid_until,
        source_event_id=UUID(int=100 + number),
        evidence_id=UUID(int=200 + (evidence_number or number)),
        extractor_name="test",
        extractor_version="1",
        created_at=occurred_at,
    )


def test_recency_short_term_responds_faster_than_long_term() -> None:
    observations = [
        make_observation(1, AS_OF - timedelta(days=30), Polarity.POSITIVE, 1.0),
        make_observation(2, AS_OF, Polarity.NEGATIVE, -1.0),
    ]

    state = RecencyDecayAggregator().aggregate(observations, AS_OF)

    assert RecencyDecayAggregator.version == "2.0"
    assert state.short_term_score < state.long_term_score
    assert state.positive_evidence_count == 1
    assert state.negative_evidence_count == 1
    assert state.neutral_evidence_count == 0


def test_recency_keeps_source_and_model_factors_separate_from_time() -> None:
    observations = [
        make_observation(
            1,
            AS_OF - timedelta(days=30),
            Polarity.POSITIVE,
            1.0,
            source_reliability=0.5,
            confidence=0.4,
        ),
        make_observation(
            2,
            AS_OF,
            Polarity.NEGATIVE,
            -0.8,
            source_reliability=1.0,
            confidence=0.8,
        ),
    ]

    state = RecencyDecayAggregator().aggregate(observations, AS_OF)
    assert state.confidence_factors is not None
    factors = state.confidence_factors

    assert factors.source_reliability == pytest.approx(0.75)
    assert factors.model_confidence == pytest.approx(0.6)
    assert factors.temporal_freshness == pytest.approx(0.75)
    assert factors.evidence_sufficiency == pytest.approx(0.4)
    assert factors.consistency == pytest.approx(0.5)
    assert factors.overall == pytest.approx(
        sum(
            (
                0.75,
                (1.0 * 0.5 + 0.8 * 1.0) / 1.5,
                0.4,
                0.75,
                0.6,
                0.5,
            )
        )
        / 6
    )
    assert state.confidence == factors.overall


def test_recency_filters_future_and_expired_observations_at_as_of() -> None:
    observations = [
        make_observation(
            1,
            AS_OF - timedelta(days=3),
            Polarity.POSITIVE,
            0.2,
            valid_until=AS_OF,
        ),
        make_observation(
            2,
            AS_OF - timedelta(days=2),
            Polarity.POSITIVE,
            0.3,
            valid_from=AS_OF + timedelta(seconds=1),
        ),
        make_observation(
            3,
            AS_OF + timedelta(seconds=1),
            Polarity.NEGATIVE,
            -1.0,
        ),
        make_observation(
            4,
            AS_OF - timedelta(days=1),
            Polarity.POSITIVE,
            0.8,
            valid_from=AS_OF - timedelta(days=1),
            valid_until=AS_OF + timedelta(days=1),
        ),
    ]

    state = RecencyDecayAggregator().aggregate(observations, AS_OF)

    assert state.long_term_score == pytest.approx(0.8)
    assert state.short_term_score == pytest.approx(0.8)
    assert state.positive_evidence_count == 1
    assert state.negative_evidence_count == 0
    assert state.evidence_ids == [UUID(int=204)]

    with pytest.raises(ValueError, match="no observations"):
        RecencyDecayAggregator().aggregate(
            [make_observation(5, AS_OF + timedelta(seconds=1), Polarity.POSITIVE, 0.5)],
            AS_OF,
        )


def test_recency_handles_zero_age_and_extremely_old_observations_finitely() -> None:
    observations = [
        make_observation(1, AS_OF - timedelta(days=10_000), Polarity.POSITIVE, 1.0),
        make_observation(2, AS_OF, Polarity.NEGATIVE, -1.0),
    ]

    state = RecencyDecayAggregator().aggregate(observations, AS_OF)

    assert math.isfinite(state.long_term_score)
    assert math.isfinite(state.short_term_score)
    assert math.isfinite(state.confidence)
    assert state.confidence_factors is not None
    assert 0.0 <= state.confidence_factors.temporal_freshness <= 1.0


def test_recency_rejects_mixed_groups_and_deduplicates_evidence() -> None:
    first = make_observation(1, AS_OF, Polarity.POSITIVE, 0.5, evidence_number=9)
    mixed_value = make_observation(
        2, AS_OF, Polarity.POSITIVE, 0.5, value_key="rust", evidence_number=9
    )
    with pytest.raises(ValueError, match="one value"):
        RecencyDecayAggregator().aggregate([first, mixed_value], AS_OF)

    second = make_observation(3, AS_OF, Polarity.NEGATIVE, -0.5, evidence_number=9)
    state = RecencyDecayAggregator().aggregate([first, second], AS_OF)
    assert state.evidence_ids == [UUID(int=209)]
