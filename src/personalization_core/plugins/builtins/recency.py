from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

from personalization_core.domain.enums import Polarity
from personalization_core.domain.features import (
    FeatureConfidence,
    FeatureObservation,
    FeatureStateDraft,
)


class RecencyDecayAggregator:
    """Versioned deterministic short/long temporal aggregation.

    Version ``2.0`` uses ``2 ** (-age / half_life)`` as the temporal weight,
    with negative ages clamped to zero. The weighted score applies that weight
    to the signed contribution after multiplying source reliability and model
    confidence; those two factors are also returned as unweighted averages so
    time cannot masquerade as either factor. ``temporal_freshness`` is the
    average long-term weight, and ``overall`` is the arithmetic mean of all six
    independent factors. An input with no valid observations raises
    ``ValueError``; producing an expired FeatureState is the application
    projection boundary, not an aggregator Draft concern.
    """

    name = "recency_decay"
    version = "2.0"

    def __init__(
        self,
        dimension: str = "*",
        short_half_life: timedelta = timedelta(days=7),
        long_half_life: timedelta = timedelta(days=30),
    ) -> None:
        if not dimension.strip():
            raise ValueError("dimension must not be blank")
        if short_half_life.total_seconds() <= 0:
            raise ValueError("short_half_life must be positive")
        if long_half_life.total_seconds() <= 0:
            raise ValueError("long_half_life must be positive")
        self.dimension = dimension
        self.short_half_life = short_half_life
        self.long_half_life = long_half_life

    def aggregate(
        self,
        observations: Sequence[FeatureObservation],
        now: datetime,
    ) -> FeatureStateDraft:
        if not observations:
            raise ValueError("cannot aggregate an empty observation sequence")

        _validate_group(observations, self.dimension)
        valid = [item for item in observations if _is_valid_at(item, now)]
        if not valid:
            raise ValueError("no observations are valid at the requested as_of")

        ordered = sorted(valid, key=lambda item: (item.occurred_at, str(item.id)))
        latest = ordered[-1]
        counts = _counts(ordered)
        factors = _confidence_factors(ordered, counts, now, self.long_half_life)
        return FeatureStateDraft(
            dimension=latest.dimension,
            value_key=latest.value_key,
            value=dict(latest.value),
            long_term_score=_weighted_average(ordered, now, self.long_half_life),
            short_term_score=_weighted_average(ordered, now, self.short_half_life),
            confidence=factors.overall,
            confidence_factors=factors,
            positive_evidence_count=counts[0],
            negative_evidence_count=counts[1],
            neutral_evidence_count=counts[2],
            first_evidence_at=ordered[0].occurred_at,
            last_evidence_at=latest.occurred_at,
            evidence_ids=_unique_evidence_ids(ordered),
        )


def _validate_group(observations: Sequence[FeatureObservation], dimension: str) -> None:
    dimensions = {item.dimension for item in observations}
    if len(dimensions) != 1:
        raise ValueError("recency aggregation requires one dimension")
    actual_dimension = next(iter(dimensions))
    if dimension != "*" and actual_dimension != dimension:
        raise ValueError("observation dimension does not match aggregator dimension")
    if len({item.value_key for item in observations}) != 1:
        raise ValueError("recency aggregation requires one value")


def _is_valid_at(observation: FeatureObservation, as_of: datetime) -> bool:
    valid_from = observation.valid_from or observation.occurred_at
    return (
        observation.occurred_at <= as_of
        and valid_from <= as_of
        and (observation.valid_until is None or as_of < observation.valid_until)
    )


def _signed_score(observation: FeatureObservation) -> float:
    if observation.polarity is Polarity.POSITIVE:
        return abs(observation.score)
    if observation.polarity is Polarity.NEGATIVE:
        return -abs(observation.score)
    return observation.score


def _age_seconds(observed_at: datetime, as_of: datetime) -> float:
    return max(0.0, (as_of - observed_at).total_seconds())


def _raw_weight(
    observed_at: datetime,
    as_of: datetime,
    half_life: timedelta,
) -> float:
    exponent = (
        -math.log(2) * _age_seconds(observed_at, as_of) / half_life.total_seconds()
    )
    return math.exp(exponent)


def _stable_weights(
    observations: Sequence[FeatureObservation],
    as_of: datetime,
    half_life: timedelta,
) -> list[float]:
    exponents = [
        -math.log(2) * _age_seconds(item.occurred_at, as_of) / half_life.total_seconds()
        for item in observations
    ]
    maximum = max(exponents)
    return [math.exp(exponent - maximum) for exponent in exponents]


def _weighted_average(
    observations: Sequence[FeatureObservation],
    as_of: datetime,
    half_life: timedelta,
) -> float:
    weights = _stable_weights(observations, as_of, half_life)
    weighted_total = sum(
        weight * _signed_score(item) * item.source_reliability * item.confidence
        for item, weight in zip(observations, weights, strict=True)
    )
    return weighted_total / sum(weights)


def _counts(observations: Sequence[FeatureObservation]) -> tuple[int, int, int]:
    positive = sum(item.polarity is Polarity.POSITIVE for item in observations)
    negative = sum(item.polarity is Polarity.NEGATIVE for item in observations)
    neutral = len(observations) - positive - negative
    return positive, negative, neutral


def _confidence_factors(
    observations: Sequence[FeatureObservation],
    counts: tuple[int, int, int],
    as_of: datetime,
    long_half_life: timedelta,
) -> FeatureConfidence:
    observation_count = len(observations)
    source_reliability = _average([item.source_reliability for item in observations])
    behavior_strength = _weighted_behavior_strength(observations, as_of, long_half_life)
    evidence_sufficiency = min(1.0, observation_count / 5)
    temporal_freshness = _average(
        [_raw_weight(item.occurred_at, as_of, long_half_life) for item in observations]
    )
    model_confidence = _average([item.confidence for item in observations])
    consistency = max(counts) / observation_count
    overall = _average(
        [
            source_reliability,
            behavior_strength,
            evidence_sufficiency,
            temporal_freshness,
            model_confidence,
            consistency,
        ]
    )
    return FeatureConfidence(
        source_reliability=source_reliability,
        behavior_strength=behavior_strength,
        evidence_sufficiency=evidence_sufficiency,
        temporal_freshness=temporal_freshness,
        model_confidence=model_confidence,
        consistency=consistency,
        overall=overall,
    )


def _weighted_behavior_strength(
    observations: Sequence[FeatureObservation],
    as_of: datetime,
    half_life: timedelta,
) -> float:
    weights = _stable_weights(observations, as_of, half_life)
    return sum(
        weight * item.behavior_strength
        for item, weight in zip(observations, weights, strict=True)
    ) / sum(weights)


def _average(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _unique_evidence_ids(observations: Sequence[FeatureObservation]) -> list[UUID]:
    seen: set[UUID] = set()
    result: list[UUID] = []
    for observation in observations:
        if observation.evidence_id not in seen:
            seen.add(observation.evidence_id)
            result.append(observation.evidence_id)
    return result
