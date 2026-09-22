from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.enums import FeatureStateStatus
from personalization_core.domain.features import FeatureState

from .inference_policy import CandidatePromotionPolicy


class GovernanceReason(StrEnum):
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    LOW_OVERALL_CONFIDENCE = "low_overall_confidence"
    INCONSISTENT_EVIDENCE = "inconsistent_evidence"


class FeatureGovernanceDecision(StrictFrozenDomainModel):
    """Pure governance output for one FeatureState projection."""

    status: FeatureStateStatus
    reason_codes: tuple[GovernanceReason, ...] = ()


def evaluate_feature_state(
    state: FeatureState,
    policy: CandidatePromotionPolicy,
    *,
    as_of: datetime | None = None,
) -> FeatureGovernanceDecision:
    """Evaluate validity, evidence, confidence, and consistency gates.

    The checks are ordered and deterministic. Expiry wins first, then each
    independent promotion gate contributes a stable reason code. No single
    model-confidence value can bypass the other gates.
    """

    effective_as_of = as_of or state.as_of
    if state.confidence_factors is None:
        raise ValueError("FeatureState requires confidence_factors")
    reasons: list[GovernanceReason] = []
    if state.valid_until is not None and effective_as_of >= state.valid_until:
        return FeatureGovernanceDecision(
            status=FeatureStateStatus.EXPIRED,
            reason_codes=(GovernanceReason.EXPIRED,),
        )
    if state.valid_from is not None and effective_as_of < state.valid_from:
        reasons.append(GovernanceReason.NOT_YET_VALID)
    if state.evidence_count < policy.min_evidence_count:
        reasons.append(GovernanceReason.INSUFFICIENT_EVIDENCE)
    if state.confidence_factors.overall < policy.min_overall_confidence:
        reasons.append(GovernanceReason.LOW_OVERALL_CONFIDENCE)
    if state.confidence_factors.consistency < policy.min_consistency:
        reasons.append(GovernanceReason.INCONSISTENT_EVIDENCE)
    status = (
        FeatureStateStatus.ESTABLISHED if not reasons else FeatureStateStatus.CANDIDATE
    )
    return FeatureGovernanceDecision(status=status, reason_codes=tuple(reasons))


def govern_feature_state(
    state: FeatureState,
    policy: CandidatePromotionPolicy,
    *,
    as_of: datetime | None = None,
) -> FeatureState:
    """Return a new State with the deterministic governance status applied."""

    decision = evaluate_feature_state(state, policy, as_of=as_of)
    updates: dict[str, object] = {"status": decision.status}
    if as_of is not None:
        updates["as_of"] = as_of
    return state.model_copy(update=updates)


apply_feature_governance = govern_feature_state
