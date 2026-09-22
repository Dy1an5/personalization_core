"""Deterministic, provider-independent evaluation utilities."""

from .metrics import (
    candidate_gate_accuracy,
    conflict_retention_rate,
    context_constraint_retention,
    evidence_coverage,
    explicit_precedence_accuracy,
    memory_extraction_precision,
    memory_extraction_recall,
    preference_conflict_accuracy,
    profile_change_sensitivity,
    profile_stability,
    provider_failure_mapping_accuracy,
    rebuild_determinism,
    retrieval_mrr,
    retrieval_recall_at_k,
    tenant_isolation_leakage_rate,
)
from .models import (
    CalibrationBin,
    EvaluationDataset,
    EvaluationReport,
    InferenceBaselineCase,
    MetricResult,
)
from .runner import load_dataset, run_evaluation

__all__ = [
    "EvaluationDataset",
    "EvaluationReport",
    "CalibrationBin",
    "InferenceBaselineCase",
    "MetricResult",
    "candidate_gate_accuracy",
    "context_constraint_retention",
    "conflict_retention_rate",
    "evidence_coverage",
    "explicit_precedence_accuracy",
    "load_dataset",
    "memory_extraction_precision",
    "memory_extraction_recall",
    "preference_conflict_accuracy",
    "profile_change_sensitivity",
    "profile_stability",
    "provider_failure_mapping_accuracy",
    "rebuild_determinism",
    "retrieval_mrr",
    "retrieval_recall_at_k",
    "run_evaluation",
    "tenant_isolation_leakage_rate",
]
