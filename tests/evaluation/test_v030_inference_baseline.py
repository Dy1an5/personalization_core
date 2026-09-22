import json
from pathlib import Path

import pytest

from personalization_core.evaluation.cli import main
from personalization_core.evaluation.report import render_json, render_markdown
from personalization_core.evaluation.runner import load_dataset, run_evaluation

pytestmark = pytest.mark.unit


def baseline_path() -> Path:
    return (
        Path(__file__).parents[2]
        / "src"
        / "personalization_core"
        / "evaluation"
        / "datasets"
        / "inference_v030.json"
    )


def test_v030_baseline_is_offline_and_all_core_invariants_pass() -> None:
    dataset = load_dataset(baseline_path())
    report = run_evaluation(dataset, dataset_name="inference_v030")

    assert report.passed
    assert report.dataset_version == "v0.3.0-inference-baseline-1"
    assert report.pipeline_version == "default@0.3.0"
    assert report.extractor_versions == ["precomputed-observation@1.0"]
    assert report.aggregator_versions == ["frequency@2.0", "recency_decay@2.0"]
    assert report.profile_algorithm_version == "profile-resolver-1.0"
    assert report.external_scenarios == []
    assert report.sample_count == 7
    assert [metric.name for metric in report.metrics] == [
        "candidate_gate_accuracy",
        "explicit_precedence_accuracy",
        "conflict_retention_rate",
        "evidence_coverage",
        "rebuild_determinism",
    ]
    assert all(metric.value == 1.0 and metric.passed for metric in report.metrics)
    assert all(
        metric.definition and metric.sample_count > 0 for metric in report.metrics
    )
    assert sum(item.sample_count for item in report.calibration) == 7


def test_v030_baseline_contains_required_scenarios() -> None:
    scenarios = {
        case.scenario for case in load_dataset(baseline_path()).inference_baseline
    }

    assert scenarios == {
        "one_behavior",
        "repeated_consistency",
        "positive_negative_mix",
        "recent_reversal",
        "expired",
        "explicit_conflict",
        "scope_negative",
    }


def test_v030_report_is_versioned_parseable_and_calibration_is_descriptive() -> None:
    report = run_evaluation(load_dataset(baseline_path()), "inference_v030")

    parsed = json.loads(render_json(report))
    markdown = render_markdown(report)

    assert parsed["sample_count"] == 7
    assert parsed["dataset_version"] == "v0.3.0-inference-baseline-1"
    assert parsed["calibration"]
    assert "Confidence calibration (descriptive)" in markdown
    assert "does not affect PASS/FAIL" in markdown
    assert markdown == render_markdown(report)


def test_v030_cli_runs_without_external_provider(tmp_path: Path) -> None:
    json_path = tmp_path / "report.json"
    markdown_path = tmp_path / "report.md"

    assert (
        main(
            [
                "--dataset",
                str(baseline_path()),
                "--json-out",
                str(json_path),
                "--markdown-out",
                str(markdown_path),
            ]
        )
        == 0
    )
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert all(metric["passed"] for metric in payload["metrics"])
    assert payload["dataset_version"] == "v0.3.0-inference-baseline-1"
    assert "candidate_gate_accuracy" in markdown_path.read_text(encoding="utf-8")
