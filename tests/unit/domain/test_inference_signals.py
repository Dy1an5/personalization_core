from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from personalization_core.domain.enums import Polarity
from personalization_core.domain.features import (
    FeatureConfidence,
    FeatureObservationDraft,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 22, tzinfo=UTC)


def _observation_payload() -> dict[str, object]:
    return {
        "dimension": "topic",
        "value_key": "python",
        "score": 0.8,
        "polarity": Polarity.POSITIVE,
        "confidence": 0.9,
        "occurred_at": NOW,
    }


def _confidence_payload() -> dict[str, float]:
    return {
        "source_reliability": 1.0,
        "behavior_strength": 0.8,
        "evidence_sufficiency": 0.5,
        "temporal_freshness": 0.9,
        "model_confidence": 0.9,
        "consistency": 0.8,
        "overall": 0.7,
    }


def test_v020_observation_defaults_and_behavior_strength_are_compatible() -> None:
    observation = FeatureObservationDraft.model_validate(_observation_payload())

    assert observation.source_reliability == 1.0
    assert observation.valid_from is None
    assert observation.valid_until is None
    assert observation.behavior_strength == 0.8
    assert observation.model_dump(mode="json")["source_reliability"] == 1.0


@pytest.mark.parametrize(
    "field",
    [
        "source_reliability",
        "confidence",
    ],
)
@pytest.mark.parametrize("value", [True, False, math.nan, math.inf, -math.inf])
def test_observation_factors_reject_bool_and_non_finite_values(
    field: str, value: object
) -> None:
    with pytest.raises(ValidationError):
        FeatureObservationDraft.model_validate({**_observation_payload(), field: value})


@pytest.mark.parametrize(
    "polarity, score",
    [
        (Polarity.POSITIVE, -0.1),
        (Polarity.NEGATIVE, 0.1),
        (Polarity.NEUTRAL, 0.1),
        (Polarity.UNKNOWN, -0.1),
    ],
)
def test_observation_rejects_polarity_and_score_direction_mismatch(
    polarity: Polarity, score: float
) -> None:
    with pytest.raises(ValidationError, match="polarity"):
        FeatureObservationDraft.model_validate(
            {**_observation_payload(), "polarity": polarity, "score": score}
        )


@pytest.mark.parametrize(
    "polarity, score",
    [
        (Polarity.POSITIVE, 0.1),
        (Polarity.NEGATIVE, -0.1),
        (Polarity.NEUTRAL, 0.0),
        (Polarity.UNKNOWN, 0.0),
    ],
)
def test_observation_accepts_matching_polarity_and_score(
    polarity: Polarity, score: float
) -> None:
    observation = FeatureObservationDraft.model_validate(
        {**_observation_payload(), "polarity": polarity, "score": score}
    )

    assert observation.polarity is polarity
    assert observation.score == score


def test_observation_validity_window_is_ordered_and_cannot_precede_occurrence() -> None:
    valid_from = NOW + timedelta(hours=1)
    valid_until = NOW + timedelta(hours=2)
    observation = FeatureObservationDraft.model_validate(
        {
            **_observation_payload(),
            "valid_from": valid_from,
            "valid_until": valid_until,
        }
    )
    assert observation.valid_from == valid_from
    assert observation.valid_until == valid_until

    with pytest.raises(ValidationError, match="valid_from"):
        FeatureObservationDraft.model_validate(
            {**_observation_payload(), "valid_from": NOW - timedelta(seconds=1)}
        )

    with pytest.raises(ValidationError, match="valid_until"):
        FeatureObservationDraft.model_validate(
            {**_observation_payload(), "valid_until": NOW}
        )


def test_feature_confidence_is_strict_frozen_and_json_serializable() -> None:
    factors = FeatureConfidence.model_validate(_confidence_payload(), strict=True)

    assert factors.overall == 0.7
    assert factors.model_dump(mode="json") == _confidence_payload()
    with pytest.raises(ValidationError):
        FeatureConfidence.model_validate(
            {**_confidence_payload(), "overall": True}, strict=True
        )
    with pytest.raises(ValidationError):
        factors.overall = 0.8  # type: ignore[misc]
