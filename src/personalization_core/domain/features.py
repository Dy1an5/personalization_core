from __future__ import annotations

import json
from typing import Annotated, cast
from uuid import UUID

from pydantic import Field, TypeAdapter, ValidationInfo, model_validator

from .base import StrictFrozenDomainModel
from .enums import FeatureStateStatus, Polarity
from .identifiers import SubjectRef
from .types import JsonValue, NonEmptyString, UtcDatetime

Score = Annotated[
    float,
    Field(
        ge=-1.0,
        le=1.0,
        allow_inf_nan=False,
    ),
]

Confidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]

SignalFactor = Annotated[
    float,
    Field(
        ge=0.0,
        le=1.0,
        strict=True,
        allow_inf_nan=False,
    ),
]

SourceReliability = SignalFactor
BehaviorStrength = SignalFactor
ModelConfidence = SignalFactor
EvidenceSufficiency = SignalFactor
TemporalFreshness = SignalFactor
Consistency = SignalFactor

EvidenceCount = Annotated[
    int,
    Field(
        ge=0,
        strict=True,
    ),
]


class FeatureConfidence(StrictFrozenDomainModel):
    source_reliability: SourceReliability
    behavior_strength: BehaviorStrength
    evidence_sufficiency: EvidenceSufficiency
    temporal_freshness: TemporalFreshness
    model_confidence: ModelConfidence
    consistency: Consistency
    overall: SignalFactor


def _legacy_feature_confidence(data: dict[str, object]) -> FeatureConfidence | None:
    raw_confidence = data.get("confidence")
    raw_long_score = data.get("long_term_score")
    raw_short_score = data.get("short_term_score")
    raw_counts: tuple[object | None, ...] = tuple(
        data.get(field)
        for field in (
            "positive_evidence_count",
            "negative_evidence_count",
            "neutral_evidence_count",
        )
    )
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
        return None
    if isinstance(raw_long_score, bool) or not isinstance(raw_long_score, (int, float)):
        return None
    if isinstance(raw_short_score, bool) or not isinstance(
        raw_short_score, (int, float)
    ):
        return None
    if any(
        isinstance(count, bool) or not isinstance(count, int) for count in raw_counts
    ):
        return None

    counts = tuple(cast(int, count) for count in raw_counts)
    evidence_count = sum(counts)
    consistency = max(counts) / evidence_count if evidence_count else 0.0
    return FeatureConfidence(
        source_reliability=1.0,
        behavior_strength=max(abs(float(raw_long_score)), abs(float(raw_short_score))),
        evidence_sufficiency=min(1.0, evidence_count / 5),
        temporal_freshness=1.0,
        model_confidence=float(raw_confidence),
        consistency=consistency,
        overall=float(raw_confidence),
    )


class FeatureObservationDraft(StrictFrozenDomainModel):
    dimension: NonEmptyString
    value_key: NonEmptyString
    value: dict[str, JsonValue] = Field(default_factory=dict)
    score: Score
    polarity: Polarity
    confidence: Confidence
    source_reliability: SourceReliability = 1.0
    occurred_at: UtcDatetime
    valid_from: UtcDatetime | None = None
    valid_until: UtcDatetime | None = None

    @model_validator(mode="after")
    def validate_semantics(self) -> FeatureObservationDraft:
        effective_valid_from = self.valid_from or self.occurred_at
        if self.valid_from is not None and self.valid_from < self.occurred_at:
            raise ValueError("valid_from cannot precede occurred_at")
        if self.valid_until is not None and self.valid_until <= effective_valid_from:
            raise ValueError("valid_until must be later than valid_from")

        if self.polarity is Polarity.POSITIVE and self.score < 0:
            raise ValueError("positive polarity requires a non-negative score")
        if self.polarity is Polarity.NEGATIVE and self.score > 0:
            raise ValueError("negative polarity requires a non-positive score")
        if self.polarity in {Polarity.NEUTRAL, Polarity.UNKNOWN} and self.score != 0:
            raise ValueError(f"{self.polarity.value} polarity requires a zero score")
        return self

    @property
    def behavior_strength(self) -> float:
        return abs(self.score)


