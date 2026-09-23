"""Unit tests for online feedback windows and aggregate metrics (Step 4.3)."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from personalization_core.evaluation.metrics import (
    exposure_coverage_rate,
    mean_feedback_latency,
    online_acceptance_rate,
    online_correct_rate,
    online_rejection_rate,
    online_skip_rate,
)
from personalization_core.evaluation.models import OnlineFeedbackAggregate

pytestmark = pytest.mark.unit

START = datetime(2026, 9, 23, 12, tzinfo=UTC)


def _agg(**overrides: object) -> OnlineFeedbackAggregate:
    base: dict[str, object] = {
        "window_start": START,
        "window_end": START + timedelta(hours=1),
        "exposures": 100,
        "shown": 50,
        "accepted": 10,
        "rejected": 5,
        "skipped": 5,
        "modified": 2,
        "corrected": 1,
        "latency_sum_seconds": 30.0,
        "latency_count": 10,
    }
    base.update(overrides)
    return OnlineFeedbackAggregate.model_validate(base)


def test_each_feedback_kind_has_its_own_rate() -> None:
    agg = _agg()
    assert online_acceptance_rate([agg], target=0.2).value == 0.2
    assert online_rejection_rate([agg]).value == 0.1
    assert online_skip_rate([agg]).value == 0.1
    assert online_correct_rate([agg]).value == 0.02


def test_no_feedback_is_not_rejection() -> None:
    # 50 shown, no decisions at all -> every decision rate is 0 (missing feedback is
    # not counted as rejection), and the rates do not silently sum to 1.
    agg = _agg(
        accepted=0,
        rejected=0,
        skipped=0,
        modified=0,
        corrected=0,
        latency_sum_seconds=0.0,
        latency_count=0,
    )
    assert online_rejection_rate([agg]).value == 0.0
    assert online_acceptance_rate([agg]).value == 0.0
    assert online_skip_rate([agg]).value == 0.0


def test_exposure_coverage_and_latency() -> None:
    agg = _agg()
    assert exposure_coverage_rate([agg]).value == 0.5  # shown/exposures = 50/100
    assert mean_feedback_latency([agg]) == 3.0  # 30/10 seconds


def test_windows_sum() -> None:
    a = _agg(accepted=10, shown=50)
    b = _agg(accepted=5, shown=50)
    # combined acceptance over combined shown = 15/100
    assert online_acceptance_rate([a, b]).value == 0.15


def test_shown_zero_is_unavailable() -> None:
    with pytest.raises(ValueError):
        online_acceptance_rate(
            [
                _agg(
                    shown=0,
                    accepted=0,
                    rejected=0,
                    skipped=0,
                    modified=0,
                    corrected=0,
                    exposures=10,
                    latency_sum_seconds=0.0,
                    latency_count=0,
                )
            ]
        )


def test_no_latency_samples_is_unavailable() -> None:
    with pytest.raises(ValueError):
        mean_feedback_latency([_agg(latency_sum_seconds=0.0, latency_count=0)])


def test_tenant_aggregation_requires_authorization() -> None:
    with pytest.raises(ValidationError):
        _agg(scope_kind="tenant", authorized_tenant=False)
    assert _agg(scope_kind="tenant", authorized_tenant=True).scope_kind == "tenant"


def test_window_and_count_invariants_are_enforced() -> None:
    with pytest.raises(ValidationError):
        _agg(window_end=START)  # end must be strictly after start (exclusive)
    with pytest.raises(ValidationError):
        _agg(shown=1, accepted=5)  # decisions exceed shown
