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
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import Polarity
from personalization_core.domain.errors import (
    InvalidArgumentError,
    ProcessingFailedError,
    ProviderInvalidResponseError,
)
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]
NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("subject"),
)


class VersionedTopicExtractor:
    name = "topic"
    supported_event_types = frozenset({"view"})

    def __init__(self, version: str, score: float = 1.0, *, fail: bool = False) -> None:
        self.version = version
        self.score = score
        self.fail = fail
        self.calls = 0

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        self.calls += 1
        if self.fail:
            raise RuntimeError("secret provider payload")
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key="python",
                value={"label": "Python"},
                score=self.score,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            )
        ]


class InvalidTopicExtractor(VersionedTopicExtractor):
    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del event, entity
        self.calls += 1
        return [{"score": "not-a-score"}]  # type: ignore[return-value]


def pipeline(version: str, *extractors: str) -> InferencePipelineConfig:
    return InferencePipelineConfig(
        name="test-pipeline",
        version=version,
        extractors=tuple(PluginRef(name="topic", version=item) for item in extractors),
        aggregators=(PluginRef(name="frequency", version="1.0"),),
    )


async def ingest(events: EventService) -> Event:
    result = await events.ingest_event(
        SUBJECT,
        EventIngestionInput(
            event=EventCreate(
                event_type="view",
                source="test",
                idempotency_key="event-1",
                occurred_at=NOW,
                schema_version="1",
                polarity=Polarity.POSITIVE,
            )
        ),
    )
    return result.event


def make_services(
    *extractors: VersionedTopicExtractor,
    pipeline_config: InferencePipelineConfig | None = None,
) -> tuple[
    FeatureService,
    EventService,
    InMemoryUnitOfWorkFactory,
    FeatureExtractorRegistry,
]:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    registry = FeatureExtractorRegistry.with_builtins()
    for extractor in extractors:
        registry.register_extractor(extractor)
    return (
        FeatureService(
            factory,
            clock,
            subjects,
            registry,
            pipeline_config=pipeline_config,
        ),
        EventService(factory, clock, subjects),
        factory,
        registry,
    )


async def test_only_exact_pipeline_extractors_run_and_states_are_isolated() -> None:
    version_one = VersionedTopicExtractor("1.0", score=0.2)
    version_two = VersionedTopicExtractor("2.0", score=0.9)
    service, events, factory, _ = make_services(
        version_one, version_two, pipeline_config=pipeline("v2", "2.0")
    )
    event = await ingest(events)

    result = await service.process_event(SUBJECT, event.id)
    assert result.created_observation_count == 1
    assert version_one.calls == 0
    assert version_two.calls == 1
    assert {item.extractor_version for item in factory.store.observations.values()} == {
        "2.0"
    }
    states = list(factory.store.states.values())
    assert {(item.pipeline_name, item.pipeline_version) for item in states} == {
        ("test-pipeline", "v2")
    }
    assert result.run.algorithm_version == "test-pipeline@v2"

    replay = await service.process_event(SUBJECT, event.id)
    assert replay.created_observation_count == 0
    assert replay.replayed_observation_count == 1
    assert version_two.calls == 2


async def test_other_pipeline_version_does_not_mix_observations() -> None:
    version_one = VersionedTopicExtractor("1.0", score=0.2)
    version_two = VersionedTopicExtractor("2.0", score=0.9)
    service, events, factory, _ = make_services(version_one, version_two)
    event = await ingest(events)

    await service.process_event(SUBJECT, event.id, pipeline=pipeline("v1", "1.0"))
    await service.process_event(SUBJECT, event.id, pipeline=pipeline("v2", "2.0"))

    assert {item.extractor_version for item in factory.store.observations.values()} == {
        "1.0",
        "2.0",
    }
    states = list(factory.store.states.values())
    assert {(item.pipeline_name, item.pipeline_version) for item in states} == {
        ("test-pipeline", "v1"),
        ("test-pipeline", "v2"),
    }
    by_pipeline = {item.pipeline_version: item for item in states}
    assert by_pipeline["v1"].long_term_score == pytest.approx(0.2)
    assert by_pipeline["v2"].long_term_score == pytest.approx(0.9)


async def test_missing_exact_plugin_fails_without_observation() -> None:
    service, events, factory, _ = make_services()
    event = await ingest(events)

    with pytest.raises(InvalidArgumentError) as error:
        await service.process_event(
            SUBJECT, event.id, pipeline=pipeline("missing", "9.9")
        )
    assert error.value.details["reason"] == "not_found"
    assert factory.store.observations == {}


async def test_provider_failure_is_stable_and_does_not_leak_payload() -> None:
    extractor = VersionedTopicExtractor("1.0", fail=True)
    service, events, factory, _ = make_services(extractor)
    event = await ingest(events)

    with pytest.raises(ProcessingFailedError) as error:
        await service.process_event(SUBJECT, event.id, pipeline=pipeline("fail", "1.0"))
    assert "secret provider payload" not in str(error.value)
    assert error.value.code.value == "PROCESSING_FAILED"
    assert factory.store.observations == {}


async def test_invalid_provider_observation_is_mapped_without_payload() -> None:
    extractor = InvalidTopicExtractor("1.0")
    service, events, factory, _ = make_services(extractor)
    event = await ingest(events)

    with pytest.raises(ProviderInvalidResponseError) as error:
        await service.process_event(
            SUBJECT, event.id, pipeline=pipeline("invalid", "1.0")
        )
    assert "not-a-score" not in str(error.value)
    assert factory.store.observations == {}
