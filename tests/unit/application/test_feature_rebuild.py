from __future__ import annotations

from datetime import timedelta

import pytest

from personalization_core.application.rebuild_service import FeatureRebuildService
from tests.unit.application.test_feature_extraction_v030 import (
    NOW,
    SUBJECT,
    ingest,
    make_services,
    pipeline,
)

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]


async def test_rebuild_is_deterministic_and_replays_exact_pipeline_observations() -> (
    None
):
    # Reuse the concrete test extractor without changing the production API.
    from tests.unit.application.test_feature_extraction_v030 import (
        VersionedTopicExtractor,
    )

    topic = VersionedTopicExtractor("1.0", score=0.7)
    service, events, factory, _ = make_services(topic)
    event = await ingest(events)
    exact_pipeline = pipeline("v1", "1.0")
    await service.process_event(SUBJECT, event.id, pipeline=exact_pipeline)

    rebuild = FeatureRebuildService(service)
    first = await rebuild.rebuild(SUBJECT, pipeline=exact_pipeline, as_of=NOW)
    second = await rebuild.rebuild(SUBJECT, pipeline=exact_pipeline, as_of=NOW)

    assert first.processed_event_count == 1
    assert first.created_observation_count == 0
    assert first.replayed_observation_count == 1
    assert first.updated_state_count == 1
    assert first.candidate_count == 1
    assert first.source_watermark == NOW
    assert first.projection_digest == second.projection_digest
    assert second.replayed_observation_count == 1
    assert len(factory.store.observations) == 1
    assert {
        (state.pipeline_name, state.pipeline_version)
        for state in factory.store.states.values()
    } == {("test-pipeline", "v1")}


async def test_rebuild_removes_expired_projection_without_touching_other_pipeline() -> (
    None
):
    from tests.unit.application.test_feature_extraction_v030 import (
        VersionedTopicExtractor,
    )

    version_one = VersionedTopicExtractor("1.0", score=0.2)
    version_two = VersionedTopicExtractor("2.0", score=0.9)
    service, events, factory, _ = make_services(version_one, version_two)
    event = await ingest(events)
    first_pipeline = pipeline("v1", "1.0")
    second_pipeline = pipeline("v2", "2.0")
    await service.process_event(SUBJECT, event.id, pipeline=first_pipeline)
    await service.process_event(SUBJECT, event.id, pipeline=second_pipeline)

    rebuild = FeatureRebuildService(service)
    expired = await rebuild.rebuild(
        SUBJECT,
        pipeline=first_pipeline,
        as_of=NOW - timedelta(seconds=1),
    )

    assert expired.updated_state_count == 0
    assert expired.expired_count == 1
    states = list(factory.store.states.values())
    assert {(state.pipeline_name, state.pipeline_version) for state in states} == {
        ("test-pipeline", "v2")
    }


async def test_rebuild_dimension_replacement_does_not_delete_other_dimensions() -> None:
    from tests.unit.application.test_feature_extraction_v030 import (
        VersionedTopicExtractor,
    )

    topic = VersionedTopicExtractor("1.0", score=0.7)
    service, events, factory, _ = make_services(topic)
    event = await ingest(events)
    exact_pipeline = pipeline("v1", "1.0")
    await service.process_event(SUBJECT, event.id, pipeline=exact_pipeline)

    rebuild = FeatureRebuildService(service)
    result = await rebuild.rebuild(
        SUBJECT,
        pipeline=exact_pipeline,
        as_of=NOW,
        dimension="topic",
    )

    assert result.dimension == "topic"
    assert result.updated_state_count == 1
    assert all(state.dimension == "topic" for state in factory.store.states.values())
