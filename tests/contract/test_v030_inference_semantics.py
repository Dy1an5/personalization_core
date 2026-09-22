from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

import pytest
from pydantic import BaseModel, Field

from personalization_core.domain.enums import MemoryKind, Polarity
from personalization_core.domain.events import EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import (
    MemoryCandidate,
    PreferenceTarget,
    create_explicit_memory,
    create_inferred_memory,
)

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)


class ObservationSemantics(BaseModel):
    score: float = Field(ge=-1.0, le=1.0)
    polarity: Polarity
    source_reliability: float = Field(default=1.0, ge=0.0, le=1.0)
    confidence: float = Field(ge=0.0, le=1.0)
    occurred_at: datetime
    valid_from: datetime | None = None
    valid_until: datetime | None = None


class ConfidenceFactors(BaseModel):
    source_reliability: float
    behavior_strength: float
    evidence_sufficiency: float
    temporal_freshness: float
    model_confidence: float
    consistency: float
    overall: float


class StateSemantics(BaseModel):
    status: Literal["candidate", "established", "expired"]
    confidence_factors: ConfidenceFactors
    pipeline_name: str
    pipeline_version: str
    as_of: datetime


class PluginRef(BaseModel):
    name: str
    version: str


class PipelineSemantics(BaseModel):
    name: str
    version: str
    extractors: tuple[PluginRef, ...]
    aggregators: tuple[PluginRef, ...]


class MemoryProvenance(BaseModel):
    producer_name: str | None = None
    producer_version: str | None = None
    source_feature_state_keys: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(min_length=1)
    pipeline_name: str
    pipeline_version: str


class ProfileCandidate(BaseModel):
    dimension: str
    value_key: str
    resolution: Literal["candidate_behavior"]
    pipeline_name: str
    pipeline_version: str
    evidence_refs: list[str] = Field(min_length=1)


def test_v020_fact_and_derived_serialization_boundaries_remain_distinct() -> None:
    event = EventCreate(
        event_type="view",
        source="test",
        idempotency_key="event-1",
        occurred_at=NOW,
        schema_version="1",
        polarity=Polarity.POSITIVE,
    )
    observation = FeatureObservationDraft(
        dimension="topic",
        value_key="python",
        score=0.8,
        polarity=Polarity.POSITIVE,
        confidence=0.9,
        occurred_at=NOW,
    )

    event_keys = set(event.model_dump(mode="json"))
    observation_keys = set(observation.model_dump(mode="json"))
    assert {"event_type", "source", "idempotency_key", "occurred_at"} <= event_keys
    assert {"dimension", "value_key", "score", "confidence"} <= observation_keys
    assert "score" not in event_keys
    assert "algorithm_version" not in event_keys
    assert "pipeline_version" not in event_keys


def test_observation_validity_and_state_confidence_shapes_are_versionable() -> None:
    valid_from = NOW - timedelta(days=1)
    valid_until = NOW + timedelta(days=1)
    observation = ObservationSemantics(
        score=-0.7,
        polarity=Polarity.NEGATIVE,
        confidence=0.8,
        occurred_at=NOW - timedelta(days=2),
        valid_from=valid_from,
        valid_until=valid_until,
    )
    factors = ConfidenceFactors(
        source_reliability=1.0,
        behavior_strength=0.7,
        evidence_sufficiency=0.5,
        temporal_freshness=0.9,
        model_confidence=0.8,
        consistency=0.6,
        overall=0.6,
    )
    state = StateSemantics(
        status="candidate",
        confidence_factors=factors,
        pipeline_name="default",
        pipeline_version="0.3.0",
        as_of=NOW,
    )

    assert observation.source_reliability == 1.0
    assert observation.valid_from is not None
    assert observation.valid_until is not None
    assert observation.valid_from <= NOW < observation.valid_until
    assert state.confidence_factors.overall == 0.6
    assert state.status == "candidate"


def test_exact_pipeline_refs_and_projection_scope_prevent_version_mixing() -> None:
    pipeline = PipelineSemantics(
        name="default",
        version="0.3.0",
        extractors=(PluginRef(name="topic", version="1.0"),),
        aggregators=(PluginRef(name="recency_decay", version="1.0"),),
    )
    same_pipeline = pipeline.model_copy(deep=True)
    different_pipeline = pipeline.model_copy(update={"version": "0.3.1"})

    assert same_pipeline == pipeline
    assert different_pipeline.version != pipeline.version
    assert different_pipeline.extractors == pipeline.extractors
    assert {
        pipeline.name,
        pipeline.version,
        pipeline.extractors[0].name,
        pipeline.extractors[0].version,
    } == {"default", "0.3.0", "topic", "1.0"}


def test_memory_provenance_and_profile_candidates_are_not_formal_preferences() -> None:
    explicit = create_explicit_memory(
        subject=SUBJECT,
        key="topic.python",
        kind=MemoryKind.PREFERENCE,
        content="prefers Python",
        target=PreferenceTarget(dimension="topic", value_key="python"),
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=1),
    )
    inferred = create_inferred_memory(
        subject=SUBJECT,
        candidate=MemoryCandidate(
            key="topic.python",
            kind=MemoryKind.PREFERENCE,
            content="may prefer Python",
            target=PreferenceTarget(dimension="topic", value_key="python"),
            polarity=Polarity.POSITIVE,
            confidence=0.7,
        ),
        now=NOW,
        memory_id=UUID(int=2),
    )
    provenance = MemoryProvenance(
        producer_name="feature-consolidator",
        producer_version="1.0",
        source_feature_state_keys=['["topic","python","recency_decay"]'],
        evidence_refs=["evidence:00000000-0000-0000-0000-000000000001"],
        pipeline_name="default",
        pipeline_version="0.3.0",
    )
    candidate = ProfileCandidate(
        dimension="topic",
        value_key="python",
        resolution="candidate_behavior",
        pipeline_name="default",
        pipeline_version="0.3.0",
        evidence_refs=provenance.evidence_refs,
    )

    assert explicit.authority.value == "explicit"
    assert explicit.state.value == "active"
    assert inferred.authority.value == "inferred"
    assert inferred.state.value == "candidate"
    assert candidate.resolution == "candidate_behavior"
    assert candidate.model_dump()["resolution"] != "behavior_only"
