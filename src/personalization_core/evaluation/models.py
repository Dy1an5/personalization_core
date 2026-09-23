"""Strict, provider-independent contracts for deterministic evaluation."""

from __future__ import annotations

import re
from typing import Literal, Self

from pydantic import ConfigDict, Field, field_validator, model_validator

from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.context import ContextTruncationReason
from personalization_core.domain.enums import ResolutionType, TraceStatus
from personalization_core.domain.types import NonEmptyString, UtcDatetime

_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


class _EvaluationModel(StrictFrozenDomainModel):
    """Evaluation models accept field names as well as JSON field aliases."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        strict=True,
    )


def _require_unique(values: list[str], field_name: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{field_name} must contain unique values")


class MemoryExtractionCase(_EvaluationModel):
    case_id: NonEmptyString
    expected_keys: list[NonEmptyString] = Field(min_length=1)
    predicted_keys: list[NonEmptyString] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_keys(self) -> Self:
        _require_unique(self.expected_keys, "expected_keys")
        _require_unique(self.predicted_keys, "predicted_keys")
        return self


class RetrievalCase(_EvaluationModel):
    case_id: NonEmptyString
    relevant_ids: list[NonEmptyString] = Field(min_length=1)
    ranked_ids: list[NonEmptyString] = Field(min_length=1)
    k: int = Field(ge=1, strict=True)

    @model_validator(mode="after")
    def validate_ids(self) -> Self:
        _require_unique(self.relevant_ids, "relevant_ids")
        _require_unique(self.ranked_ids, "ranked_ids")
        return self


class ConflictCase(_EvaluationModel):
    case_id: NonEmptyString
    expected_resolution: ResolutionType
    observed_resolution: ResolutionType

    @field_validator("expected_resolution", "observed_resolution", mode="before")
    @classmethod
    def parse_resolution(cls, value: object) -> ResolutionType:
        return ResolutionType(value)


class ConstraintRetentionCase(_EvaluationModel):
    case_id: NonEmptyString
    constraint_ids: list[NonEmptyString] = Field(min_length=1)
    retained_ids: list[NonEmptyString] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_ids(self) -> Self:
        _require_unique(self.constraint_ids, "constraint_ids")
        _require_unique(self.retained_ids, "retained_ids")
        return self


class ProfilePreference(_EvaluationModel):
    dimension: NonEmptyString
    value_key: NonEmptyString
    state: NonEmptyString

    @property
    def coordinate(self) -> str:
        return f"{self.dimension}:{self.value_key}"


def _empty_profile_preferences() -> list[ProfilePreference]:
    return []


class ProfileCase(_EvaluationModel):
    case_id: NonEmptyString
    before: list[ProfilePreference] = Field(default_factory=_empty_profile_preferences)
    after: list[ProfilePreference] = Field(default_factory=_empty_profile_preferences)
    expected_changed: list[NonEmptyString] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_profile(self) -> Self:
        before_coordinates = [item.coordinate for item in self.before]
        after_coordinates = [item.coordinate for item in self.after]
        _require_unique(before_coordinates, "before coordinates")
        _require_unique(after_coordinates, "after coordinates")
        _require_unique(self.expected_changed, "expected_changed")
        coordinates = set(before_coordinates) | set(after_coordinates)
        if not coordinates:
            raise ValueError("a profile case must contain at least one coordinate")
        if not set(self.expected_changed).issubset(coordinates):
            raise ValueError("expected_changed must reference profile coordinates")
        return self


class TenantIsolationCase(_EvaluationModel):
    case_id: NonEmptyString
    allowed_ids: list[NonEmptyString] = Field(min_length=1)
    returned_ids: list[NonEmptyString] = Field(min_length=1)
    foreign_ids: list[NonEmptyString] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_ids(self) -> Self:
        _require_unique(self.allowed_ids, "allowed_ids")
        _require_unique(self.returned_ids, "returned_ids")
        _require_unique(self.foreign_ids, "foreign_ids")
        if set(self.allowed_ids) & set(self.foreign_ids):
            raise ValueError("allowed_ids and foreign_ids must be disjoint")
        return self


class ProviderFailureCase(_EvaluationModel):
    case_id: NonEmptyString
    expected_error_code: NonEmptyString
    observed_error_code: NonEmptyString


class InferenceBaselineCase(_EvaluationModel):
    """One deterministic, precomputed v0.3 inference baseline scenario."""

    case_id: NonEmptyString
    scenario: NonEmptyString
    expected_candidate_gate: bool
    observed_candidate_gate: bool
    expected_explicit_precedence: bool | None = None
    observed_explicit_precedence: bool | None = None
    expected_conflict_retention: bool | None = None
    observed_conflict_retention: bool | None = None
    expected_evidence_count: int = Field(ge=1, strict=True)
    observed_evidence_count: int = Field(ge=0, strict=True)
    rebuild_digest_before: NonEmptyString
    rebuild_digest_after: NonEmptyString
    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    outcome_correct: bool

    @model_validator(mode="after")
    def validate_optional_pairs(self) -> Self:
        if (self.expected_explicit_precedence is None) != (
            self.observed_explicit_precedence is None
        ):
            raise ValueError(
                "expected_explicit_precedence and observed_explicit_precedence "
                "must be provided together"
            )
        if (self.expected_conflict_retention is None) != (
            self.observed_conflict_retention is None
        ):
            raise ValueError(
                "expected_conflict_retention and observed_conflict_retention "
                "must be provided together"
            )
        return self


_CONTEXT_SECTIONS = frozenset(
    {
        "hard_constraints",
        "explicit_preferences",
        "inferred_preferences",
        "recent_interests",
        "long_term_interests",
        "conflicts",
        "memories",
        "structured_constraints",
        "structured_interests",
        "structured_conflicts",
        "evidence_ids",
        "metadata",
        "truncation",
        "source_summary",
    }
)


class ContextBaselineCase(_EvaluationModel):
    """One deterministic v0.4 Context build, measured as ids, counts and digests.

    Nothing in a case may carry user text: every string is a case/scenario name, a
    selector label, or a lowercase SHA-256 digest.
    """

    case_id: NonEmptyString
    scenario: NonEmptyString
    selectors: list[NonEmptyString] = Field(min_length=1)
    expected_sections: list[NonEmptyString] = Field(min_length=1)
    token_budget: int | None = Field(default=None, ge=1, le=1_000_000, strict=True)
    expected_field_count: int = Field(ge=1, strict=True)
    observed_field_count: int = Field(ge=0, strict=True)
    returned_item_count: int = Field(ge=0, strict=True)
    scope_violations: int = Field(ge=0, strict=True)
    mandatory_expected: int = Field(ge=0, strict=True)
    mandatory_retained: int = Field(ge=0, strict=True)
    evidence_reference_count: int = Field(ge=0, strict=True)
    evidence_closed: bool
    explicit_precedence_correct: bool
    conflict_expected: int = Field(ge=0, strict=True)
    conflict_retained: int = Field(ge=0, strict=True)
    ranking_stable: bool
    replay_digest_before: NonEmptyString
    replay_digest_after: NonEmptyString
    estimated_tokens: int = Field(ge=0, strict=True)
    truncation_reason: ContextTruncationReason
    budget_respected: bool

    @field_validator("truncation_reason", mode="before")
    @classmethod
    def parse_truncation_reason(cls, value: object) -> ContextTruncationReason:
        return ContextTruncationReason(value)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        _require_unique(self.selectors, "selectors")
        _require_unique(self.expected_sections, "expected_sections")
        unknown = set(self.expected_sections) - _CONTEXT_SECTIONS
        if unknown:
            raise ValueError(f"unknown context sections: {sorted(unknown)}")
        if self.mandatory_retained > self.mandatory_expected:
            raise ValueError("mandatory_retained cannot exceed mandatory_expected")
        if self.observed_field_count > self.expected_field_count:
            raise ValueError("observed_field_count cannot exceed expected_field_count")
        if self.scope_violations > self.returned_item_count:
            raise ValueError("scope_violations cannot exceed returned_item_count")
        if self.conflict_retained > self.conflict_expected:
            raise ValueError("conflict_retained cannot exceed conflict_expected")
        if not _DIGEST_RE.fullmatch(self.replay_digest_before):
            raise ValueError("replay_digest_before must be a lowercase SHA-256 digest")
        if not _DIGEST_RE.fullmatch(self.replay_digest_after):
            raise ValueError("replay_digest_after must be a lowercase SHA-256 digest")
        if self.token_budget is None and not self.budget_respected:
            raise ValueError("an unbudgeted build always respects its budget")
        return self


class FeatureExtractionCase(_EvaluationModel):
    """Extracted feature coordinates: expected vs observed, for P/R/F1."""

    case_id: NonEmptyString
    expected_feature_keys: list[NonEmptyString] = Field(min_length=1)
    observed_feature_keys: list[NonEmptyString] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_keys(self) -> Self:
        _require_unique(self.expected_feature_keys, "expected_feature_keys")
        _require_unique(self.observed_feature_keys, "observed_feature_keys")
        return self


class PreferenceLabel(_EvaluationModel):
    dimension: NonEmptyString
    value_key: NonEmptyString
    polarity: NonEmptyString
    value: NonEmptyString | None = None

    @property
    def coordinate(self) -> str:
        return f"{self.dimension}:{self.value_key}"


def _empty_preference_labels() -> list[PreferenceLabel]:
    return []


class PreferenceInferenceCase(_EvaluationModel):
    """Inferred preferences matched on coordinate AND polarity/value."""

    case_id: NonEmptyString
    expected: list[PreferenceLabel] = Field(default_factory=_empty_preference_labels)
    observed: list[PreferenceLabel] = Field(default_factory=_empty_preference_labels)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        _require_unique([item.coordinate for item in self.expected], "expected coords")
        _require_unique([item.coordinate for item in self.observed], "observed coords")
        if not self.expected and not self.observed:
            raise ValueError(
                "preference inference case must contain at least one label"
            )
        return self


class EvidenceCoverageCase(_EvaluationModel):
    """Coverage of required evidence references; the denominator is expected."""

    case_id: NonEmptyString
    expected_evidence: list[NonEmptyString] = Field(min_length=1)
    covered_evidence: list[NonEmptyString] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        _require_unique(self.expected_evidence, "expected_evidence")
        _require_unique(self.covered_evidence, "covered_evidence")
        return self


class CalibrationLabelCase(_EvaluationModel):
    """A single probabilistic confidence with a binary correctness label."""

    case_id: NonEmptyString
    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    correct: bool


class RelevanceLabel(_EvaluationModel):
    item_id: NonEmptyString
    relevance: int = Field(ge=0, strict=True)


def _empty_relevance() -> list[RelevanceLabel]:
    return []


class ContextQualityCase(_EvaluationModel):
    """Ranked Context items with graded relevance, constraints and conflicts.

    Every string is an item id, a selector/constraint label, or a coordinate; no
    case may carry user text or candidate bodies.
    """

    case_id: NonEmptyString
    ranked: list[RelevanceLabel] = Field(default_factory=_empty_relevance)
    required_constraints: list[NonEmptyString] = Field(default_factory=list)
    forbidden_constraints: list[NonEmptyString] = Field(default_factory=list)
    retained_constraints: list[NonEmptyString] = Field(default_factory=list)
    violated_constraints: list[NonEmptyString] = Field(default_factory=list)
    expected_conflicts: list[NonEmptyString] = Field(default_factory=list)
    surfaced_conflicts: list[NonEmptyString] = Field(default_factory=list)
    relevant_item_count: int = Field(ge=1, strict=True)
    estimated_tokens: int = Field(ge=1, strict=True)
    estimator_name: NonEmptyString = "unspecified"
    estimator_version: NonEmptyString = "unspecified"

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        _require_unique([item.item_id for item in self.ranked], "ranked item_id")
        for field_name in (
            "required_constraints",
            "forbidden_constraints",
            "retained_constraints",
            "violated_constraints",
            "expected_conflicts",
            "surfaced_conflicts",
        ):
            _require_unique(getattr(self, field_name), field_name)
        if not set(self.violated_constraints).issubset(
            set(self.required_constraints) | set(self.forbidden_constraints)
        ):
            raise ValueError("violated_constraints must reference known constraints")
        return self


class ProviderRunRecord(_EvaluationModel):
    """One provider's structured result for one shared dataset case.

    ``provider_name``/``provider_version`` are descriptors only and bind no SDK or
    implementation class. ``predicted`` holds structured labels/coordinates — never
    a prompt, raw response, or candidate body. ``cost`` is optional and must state
    its unit; it is not comparable across providers unless units match.
    """

    case_id: NonEmptyString
    input_contract_version: NonEmptyString
    provider_name: NonEmptyString
    provider_version: NonEmptyString
    status: TraceStatus
    predicted: list[NonEmptyString] = Field(default_factory=list)
    error_code: NonEmptyString | None = None
    cost: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    cost_unit: NonEmptyString | None = None
    ran_at: UtcDatetime

    @field_validator("status", mode="before")
    @classmethod
    def parse_status(cls, value: object) -> TraceStatus:
        return TraceStatus(value)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        _require_unique(self.predicted, "predicted")
        if self.error_code is not None and self.status is not TraceStatus.ERROR:
            raise ValueError("error_code is only allowed when status is error")
        if self.status is TraceStatus.ERROR and self.error_code is None:
            raise ValueError("error status requires an error_code")
        if (self.cost is None) != (self.cost_unit is None):
            raise ValueError("cost and cost_unit must be provided together")
        return self


class ProviderComparisonSpec(_EvaluationModel):
    """Fair-comparison contract: identical cases, dataset, metric and target."""

    dataset_version: NonEmptyString
    contract_version: NonEmptyString
    metric: NonEmptyString
    case_ids: list[NonEmptyString] = Field(min_length=1)
    target: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        _require_unique(self.case_ids, "case_ids")
        return self


class ProviderScore(_EvaluationModel):
    """A single provider's fair-comparison result; carries no raw outputs."""

    provider_name: NonEmptyString
    provider_version: NonEmptyString
    input_contract_version: NonEmptyString
    score: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    passed: bool
    cases_evaluated: int = Field(ge=0, strict=True)
    cases_failed: int = Field(ge=0, strict=True)
    cases_skipped: int = Field(ge=0, strict=True)
    cases_missing: int = Field(ge=0, strict=True)

    @property
    def descriptor(self) -> str:
        return f"{self.provider_name}@{self.provider_version}"


