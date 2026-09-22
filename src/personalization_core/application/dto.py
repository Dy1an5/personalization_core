from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.enums import (
    MemoryKind,
    MemoryScope,
    Polarity,
)
from personalization_core.domain.errors import ErrorCode
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.evidence import Evidence, EvidenceCreate
from personalization_core.domain.features import FeatureObservation, FeatureState
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.jobs import JobKind, JobStatus, ProcessingRun
from personalization_core.domain.memory import (
    MemoryAssertion,
    MemoryRecord,
    MemoryRevision,
    PreferenceTarget,
)
from personalization_core.domain.profile import ProfileSnapshot, ResolvedPreference
from personalization_core.domain.subjects import Subject
from personalization_core.domain.types import JsonValue, NonEmptyString, UtcDatetime

PageLimit = Annotated[int, Field(ge=1, le=200)]


class EventIngestionInput(StrictFrozenDomainModel):
    """Validated Event input; the owning SubjectRef remains a service argument."""

    event: EventCreate
    evidence: EvidenceCreate | None = None


class BatchMode(StrEnum):
    ATOMIC = "atomic"
    BEST_EFFORT = "best_effort"


class EventIngestionStatus(StrEnum):
    CREATED = "created"
    REPLAYED = "replayed"
    FAILED = "failed"


class EventIngestionResult(StrictFrozenDomainModel):
    status: EventIngestionStatus
    event: Event
    evidence: Evidence | None


class BatchItemResult(StrictFrozenDomainModel):
    index: int
    status: EventIngestionStatus
    event: Event | None = None
    evidence: Evidence | None = None
    error_code: ErrorCode | None = None
    error_message: str | None = None


class BatchIngestionResult(StrictFrozenDomainModel):
    mode: BatchMode
    items: list[BatchItemResult]
    created_count: int
    replayed_count: int
    failed_count: int


class EventPage(StrictFrozenDomainModel):
    items: list[Event]
    limit: int
    offset: int
    has_more: bool
    next_offset: int | None


class MemoryCreateInput(StrictFrozenDomainModel):
    key: NonEmptyString
    kind: MemoryKind
    content: NonEmptyString
    structured_value: dict[str, JsonValue] | None = None
    target: PreferenceTarget | None = None
    polarity: Polarity = Polarity.UNKNOWN
    scope: MemoryScope = MemoryScope.GLOBAL
    scope_value: NonEmptyString | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    valid_from: UtcDatetime | None = None
    valid_until: UtcDatetime | None = None
    evidence: EvidenceCreate | None = None
    actor: NonEmptyString = "user"
    reason: NonEmptyString = "manual memory creation"


class MemoryPatchInput(StrictFrozenDomainModel):
    expected_revision: int = Field(ge=1)
    actor: NonEmptyString = "user"
    reason: NonEmptyString = "manual memory update"
    content: NonEmptyString | None = None
    structured_value: dict[str, JsonValue] | None = None
    target: PreferenceTarget | None = None
    polarity: Polarity | None = None
    scope: MemoryScope | None = None
    scope_value: NonEmptyString | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    valid_from: UtcDatetime | None = None
    valid_until: UtcDatetime | None = None


class MemoryPage(StrictFrozenDomainModel):
    items: list[MemoryRecord]
    limit: PageLimit
    offset: int = Field(ge=0)
    has_more: bool
    next_offset: int | None = None


class MemoryExtractionStatus(StrEnum):
    CREATED = "created"
    MERGED = "merged"
    REUSED = "reused"


class MemoryExtractionItem(StrictFrozenDomainModel):
    status: MemoryExtractionStatus
    memory: MemoryRecord
    evidence_id: UUID


class MemoryExtractionResult(StrictFrozenDomainModel):
    extractor_name: NonEmptyString
    extractor_version: NonEmptyString
    items: list[MemoryExtractionItem]


class MemoryProjectionResult(StrictFrozenDomainModel):
    memory_count: int = Field(ge=0, strict=True)
    assertion_count: int = Field(ge=0, strict=True)
    imported_baseline_count: int = Field(ge=0, strict=True)
    applied_revision_count: int = Field(ge=0, strict=True)
    as_of: UtcDatetime
    projection_digest: NonEmptyString


class MemoryConsolidationResult(StrictFrozenDomainModel):
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    as_of: UtcDatetime
    created_count: int = Field(ge=0, strict=True)
    updated_count: int = Field(ge=0, strict=True)
    expired_count: int = Field(ge=0, strict=True)
    skipped_count: int = Field(ge=0, strict=True)


class FeatureProcessingResult(StrictFrozenDomainModel):
    event_id: UUID
    created_observation_count: int = Field(ge=0, strict=True)
    replayed_observation_count: int = Field(ge=0, strict=True)
    updated_state_count: int = Field(ge=0, strict=True)
    run: ProcessingRun


