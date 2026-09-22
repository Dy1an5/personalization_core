from __future__ import annotations

from datetime import UTC, datetime

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.application.rebuild_service import FeatureRebuildService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import Polarity
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.ports.repositories import FeatureStateFilter
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)


class TopicExtractor:
    name = "topic"
    version = "1.0"
    supported_event_types = frozenset({"view"})

    def __init__(self) -> None:
        self.fail = False

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        if self.fail:
            raise RuntimeError("provider failed")
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key="python",
                value={"label": "Python"},
                score=0.7,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            )
        ]


def pipeline() -> InferencePipelineConfig:
    return InferencePipelineConfig(
        name="sqlite-rebuild",
        version="1.0",
        extractors=(PluginRef(name="topic", version="1.0"),),
        aggregators=(PluginRef(name="frequency", version="2.0"),),
    )


def event_input(key: str) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="view",
            source="rebuild-test",
            idempotency_key=key,
            occurred_at=NOW,
            schema_version="1",
            polarity=Polarity.POSITIVE,
        )
    )


async def test_sqlite_rebuild_is_persistent_and_second_run_is_equivalent(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    events = EventService(sqlite_factory, clock, subjects)
    registry = FeatureExtractorRegistry.with_builtins()
    extractor = TopicExtractor()
    registry.register_extractor(extractor)
    features = FeatureService(sqlite_factory, clock, subjects, registry)
    rebuild = FeatureRebuildService(features)
    subject = subject_ref("sqlite-rebuild")
    event = await events.ingest_event(subject, event_input("one"))
    config = pipeline()

    first = await features.process_event(subject, event.event.id, pipeline=config)
    result_one = await rebuild.rebuild(subject, pipeline=config, as_of=NOW)
    result_two = await rebuild.rebuild(subject, pipeline=config, as_of=NOW)

    assert first.updated_state_count == 1
    assert result_one.projection_digest == result_two.projection_digest
    assert result_one.replayed_observation_count == 1
    assert result_two.replayed_observation_count == 1
    async with sqlite_factory() as uow:
        states = await uow.features.list_states(
            subject,
            filters=FeatureStateFilter(
                pipeline_name="sqlite-rebuild", pipeline_version="1.0"
            ),
        )
        await uow.commit()
    assert len(states) == 1
    assert states[0].as_of == NOW


async def test_sqlite_rebuild_rolls_back_projection_on_extractor_failure(
    sqlite_factory: SQLAlchemyUnitOfWorkFactory,
) -> None:
    clock = FakeClock(NOW)
    subjects = SubjectService(sqlite_factory, clock)
    events = EventService(sqlite_factory, clock, subjects)
    registry = FeatureExtractorRegistry.with_builtins()
    extractor = TopicExtractor()
    registry.register_extractor(extractor)
    features = FeatureService(sqlite_factory, clock, subjects, registry)
    rebuild = FeatureRebuildService(features)
    subject = subject_ref("sqlite-rebuild-rollback")
    event = await events.ingest_event(subject, event_input("one"))
    config = pipeline()
    await features.process_event(subject, event.event.id, pipeline=config)

    extractor.fail = True
    with pytest.raises(RuntimeError):
        await rebuild.rebuild(subject, pipeline=config, as_of=NOW)

    async with sqlite_factory() as uow:
        states = await uow.features.list_states(
            subject,
            FeatureStateFilter(pipeline_name="sqlite-rebuild", pipeline_version="1.0"),
        )
        observations = await uow.features.list_observations(subject)
        await uow.commit()
    assert len(states) == 1
    assert len(observations) == 1