class ProviderComparisonReport(_EvaluationModel):
    dataset_version: NonEmptyString
    contract_version: NonEmptyString
    metric: NonEmptyString
    target: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    case_count: int = Field(ge=1, strict=True)
    data_source: NonEmptyString = "offline"
    scores: list[ProviderScore] = Field(min_length=1)
    ranking: list[NonEmptyString] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        descriptors = [score.descriptor for score in self.scores]
        _require_unique(descriptors, "provider descriptors")
        return self


class OnlineFeedbackAggregate(_EvaluationModel):
    """Privacy-bounded online feedback counts for one window and scope.

    Counts are aggregated by the caller's authorized query layer; Core never
    aggregates across tenants unless ``scope_kind`` is ``tenant`` AND
    ``authorized_tenant`` is set. ``window_end`` is exclusive. Absence of feedback
    is tracked separately from explicit rejection (no implicit negative label).
    """

    window_start: UtcDatetime
    window_end: UtcDatetime
    scope_kind: Literal["subject", "tenant"] = "subject"
    authorized_tenant: bool = False
    consent_filtered: bool = True
    exposures: int = Field(ge=0, strict=True)
    shown: int = Field(ge=0, strict=True)
    accepted: int = Field(ge=0, strict=True)
    rejected: int = Field(ge=0, strict=True)
    skipped: int = Field(ge=0, strict=True)
    modified: int = Field(ge=0, strict=True)
    corrected: int = Field(ge=0, strict=True)
    latency_sum_seconds: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    latency_count: int = Field(default=0, ge=0, strict=True)

    @model_validator(mode="after")
    def validate_case(self) -> Self:
        if self.window_end <= self.window_start:
            raise ValueError("window_end must be after window_start (end is exclusive)")
        if self.shown > self.exposures:
            raise ValueError("shown cannot exceed exposures")
        decisions = (
            self.accepted
            + self.rejected
            + self.skipped
            + self.modified
            + self.corrected
        )
        if decisions > self.shown:
            raise ValueError("decided feedback cannot exceed shown events")
        if self.latency_count > decisions:
            raise ValueError("latency_count cannot exceed decided events")
        if self.scope_kind == "tenant" and not self.authorized_tenant:
            raise ValueError("tenant aggregation requires explicit authorization")
        return self


