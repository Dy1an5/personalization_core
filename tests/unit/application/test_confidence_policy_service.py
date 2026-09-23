"""Application confidence policy service delegates to the pure domain policy (5.1)."""

import pytest

from personalization_core.application.confidence_policy import ConfidencePolicyService
from personalization_core.domain.confidence_policy import (
    ConfidencePolicy,
    ConfidenceSignals,
)
from personalization_core.domain.enums import ConfidenceAction

pytestmark = pytest.mark.unit


def _signals() -> ConfidenceSignals:
    return ConfidenceSignals(
        has_evidence=True,
        in_scope=True,
        has_explicit_conflict=False,
        confidence=0.9,
        calibrated=True,
    )


def _policy() -> ConfidencePolicy:
    return ConfidencePolicy(
        name="p",
        accept_threshold=0.8,
        degrade_threshold=0.5,
        requires_calibration=True,
    )


def test_application_service_delegates_to_domain() -> None:
    result = ConfidencePolicyService().recommend(_signals(), _policy())
    assert result.action is ConfidenceAction.ACCEPT
