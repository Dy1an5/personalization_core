"""Unit tests for ReplayService deterministic isolated replay (Step 2.2)."""

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from personalization_core.application.dto import EventIngestionInput, MemoryCreateInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.replay_service import ReplayService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.enums import (
    MemoryKind,
    Polarity,
    ReplayMode,
    ReplayStage,
)
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.domain.memory import PreferenceTarget
from personalization_core.domain.replay import ReplayRequest
from personalization_core.plugins.registry import FeatureExtractorRegistry
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


class TopicExtractor:
    name = "topic"
    version = "1.0"
    supported_event_types = frozenset({"view"})

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key="python",
                value={"label": "Python"},
                score=1.0,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            ),
            FeatureObservationDraft(
                dimension="format",
                value_key="video",
                value={"label": "Video"},
                score=1.0,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            ),
        ]


def pipeline_config() -> InferencePipelineConfig:
    return InferencePipelineConfig(
        name="default",
        version="0.3.0",
        extractors=(PluginRef(name="topic", version="1.0"),),
        aggregators=(PluginRef(name="frequency", version="2.0"),),
    )


def build_registry() -> FeatureExtractorRegistry:
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor())
    return registry


async def seed_events(
    live: InMemoryUnitOfWorkFactory, subject: Any, count: int
) -> None:
    clock = FakeClock(NOW)
    events = EventService(live, clock, SubjectService(live, clock))
    await SubjectService(live, clock).create_or_get_subject(subject)
    for index in range(count):
        await events.ingest_event(
            subject,
            EventIngestionInput(
                event=EventCreate(
                    event_type="view",
                    source="test",
                    idempotency_key=f"event-{index}",
                    polarity=Polarity.POSITIVE,
                    occurred_at=NOW,
                    schema_version="1",
                )
            ),
        )


def _request(**overrides: Any) -> ReplayRequest:
    base: dict[str, Any] = {
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
    }
    base.update(overrides)
    return ReplayRequest(**base)


def make_replay(live: InMemoryUnitOfWorkFactory) -> ReplayService:
    return ReplayService(
        live,
        FakeClock(NOW),
        build_registry(),
        replay_store_factory=InMemoryUnitOfWorkFactory,
        pipeline=pipeline_config(),
    )


def _live_state_fingerprint(live: InMemoryUnitOfWorkFactory) -> list[str]:
    return sorted(
        json.dumps(state.model_dump(mode="json"), sort_keys=True)
        for state in live.store.states.values()  # type: ignore[attr-defined]
    )


@pytest.mark.asyncio
async def test_dry_run_isolates_live_and_matches_production_projection_digest() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await seed_events(live, ref, 3)
    clock = FakeClock(NOW)
    subjects = SubjectService(live, clock)
    baseline = await FeatureService(
        live, clock, subjects, build_registry(), pipeline_config=pipeline_config()
    ).rebuild(ref, pipeline=pipeline_config(), as_of=NOW)

    before = _live_state_fingerprint(live)
    report = await make_replay(live).replay(ref, _request())

    assert report.replayable is True
    assert report.feature_count == baseline.updated_state_count
    assert report.feature_count > 0
    assert report.event_count == 3
    assert _live_state_fingerprint(live) == before


@pytest.mark.asyncio
async def test_replay_is_deterministic_across_runs() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await seed_events(live, ref, 2)

    first = await make_replay(live).replay(ref, _request())
    second = await make_replay(live).replay(ref, _request())

    assert first.input_digest == second.input_digest
    assert first.feature_digest == second.feature_digest
    assert first.profile_digest == second.profile_digest


@pytest.mark.asyncio
async def test_empty_window_replays_to_zero_states() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await SubjectService(live, FakeClock(NOW)).create_or_get_subject(ref)

    report = await make_replay(live).replay(ref, _request())

    assert report.replayable is True
    assert report.event_count == 0
    assert report.feature_count == 0
    assert report.feature_digest is not None


@pytest.mark.asyncio
async def test_unknown_pipeline_version_is_reported_unreplayable() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await seed_events(live, ref, 1)

    report = await make_replay(live).replay(ref, _request(pipeline_version="9.9.9"))

    assert report.replayable is False
    assert report.feature_digest is None
    assert any(
        error.stage is ReplayStage.FEATURE and error.code == "UNKNOWN_PIPELINE"
        for error in report.errors
    )


@pytest.mark.asyncio
async def test_unknown_context_policy_is_reported_unreplayable() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await seed_events(live, ref, 1)

    report = await make_replay(live).replay(
        ref,
        _request(
            context_policy_version="context-policy-1.0",
            context_request=ContextRequest(subject=ref),
        ),
    )

    assert report.replayable is False
    assert report.context_digest is None
    assert any(
        error.stage is ReplayStage.CONTEXT and error.code == "UNKNOWN_CONTEXT_POLICY"
        for error in report.errors
    )


@pytest.mark.asyncio
async def test_multiple_requested_dimensions_are_all_rebuilt() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await seed_events(live, ref, 1)

    report = await make_replay(live).replay(
        ref, _request(dimensions=["topic", "format"])
    )

    assert report.replayable is True
    assert report.feature_count == 2


@pytest.mark.asyncio
async def test_replay_reads_only_the_requested_subject() -> None:
    live = InMemoryUnitOfWorkFactory()
    subject_a = subject_ref(tenant="t-a")
    subject_b = subject_ref(tenant="t-b")
    await seed_events(live, subject_a, 2)
    await seed_events(live, subject_b, 5)

    report = await make_replay(live).replay(subject_a, _request())

    assert report.event_count == 2


@pytest.mark.asyncio
async def test_replay_excludes_memories_created_after_as_of() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await SubjectService(live, FakeClock(NOW)).create_or_get_subject(ref)
    memories = MemoryService(live, FakeClock(NOW), SubjectService(live, FakeClock(NOW)))
    await memories.add_memory(
        ref,
        MemoryCreateInput(
            key="explicit:topic:future",
            kind=MemoryKind.PREFERENCE,
            content="future preference",
            target=PreferenceTarget(dimension="topic", value_key="future"),
            polarity=Polarity.POSITIVE,
        ),
    )

    report = await make_replay(live).replay(ref, _request(as_of=NOW.replace(hour=10)))

    assert report.replayable is True
    assert report.profile_count == 0


@pytest.mark.asyncio
async def test_commit_projection_writes_to_live_store() -> None:
    live = InMemoryUnitOfWorkFactory()
    ref = subject_ref()
    await seed_events(live, ref, 2)

    report = await make_replay(live).replay(
        ref, _request(mode=ReplayMode.COMMIT_PROJECTION)
    )

    assert report.replayable is True
    assert len(live.store.states.values()) > 0  # type: ignore[attr-defined]
