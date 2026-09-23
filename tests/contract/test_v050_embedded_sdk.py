"""Embedded SDK parity for feedback + trace methods (Step 5.3)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from personalization_core.domain.enums import FeedbackKind
from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.traces import ContextUsageTrace
from personalization_core.sdk.async_client import PersonalizationEngine
from personalization_core.sdk.client import PersonalizationClient
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64


def _engine() -> PersonalizationEngine:
    return PersonalizationEngine.from_components(
        uow_factory=InMemoryUnitOfWorkFactory(), clock=FakeClock(NOW)
    )


def _feedback(key: str = "fb-1") -> FeedbackEventPayload:
    return FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key=key,
        occurred_at=NOW,
    )


def _trace() -> ContextUsageTrace:
    return ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=NOW,
        bundle_digest=HEX,
        occurred_at=NOW,
    )


@pytest.mark.asyncio
async def test_async_feedback_and_trace_round_trip() -> None:
    engine = _engine()
    ref = subject_ref()

    result = await engine.feedback.record_feedback(ref, _feedback())
    assert result.status.value == "created"
    assert result.event.event_type == "feedback.recorded"

    trace = _trace()
    recorded = await engine.traces.record_context_trace(ref, trace)
    assert recorded.status.value == "created"
    listed = await engine.traces.list_context_traces(ref)
    assert [t.trace_id for t in listed] == [trace.trace_id]


@pytest.mark.asyncio
async def test_async_idempotent_repeat_replays() -> None:
    engine = _engine()
    ref = subject_ref()

    first = await engine.feedback.record_feedback(ref, _feedback())
    second = await engine.feedback.record_feedback(ref, _feedback())
    assert second.status.value == "replayed"
    assert second.event.id == first.event.id


@pytest.mark.asyncio
async def test_async_feedback_cross_scope_trace_is_rejected() -> None:
    engine = _engine()
    owner = subject_ref(tenant="t-a")
    other = subject_ref(tenant="t-b")

    recorded = await engine.traces.record_context_trace(owner, _trace())
    trace_event_id = str(recorded.event.id)
    with pytest.raises(InvalidArgumentError):
        await engine.feedback.record_feedback(
            other,
            FeedbackEventPayload(
                feedback_kind=FeedbackKind.ACCEPTED,
                source="app-ui",
                idempotency_key="x",
                trace_id=trace_event_id,
                occurred_at=NOW,
            ),
        )


@pytest.mark.asyncio
async def test_async_feedback_summary() -> None:
    engine = _engine()
    ref = subject_ref()
    await engine.feedback.record_feedback(ref, _feedback("a"))
    await engine.feedback.record_feedback(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.SHOWN,
            source="app-ui",
            idempotency_key="s",
            occurred_at=NOW,
        ),
    )

    summary = await engine.feedback.feedback_summary(
        ref, window_start=NOW, window_end=NOW.replace(hour=13)
    )
    assert summary.counts["accepted"] == 1
    assert summary.counts["shown"] == 1


def test_sync_wrappers_match_async_semantics() -> None:
    client = PersonalizationClient(_engine())
    ref = subject_ref()

    result = client.feedback.record_feedback(ref, _feedback("sync"))
    assert result.status.value == "created"

    trace = _trace()
    client.traces.record_context_trace(ref, trace)
    listed = client.traces.list_context_traces(ref)
    assert [t.trace_id for t in listed] == [trace.trace_id]
