"""Unit tests for the low-confidence disposition policy (Step 5.1)."""

import pytest
from pydantic import ValidationError

from personalization_core.domain.confidence_policy import (
    ConfidencePolicy,
    ConfidenceSignals,
    recommend,
)
from personalization_core.domain.enums import ConfidenceAction

pytestmark = pytest.mark.unit


def _signals(**overrides: object) -> ConfidenceSignals:
    base: dict[str, object] = {
        "has_evidence": True,
        "in_scope": True,
        "has_explicit_conflict": False,
        "confidence": 0.5,
        "calibrated": True,
    }
    base.update(overrides)
    return ConfidenceSignals(**base)  # type: ignore[arg-type]


def _policy(**overrides: object) -> ConfidencePolicy:
    base: dict[str, object] = {
        "name": "p",
        "accept_threshold": 0.8,
        "degrade_threshold": 0.5,
        "requires_calibration": True,
        "confirm_when_low": False,
        "fallback_action": ConfidenceAction.REQUEST_CONFIRMATION,
    }
    base.update(overrides)
    return ConfidencePolicy(**base)  # type: ignore[arg-type]


def test_evidence_gate_overrides_high_confidence() -> None:
    result = recommend(_signals(has_evidence=False, confidence=0.99), _policy())
    assert result.action is ConfidenceAction.SKIP
    assert result.reason_code == "EVIDENCE_GATE"


def test_scope_gate_skips() -> None:
    result = recommend(_signals(in_scope=False, confidence=0.99), _policy())
    assert result.action is ConfidenceAction.SKIP
    assert result.reason_code == "SCOPE_GATE"


def test_explicit_conflict_forces_confirmation() -> None:
    result = recommend(_signals(has_explicit_conflict=True, confidence=0.99), _policy())
    assert result.action is ConfidenceAction.REQUEST_CONFIRMATION
    assert result.reason_code == "EXPLICIT_CONFLICT"


def test_missing_confidence_uses_fallback() -> None:
    result = recommend(_signals(confidence=None), _policy())
    assert result.action is ConfidenceAction.REQUEST_CONFIRMATION
    assert result.reason_code == "NO_CONFIDENCE_SIGNAL"


def test_uncalibrated_uses_fallback_when_required() -> None:
    result = recommend(_signals(calibrated=False, confidence=0.99), _policy())
    assert result.action is ConfidenceAction.REQUEST_CONFIRMATION
    assert result.reason_code == "NOT_CALIBRATED"


def test_high_confidence_accepts_without_caller_action() -> None:
    result = recommend(_signals(confidence=0.85), _policy())
    assert result.action is ConfidenceAction.ACCEPT
    assert result.requires_caller_action is False


def test_boundary_value_accepts() -> None:
    assert recommend(_signals(confidence=0.8), _policy()).action is (
        ConfidenceAction.ACCEPT
    )
    assert recommend(_signals(confidence=0.5), _policy()).action is (
        ConfidenceAction.DEGRADE
    )


def test_low_band_degrades() -> None:
    result = recommend(_signals(confidence=0.6), _policy())
    assert result.action is ConfidenceAction.DEGRADE


def test_low_confidence_retries_when_not_confirming() -> None:
    result = recommend(_signals(confidence=0.1), _policy())
    assert result.action is ConfidenceAction.RETRY_STRONGER_PROVIDER
    assert result.reason_code == "CONFIDENCE_RETRY"


def test_low_confidence_confirms_when_policy_says_so() -> None:
    result = recommend(_signals(confidence=0.1), _policy(confirm_when_low=True))
    assert result.action is ConfidenceAction.REQUEST_CONFIRMATION


def test_no_confidence_signal_does_not_mutate_inference() -> None:
    # A disposition is pure advisory data; it carries no provider/confirmation side
    # effect and does not alter the underlying signals.
    signals = _signals(confidence=None)
    disposition = recommend(signals, _policy())
    assert disposition.dependency_metric == "confidence"
    assert signals.confidence is None


def test_policy_rejects_inverted_thresholds() -> None:
    with pytest.raises(ValueError):
        _policy(accept_threshold=0.4, degrade_threshold=0.6)


def test_recommend_rejects_extra_field() -> None:
    with pytest.raises(ValidationError):
        ConfidenceSignals.model_validate(
            {
                "has_evidence": True,
                "in_scope": True,
                "has_explicit_conflict": False,
                "raw_text": "no",
            }
        )
