"""SQLite integration: deterministic isolated Context replay (Step 2.3)."""

from datetime import UTC, datetime, timedelta

import pytest

from personalization_core.application.dto import MemoryCreateInput
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.replay_service import ReplayService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.enums import (
    MemoryKind,
    Polarity,
    ReplayStage,
)
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.memory import PreferenceTarget
from personalization_core.domain.replay import ReplayRequest
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.ports.repositories import EventFilter, MemoryFilter, Page
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
QUERY_SENTINEL = "SECRET-QUERY-TEXT-do-not-log"


def _request(
    context_request: ContextRequest | None = None, **overrides: object
) -> ReplayRequest:
    base: dict[str, object] = {
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "context_request": context_request,
    }
    base.update(overrides)
    return ReplayRequest(**base)  # type: ignore[arg-type]


async def _seed_subject(
    factory: SQLAlchemyUnitOfWorkFactory, ref: SubjectRef, *, valid_until: datetime
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    memories = MemoryService(factory, clock, subjects)
    await subjects.create_or_get_subject(ref)
    await memories.add_memory(
        ref,
        MemoryCreateInput(
            key="explicit:topic:horror",
            kind=MemoryKind.PREFERENCE,
            content="User explicitly likes horror films.",
            target=PreferenceTarget(dimension="topic", value_key="horror"),
            polarity=Polarity.POSITIVE,
            valid_until=valid_until,
        ),
    )


def make_replay(factory: SQLAlchemyUnitOfWorkFactory) -> ReplayService:
    return ReplayService(
        factory,
        FakeClock(NOW),
        FeatureExtractorRegistry.with_builtins(),
        replay_store_factory=InMemoryUnitOfWorkFactory,
    )


async def _live_counts(
    factory: SQLAlchemyUnitOfWorkFactory, ref: SubjectRef
) -> tuple[int, int]:
    async with factory() as uow:
        events = list(await uow.events.list(ref, EventFilter(), Page(200)))
        memories = list(await uow.memories.list(ref, MemoryFilter(), Page(200)))
    return len(events), len(memories)


@pytest.mark.asyncio
async def test_context_replay_is_deterministic_and_hides_query(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    ref = subject_ref("ctx-replay")
    await _seed_subject(sqlite_factory, ref, valid_until=NOW + timedelta(days=30))
    context_request = ContextRequest(
        subject=ref, policy_version="context-policy-2.0", query=QUERY_SENTINEL
    )

    first = await make_replay(sqlite_factory).replay(ref, _request(context_request))
    second = await make_replay(sqlite_factory).replay(ref, _request(context_request))

    assert first.replayable is True
    assert first.context_digest is not None
    assert first.context_count > 0
    assert first.context_digest == second.context_digest
    # The raw query text must never appear anywhere in the report.
    assert QUERY_SENTINEL not in first.model_dump_json()


@pytest.mark.asyncio
async def test_context_policy_version_mismatch_is_localized(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    ref = subject_ref("ctx-policy")
    await _seed_subject(sqlite_factory, ref, valid_until=NOW + timedelta(days=30))
    context_request = ContextRequest(subject=ref, policy_version="context-policy-9.9")

    report = await make_replay(sqlite_factory).replay(ref, _request(context_request))

    assert report.replayable is False  # a requested stage could not be replayed
    assert report.feature_digest is not None
    assert report.profile_digest is not None
    assert report.context_digest is None
    assert any(
        error.stage is ReplayStage.CONTEXT and error.code == "UNREPLAYABLE"
        for error in report.errors
    )


@pytest.mark.asyncio
async def test_as_of_expiry_changes_context_projection(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    ref = subject_ref("ctx-expiry")
    await _seed_subject(sqlite_factory, ref, valid_until=NOW + timedelta(days=1))
    context_request = ContextRequest(subject=ref, policy_version="context-policy-2.0")

    effective = await make_replay(sqlite_factory).replay(
        ref, _request(context_request, as_of=NOW)
    )
    expired = await make_replay(sqlite_factory).replay(
        ref, _request(context_request, as_of=NOW + timedelta(days=5))
    )

    assert effective.context_count > 0
    assert expired.context_count == 0
    assert effective.context_digest != expired.context_digest


@pytest.mark.asyncio
async def test_dry_run_context_replay_leaves_live_untouched(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    ref = subject_ref("ctx-isolate")
    await _seed_subject(sqlite_factory, ref, valid_until=NOW + timedelta(days=30))
    before = await _live_counts(sqlite_factory, ref)
    context_request = ContextRequest(subject=ref, policy_version="context-policy-2.0")

    await make_replay(sqlite_factory).replay(ref, _request(context_request))

    assert await _live_counts(sqlite_factory, ref) == before
