from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.domain.enums import Polarity
from personalization_core.domain.features import FeatureObservation
from personalization_core.plugins.builtins import FrequencyAggregator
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


def test_frequency_returns_versioned_signed_scores_and_independent_factors() -> None:
    observations = [
        make_observation(
            1,
            AS_OF - timedelta(days=2),
            Polarity.POSITIVE,
            0.8,
            source_reliability=0.5,
            confidence=0.5,
        ),
        make_observation(
            2,
            AS_OF - timedelta(days=1),
            Polarity.NEGATIVE,
            -0.4,
            source_reliability=1.0,
            confidence=0.8,
        ),
        make_observation(
            3,
            AS_OF,
            Polarity.NEUTRAL,
            0.0,
            source_reliability=0.2,
            confidence=0.6,
            evidence_number=1,
        ),
    ]

    state = FrequencyAggregator(recent_count=2).aggregate(
        list(reversed(observations)), AS_OF
    )

    assert FrequencyAggregator.version == "2.0"
    assert state.long_term_score == pytest.approx(-0.04)
    assert state.short_term_score == pytest.approx(-0.16)
    assert state.positive_evidence_count == 1
    assert state.negative_evidence_count == 1
    assert state.neutral_evidence_count == 1
    assert state.evidence_ids == [UUID(int=201), UUID(int=202)]

    assert state.confidence_factors is not None
    factors = state.confidence_factors
    assert factors.source_reliability == pytest.approx(0.5666666667)
    assert factors.behavior_strength == pytest.approx(0.4)
    assert factors.evidence_sufficiency == pytest.approx(0.6)
    assert factors.temporal_freshness == pytest.approx(1.0)
    assert factors.model_confidence == pytest.approx(0.6333333333)
    assert factors.consistency == pytest.approx(1 / 3)
    assert factors.overall == pytest.approx(0.5888888889)
    assert state.confidence == factors.overall


def test_frequency_filters_observations_outside_as_of_validity_window() -> None:
    observations = [
        make_observation(
            1,
            AS_OF - timedelta(days=5),
            Polarity.POSITIVE,
            0.5,
            valid_until=AS_OF,
        ),
        make_observation(
            2,
            AS_OF - timedelta(days=4),
            Polarity.POSITIVE,
            0.7,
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
            0.9,
            valid_from=AS_OF - timedelta(days=1),
            valid_until=AS_OF + timedelta(days=1),
        ),
    ]

    state = FrequencyAggregator().aggregate(observations, AS_OF)

    assert state.long_term_score == pytest.approx(0.9)
    assert state.short_term_score == pytest.approx(0.9)
    assert state.positive_evidence_count == 1
    assert state.negative_evidence_count == 0
    assert state.evidence_ids == [UUID(int=204)]

    with pytest.raises(ValueError, match="no observations"):
        FrequencyAggregator().aggregate(
            [make_observation(5, AS_OF + timedelta(seconds=1), Polarity.POSITIVE, 0.5)],
            AS_OF,
        )


def test_frequency_rejects_mixed_dimension_or_value_groups() -> None:
    first = make_observation(1, AS_OF, Polarity.POSITIVE, 0.5)
    mixed_dimension = make_observation(
        2, AS_OF, Polarity.POSITIVE, 0.5, dimension="language"
    )
    mixed_value = make_observation(3, AS_OF, Polarity.POSITIVE, 0.5, value_key="rust")

    with pytest.raises(ValueError, match="one dimension"):
        FrequencyAggregator().aggregate([first, mixed_dimension], AS_OF)
    with pytest.raises(ValueError, match="one value"):
        FrequencyAggregator().aggregate([first, mixed_value], AS_OF)


def test_frequency_deduplicates_evidence_references_without_dropping_observations() -> (
    None
):
    observations = [
        make_observation(
            1, AS_OF - timedelta(days=1), Polarity.POSITIVE, 0.5, evidence_number=9
        ),
        make_observation(2, AS_OF, Polarity.NEGATIVE, -0.5, evidence_number=9),
    ]

    state = FrequencyAggregator().aggregate(observations, AS_OF)

    assert state.positive_evidence_count == 1
    assert state.negative_evidence_count == 1
    assert state.evidence_ids == [UUID(int=209)]
