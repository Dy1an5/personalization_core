"""Unit tests for provider-comparison records and fair-comparison spec (Step 4.1)."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from personalization_core.evaluation.models import (
    ProviderComparisonSpec,
    ProviderRunRecord,
)

pytestmark = pytest.mark.unit

RAN = datetime(2026, 9, 23, 12, tzinfo=UTC)


def _record(**overrides: object) -> ProviderRunRecord:
    base: dict[str, object] = {
        "case_id": "c1",
        "input_contract_version": "context-usage-trace-1.0",
        "provider_name": "alpha",
        "provider_version": "1.0",
        "status": "ok",
        "predicted": ["topic:cooking"],
        "ran_at": RAN,
    }
    base.update(overrides)
    return ProviderRunRecord.model_validate(base)


def test_multiple_providers_share_the_same_case() -> None:
    alpha = _record(provider_name="alpha")
    beta = _record(provider_name="beta", predicted=["topic:cooking", "topic:tech"])
    assert alpha.case_id == beta.case_id == "c1"


def test_error_status_requires_error_code() -> None:
    with pytest.raises(ValidationError):
        _record(status="error")
    ok = _record(status="error", error_code="timeout")
    assert ok.error_code == "timeout"


def test_error_code_rejected_on_non_error_status() -> None:
    with pytest.raises(ValidationError):
        _record(status="ok", error_code="boom")


def test_skipped_status_allows_no_predicted_or_code() -> None:
    record = _record(status="skipped", predicted=[])
    assert record.status.value == "skipped"


def test_cost_and_unit_must_cooccur() -> None:
    priced = _record(cost=0.02, cost_unit="usd_per_1k_tokens")
    assert priced.cost == 0.02
    with pytest.raises(ValidationError):
        _record(cost=0.02)
    with pytest.raises(ValidationError):
        _record(cost_unit="usd")


def test_predicted_labels_must_be_unique() -> None:
    with pytest.raises(ValidationError):
        _record(predicted=["a", "a"])


def test_raw_response_field_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _record(raw_response="the whole prompt and answer")


def test_cost_strictly_numeric() -> None:
    with pytest.raises(ValidationError):
        _record(cost="0.02")


def test_comparison_spec_requires_unique_nonempty_cases() -> None:
    spec = ProviderComparisonSpec.model_validate(
        {
            "dataset_version": "v1",
            "contract_version": "evaluation-1",
            "metric": "feature_extraction_f1",
            "case_ids": ["c1", "c2"],
            "target": 0.9,
        }
    )
    assert spec.case_ids == ["c1", "c2"]
    with pytest.raises(ValidationError):
        ProviderComparisonSpec.model_validate(
            {
                "dataset_version": "v1",
                "contract_version": "evaluation-1",
                "metric": "m",
                "case_ids": ["c1", "c1"],
                "target": 0.9,
            }
        )
    with pytest.raises(ValidationError):
        ProviderComparisonSpec.model_validate(
            {
                "dataset_version": "v1",
                "contract_version": "evaluation-1",
                "metric": "m",
                "case_ids": [],
                "target": 0.9,
            }
        )
