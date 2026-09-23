"""Unit tests for optional confidence guidance at the Context boundary (Step 5.2)."""

from datetime import UTC, datetime

import pytest

from personalization_core.application.context_service import ContextService
from personalization_core.application.dto import MemoryCreateInput
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.confidence_policy import ConfidencePolicy
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.enums import (
    ConfidenceAction,
    FeedbackAssertion,
    MemoryKind,
    Polarity,
)
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


def _policy() -> ConfidencePolicy:
    return ConfidencePolicy(
        name="p",
        accept_threshold=0.8,
        degrade_threshold=0.5,
        requires_calibration=True,
    )


@pytest.mark.asyncio
async def test_bundle_is_identical_to_plain_resolve_context() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    memories = MemoryService(factory, clock, subjects)
    service = ContextService(factory, clock, subjects)
    ref = subject_ref()

    await memories.add_memory(
        ref,
        MemoryCreateInput(
            key="safety.no_spoilers",
            kind=MemoryKind.CONSTRAINT,
            content="Never reveal spoilers",
            polarity=Polarity.NEGATIVE,
        ),
    )
    request = ContextRequest(subject=ref, as_of=NOW)

    plain = await service.resolve_context(request)
    with_guidance, guidance = await service.resolve_with_confidence_guidance(
        request, _policy()
    )

    assert with_guidance.model_dump() == plain.model_dump()
    assert isinstance(guidance, list)
    # an explicit constraint is authoritative; it is never given a downgrade/skip
    # suggestion, so guidance stays empty for a constraint-only bundle.
    assert guidance == []


@pytest.mark.asyncio
async def test_mandatory_constraint_is_never_removed_by_policy() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    memories = MemoryService(factory, clock, subjects)
    service = ContextService(factory, clock, subjects)
    ref = subject_ref()
    await memories.add_memory(
        ref,
        MemoryCreateInput(
            key="safety.no_spoilers",
            kind=MemoryKind.CONSTRAINT,
            content="Never reveal spoilers",
            polarity=Polarity.NEGATIVE,
        ),
    )
    request = ContextRequest(subject=ref, as_of=NOW)

    aggressive = ConfidencePolicy(
        name="harsh", accept_threshold=1.0, degrade_threshold=1.0
    )
    bundle, _ = await service.resolve_with_confidence_guidance(request, aggressive)

    assert len(bundle.hard_constraints) == 1
    assert bundle.hard_constraints[0].content == "Never reveal spoilers"


def test_confidence_action_importable_and_guidance_disposition_typed() -> None:
    # Sanity: the disposition enum is shared with the policy layer.
    assert ConfidenceAction.SKIP.value == "skip"
    assert FeedbackAssertion.AFFIRM.value == "affirm"
