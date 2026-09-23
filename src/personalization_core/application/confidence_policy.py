"""Application entry point for the confidence disposition policy (Step 5.1).

Keeps the decision in the domain layer (pure) while exposing a stable application
surface for the Context handoff and public API (Step 5.2+). It performs no side
effects: it returns an advisory disposition only.
"""

from __future__ import annotations

from personalization_core.domain.confidence_policy import (
    ConfidenceDisposition,
    ConfidencePolicy,
    ConfidenceSignals,
)
from personalization_core.domain.confidence_policy import (
    recommend as _recommend,
)


class ConfidencePolicyService:
    def recommend(
        self, signals: ConfidenceSignals, policy: ConfidencePolicy
    ) -> ConfidenceDisposition:
        return _recommend(signals, policy)


__all__ = ["ConfidencePolicyService"]