class EvaluationDataset(_EvaluationModel):
    dataset_name: NonEmptyString = "evaluation"
    dataset_version: NonEmptyString = "legacy-1"
    domain: NonEmptyString = "generic"
    task: NonEmptyString = "mixed"
    contract_version: NonEmptyString = "evaluation-1"
    pipeline_version: NonEmptyString = "unspecified"
    context_algorithm_version: NonEmptyString = "unspecified"
    context_policy_version: NonEmptyString = "unspecified"
    token_estimator_name: NonEmptyString = "unspecified"
    token_estimator_version: NonEmptyString = "unspecified"
    extractor_versions: list[NonEmptyString] = Field(
        default_factory=list[NonEmptyString]
    )
    aggregator_versions: list[NonEmptyString] = Field(
        default_factory=list[NonEmptyString]
    )
    profile_algorithm_version: NonEmptyString = "unspecified"
    external_scenarios: list[NonEmptyString] = Field(
        default_factory=list[NonEmptyString]
    )
    memory_extraction: list[MemoryExtractionCase] = Field(
        default_factory=list[MemoryExtractionCase]
    )
    memory_retrieval: list[RetrievalCase] = Field(default_factory=list[RetrievalCase])
    preference_conflicts: list[ConflictCase] = Field(default_factory=list[ConflictCase])
    constraint_retention: list[ConstraintRetentionCase] = Field(
        default_factory=list[ConstraintRetentionCase]
    )
    profiles: list[ProfileCase] = Field(default_factory=list[ProfileCase])
    tenant_isolation: list[TenantIsolationCase] = Field(
        default_factory=list[TenantIsolationCase]
    )
    provider_failures: list[ProviderFailureCase] = Field(
        default_factory=list[ProviderFailureCase]
    )
    inference_baseline: list[InferenceBaselineCase] = Field(
        default_factory=list[InferenceBaselineCase]
    )
    context_baseline: list[ContextBaselineCase] = Field(
        default_factory=list[ContextBaselineCase]
    )
    feature_extraction: list[FeatureExtractionCase] = Field(
        default_factory=list[FeatureExtractionCase]
    )
    preference_inference: list[PreferenceInferenceCase] = Field(
        default_factory=list[PreferenceInferenceCase]
    )
    evidence_coverage: list[EvidenceCoverageCase] = Field(
        default_factory=list[EvidenceCoverageCase]
    )
    calibration_labels: list[CalibrationLabelCase] = Field(
        default_factory=list[CalibrationLabelCase]
    )
    context_quality: list[ContextQualityCase] = Field(
        default_factory=list[ContextQualityCase]
    )

    @model_validator(mode="after")
    def validate_case_ids(self) -> Self:
        collections = {
            "memory_extraction": self.memory_extraction,
            "memory_retrieval": self.memory_retrieval,
            "preference_conflicts": self.preference_conflicts,
            "constraint_retention": self.constraint_retention,
            "profiles": self.profiles,
            "tenant_isolation": self.tenant_isolation,
            "provider_failures": self.provider_failures,
            "context_baseline": self.context_baseline,
            "feature_extraction": self.feature_extraction,
            "preference_inference": self.preference_inference,
            "evidence_coverage": self.evidence_coverage,
            "calibration_labels": self.calibration_labels,
            "context_quality": self.context_quality,
        }
        for name, cases in collections.items():
            _require_unique([case.case_id for case in cases], f"{name} case_id")
        _require_unique(
            [case.case_id for case in self.inference_baseline],
            "inference_baseline case_id",
        )
        if not any(
            (
                self.memory_extraction,
                self.memory_retrieval,
                self.preference_conflicts,
                self.constraint_retention,
                self.profiles,
                self.tenant_isolation,
                self.provider_failures,
                self.inference_baseline,
                self.context_baseline,
                self.feature_extraction,
                self.preference_inference,
                self.evidence_coverage,
                self.calibration_labels,
                self.context_quality,
            )
        ):
            raise ValueError("evaluation dataset must contain at least one case")
        return self


