"""End-to-end v0.5 replay lifecycle matrix (Step 2.4).

Verifies Event -> Feature -> Profile -> Context traceability and non-destructive,
idempotent replay against a real SQLite store, including: explicit feedback
corrections becoming Memory, Context/Provider trace + feedback correlation, an
unavailable pipeline version reported unreplayable, dry-run leaving persisted
derived state byte-identical, and cross-subject isolation with no existence leak.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from personalization_core.application.dto import (
    EventIngestionInput,
    ProfileRefreshOptions,
)
from personalization_core.application.event_service import EventService
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.feedback_projection_service import (
    FeedbackProjectionService,
)
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.replay_service import ReplayService
from personalization_core.application.subject_service import SubjectService
from personalization_core.application.trace_service import TraceService
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.enums import (
    FeedbackAssertion,
    FeedbackKind,
    Polarity,
    ReplayStage,
    TraceStatus,
)
from personalization_core.domain.errors import (
    IdempotencyConflictError,
    InvalidArgumentError,
)
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.domain.feedback import FeedbackChange, FeedbackEventPayload
from personalization_core.domain.replay import ReplayRequest
from personalization_core.domain.traces import ContextUsageTrace, ProviderExecutionTrace
from personalization_core.infrastructure.persistence.database import (
    create_session_factory,
    create_sqlite_engine,
    initialize_sqlite_engine,
)
from personalization_core.infrastructure.persistence.sqlalchemy_models import (
    Base,
    FeatureStateRow,
    ProfileSnapshotRow,
)
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
_test_engines: list[AsyncEngine] = []


@pytest_asyncio.fixture(autouse=True)
async def dispose_test_engines() -> AsyncIterator[None]:
    yield
    while _test_engines:
        await _test_engines.pop().dispose()


HEX = "a" * 64


class TopicExtractor:
    name = "e2e-topic"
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
            )
        ]


PIPELINE = InferencePipelineConfig(
    name="e2e-replay",
    version="1.0",
    extractors=(PluginRef(name="e2e-topic", version="1.0"),),
    aggregators=(PluginRef(name="frequency", version="2.0"),),
)


def _registry() -> FeatureExtractorRegistry:
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor())
    return registry


async def _factory(tmp_path: Path) -> tuple[AsyncEngine, SQLAlchemyUnitOfWorkFactory]:
    engine = create_sqlite_engine(tmp_path / "lifecycle.sqlite")
    await initialize_sqlite_engine(engine, enable_wal=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    _test_engines.append(engine)
    return engine, SQLAlchemyUnitOfWorkFactory(create_session_factory(engine))


async def _derived_fingerprint(engine: AsyncEngine) -> str:
    async with engine.connect() as conn:
        states = (
            await conn.execute(select(FeatureStateRow).order_by(FeatureStateRow.id))
        ).all()
        profiles = (
            await conn.execute(
                select(ProfileSnapshotRow).order_by(ProfileSnapshotRow.id)
            )
        ).all()
    payload = json.dumps(
        {"states": [list(s) for s in states], "profiles": [list(p) for p in profiles]},
        default=str,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class _Harness:
    def __init__(self, factory: SQLAlchemyUnitOfWorkFactory) -> None:
        self.clock = FakeClock(NOW)
        self.subjects = SubjectService(factory, self.clock)
        self.events = EventService(factory, self.clock, self.subjects)
        self.memories = MemoryService(factory, self.clock, self.subjects)
        self.traces = TraceService(factory, self.clock, self.events)
        self.feedback = FeedbackService(factory, self.clock, self.events)
        self.projection = FeedbackProjectionService(self.feedback, self.memories)
        self.replay = ReplayService(
            factory,
            self.clock,
            _registry(),
            replay_store_factory=InMemoryUnitOfWorkFactory,
            pipeline=PIPELINE,
        )


def _view(key: str, offset_min: int) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="view",
            source="e2e",
            idempotency_key=key,
            polarity=Polarity.POSITIVE,
            occurred_at=NOW - timedelta(minutes=offset_min),
            schema_version="1",
        )
    )


def _replay_request(**overrides: Any) -> ReplayRequest:
    base: dict[str, Any] = {
        "pipeline_name": PIPELINE.name,
        "pipeline_version": PIPELINE.version,
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
    }
    base.update(overrides)
    return ReplayRequest(**base)


@pytest.mark.asyncio
async def test_replay_is_non_destructive_deterministic_and_explainable(
    tmp_path: Path,
) -> None:
    engine, factory = await _factory(tmp_path)
    h = _Harness(factory)
    ref = subject_ref("replay-lifecycle")
    await h.subjects.create_or_get_subject(ref)
    for index in range(3):
        await h.events.ingest_event(ref, _view(f"v{index}", index))

    # Establish persisted derived state, then confirm a dry-run does not touch it.
    live_features = FeatureService(
        factory, h.clock, h.subjects, _registry(), pipeline_config=PIPELINE
    )
    await live_features.rebuild(ref, pipeline=PIPELINE, as_of=NOW)
    await ProfileService(factory, h.clock, h.subjects).refresh_profile(
        ref, ProfileRefreshOptions(as_of=NOW)
    )
    before = await _derived_fingerprint(engine)

    report = await h.replay.replay(
        ref,
        _replay_request(
            context_request=ContextRequest(
                subject=ref, policy_version="context-policy-2.0"
            )
        ),
    )
    assert report.replayable is True
    assert report.event_count == 3
    assert report.feature_count > 0
    assert report.context_count >= 0
    assert "isolated store" in report.replayability
    assert await _derived_fingerprint(engine) == before

    second = await h.replay.replay(
        ref,
        _replay_request(
            context_request=ContextRequest(
                subject=ref, policy_version="context-policy-2.0"
            )
        ),
    )
    assert second.input_digest == report.input_digest
    assert second.feature_digest == report.feature_digest
    assert second.profile_digest == report.profile_digest


@pytest.mark.asyncio
async def test_unregistered_pipeline_version_is_unreplayable(tmp_path: Path) -> None:
    _, factory = await _factory(tmp_path)
    h = _Harness(factory)
    ref = subject_ref("replay-unknown")
    await h.subjects.create_or_get_subject(ref)
    await h.events.ingest_event(ref, _view("v0", 0))

    report = await h.replay.replay(ref, _replay_request(pipeline_version="9.9.9"))

    assert report.replayable is False
    assert report.feature_digest is None
    assert any(
        error.stage is ReplayStage.FEATURE and error.code == "UNKNOWN_PIPELINE"
        for error in report.errors
    )


@pytest.mark.asyncio
async def test_correction_and_trace_correlation_close_the_loop(
    tmp_path: Path,
) -> None:
    _, factory = await _factory(tmp_path)
    h = _Harness(factory)
    ref = subject_ref("replay-loop")
    other = subject_ref("replay-loop", tenant="other-tenant")
    await h.subjects.create_or_get_subject(ref)

    ctx = ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=NOW,
        bundle_digest=HEX,
        occurred_at=NOW,
    )
    trace_result = await h.traces.record_context_trace(ref, ctx)
    await h.traces.record_provider_trace(
        ref,
        ProviderExecutionTrace(
            trace_id=str(uuid4()),
            context_trace_id=ctx.trace_id,
            provider_name="example",
            provider_version="1.0",
            input_contract_version="context-usage-trace-1.0",
            status=TraceStatus.OK,
            result_digest=HEX,
            occurred_at=NOW,
        ),
    )
    assert len(await h.traces.list_context_traces(ref)) == 1

    correction = FeedbackEventPayload(
        feedback_kind=FeedbackKind.CORRECTED,
        source="app-ui",
        idempotency_key="loop-1",
        trace_id=str(trace_result.event.id),
        change=FeedbackChange(
            slot_dimension="topic",
            slot_value_key="horror",
            assertion=FeedbackAssertion.AFFIRM,
            value=True,
            polarity=Polarity.POSITIVE,
        ),
        occurred_at=NOW,
    )
    projected = await h.projection.record(ref, correction)
    assert projected.projected is True
    assert projected.memory is not None

    # Re-projecting the same correction is idempotent (no new memory revision).
    repeat = await h.projection.record(ref, correction)
    assert repeat.memory is not None
    assert repeat.memory.revision == projected.memory.revision

    # A different subject cannot bind this subject's trace id — rejected identically
    # to a missing reference, revealing nothing about the other subject.
    with pytest.raises(InvalidArgumentError):
        await h.feedback.record(
            other,
            FeedbackEventPayload(
                feedback_kind=FeedbackKind.ACCEPTED,
                source="app-ui",
                idempotency_key="other-1",
                trace_id=str(trace_result.event.id),
                occurred_at=NOW,
            ),
        )


@pytest.mark.asyncio
async def test_same_idempotency_key_different_content_conflicts(
    tmp_path: Path,
) -> None:
    _, factory = await _factory(tmp_path)
    h = _Harness(factory)
    ref = subject_ref("replay-conflict")
    await h.subjects.create_or_get_subject(ref)

    await h.feedback.record(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.ACCEPTED,
            source="app-ui",
            idempotency_key="dup",
            occurred_at=NOW,
        ),
    )
    with pytest.raises(IdempotencyConflictError):
        await h.feedback.record(
            ref,
            FeedbackEventPayload(
                feedback_kind=FeedbackKind.REJECTED,
                source="app-ui",
                idempotency_key="dup",
                occurred_at=NOW,
            ),
        )
