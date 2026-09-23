"""Dataset loading and deterministic evaluation orchestration."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from .metrics import (
    brier_score,
    calibration_bins,
    candidate_gate_accuracy,
    conflict_retention_rate,
    context_baseline_metrics,
    context_conflict_exposure,
    context_constraint_compliance,
    context_constraint_retention,
    context_relevance_ndcg,
    context_token_efficiency,
    evidence_coverage,
    expected_calibration_error,
    explicit_precedence_accuracy,
    feature_extraction_f1,
    feature_extraction_precision,
    feature_extraction_recall,
    memory_extraction_precision,
    memory_extraction_recall,
    preference_accuracy,
    preference_conflict_accuracy,
    profile_change_sensitivity,
    profile_stability,
    provider_failure_mapping_accuracy,
    rebuild_determinism,
    required_evidence_coverage,
    retrieval_mrr,
    retrieval_recall_at_k,
    tenant_isolation_leakage_rate,
)
from .models import (
    CalibrationBin,
    ContextQualityCase,
    EvaluationDataset,
    EvaluationReport,
    InferenceBaselineCase,
    MetricResult,
)

_DATASET_PATH = Path(__file__).with_name("datasets") / "minimal.json"
_CONTEXT_DATASET_PATH = Path(__file__).with_name("datasets") / "context_v040.json"


def default_dataset_path() -> Path:
    return _DATASET_PATH


def default_context_dataset_path() -> Path:
    """The committed v0.4 Context baseline that ships with the package."""

    return _CONTEXT_DATASET_PATH


def load_context_dataset() -> EvaluationDataset:
    return load_dataset(_CONTEXT_DATASET_PATH)


def load_dataset(path: str | Path | None = None) -> EvaluationDataset:
    source = Path(path) if path is not None else _DATASET_PATH
    if source.is_dir():
        source = source / "minimal.json"
    with source.open(encoding="utf-8") as handle:
        return EvaluationDataset.model_validate(json.load(handle))


def source_hash_of(path: str | Path) -> str:
    """SHA-256 of a dataset file, recorded so a report is tied to exact inputs."""

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_evaluation(
    dataset: EvaluationDataset,
    dataset_name: str = "evaluation",
    *,
    source_hash: str | None = None,
) -> EvaluationReport:
    metrics: list[MetricResult] = []
    skipped: list[str] = []
    if dataset.inference_baseline:
        metrics.extend(
            [
                candidate_gate_accuracy(dataset.inference_baseline),
                explicit_precedence_accuracy(dataset.inference_baseline),
                conflict_retention_rate(dataset.inference_baseline),
                evidence_coverage(dataset.inference_baseline),
                rebuild_determinism(dataset.inference_baseline),
            ]
        )
    if dataset.memory_extraction:
        metrics.extend(
            [
                memory_extraction_precision(dataset.memory_extraction),
                memory_extraction_recall(dataset.memory_extraction),
            ]
        )
    if dataset.memory_retrieval:
        metrics.extend(
            [
                retrieval_recall_at_k(dataset.memory_retrieval),
                retrieval_mrr(dataset.memory_retrieval),
            ]
        )
    if dataset.preference_conflicts:
        metrics.append(preference_conflict_accuracy(dataset.preference_conflicts))
    if dataset.constraint_retention:
        metrics.append(context_constraint_retention(dataset.constraint_retention))
    if dataset.profiles:
        metrics.extend(
            [
                profile_stability(dataset.profiles),
                profile_change_sensitivity(dataset.profiles),
            ]
        )
    if dataset.tenant_isolation:
        metrics.append(tenant_isolation_leakage_rate(dataset.tenant_isolation))
    if dataset.provider_failures:
        metrics.append(provider_failure_mapping_accuracy(dataset.provider_failures))
    if dataset.context_baseline:
        metrics.extend(context_baseline_metrics(dataset.context_baseline))
    if dataset.calibration_labels:
        metrics.extend(
            [
                expected_calibration_error(dataset.calibration_labels),
                brier_score(dataset.calibration_labels),
            ]
        )
    if dataset.feature_extraction:
        metrics.extend(
            [
                feature_extraction_precision(dataset.feature_extraction),
                feature_extraction_recall(dataset.feature_extraction),
                feature_extraction_f1(dataset.feature_extraction),
            ]
        )
    if dataset.preference_inference:
        metrics.append(preference_accuracy(dataset.preference_inference))
    if dataset.evidence_coverage:
        metrics.append(required_evidence_coverage(dataset.evidence_coverage))
    if dataset.context_quality:
        metrics.extend(_context_quality_metrics(dataset.context_quality, skipped))

    sample_count = sum(
        len(collection)
        for collection in (
            dataset.inference_baseline,
            dataset.memory_extraction,
            dataset.memory_retrieval,
            dataset.preference_conflicts,
            dataset.constraint_retention,
            dataset.profiles,
            dataset.tenant_isolation,
            dataset.provider_failures,
            dataset.context_baseline,
            dataset.calibration_labels,
            dataset.feature_extraction,
            dataset.preference_inference,
            dataset.evidence_coverage,
            dataset.context_quality,
        )
    )
    return EvaluationReport(
        dataset_name=dataset_name,
        dataset_version=dataset.dataset_version,
        domain=dataset.domain,
        task=dataset.task,
        contract_version=dataset.contract_version,
        data_source="offline",
        source_hash=source_hash,
        skipped=skipped,
        pipeline_version=dataset.pipeline_version,
        context_algorithm_version=dataset.context_algorithm_version,
        context_policy_version=dataset.context_policy_version,
        token_estimator_name=dataset.token_estimator_name,
        token_estimator_version=dataset.token_estimator_version,
        extractor_versions=dataset.extractor_versions,
        aggregator_versions=dataset.aggregator_versions,
        profile_algorithm_version=dataset.profile_algorithm_version,
        external_scenarios=dataset.external_scenarios,
        sample_count=sample_count,
        metrics=metrics,
        calibration=(
            _calibration(dataset.inference_baseline)
            + calibration_bins(dataset.calibration_labels)
        ),
    )


def _context_quality_metrics(
    cases: Sequence[ContextQualityCase], skipped: list[str]
) -> list[MetricResult]:
    """Compute the four Context metrics, recording any that are unavailable.

    ``skipped`` collects metrics whose denominator is empty (e.g. a dataset with no
    constraints or no expected conflicts) instead of failing the whole report.
    """

    builders = (
        ("context_relevance_ndcg", lambda: context_relevance_ndcg(cases)),
        (
            "context_constraint_compliance",
            lambda: context_constraint_compliance(cases),
        ),
        ("context_conflict_exposure", lambda: context_conflict_exposure(cases)),
        ("context_token_efficiency", lambda: context_token_efficiency(cases)),
    )
    results: list[MetricResult] = []
    for name, build in builders:
        try:
            results.append(build())
        except ValueError as error:
            skipped.append(f"{name}: unavailable ({error})")
    return results


def _calibration(cases: Sequence[InferenceBaselineCase]) -> list[CalibrationBin]:
    """Build descriptive fixed-width bins without imposing a calibration target."""

    if not cases:
        return []
    boundaries = ((0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.0))
    result: list[CalibrationBin] = []
    for lower, upper in boundaries:
        selected = [
            case
            for case in cases
            if lower <= case.confidence < upper
            or (upper == 1.0 and case.confidence == upper)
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
                    sum(case.outcome_correct for case in selected) / len(selected), 12
                ),
            )
        )
    return result