class FeatureProcessingOptions(StrictFrozenDomainModel):
    """Optional exact pipeline binding for Feature extraction operations."""

    pipeline: InferencePipelineConfig | None = None


class JobAccepted(StrictFrozenDomainModel):
    id: UUID
    kind: JobKind
    status: JobStatus
    created_at: UtcDatetime


class JobStatusView(StrictFrozenDomainModel):
    id: UUID
    kind: JobKind
    status: JobStatus
    attempts: int = Field(ge=0, strict=True)
    max_attempts: int = Field(ge=1, strict=True)
    available_at: UtcDatetime
    created_at: UtcDatetime
    updated_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    last_error_code: NonEmptyString | None = None


class ExportDurableJob(StrictFrozenDomainModel):
    """Safe export view of a Job without payload or lease credentials."""

    id: UUID
    kind: JobKind
    status: JobStatus
    payload_digest: NonEmptyString
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    attempts: int = Field(ge=0, strict=True)
    max_attempts: int = Field(ge=1, strict=True)
    available_at: UtcDatetime
    created_at: UtcDatetime
    updated_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    last_error_code: NonEmptyString | None = None


class FeatureRebuildResult(StrictFrozenDomainModel):
    """Deterministic result summary for a versioned Feature projection rebuild."""

    dimension: NonEmptyString | None = None
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    as_of: UtcDatetime
    processed_event_count: int = Field(ge=0, strict=True)
    created_observation_count: int = Field(ge=0, strict=True)
    replayed_observation_count: int = Field(ge=0, strict=True)
    updated_state_count: int = Field(ge=0, strict=True)
    candidate_count: int = Field(ge=0, strict=True)
    established_count: int = Field(ge=0, strict=True)
    expired_count: int = Field(ge=0, strict=True)
    source_watermark: UtcDatetime | None = None
    projection_digest: NonEmptyString
    run: ProcessingRun


class ProfileRefreshOptions(StrictFrozenDomainModel):
    as_of: UtcDatetime | None = None
    horizon: Literal["long_term", "short_term"] = "long_term"
    use_case: NonEmptyString | None = None
    topic: NonEmptyString | None = None
    entity: NonEmptyString | None = None
    force_new_snapshot: bool = False


class ExportEntity(StrictFrozenDomainModel):
    """Validated wire representation for the legacy non-Pydantic Entity model."""

    id: UUID
    subject: SubjectRef
    entity_type: str
    external_id: str
    attributes: dict[str, JsonValue]
    content_text: str | None
    content_hash: str | None
    schema_version: str
    first_seen_at: UtcDatetime
    last_seen_at: UtcDatetime
    deleted_at: UtcDatetime | None


class MemoryEvidenceBinding(StrictFrozenDomainModel):
    memory_id: UUID
    evidence_id: UUID


class SubjectExport(StrictFrozenDomainModel):
    subject: Subject
    exported_at: UtcDatetime
    export_version: NonEmptyString = "subject-export-1"
    entities: list[ExportEntity] = Field(default_factory=list[ExportEntity])
    events: list[Event] = Field(default_factory=list[Event])
    evidence: list[Evidence] = Field(default_factory=list[Evidence])
    memories: list[MemoryRecord] = Field(default_factory=list[MemoryRecord])
    memory_revisions: list[MemoryRevision] = Field(default_factory=list[MemoryRevision])
    memory_evidence: list[MemoryEvidenceBinding] = Field(
        default_factory=list[MemoryEvidenceBinding]
    )
    memory_assertions: list[MemoryAssertion] = Field(
        default_factory=list[MemoryAssertion]
    )
    jobs: list[ExportDurableJob] = Field(default_factory=list[ExportDurableJob])
    feature_observations: list[FeatureObservation] = Field(
        default_factory=list[FeatureObservation]
    )
    feature_states: list[FeatureState] = Field(default_factory=list[FeatureState])
    profiles: list[ProfileSnapshot] = Field(default_factory=list[ProfileSnapshot])
    processing_runs: list[ProcessingRun] = Field(default_factory=list[ProcessingRun])


class PurgeResult(StrictFrozenDomainModel):
    subject: SubjectRef
    purged: bool = True
    database_deleted: bool = True
    full_text_deleted: bool = True
    vector_deleted: bool = True


class PreferenceExplanation(StrictFrozenDomainModel):
    """Auditable sources used to explain one resolved preference."""

    subject: SubjectRef
    dimension: NonEmptyString
    value_key: NonEmptyString
    preference: ResolvedPreference | None = None
    memories: list[MemoryRecord] = Field(default_factory=list[MemoryRecord])
    feature_states: list[FeatureState] = Field(default_factory=list[FeatureState])
    evidence_ids: list[UUID] = Field(default_factory=list[UUID])
    generated_at: UtcDatetime
    algorithm_version: NonEmptyString = "context-resolver-1.0"
