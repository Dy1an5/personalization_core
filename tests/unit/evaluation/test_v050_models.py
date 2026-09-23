"""Unit tests for the v0.5 domain-neutral evaluation dataset models (Step 3.1)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from personalization_core.evaluation.models import (
    CalibrationLabelCase,
    ContextQualityCase,
    EvaluationDataset,
    EvidenceCoverageCase,
    FeatureExtractionCase,
    PreferenceInferenceCase,
)
from personalization_core.evaluation.runner import (
    load_context_dataset,
    load_dataset,
)

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[3]
DATASETS = REPO / "src" / "personalization_core" / "evaluation" / "datasets"


def test_new_quality_dataset_parses() -> None:
    dataset = load_dataset(DATASETS / "quality_v050.json")
    assert dataset.dataset_name == "generic-quality"
    assert dataset.domain == "generic"
    assert dataset.contract_version == "evaluation-1"
    assert len(dataset.feature_extraction) == 1
    assert len(dataset.preference_inference) == 1
    assert len(dataset.evidence_coverage) == 1
    assert len(dataset.calibration_labels) == 4
    assert len(dataset.context_quality) == 1


def test_existing_datasets_remain_backward_compatible() -> None:
    assert load_dataset(DATASETS / "minimal.json").memory_extraction
    assert load_dataset(DATASETS / "inference_v030.json").inference_baseline
    assert load_context_dataset().context_baseline


def test_quality_dataset_has_no_domain_specific_or_identity_terms() -> None:
    text = (DATASETS / "quality_v050.json").read_text(encoding="utf-8").lower()
    for banned in ("bilibili", "video", "up主", "弹幕", "article", "adapter"):
        assert banned not in text


def test_feature_extraction_case_rejects_duplicates() -> None:
    with pytest.raises(ValidationError):
        FeatureExtractionCase(
            case_id="f", expected_feature_keys=["a", "a"], observed_feature_keys=["b"]
        )


def test_preference_case_requires_label_and_unique_coordinates() -> None:
    with pytest.raises(ValidationError):
        PreferenceInferenceCase.model_validate(
            {"case_id": "p", "expected": [], "observed": []}
        )
    with pytest.raises(ValidationError):
        PreferenceInferenceCase.model_validate(
            {
                "case_id": "p",
                "expected": [
                    {"dimension": "t", "value_key": "a", "polarity": "positive"},
                    {"dimension": "t", "value_key": "a", "polarity": "negative"},
                ],
                "observed": [],
            }
        )


def test_evidence_coverage_requires_expected() -> None:
    with pytest.raises(ValidationError):
        EvidenceCoverageCase(case_id="e", expected_evidence=[], covered_evidence=["x"])


def test_calibration_confidence_bounds_and_strictness() -> None:
    CalibrationLabelCase(case_id="c", confidence=0.5, correct=True)
    with pytest.raises(ValidationError):
        CalibrationLabelCase.model_validate(
            {"case_id": "c", "confidence": 1.5, "correct": True}
        )
    with pytest.raises(ValidationError):
        CalibrationLabelCase.model_validate(
            {"case_id": "c", "confidence": "0.5", "correct": True}
        )


def test_context_quality_rejects_unknown_violated_constraint() -> None:
    with pytest.raises(ValidationError):
        ContextQualityCase.model_validate(
            {
                "case_id": "q",
                "ranked": [{"item_id": "a", "relevance": 2}],
                "required_constraints": ["r1"],
                "violated_constraints": ["unknown"],
                "relevant_item_count": 1,
                "estimated_tokens": 10,
            }
        )


def test_context_quality_rejects_duplicate_ranked_items() -> None:
    with pytest.raises(ValidationError):
        ContextQualityCase.model_validate(
            {
                "case_id": "q",
                "ranked": [
                    {"item_id": "a", "relevance": 2},
                    {"item_id": "a", "relevance": 1},
                ],
                "relevant_item_count": 1,
                "estimated_tokens": 10,
            }
        )


def test_extra_field_is_rejected_on_new_case() -> None:
    with pytest.raises(ValidationError):
        FeatureExtractionCase.model_validate(
            {
                "case_id": "f",
                "expected_feature_keys": ["a"],
                "observed_feature_keys": ["b"],
                "raw_text": "must be rejected",
            }
        )


def test_dataset_requires_at_least_one_case() -> None:
    with pytest.raises(ValidationError):
        EvaluationDataset(dataset_version="empty")


def test_dataset_rejects_duplicate_case_ids_across_new_collection() -> None:
    payload = json.loads((DATASETS / "quality_v050.json").read_text(encoding="utf-8"))
    payload["calibration_labels"].append(
        {"case_id": "cal-01", "confidence": 0.3, "correct": True}
    )
    with pytest.raises(ValidationError):
        EvaluationDataset.model_validate(payload)
