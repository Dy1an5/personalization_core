"""Public API surface for v0.5 feedback/trace (Step 5.3)."""

import pytest

from personalization_core import public

pytestmark = pytest.mark.contract

FEEDBACK_EXPORTS = (
    "FeedbackEventPayload",
    "FeedbackKind",
    "FeedbackOperations",
    "ContextUsageTrace",
    "ProviderExecutionTrace",
    "TraceStatus",
    "TraceOperations",
    "OnlineFeedbackSummary",
)


@pytest.mark.parametrize("name", FEEDBACK_EXPORTS)
def test_feedback_and_trace_symbols_are_public(name: str) -> None:
    assert name in public.PUBLIC_API_EXPORTS
    assert hasattr(public, name)


def test_version_unchanged_and_services_stay_internal() -> None:
    # Step 5.3 adds exports without bumping the public API version (that is a release
    # decision); and application services must not leak into the public surface.
    assert public.PUBLIC_API_VERSION == "0.4.0"
    for internal in ("FeedbackService", "TraceService", "OnlineEvaluationService"):
        assert internal not in public.__all__