class FeatureObservation(FeatureObservationDraft):
    id: UUID
    subject: SubjectRef
    source_event_id: UUID
    evidence_id: UUID
    extractor_name: NonEmptyString
    extractor_version: NonEmptyString
    created_at: UtcDatetime

    @property
    def identity_key(self) -> tuple[UUID, str, str, str, str]:
        return (
            self.source_event_id,
            self.dimension,
            self.value_key,
            self.extractor_name,
            self.extractor_version,
        )


class FeatureStateDraft(StrictFrozenDomainModel):
    dimension: NonEmptyString
    value_key: NonEmptyString
    value: dict[str, JsonValue] = Field(default_factory=dict)
    long_term_score: Score
    short_term_score: Score
    confidence: Confidence
    confidence_factors: FeatureConfidence | None = None
    positive_evidence_count: EvidenceCount
    negative_evidence_count: EvidenceCount
    neutral_evidence_count: EvidenceCount
    first_evidence_at: UtcDatetime
    last_evidence_at: UtcDatetime
    evidence_ids: list[UUID] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_evidence(self) -> FeatureStateDraft:
        if (
            self.confidence_factors is not None
            and self.confidence != self.confidence_factors.overall
        ):
            raise ValueError("confidence must equal confidence_factors.overall")
        if self.first_evidence_at > self.last_evidence_at:
            raise ValueError("first_evidence_at must not exceed last_evidence_at")
        if self.evidence_count == 0:
            raise ValueError("FeatureState requires at least one counted observation")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("evidence_ids must be unique")
        return self

    @property
    def evidence_count(self) -> int:
        return (
            self.positive_evidence_count
            + self.negative_evidence_count
            + self.neutral_evidence_count
        )


class FeatureState(FeatureStateDraft):
    subject: SubjectRef
    status: FeatureStateStatus = FeatureStateStatus.CANDIDATE
    confidence_factors: FeatureConfidence | None = Field(...)
    as_of: UtcDatetime
    valid_from: UtcDatetime | None = None
    valid_until: UtcDatetime | None = None
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    aggregator_name: NonEmptyString
    algorithm_version: NonEmptyString
    updated_at: UtcDatetime

    @model_validator(mode="before")
    @classmethod
    def populate_legacy_defaults(cls, data: object, info: ValidationInfo) -> object:
        if not isinstance(data, dict):
            return data
        raw_data = cast(dict[str, object], data)
        values = dict(raw_data)
        if info.mode == "json":
            for field in (
                "first_evidence_at",
                "last_evidence_at",
                "as_of",
                "valid_from",
                "valid_until",
                "updated_at",
            ):
                value = values.get(field)
                if isinstance(value, str):
                    values[field] = TypeAdapter(UtcDatetime).validate_json(
                        json.dumps(value)
                    )
        if values.get("confidence_factors") is None:
            factors = _legacy_feature_confidence(values)
            if factors is not None:
                values["confidence_factors"] = factors
        if values.get("as_of") is None and values.get("updated_at") is not None:
            values["as_of"] = values["updated_at"]
        if (
            values.get("valid_from") is None
            and values.get("first_evidence_at") is not None
        ):
            values["valid_from"] = values["first_evidence_at"]
        values.setdefault("pipeline_name", "legacy")
        values.setdefault("pipeline_version", "0.2.0")
        return values

    @model_validator(mode="after")
    def validate_state_semantics(self) -> FeatureState:
        if self.confidence_factors is None:
            raise ValueError("FeatureState requires confidence_factors")
        if self.confidence != self.confidence_factors.overall:
            raise ValueError("confidence must equal confidence_factors.overall")

        effective_valid_from = self.valid_from or self.first_evidence_at
        if self.valid_until is not None and self.valid_until <= effective_valid_from:
            raise ValueError("valid_until must be later than valid_from")
        if effective_valid_from > self.as_of:
            raise ValueError("valid_from cannot be later than as_of")

        if self.status is FeatureStateStatus.EXPIRED:
            if self.valid_until is None or self.valid_until > self.as_of:
                raise ValueError("expired state requires an ended validity window")
        elif self.valid_until is not None and self.valid_until <= self.as_of:
            raise ValueError("active state cannot have an ended validity window")
        return self
