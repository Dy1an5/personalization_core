"""Pure metric implementations for deterministic evaluation."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from .models import (
    CalibrationBin,
    CalibrationLabelCase,
    ConflictCase,
    ConstraintRetentionCase,
    ContextBaselineCase,
    ContextQualityCase,
    EvidenceCoverageCase,
    FeatureExtractionCase,
    InferenceBaselineCase,
    MemoryExtractionCase,
    MetricResult,
    OnlineFeedbackAggregate,
    PreferenceInferenceCase,
    PreferenceLabel,
    ProfileCase,
    ProviderFailureCase,
    RetrievalCase,
    TenantIsolationCase,
)


def _result(
    name: str,
    numerator: int | float,
    denominator: int | float,
    target: float,
    *,
    lower_is_better: bool = False,
    definition: str = "ratio of the metric numerator to denominator",
    sample_count: int = 1,
) -> MetricResult:
    if denominator <= 0:
        raise ValueError(f"{name} requires a positive denominator")
    value = round(float(numerator) / float(denominator), 12)
    passed = value <= target if lower_is_better else value >= target
    return MetricResult(
        name=name,
        definition=definition,
        value=value,
        numerator=float(numerator),
        denominator=float(denominator),
        sample_count=sample_count,
        target=target,
        passed=passed,
    )


def _intersection_size(left: Iterable[str], right: Iterable[str]) -> int:
    return len(set(left) & set(right))


def memory_extraction_precision(
    cases: Sequence[MemoryExtractionCase], target: float = 0.90
) -> MetricResult:
    true_positive = sum(
        _intersection_size(case.expected_keys, case.predicted_keys) for case in cases
    )
    predicted = sum(len(case.predicted_keys) for case in cases)
    return _result(
        "memory_extraction_precision",
        true_positive,
        predicted,
        target,
        definition="predicted memory keys that match the expected key set",
        sample_count=len(cases),
    )


def memory_extraction_recall(
    cases: Sequence[MemoryExtractionCase], target: float = 0.90
) -> MetricResult:
    true_positive = sum(
        _intersection_size(case.expected_keys, case.predicted_keys) for case in cases
    )
    expected = sum(len(case.expected_keys) for case in cases)
    return _result(
        "memory_extraction_recall",
        true_positive,
        expected,
        target,
        definition="expected memory keys recovered by the prediction",
        sample_count=len(cases),
    )


def _retrieval_k(cases: Sequence[RetrievalCase]) -> int:
    values = {case.k for case in cases}
    return next(iter(values)) if len(values) == 1 else 0


def retrieval_recall_at_k(
    cases: Sequence[RetrievalCase], target: float = 0.85
) -> MetricResult:
    k = _retrieval_k(cases)
    name = f"memory_retrieval_recall_at_{k}" if k else "memory_retrieval_recall_at_k"
    hits = sum(
        _intersection_size(case.relevant_ids, case.ranked_ids[: case.k])
        for case in cases
    )
    relevant = sum(len(case.relevant_ids) for case in cases)
    return _result(
        name,
        hits,
        relevant,
        target,
        definition=f"relevant retrieval ids retained in the first {k} ranks",
        sample_count=len(cases),
    )


def retrieval_mrr(cases: Sequence[RetrievalCase], target: float = 0.85) -> MetricResult:
    reciprocal_sum = 0.0
    for case in cases:
        relevant = set(case.relevant_ids)
        rank = next(
            (
                index
                for index, item in enumerate(case.ranked_ids, 1)
                if item in relevant
            ),
            None,
        )
        reciprocal_sum += 0.0 if rank is None else 1.0 / rank
    return _result(
        "memory_retrieval_mrr",
        reciprocal_sum,
        len(cases),
        target,
        definition="mean reciprocal rank of the first relevant retrieval",
        sample_count=len(cases),
    )


def preference_conflict_accuracy(
    cases: Sequence[ConflictCase], target: float = 1.0
) -> MetricResult:
    correct = sum(
        case.expected_resolution == case.observed_resolution for case in cases
    )
    return _result(
        "preference_conflict_accuracy",
        correct,
        len(cases),
        target,
        definition="preference resolution values matching the expected resolution",
        sample_count=len(cases),
    )


def context_constraint_retention(
    cases: Sequence[ConstraintRetentionCase], target: float = 1.0
) -> MetricResult:
    retained = sum(
        _intersection_size(case.constraint_ids, case.retained_ids) for case in cases
    )
    constraints = sum(len(case.constraint_ids) for case in cases)
    return _result(
        "context_constraint_retention_rate",
        retained,
        constraints,
        target,
        definition="known context constraints retained by the result",
        sample_count=len(cases),
    )


def _profile_changes(case: ProfileCase) -> set[str]:
    before = {item.coordinate: item.state for item in case.before}
    after = {item.coordinate: item.state for item in case.after}
    return {
        coordinate
        for coordinate in before.keys() | after.keys()
        if before.get(coordinate) != after.get(coordinate)
    }


def profile_stability(
    cases: Sequence[ProfileCase], target: float = 1.0
) -> MetricResult:
    unchanged = 0
    coordinates = 0
    for case in cases:
        if case.expected_changed:
            continue
        before = {item.coordinate: item.state for item in case.before}
        after = {item.coordinate: item.state for item in case.after}
        keys = before.keys() | after.keys()
        unchanged += sum(before.get(key) == after.get(key) for key in keys)
        coordinates += len(keys)
    return _result(
        "profile_stability",
        unchanged,
        coordinates,
        target,
        definition="profile coordinates unchanged when no change is expected",
        sample_count=len(cases),
    )


def profile_change_sensitivity(
    cases: Sequence[ProfileCase], target: float = 1.0
) -> MetricResult:
    detected = 0
    expected = 0
    for case in cases:
        changes = _profile_changes(case)
        expected += max(len(case.expected_changed), 1)
        if case.expected_changed:
            detected += len(changes & set(case.expected_changed))
        elif not changes:
            detected += 1
    return _result(
        "profile_change_sensitivity",
        detected,
        expected,
        target,
        definition="expected profile changes detected without false change claims",
        sample_count=len(cases),
    )


def tenant_isolation_leakage_rate(
    cases: Sequence[TenantIsolationCase], target: float = 0.0
) -> MetricResult:
    leaked = sum(len(set(case.returned_ids) - set(case.allowed_ids)) for case in cases)
    returned = sum(len(case.returned_ids) for case in cases)
    return _result(
        "tenant_isolation_leakage_rate",
        leaked,
        returned,
        target,
        lower_is_better=True,
        definition="returned ids outside the allowed scope",
        sample_count=len(cases),
    )


def provider_failure_mapping_accuracy(
    cases: Sequence[ProviderFailureCase], target: float = 1.0
) -> MetricResult:
    correct = sum(
        case.expected_error_code == case.observed_error_code for case in cases
    )
    return _result(
        "provider_failure_mapping_accuracy",
        correct,
        len(cases),
        target,
        definition="provider failures mapped to their expected stable error code",
        sample_count=len(cases),
    )


def _defined_cases(
    cases: Sequence[InferenceBaselineCase],
    expected: str,
    observed: str,
) -> list[InferenceBaselineCase]:
    return [
        case
        for case in cases
        if getattr(case, expected) is not None and getattr(case, observed) is not None
    ]


def candidate_gate_accuracy(
    cases: Sequence[InferenceBaselineCase], target: float = 1.0
) -> MetricResult:
    correct = sum(
        case.expected_candidate_gate == case.observed_candidate_gate for case in cases
    )
    return _result(
        "candidate_gate_accuracy",
        correct,
        len(cases),
        target,
        definition="candidate versus non-candidate gate decisions matching the fixture",
        sample_count=len(cases),
    )


def explicit_precedence_accuracy(
    cases: Sequence[InferenceBaselineCase], target: float = 1.0
) -> MetricResult:
    selected = _defined_cases(
        cases, "expected_explicit_precedence", "observed_explicit_precedence"
    )
    correct = sum(
        case.expected_explicit_precedence == case.observed_explicit_precedence
        for case in selected
    )
    return _result(
        "explicit_precedence_accuracy",
        correct,
        len(selected),
        target,
        definition="explicit preference precedence decisions matching the fixture",
        sample_count=len(selected),
    )


def conflict_retention_rate(
    cases: Sequence[InferenceBaselineCase], target: float = 1.0
) -> MetricResult:
    selected = _defined_cases(
        cases, "expected_conflict_retention", "observed_conflict_retention"
    )
    retained = sum(
        case.expected_conflict_retention == case.observed_conflict_retention
        for case in selected
    )
    return _result(
        "conflict_retention_rate",
        retained,
        len(selected),
        target,
        definition="conflict retention decisions matching the fixture",
        sample_count=len(selected),
    )


def evidence_coverage(
    cases: Sequence[InferenceBaselineCase], target: float = 1.0
) -> MetricResult:
    covered = sum(
        min(case.expected_evidence_count, case.observed_evidence_count)
        for case in cases
    )
    expected = sum(case.expected_evidence_count for case in cases)
    return _result(
        "evidence_coverage",
        covered,
        expected,
        target,
        definition="expected evidence references covered by the derived result",
        sample_count=len(cases),
    )


def rebuild_determinism(
    cases: Sequence[InferenceBaselineCase], target: float = 1.0
) -> MetricResult:
    deterministic = sum(
        case.rebuild_digest_before == case.rebuild_digest_after for case in cases
    )
    return _result(
        "rebuild_determinism",
        deterministic,
        len(cases),
        target,
        definition="rebuild output digests that remain identical across repeated runs",
        sample_count=len(cases),
    )


def context_field_completeness(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    observed = sum(
        min(case.observed_field_count, case.expected_field_count) for case in cases
    )
    expected = sum(case.expected_field_count for case in cases)
    return _result(
        "context_field_completeness",
        observed,
        expected,
        target,
        definition="required Context item fields present in the emitted bundle",
        sample_count=len(cases),
    )


def context_mandatory_retention(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    retained = sum(case.mandatory_retained for case in cases)
    expected = sum(case.mandatory_expected for case in cases)
    return _result(
        "context_mandatory_retention",
        retained,
        expected,
        target,
        definition="mandatory constraints, preferences and conflicts kept under budget",
        sample_count=len(cases),
    )


def context_evidence_closure(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    closed = sum(case.evidence_closed for case in cases)
    return _result(
        "context_evidence_closure",
        closed,
        len(cases),
        target,
        definition="bundles whose evidence ids cover every emitted item reference",
        sample_count=len(cases),
    )


def context_scope_leakage_rate(
    cases: Sequence[ContextBaselineCase], target: float = 0.0
) -> MetricResult:
    violations = sum(case.scope_violations for case in cases)
    returned = sum(case.returned_item_count for case in cases)
    return _result(
        "context_scope_leakage_rate",
        violations,
        returned or len(cases),
        target,
        lower_is_better=True,
        definition="emitted items outside the requested tenant, namespace and subject",
        sample_count=len(cases),
    )


def context_explicit_precedence(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    correct = sum(case.explicit_precedence_correct for case in cases)
    return _result(
        "context_explicit_precedence",
        correct,
        len(cases),
        target,
        definition="explicit statements that outrank inferred behaviour per coordinate",
        sample_count=len(cases),
    )


def context_conflict_retention(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    complete = sum(case.conflict_retained == case.conflict_expected for case in cases)
    return _result(
        "context_conflict_retention",
        complete,
        len(cases),
        target,
        definition=(
            "cases where every expected explicit/behaviour conflict is still emitted"
        ),
        sample_count=len(cases),
    )


def context_ranking_determinism(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    stable = sum(case.ranking_stable for case in cases)
    return _result(
        "context_ranking_determinism",
        stable,
        len(cases),
        target,
        definition="repeated builds at one as_of that emit an identical ordering",
        sample_count=len(cases),
    )


def context_replay_digest(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    identical = sum(
        case.replay_digest_before == case.replay_digest_after for case in cases
    )
    return _result(
        "context_replay_digest",
        identical,
        len(cases),
        target,
        definition="replay digests that stay identical across repeated builds",
        sample_count=len(cases),
    )


def context_budget_compliance(
    cases: Sequence[ContextBaselineCase], target: float = 1.0
) -> MetricResult:
    respected = sum(case.budget_respected for case in cases)
    return _result(
        "context_budget_compliance",
        respected,
        len(cases),
        target,
        definition=(
            "builds that fit their token budget, or stop without dropping mandatory "
            "items when the mandatory set alone is too large"
        ),
        sample_count=len(cases),
    )


CONTEXT_METRICS = (
    context_field_completeness,
    context_mandatory_retention,
    context_evidence_closure,
    context_scope_leakage_rate,
    context_explicit_precedence,
    context_conflict_retention,
    context_ranking_determinism,
    context_replay_digest,
    context_budget_compliance,
)


def context_baseline_metrics(
    cases: Sequence[ContextBaselineCase],
) -> list[MetricResult]:
    """Compute every v0.4 Context metric over one baseline dataset."""

    return [metric(cases) for metric in CONTEXT_METRICS]


def _pref_key(label: PreferenceLabel) -> tuple[str, str, str, str]:
    return (
        label.dimension,
        label.value_key,
        label.polarity,
        str(label.value),
    )


def _feature_confusion(
    cases: Sequence[FeatureExtractionCase],
) -> tuple[int, int, int]:
    tp = fp = fn = 0
    for case in cases:
        expected = set(case.expected_feature_keys)
        observed = set(case.observed_feature_keys)
        tp += len(expected & observed)
        fp += len(observed - expected)
        fn += len(expected - observed)
    return tp, fp, fn


def feature_extraction_precision(
    cases: Sequence[FeatureExtractionCase], target: float = 0.90
) -> MetricResult:
    tp, fp, _ = _feature_confusion(cases)
    return _result(
        "feature_extraction_precision",
        tp,
        tp + fp,
        target,
        definition="observed feature keys that match the expected feature key set",
        sample_count=len(cases),
    )


def feature_extraction_recall(
    cases: Sequence[FeatureExtractionCase], target: float = 0.90
) -> MetricResult:
    tp, _, fn = _feature_confusion(cases)
    return _result(
        "feature_extraction_recall",
        tp,
        tp + fn,
        target,
        definition="expected feature keys recovered by the observed set",
        sample_count=len(cases),
    )


def feature_extraction_f1(
    cases: Sequence[FeatureExtractionCase], target: float = 0.90
) -> MetricResult:
    tp, fp, fn = _feature_confusion(cases)
    return _result(
        "feature_extraction_f1",
        2 * tp,
        2 * tp + fp + fn,
        target,
        definition="harmonic mean of feature extraction precision and recall",
        sample_count=len(cases),
    )


def preference_accuracy(
    cases: Sequence[PreferenceInferenceCase], target: float = 0.90
) -> MetricResult:
    """F1 over preferences matched on coordinate AND polarity/value.

    A label only counts when its full key matches; matching only the count or
    coordinate while the polarity/value differs is a miss.
    """

    tp = fp = fn = 0
    for case in cases:
        expected = {_pref_key(label) for label in case.expected}
        observed = {_pref_key(label) for label in case.observed}
        tp += len(expected & observed)
        fp += len(observed - expected)
        fn += len(expected - observed)
    return _result(
        "preference_accuracy",
        2 * tp,
        2 * tp + fp + fn,
        target,
        definition="F1 over preference labels matched on coordinate and polarity/value",
        sample_count=len(cases),
    )


def required_evidence_coverage(
    cases: Sequence[EvidenceCoverageCase], target: float = 1.0
) -> MetricResult:
    """Fraction of required evidence references that are covered (deduplicated).

    The denominator is the count of expected references, so an empty expected set
    is unavailable (raises) rather than a fabricated perfect score.
    """

    numerator = sum(
        _intersection_size(case.expected_evidence, case.covered_evidence)
        for case in cases
    )
    denominator = sum(len(set(case.expected_evidence)) for case in cases)
    return _result(
        "required_evidence_coverage",
        numerator,
        denominator,
        target,
        definition="expected evidence references covered, over all expected references",
        sample_count=len(cases),
    )


_CALIBRATION_BOUNDARIES: tuple[tuple[float, float], ...] = (
    (0.0, 0.2),
    (0.2, 0.4),
    (0.4, 0.6),
    (0.6, 0.8),
    (0.8, 1.0),
)


def calibration_bins(
    cases: Sequence[CalibrationLabelCase],
) -> list[CalibrationBin]:
    """Descriptive fixed-width confidence bins; they never set a policy threshold."""

    result: list[CalibrationBin] = []
    for lower, upper in _CALIBRATION_BOUNDARIES:
        selected = [
            case
            for case in cases
            if lower <= case.confidence < upper
            or (upper == 1.0 and case.confidence == 1.0)
        ]
        if not selected:
            continue
        result.append(
            CalibrationBin(
                lower_bound=lower,
                upper_bound=upper,
                sample_count=len(selected),
                mean_confidence=round(
                    sum(case.confidence for case in selected) / len(selected), 12
                ),
                empirical_accuracy=round(
                    sum(int(case.correct) for case in selected) / len(selected), 12
                ),
            )
        )
    return result


def expected_calibration_error(
    cases: Sequence[CalibrationLabelCase], target: float = 0.10
) -> MetricResult:
    """Weighted mean |mean confidence - accuracy| across bins (lower is better)."""

    bins = calibration_bins(cases)
    total = sum(bin.sample_count for bin in bins)
    if total <= 0:
        raise ValueError("expected_calibration_error requires at least one sample")
    numerator = sum(
        bin.sample_count * abs(bin.mean_confidence - bin.empirical_accuracy)
        for bin in bins
    )
    return _result(
        "expected_calibration_error",
        numerator,
        total,
        target,
        lower_is_better=True,
        definition="bin-weighted mean absolute gap between confidence and accuracy",
        sample_count=len(cases),
    )


def brier_score(
    cases: Sequence[CalibrationLabelCase], target: float = 0.10
) -> MetricResult:
    """Mean squared error between confidence and the binary correct label."""

    if not cases:
        raise ValueError("brier_score requires at least one sample")
    numerator = sum(
        (case.confidence - (1.0 if case.correct else 0.0)) ** 2 for case in cases
    )
    return _result(
        "brier_score",
        numerator,
        len(cases),
        target,
        lower_is_better=True,
        definition="mean squared difference between confidence and correct(0/1)",
        sample_count=len(cases),
    )


def _dcg(relevances: Sequence[int]) -> float:
    return sum(
        (2**rel - 1) / math.log2(rank + 2) for rank, rel in enumerate(relevances)
    )


def context_relevance_ndcg(
    cases: Sequence[ContextQualityCase], target: float = 0.80
) -> MetricResult:
    """Normalized discounted cumulative gain over graded relevance ranking."""

    total_dcg = 0.0
    total_idcg = 0.0
    for case in cases:
        relevances = [item.relevance for item in case.ranked]
        total_dcg += _dcg(relevances)
        total_idcg += _dcg(sorted(relevances, reverse=True))
    return _result(
        "context_relevance_ndcg",
        total_dcg,
        total_idcg,
        target,
        definition="NDCG of the returned ranking against the ideal relevance ordering",
        sample_count=len(cases),
    )


def context_constraint_compliance(
    cases: Sequence[ContextQualityCase], target: float = 1.0
) -> MetricResult:
    """Required constraints retained plus forbidden constraints avoided."""

    numerator = 0
    denominator = 0
    for case in cases:
        required_retained = len(
            set(case.required_constraints) & set(case.retained_constraints)
        )
        forbidden_violated = len(
            set(case.forbidden_constraints) & set(case.violated_constraints)
        )
        numerator += required_retained + (
            len(case.forbidden_constraints) - forbidden_violated
        )
        denominator += len(case.required_constraints) + len(case.forbidden_constraints)
    return _result(
        "context_constraint_compliance",
        numerator,
        denominator,
        target,
        definition="retained required plus non-violated forbidden constraints",
        sample_count=len(cases),
    )


def context_conflict_exposure(
    cases: Sequence[ContextQualityCase], target: float = 1.0
) -> MetricResult:
    """Fraction of expected conflicts that were surfaced (never silently dropped)."""

    numerator = sum(
        _intersection_size(case.expected_conflicts, case.surfaced_conflicts)
        for case in cases
    )
    denominator = sum(len(set(case.expected_conflicts)) for case in cases)
    return _result(
        "context_conflict_exposure",
        numerator,
        denominator,
        target,
        definition="expected conflicts surfaced over all expected conflicts",
        sample_count=len(cases),
    )


def context_token_efficiency(
    cases: Sequence[ContextQualityCase], target: float = 0.0
) -> MetricResult:
    """Relevant items returned per estimated token.

    ``estimated_tokens`` comes from a versioned estimator, so this measures the
    return on an ESTIMATED budget, not a real model token count; the estimator
    name/version are provenance only and never change the numeric value.
    """

    numerator = sum(
        sum(1 for item in case.ranked if item.relevance > 0) for case in cases
    )
    denominator = sum(case.estimated_tokens for case in cases)
    return _result(
        "context_token_efficiency",
        numerator,
        denominator,
        target,
        definition=(
            "relevant items per estimated token (estimator-based, not real cost)"
        ),
        sample_count=len(cases),
    )


_ONLINE_BIAS_NOTE = (
    "descriptive online rate within authorized subject scope; absence of feedback is "
    "NOT treated as rejection, and accept-rate is not a proxy for true relevance "
    "(selection and exposure bias apply)"
)


def _online_rate(
    cases: Sequence[OnlineFeedbackAggregate], field: str, name: str, target: float
) -> MetricResult:
    numerator = sum(getattr(case, field) for case in cases)
    shown = sum(case.shown for case in cases)
    return _result(
        name,
        numerator,
        shown,
        target,
        definition=f"{field} events over shown events; {_ONLINE_BIAS_NOTE}",
        sample_count=len(cases),
    )


def online_acceptance_rate(
    cases: Sequence[OnlineFeedbackAggregate], target: float = 0.0
) -> MetricResult:
    return _online_rate(cases, "accepted", "online_acceptance_rate", target)


def online_rejection_rate(
    cases: Sequence[OnlineFeedbackAggregate], target: float = 0.0
) -> MetricResult:
    return _online_rate(cases, "rejected", "online_rejection_rate", target)


def online_skip_rate(
    cases: Sequence[OnlineFeedbackAggregate], target: float = 0.0
) -> MetricResult:
    return _online_rate(cases, "skipped", "online_skip_rate", target)


def online_modify_rate(
    cases: Sequence[OnlineFeedbackAggregate], target: float = 0.0
) -> MetricResult:
    return _online_rate(cases, "modified", "online_modify_rate", target)


def online_correct_rate(
    cases: Sequence[OnlineFeedbackAggregate], target: float = 0.0
) -> MetricResult:
    return _online_rate(cases, "corrected", "online_correct_rate", target)


def exposure_coverage_rate(
    cases: Sequence[OnlineFeedbackAggregate], target: float = 0.0
) -> MetricResult:
    """Shown events over exposures: how much of the exposed population got feedback."""

    shown = sum(case.shown for case in cases)
    exposures = sum(case.exposures for case in cases)
    return _result(
        "exposure_coverage_rate",
        shown,
        exposures,
        target,
        definition="shown events over exposures; low coverage signals exposure bias",
        sample_count=len(cases),
    )


def mean_feedback_latency(cases: Sequence[OnlineFeedbackAggregate]) -> float:
    """Mean decided-minus-shown latency in seconds, or raise when no latencies."""

    total = sum(case.latency_sum_seconds for case in cases)
    count = sum(case.latency_count for case in cases)
    if count <= 0:
        raise ValueError("mean_feedback_latency requires at least one latency sample")
    return total / count
