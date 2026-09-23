"""Offline replay evaluation runner + CLI tests (Step 3.5)."""

import json
from pathlib import Path

import pytest

from personalization_core.evaluation.cli import main
from personalization_core.evaluation.models import EvaluationDataset
from personalization_core.evaluation.report import render_json, render_markdown
from personalization_core.evaluation.runner import (
    load_dataset,
    run_evaluation,
    source_hash_of,
)

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
DATASETS = REPO / "src" / "personalization_core" / "evaluation" / "datasets"
QUALITY = DATASETS / "quality_v050.json"


def test_offline_runner_computes_all_new_collections() -> None:
    dataset = load_dataset(QUALITY)
    report = run_evaluation(
        dataset, dataset_name="generic-quality", source_hash=source_hash_of(QUALITY)
    )
    names = {metric.name for metric in report.metrics}
    assert {
        "feature_extraction_precision",
        "feature_extraction_recall",
        "feature_extraction_f1",
        "preference_accuracy",
        "required_evidence_coverage",
        "expected_calibration_error",
        "brier_score",
        "context_relevance_ndcg",
        "context_constraint_compliance",
        "context_conflict_exposure",
        "context_token_efficiency",
    } <= names
    assert report.data_source == "offline"
    assert report.domain == "generic"
    assert report.task == "mixed"
    assert report.source_hash is not None and len(report.source_hash) == 64
    assert report.sample_count == (
        len(dataset.feature_extraction)
        + len(dataset.preference_inference)
        + len(dataset.evidence_coverage)
        + len(dataset.calibration_labels)
        + len(dataset.context_quality)
    )


def test_metric_sample_counts_match_real_samples() -> None:
    dataset = load_dataset(QUALITY)
    report = run_evaluation(dataset)
    by_name = {metric.name: metric for metric in report.metrics}
    assert by_name["feature_extraction_f1"].sample_count == len(
        dataset.feature_extraction
    )
    assert by_name["context_relevance_ndcg"].sample_count == len(
        dataset.context_quality
    )


def test_report_rendering_is_deterministic_and_free_of_bodies() -> None:
    dataset = load_dataset(QUALITY)
    first = run_evaluation(dataset, source_hash=source_hash_of(QUALITY))
    second = run_evaluation(dataset, source_hash=source_hash_of(QUALITY))
    assert render_json(first) == render_json(second)
    markdown = render_markdown(first)
    assert "Data source: `offline`" in markdown
    assert "estimated, not real cost" in markdown
    # The dataset carries no user bodies, so neither does the report.
    assert "User explicitly likes" not in render_json(first)


def test_unavailable_context_metrics_are_skipped_not_fatal() -> None:
    # A dataset with only context-quality cases that lack constraints/conflicts
    # records skip reasons instead of crashing the whole report.
    dataset = EvaluationDataset.model_validate(
        {
            "dataset_version": "skip-1",
            "context_quality": [
                {
                    "case_id": "q1",
                    "ranked": [{"item_id": "a", "relevance": 1}],
                    "relevant_item_count": 1,
                    "estimated_tokens": 10,
                }
            ],
        }
    )
    report = run_evaluation(dataset)
    assert report.skipped  # constraint compliance + conflict exposure unavailable
    assert any("constraint_compliance" in reason for reason in report.skipped)
    assert "context_relevance_ndcg" in {m.name for m in report.metrics}


def test_cli_writes_reports_for_new_dataset(tmp_path: Path) -> None:
    json_out = tmp_path / "report.json"
    md_out = tmp_path / "report.md"
    code = main(
        [
            "--dataset",
            str(QUALITY),
            "--json-out",
            str(json_out),
            "--markdown-out",
            str(md_out),
        ]
    )
    assert code in (0, 1)  # some targets may not be met, but it runs offline
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["data_source"] == "offline"
    assert payload["source_hash"] and len(payload["source_hash"]) == 64
    assert "Sample count" in md_out.read_text(encoding="utf-8")


def test_cli_rejects_bad_and_empty_datasets(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert main(["--dataset", str(bad)]) == 2
    empty = tmp_path / "empty.json"
    empty.write_text("{}", encoding="utf-8")
    assert main(["--dataset", str(empty)]) == 2
