"""Unit tests for v0.5 confidence calibration metrics and binned report (Step 3.3)."""

import pytest

from personalization_core.evaluation.metrics import (
    brier_score,
    calibration_bins,
    expected_calibration_error,
)
from personalization_core.evaluation.models import (
    CalibrationLabelCase,
    EvaluationDataset,
)
from personalization_core.evaluation.report import render_json
from personalization_core.evaluation.runner import run_evaluation

pytestmark = pytest.mark.unit


def _case(case_id: str, confidence: float, correct: bool) -> CalibrationLabelCase:
    return CalibrationLabelCase(case_id=case_id, confidence=confidence, correct=correct)


def test_bins_partition_all_samples_and_are_mutually_exclusive() -> None:
    cases = [
        _case(f"c{i}", conf, True)
        for i, conf in enumerate([0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0, 1.0])
    ]
    bins = calibration_bins(cases)
    assert sum(bin.sample_count for bin in bins) == len(cases)
    bounds = [(b.lower_bound, b.upper_bound) for b in bins]
    assert bounds == sorted(bounds)
    # boundary 1.0 lands in the top bin, 0.0 in the bottom bin.
    assert bins[0].lower_bound == 0.0
    assert bins[-1].upper_bound == 1.0
    assert any(b.sample_count >= 2 for b in bins)  # the two 1.0 cases co-locate


def test_perfect_calibration_has_zero_error() -> None:
    cases = [_case("a", 1.0, True), _case("b", 1.0, True)]
    assert expected_calibration_error(cases).value == 0.0
    assert brier_score(cases).value == 0.0


def test_overconfident_predictions_raise_error() -> None:
    cases = [_case("a", 1.0, False), _case("b", 1.0, False)]
    ece = expected_calibration_error(cases)
    assert ece.value == 1.0
    assert not ece.passed  # default target 0.10
    assert brier_score(cases).value == 1.0


def test_empty_calibration_is_unavailable() -> None:
    assert calibration_bins([]) == []
    with pytest.raises(ValueError):
        expected_calibration_error([])
    with pytest.raises(ValueError):
        brier_score([])


def test_single_sample_produces_one_bin() -> None:
    bins = calibration_bins([_case("only", 0.42, True)])
    assert len(bins) == 1
    assert bins[0].sample_count == 1
    assert bins[0].lower_bound <= 0.42 < bins[0].upper_bound


def test_calibration_report_is_deterministic() -> None:
    dataset = EvaluationDataset(
        dataset_version="cal-1",
        calibration_labels=[
            _case("a", 0.9, True),
            _case("b", 0.8, False),
            _case("c", 0.2, False),
        ],
    )
    first = run_evaluation(dataset, dataset_name="cal")
    second = run_evaluation(dataset, dataset_name="cal")
    assert render_json(first) == render_json(second)
    metric_names = {metric.name for metric in first.metrics}
    assert {"expected_calibration_error", "brier_score"} <= metric_names
    assert first.sample_count == 3
    assert first.calibration  # descriptive bins are present
