"""Stable report renderers for evaluation results."""

from __future__ import annotations

import json

from .models import EvaluationReport, ProviderComparisonReport


def render_json(report: EvaluationReport) -> str:
    return report.model_dump_json(indent=2) + "\n"


def render_markdown(report: EvaluationReport) -> str:
    lines = [
        f"# Evaluation report: {report.dataset_name}",
        "",
        f"Overall: **{'PASS' if report.passed else 'FAIL'}**",
        "",
        f"Data source: `{report.data_source}` "
        "(offline only; never a proxy for online effect)",
        f"Domain: `{report.domain}` | Task: `{report.task}` "
        f"| Contract: `{report.contract_version}`",
        f"Dataset version: `{report.dataset_version}`",
        f"Source hash: `{report.source_hash or 'unknown'}`",
        f"Pipeline version: `{report.pipeline_version}`",
        f"Context policy version: `{report.context_policy_version}`",
        f"Token estimator: `{report.token_estimator_name}` "
        f"`{report.token_estimator_version}` (estimated, not real cost)",
        f"Extractor versions: `{', '.join(report.extractor_versions) or 'none'}`",
        f"Aggregator versions: `{', '.join(report.aggregator_versions) or 'none'}`",
        f"Profile algorithm version: `{report.profile_algorithm_version}`",
        f"Sample count: **{report.sample_count}**",
        "",
        "| Metric | Value | Target | Numerator | Denominator | Status |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for metric in report.metrics:
        lines.append(
            "| {name} | {value:.6f} | {target:.6f} | {numerator:.3f} | "
            "{denominator:.3f} | {status} |".format(
                name=metric.name,
                value=metric.value,
                target=metric.target,
                numerator=metric.numerator,
                denominator=metric.denominator,
                status="PASS" if metric.passed else "FAIL",
            )
        )
    if report.calibration:
        lines.extend(
            [
                "",
                "## Confidence calibration (descriptive)",
                "",
                "| Bin | Samples | Mean confidence | Empirical accuracy |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for calibration in report.calibration:
            lines.append(
                f"| [{calibration.lower_bound:.1f}, {calibration.upper_bound:.1f}] | "
                f"{calibration.sample_count} | {calibration.mean_confidence:.6f} | "
                f"{calibration.empirical_accuracy:.6f} |"
            )
        lines.append("\nCalibration is descriptive only and does not affect PASS/FAIL.")
    if report.skipped:
        lines.extend(["", "## Skipped metrics", ""])
        lines.extend(f"- {reason}" for reason in report.skipped)
    return "\n".join(lines) + "\n"


def report_as_dict(report: EvaluationReport) -> dict[str, object]:
    """Return a JSON-compatible mapping for callers that need structured output."""

    return json.loads(render_json(report))


def render_provider_comparison_markdown(
    report: ProviderComparisonReport,
) -> str:
    """Render a fair provider comparison. No provider inputs or outputs are shown."""

    lines = [
        f"# Provider comparison: {report.metric}",
        "",
        f"Data source: `{report.data_source}` "
        "(offline; never a proxy for online effect)",
        f"Dataset version: `{report.dataset_version}` "
        f"| Contract: `{report.contract_version}`",
        f"Target: **{report.target:.6f}** | Cases: **{report.case_count}**",
        "",
        "| Rank | Provider | Score | Pass | Eval | Fail | Skip | Miss |",
        "| ---: | --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for rank, score in enumerate(report.scores, start=1):
        lines.append(
            f"| {rank} | {score.provider_name}@{score.provider_version} | "
            f"{score.score:.6f} | {'PASS' if score.passed else 'FAIL'} | "
            f"{score.cases_evaluated} | {score.cases_failed} | "
            f"{score.cases_skipped} | {score.cases_missing} |"
        )
    return "\n".join(lines) + "\n"
