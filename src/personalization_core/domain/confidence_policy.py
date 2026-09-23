"""Explainable low-confidence disposition policy (Step 5.1).

A pure decision that turns observable signals plus a caller-supplied policy into an
advisory :class:`ConfidenceDisposition`. Hard gates are evaluated before any
confidence number: missing evidence, out-of-scope, or an explicit conflict can never be
overridden by a high confidence score. Confidence only chooses among soft actions when
the gates pass, and only when a calibration profile is trusted. Core emits a
recommendation — it never calls a provider, requests confirmation itself, or mutates
inference results.
"""

from typing import Literal

from pydantic import Field, model_validator

from .base import FrozenDomainModel
from .enums import ConfidenceAction
from .types import NonEmptyString


class ConfidenceSignals(FrozenDomainModel):
    has_evidence: bool
    in_scope: bool
    has_explicit_conflict: bool
    confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    calibrated: bool = False


class ConfidencePolicy(FrozenDomainModel):
    """Thresholds supplied by the caller/domain; no universal default is baked in."""

    name: NonEmptyString
    accept_threshold: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    degrade_threshold: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    requires_calibration: bool = True
    confirm_when_low: bool = False
    fallback_action: ConfidenceAction = ConfidenceAction.REQUEST_CONFIRMATION
    calibration_profile: NonEmptyString | None = None

    @model_validator(mode="after")
    def validate_thresholds(self) -> "ConfidencePolicy":
        if self.degrade_threshold > self.accept_threshold:
            raise ValueError("degrade_threshold must not exceed accept_threshold")
        return self


class ConfidenceDisposition(FrozenDomainModel):
    action: ConfidenceAction
    reason_code: NonEmptyString
    dependency_metric: NonEmptyString | None = None
    requires_caller_action: bool = True
    message: NonEmptyString


def recommend(
    signals: ConfidenceSignals, policy: ConfidencePolicy
) -> ConfidenceDisposition:
    """Resolve a disposition with evidence/scope/conflict gates ahead of confidence."""

    if not signals.has_evidence:
        return ConfidenceDisposition(
            action=ConfidenceAction.SKIP,
            reason_code="EVIDENCE_GATE",
            message="no supporting evidence; confidence cannot authorize a result",
        )
    if not signals.in_scope:
        return ConfidenceDisposition(
            action=ConfidenceAction.SKIP,
            reason_code="SCOPE_GATE",
            message="result is outside the caller's authorized scope",
        )
    if signals.has_explicit_conflict:
        return ConfidenceDisposition(
            action=ConfidenceAction.REQUEST_CONFIRMATION,
            reason_code="EXPLICIT_CONFLICT",
            message="behaviour conflicts with an explicit statement; confirm with user",
        )
    if signals.confidence is None:
        return ConfidenceDisposition(
            action=policy.fallback_action,
            reason_code="NO_CONFIDENCE_SIGNAL",
            dependency_metric="confidence",
            message="no confidence signal; using the policy's conservative fallback",
        )
    if policy.requires_calibration and not signals.calibrated:
        return ConfidenceDisposition(
            action=policy.fallback_action,
            reason_code="NOT_CALIBRATED",
            dependency_metric="calibration",
            message="raw confidence without a calibration profile; using the fallback",
        )

    dependency: Literal["confidence"] = "confidence"
    if signals.confidence >= policy.accept_threshold:
        return ConfidenceDisposition(
            action=ConfidenceAction.ACCEPT,
            reason_code="CONFIDENCE_ACCEPT",
            dependency_metric=dependency,
            requires_caller_action=False,
            message="confidence meets the accept threshold",
        )
    if signals.confidence >= policy.degrade_threshold:
        return ConfidenceDisposition(
            action=ConfidenceAction.DEGRADE,
            reason_code="CONFIDENCE_DEGRADE",
            dependency_metric=dependency,
            message="confidence in the degrade band; use with reduced weight",
        )
    if policy.confirm_when_low:
        return ConfidenceDisposition(
            action=ConfidenceAction.REQUEST_CONFIRMATION,
            reason_code="CONFIDENCE_CONFIRM",
            dependency_metric=dependency,
            message="confidence below review threshold; request confirmation",
        )
    return ConfidenceDisposition(
        action=ConfidenceAction.RETRY_STRONGER_PROVIDER,
        reason_code="CONFIDENCE_RETRY",
        dependency_metric=dependency,
        message="confidence low; caller may retry with a stronger provider",
    )
