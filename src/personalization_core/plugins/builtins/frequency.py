from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from personalization_core.domain.enums import Polarity
from personalization_core.domain.features import (
    FeatureConfidence,
    FeatureObservation,
    FeatureStateDraft,
)


class FrequencyAggregator:
    """Versioned, non-decaying baseline for one exact feature group.

    Version ``2.0`` uses ``score * source_reliability * confidence`` for each
    signed contribution. It returns independent factors for source reliability,
    behavior strength, evidence sufficiency, temporal freshness, model
    confidence, and consistency. ``overall`` is the arithmetic mean of those
    six factors; it is the versioned aggregate result, not a copy of one
    factor. Temporal freshness is ``1.0`` for every observation valid at
    ``now``; half-life weighting belongs to the recency aggregator.
    """

    name = "frequency"
    version = "2.0"

    def __init__(self, dimension: str = "*", recent_count: int = 10) -> None:
        if not dimension.strip():
            raise ValueError("dimension must not be blank")
        if recent_count < 1:
            raise ValueError("recent_count must be positive")
        self.dimension = dimension
        self.recent_count = recent_count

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
        recent = ordered[-self.recent_count :]
        counts = _counts(ordered)
        latest = ordered[-1]
        factors = _confidence_factors(ordered, counts)
        return FeatureStateDraft(
            dimension=latest.dimension,
            value_key=latest.value_key,
            value=dict(latest.value),
            long_term_score=_average(_signed_contributions(ordered)),
            short_term_score=_average(_signed_contributions(recent)),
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
        raise ValueError("frequency aggregation requires one dimension")
    actual_dimension = next(iter(dimensions))
    if dimension != "*" and actual_dimension != dimension:
        raise ValueError("observation dimension does not match aggregator dimension")
    if len({item.value_key for item in observations}) != 1:
        raise ValueError("frequency aggregation requires one value")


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


def _signed_contributions(
    observations: Sequence[FeatureObservation],
) -> list[float]:
    return [
        _signed_score(item) * item.source_reliability * item.confidence
        for item in observations
    ]


def _counts(observations: Sequence[FeatureObservation]) -> tuple[int, int, int]:
    positive = sum(item.polarity is Polarity.POSITIVE for item in observations)
    negative = sum(item.polarity is Polarity.NEGATIVE for item in observations)
    neutral = len(observations) - positive - negative
    return positive, negative, neutral


def _confidence_factors(
    observations: Sequence[FeatureObservation],
    counts: tuple[int, int, int],
) -> FeatureConfidence:
    observation_count = len(observations)
    source_reliability = _average([item.source_reliability for item in observations])
    behavior_strength = _average([item.behavior_strength for item in observations])
    evidence_sufficiency = min(1.0, observation_count / 5)
    temporal_freshness = 1.0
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


def _average(scores: Sequence[float]) -> float:
    return sum(scores) / len(scores)


def _unique_evidence_ids(observations: Sequence[FeatureObservation]) -> list[UUID]:
    seen: set[UUID] = set()
    result: list[UUID] = []
    for observation in observations:
        if observation.evidence_id not in seen:
            seen.add(observation.evidence_id)
            result.append(observation.evidence_id)
    return result
