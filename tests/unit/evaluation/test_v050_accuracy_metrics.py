"""Unit tests for v0.5 feature/preference/evidence accuracy metrics (Step 3.2)."""

import pytest
from pydantic import ValidationError

from personalization_core.evaluation.metrics import (
    feature_extraction_f1,
    feature_extraction_precision,
    feature_extraction_recall,
    preference_accuracy,
    required_evidence_coverage,
)
from personalization_core.evaluation.models import (
    EvidenceCoverageCase,
    FeatureExtractionCase,
    PreferenceInferenceCase,
    PreferenceLabel,
)

pytestmark = pytest.mark.unit


def _feature(
    case_id: str, expected: list[str], observed: list[str]
) -> FeatureExtractionCase:
    return FeatureExtractionCase(
        case_id=case_id,
        expected_feature_keys=expected,
        observed_feature_keys=observed,
    )


def _pref(
    case_id: str, expected: list[PreferenceLabel], observed: list[PreferenceLabel]
) -> PreferenceInferenceCase:
    return PreferenceInferenceCase(
        case_id=case_id, expected=expected, observed=observed
    )


def _label(
    dim: str, key: str, polarity: str, value: str | None = None
) -> PreferenceLabel:
    return PreferenceLabel(dimension=dim, value_key=key, polarity=polarity, value=value)


def test_feature_precision_rewarded_for_no_false_positives() -> None:
    cases = [_feature("f1", ["a", "b"], ["a", "b"]), _feature("f2", ["c"], ["c"])]
    result = feature_extraction_precision(cases, target=1.0)
    assert result.value == 1.0
    assert result.numerator == 3.0
    assert result.denominator == 3.0
    assert result.passed


def test_feature_recall_penalizes_missed_keys() -> None:
    cases = [_feature("f1", ["a", "b", "c"], ["a"])]
    result = feature_extraction_recall(cases, target=1.0)
    assert result.value == round(1 / 3, 12)
    assert result.numerator == 1.0
    assert result.denominator == 3.0
    assert not result.passed


def test_feature_overprediction_lowers_precision_not_recall() -> None:
    cases = [_feature("f1", ["a"], ["a", "b", "c"])]
    precision = feature_extraction_precision(cases)
    recall = feature_extraction_recall(cases)
    assert recall.value == 1.0
    assert precision.value == round(1 / 3, 12)


def test_feature_f1_is_harmonic_mean() -> None:
    cases = [_feature("f1", ["a", "b"], ["a", "c"])]  # tp1 fp1 fn1 -> P=R=0.5 -> F1=0.5
    result = feature_extraction_f1(cases)
    assert result.value == 0.5
    assert result.numerator == 2.0
    assert result.denominator == 4.0


def test_feature_empty_denominator_is_unavailable() -> None:
    with pytest.raises(ValueError):
        feature_extraction_precision([])


def test_preference_requires_coordinate_polarity_and_value() -> None:
    cases = [
        _pref(
            "p1",
            [_label("topic", "a", "positive", "x")],
            [_label("topic", "a", "positive", "x")],
        )
    ]
    assert preference_accuracy(cases, target=1.0).value == 1.0


def test_preference_polarity_or_value_mismatch_is_a_miss() -> None:
    cases = [
        _pref(
            "p1",
            [_label("topic", "a", "positive", "x")],
            [_label("topic", "a", "negative", "x")],
        )
    ]
    assert preference_accuracy(cases).value == 0.0


def test_preference_different_coordinate_same_value_does_not_match() -> None:
    cases = [
        _pref(
            "p1",
            [_label("topic", "a", "positive", "same")],
            [_label("topic", "b", "positive", "same")],
        )
    ]
    assert preference_accuracy(cases).value == 0.0


def test_evidence_coverage_partial() -> None:
    cases = [
        EvidenceCoverageCase(
            case_id="c1",
            expected_evidence=["e1", "e2", "e3"],
            covered_evidence=["e1", "e2"],
        )
    ]
    result = required_evidence_coverage(cases)
    assert result.numerator == 2.0
    assert result.denominator == 3.0
    assert result.value == round(2 / 3, 12)


def test_evidence_coverage_rejects_duplicate_inputs() -> None:
    with pytest.raises(ValidationError):
        EvidenceCoverageCase(
            case_id="c1",
            expected_evidence=["e1", "e1"],
            covered_evidence=["e1"],
        )


def test_evidence_coverage_empty_expected_is_unavailable() -> None:
    cases = [
        EvidenceCoverageCase(
            case_id="c1", expected_evidence=["e1"], covered_evidence=[]
        )
    ]
    result = required_evidence_coverage(cases)
    assert result.value == 0.0
    with pytest.raises(ValueError):
        required_evidence_coverage([])
