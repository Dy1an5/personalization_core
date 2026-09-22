from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.domain.context import ContextBundle
from personalization_core.domain.entities import EntityCreate, build_entity
from personalization_core.domain.enums import (
    EvidenceSourceType,
    Polarity,
    ProfileStatus,
)
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.evidence import EvidenceCreate
from personalization_core.domain.features import (
    FeatureConfidence,
    FeatureObservation,
    FeatureState,
)
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.profile import ProfileCoverage, ProfileSnapshot
from personalization_core.domain.types import JsonValue

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 22, 10, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant-a"),
    namespace=Namespace("app-a"),
    subject_id=SubjectId("user-1"),
)


def make_event(properties: dict[str, JsonValue] | None = None) -> Event:
    event_input = EventCreate(
        event_type="content.viewed",
        source="layering-test",
        idempotency_key="view-1",
        properties=properties or {"topic": "rag", "content_type": "tutorial"},
        occurred_at=NOW,
        schema_version="1",
    )
    return Event(
        id=UUID(int=1),
        subject=SUBJECT,
        observed_at=NOW,
        **event_input.model_dump(),
    )


def test_caller_owned_event_and_entity_fields_are_preserved() -> None:
    properties: dict[str, JsonValue] = {
        "topic": "rag",
        "labels": ["retrieval", "generation"],
        "quality": {"score": 0.8},
    }
    attributes: dict[str, JsonValue] = {
        "content_type": "tutorial",
        "language": "en",
    }

    event = make_event(properties)
    entity = build_entity(
        SUBJECT,
        EntityCreate(
            entity_type="content",
            external_id="content-1",
            attributes=attributes,
            schema_version="1",
        ),
        NOW,
        entity_id=UUID(int=2),
    )

    assert event.properties == properties
    assert entity.attributes == attributes
    assert "algorithm_version" not in event.properties
    assert "feature_score" not in entity.attributes


def test_derived_objects_leave_the_source_event_unchanged() -> None:
    event = make_event()
    before = event.model_dump(mode="python")
    evidence_id = UUID(int=3)
    observation = FeatureObservation(
        id=UUID(int=4),
        subject=SUBJECT,
        dimension="topic",
        value_key="rag",
        value={"label": "RAG"},
        score=0.8,
        polarity=Polarity.POSITIVE,
        confidence=0.9,
        occurred_at=NOW,
        source_event_id=event.id,
        evidence_id=evidence_id,
        extractor_name="topic-extractor",
        extractor_version="1.0",
        created_at=NOW,
    )
    state = FeatureState(
        subject=SUBJECT,
        dimension=observation.dimension,
        value_key=observation.value_key,
        value=observation.value,
        long_term_score=observation.score,
        short_term_score=observation.score,
        confidence=observation.confidence,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=observation.confidence,
            evidence_sufficiency=0.2,
            temporal_freshness=1.0,
            model_confidence=observation.confidence,
            consistency=1.0,
            overall=observation.confidence,
        ),
        as_of=NOW,
        pipeline_name="legacy",
        pipeline_version="0.2.0",
        positive_evidence_count=1,
        negative_evidence_count=0,
        neutral_evidence_count=0,
        first_evidence_at=NOW,
        last_evidence_at=NOW,
        evidence_ids=[evidence_id],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW,
    )
    profile = ProfileSnapshot(
        id=UUID(int=5),
        subject=SUBJECT,
        version=1,
        status=ProfileStatus.COMPLETE,
        generated_at=NOW,
        algorithm_version="profile-resolver-1.0",
        source_watermark=NOW,
        coverage=ProfileCoverage(
            total_events=1,
            processed_events=1,
            failed_events=0,
        ),
        preferences=[],
    )
    context = ContextBundle(
        subject=SUBJECT,
        query_hash="0" * 64,
        generated_at=NOW,
        recent_interests=[state],
        long_term_interests=[state],
        evidence_ids=[evidence_id],
    )

    assert event.model_dump(mode="python") == before
    assert observation.source_event_id == event.id
    assert observation.extractor_version == "1.0"
    assert state.algorithm_version == "1.0"
    assert profile.algorithm_version == "profile-resolver-1.0"
    assert context.algorithm_version == "context-resolver-1.0"


def test_derived_fields_are_not_part_of_the_event_input_contract() -> None:
    derived_fields = {
        "feature_score",
        "confidence",
        "algorithm_version",
        "extractor_version",
        "profile",
        "context",
        "llm_summary",
    }

    assert derived_fields.isdisjoint(EventCreate.model_fields)


def test_external_payload_retention_is_explicit_evidence_metadata() -> None:
    fragment: dict[str, JsonValue] = {
        "provider_record_id": "record-1",
        "category": "tutorial",
    }
    metadata: dict[str, JsonValue] = {"source_fragment": fragment}

    evidence = EvidenceCreate(
        source_type=EvidenceSourceType.IMPORT,
        source_ref="import:record-1",
        metadata=metadata,
        occurred_at=NOW,
    )

    assert evidence.metadata == metadata
    assert "raw_payload" not in EventCreate.model_fields
    assert "raw_payload" not in EntityCreate.model_fields
    assert "raw_payload" not in EvidenceCreate.model_fields