class MetricResult(_EvaluationModel):
    name: NonEmptyString
    definition: NonEmptyString = "ratio of the metric numerator to denominator"
    value: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    numerator: float = Field(ge=0.0, allow_inf_nan=False)
    denominator: float = Field(gt=0.0, allow_inf_nan=False)
    sample_count: int = Field(default=1, ge=1, strict=True)
    target: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    passed: bool

    @model_validator(mode="after")
    def validate_ratio(self) -> Self:
        if self.numerator > self.denominator:
            raise ValueError("numerator cannot exceed denominator")
        return self


class CalibrationBin(_EvaluationModel):
    """Descriptive confidence calibration bin; it never affects pass/fail."""

    lower_bound: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    upper_bound: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    sample_count: int = Field(ge=1, strict=True)
    mean_confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    empirical_accuracy: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if self.lower_bound >= self.upper_bound:
            raise ValueError("calibration lower_bound must be below upper_bound")
        return self


class EvaluationReport(_EvaluationModel):
    dataset_name: NonEmptyString = "evaluation"
    dataset_version: NonEmptyString = "legacy-1"
    domain: NonEmptyString = "generic"
    task: NonEmptyString = "mixed"
    contract_version: NonEmptyString = "evaluation-1"
    data_source: NonEmptyString = "offline"
    source_hash: NonEmptyString | None = None
    skipped: list[NonEmptyString] = Field(default_factory=list)
    pipeline_version: NonEmptyString = "unspecified"
    context_algorithm_version: NonEmptyString = "unspecified"
    context_policy_version: NonEmptyString = "unspecified"
    token_estimator_name: NonEmptyString = "unspecified"
    token_estimator_version: NonEmptyString = "unspecified"
    extractor_versions: list[NonEmptyString] = Field(
        default_factory=list[NonEmptyString]
    )
    aggregator_versions: list[NonEmptyString] = Field(
        default_factory=list[NonEmptyString]
    )
    profile_algorithm_version: NonEmptyString = "unspecified"
    external_scenarios: list[NonEmptyString] = Field(
        default_factory=list[NonEmptyString]
    )
    sample_count: int = Field(ge=1, strict=True)
    metrics: list[MetricResult] = Field(min_length=1)
    calibration: list[CalibrationBin] = Field(default_factory=list[CalibrationBin])

    @model_validator(mode="after")
    def validate_metrics(self) -> Self:
        _require_unique([metric.name for metric in self.metrics], "metric names")
        return self

    @property
    def passed(self) -> bool:
        return all(metric.passed for metric in self.metrics)


__all__ = [
    "CalibrationLabelCase",
    "ConflictCase",
    "CalibrationBin",
    "ConstraintRetentionCase",
    "ContextBaselineCase",
    "ContextQualityCase",
    "EvidenceCoverageCase",
    "EvaluationDataset",
    "EvaluationReport",
    "FeatureExtractionCase",
    "InferenceBaselineCase",
    "MemoryExtractionCase",
    "MetricResult",
    "OnlineFeedbackAggregate",
    "PreferenceInferenceCase",
    "PreferenceLabel",
    "ProfileCase",
    "ProfilePreference",
    "ProviderComparisonReport",
    "ProviderComparisonSpec",
    "ProviderFailureCase",
    "ProviderRunRecord",
    "ProviderScore",
    "RelevanceLabel",
    "RetrievalCase",
    "TenantIsolationCase",
]
