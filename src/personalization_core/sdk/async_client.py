from __future__ import annotations

# pyright: reportPrivateUsage=false
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar, cast
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncEngine

from personalization_core.application.context_service import ContextService
from personalization_core.application.dto import (
    BatchIngestionResult,
    BatchMode,
    EventIngestionInput,
    EventIngestionResult,
    EventPage,
    FeatureProcessingResult,
    JobAccepted,
    JobStatusView,
    MemoryCreateInput,
    MemoryExtractionResult,
    MemoryPage,
    MemoryPatchInput,
    PreferenceExplanation,
    ProfileRefreshOptions,
    PurgeResult,
    SubjectExport,
)
from personalization_core.application.event_service import EventService
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.feedback_projection_service import (
    FeedbackProjectionService,
)
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.application.job_service import JobService
from personalization_core.application.memory_consolidation_service import (
    MemoryConsolidationService,
)
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.online_evaluation_service import (
    OnlineEvaluationService,
    OnlineFeedbackSummary,
)
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.application.trace_service import TraceService
from personalization_core.domain.context import (
    Candidate,
    CandidateSet,
    ContextAnalysisInput,
    ContextBundle,
    ContextRequest,
)
from personalization_core.domain.entities import Entity, EntityCreate
from personalization_core.domain.features import FeatureState
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.jobs import DurableJob, ProcessingRun
from personalization_core.domain.memory import MemoryRecord
from personalization_core.domain.profile import ProfileDiff, ProfileSnapshot
from personalization_core.domain.subjects import Subject
from personalization_core.domain.traces import (
    ContextUsageTrace,
    ProviderExecutionTrace,
)
from personalization_core.infrastructure.context import Utf8CharEstimator
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.infrastructure.jobs import (
    InferenceJobHandlers,
    JobExecutionResult,
    JobWorker,
)
from personalization_core.infrastructure.observability.metrics import MetricsRegistry
from personalization_core.infrastructure.persistence.database import (
    DatabaseSettings,
    create_async_engine_for_url,
    create_session_factory,
    create_sqlite_engine,
    initialize_sqlite_engine,
)
from personalization_core.infrastructure.persistence.sqlalchemy_models import Base
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    create_uow_factory,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.ports.audit_sink import AuditSink
from personalization_core.ports.clock import Clock
from personalization_core.ports.embedder import Embedder
from personalization_core.ports.full_text_search import FullTextIndex
from personalization_core.ports.memory_extractor import (
    ConversationMessage,
    MemoryExtractor,
)
from personalization_core.ports.purge_tokens import (
    InMemoryPurgeTokenStore,
    PurgeToken,
    PurgeTokenStore,
)
from personalization_core.ports.repositories import (
    EventFilter,
    FeatureStateFilter,
    MemoryFilter,
    Page,
)
from personalization_core.ports.reranker import Reranker
from personalization_core.ports.retention import RetentionHook
from personalization_core.ports.token_budget import TokenBudgetEstimator
from personalization_core.ports.unit_of_work import UnitOfWorkFactory
from personalization_core.ports.vector_index import VectorIndex


class SystemClock:
    """UTC wall clock used by the embedded SDK when no clock is injected."""

    def now(self) -> datetime:
        return datetime.now(UTC)


_SchemaInitializer = Callable[[], Awaitable[None]]


class EventOperations:
    def __init__(self, engine: PersonalizationEngine, service: EventService) -> None:
        self._engine = engine
        self._service = service

    async def ingest_batch(
        self,
        subject: SubjectRef,
        events: Sequence[EventIngestionInput],
        *,
        mode: BatchMode = BatchMode.ATOMIC,
    ) -> BatchIngestionResult:
        """Persist a batch through EventService with created/replayed statuses."""

        self._engine._ensure_open()
        return await self._service.ingest_batch(subject, events, mode=mode)

    async def ingest_event(
        self, subject: SubjectRef, event: EventIngestionInput
    ) -> EventIngestionResult:
        """Persist one generic Event and return a structured result."""

        self._engine._ensure_open()
        return await self._service.ingest_event(subject, event)

    async def upsert_entity(self, subject: SubjectRef, entity: EntityCreate) -> Entity:
        self._engine._ensure_open()
        return await self._service.upsert_entity(subject, entity)

    async def list_events(
        self,
        subject: SubjectRef,
        filters: EventFilter | None = None,
        page: Page | None = None,
    ) -> EventPage:
        self._engine._ensure_open()
        return await self._service.list_events(subject, filters, page)

    async def list(
        self,
        subject: SubjectRef,
        filters: EventFilter | None = None,
        page: Page | None = None,
    ) -> EventPage:
        return await self.list_events(subject, filters, page)


class FeatureOperations:
    def __init__(self, engine: PersonalizationEngine, service: FeatureService) -> None:
        self._engine = engine
        self._service = service

    async def process_event(
        self, subject: SubjectRef, event_id: UUID
    ) -> FeatureProcessingResult:
        self._engine._ensure_open()
        return await self._service.process_event(subject, event_id)

    async def process_pending(
        self, subject: SubjectRef, limit: int = 50
    ) -> ProcessingRun:
        self._engine._ensure_open()
        return await self._service.process_pending(subject, limit)

    async def rebuild_dimension(
        self, subject: SubjectRef, dimension: str
    ) -> ProcessingRun:
        self._engine._ensure_open()
        return await self._service.rebuild_dimension(subject, dimension)

    async def list_states(
        self,
        subject: SubjectRef,
        filters: FeatureStateFilter | None = None,
    ) -> list[FeatureState]:
        self._engine._ensure_open()
        return await self._service.list_feature_states(subject, filters)


class MemoryOperations:
    def __init__(self, engine: PersonalizationEngine, service: MemoryService) -> None:
        self._engine = engine
        self._service = service

    async def add(self, subject: SubjectRef, input: MemoryCreateInput) -> MemoryRecord:
        self._engine._ensure_open()
        return await self._service.add_memory(subject, input)

    async def list(
        self,
        subject: SubjectRef,
        filters: MemoryFilter | None = None,
        page: Page | None = None,
    ) -> MemoryPage:
        self._engine._ensure_open()
        return await self._service.list_memories(subject, filters, page)

    async def patch(
        self, subject: SubjectRef, memory_id: UUID, patch: MemoryPatchInput
    ) -> MemoryRecord:
        self._engine._ensure_open()
        return await self._service.patch_memory(subject, memory_id, patch)

    async def confirm(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        self._engine._ensure_open()
        return await self._service.confirm_memory(
            subject, memory_id, expected_revision, actor, reason
        )

    async def delete(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        self._engine._ensure_open()
        return await self._service.delete_memory(
            subject, memory_id, expected_revision, actor, reason
        )

    async def restore(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        self._engine._ensure_open()
        return await self._service.restore_memory(
            subject, memory_id, expected_revision, actor, reason
        )

    async def extract(
        self, subject: SubjectRef, messages: Sequence[ConversationMessage]
    ) -> MemoryExtractionResult:
        self._engine._ensure_open()
        return await self._service.extract_memories(subject, messages)

    async def search(
        self,
        subject: SubjectRef,
        filters: MemoryFilter | None = None,
        page: Page | None = None,
    ) -> MemoryPage:
        self._engine._ensure_open()
        return await self._service.search_memories(subject, filters, page)

    async def add_memory(
        self, subject: SubjectRef, input: MemoryCreateInput
    ) -> MemoryRecord:
        return await self.add(subject, input)

    async def list_memories(
        self,
        subject: SubjectRef,
        filters: MemoryFilter | None = None,
        page: Page | None = None,
    ) -> MemoryPage:
        return await self.list(subject, filters, page)

    async def patch_memory(
        self, subject: SubjectRef, memory_id: UUID, patch: MemoryPatchInput
    ) -> MemoryRecord:
        return await self.patch(subject, memory_id, patch)

    async def confirm_memory(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        return await self.confirm(subject, memory_id, expected_revision, actor, reason)

    async def delete_memory(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        return await self.delete(subject, memory_id, expected_revision, actor, reason)

    async def restore_memory(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        return await self.restore(subject, memory_id, expected_revision, actor, reason)

    async def extract_memories(
        self, subject: SubjectRef, messages: Sequence[ConversationMessage]
    ) -> MemoryExtractionResult:
        return await self.extract(subject, messages)

    async def search_memories(
        self,
        subject: SubjectRef,
        filters: MemoryFilter | None = None,
        page: Page | None = None,
    ) -> MemoryPage:
        return await self.search(subject, filters, page)


class ProfileOperations:
    def __init__(self, engine: PersonalizationEngine, service: ProfileService) -> None:
        self._engine = engine
        self._service = service

    async def refresh(
        self, subject: SubjectRef, options: ProfileRefreshOptions | None = None
    ) -> ProfileSnapshot:
        self._engine._ensure_open()
        return await self._service.refresh_profile(subject, options)

    async def rebuild(
        self, subject: SubjectRef, options: ProfileRefreshOptions | None = None
    ) -> JobAccepted:
        self._engine._ensure_open()
        return await self._engine.enqueue_profile_rebuild(subject, options)

    async def get_latest(self, subject: SubjectRef) -> ProfileSnapshot | None:
        self._engine._ensure_open()
        return await self._service.get_latest_profile(subject)

    async def get_version(
        self, subject: SubjectRef, version: int
    ) -> ProfileSnapshot | None:
        self._engine._ensure_open()
        return await self._service.get_profile_version(subject, version)

    async def compare(self, subject: SubjectRef, left: int, right: int) -> ProfileDiff:
        self._engine._ensure_open()
        return await self._service.compare_profiles(subject, left, right)

    async def refresh_profile(
        self, subject: SubjectRef, options: ProfileRefreshOptions | None = None
    ) -> ProfileSnapshot:
        return await self.refresh(subject, options)

    async def get_latest_profile(self, subject: SubjectRef) -> ProfileSnapshot | None:
        return await self.get_latest(subject)

    async def get_profile_version(
        self, subject: SubjectRef, version: int
    ) -> ProfileSnapshot | None:
        return await self.get_version(subject, version)

    async def compare_profiles(
        self, subject: SubjectRef, left: int, right: int
    ) -> ProfileDiff:
        return await self.compare(subject, left, right)


class JobOperations:
    def __init__(self, engine: PersonalizationEngine) -> None:
        self._engine = engine

    async def get(self, subject: SubjectRef, job_id: UUID) -> JobStatusView | None:
        self._engine._ensure_open()
        return await self._engine.get_job(subject, job_id)


class ContextOperations:
    def __init__(self, engine: PersonalizationEngine, service: ContextService) -> None:
        self._engine = engine
        self._service = service

    async def resolve(self, request: ContextRequest) -> ContextBundle:
        """Return a structured ContextBundle for the complete SubjectRef scope."""

        self._engine._ensure_open()
        return await self._service.resolve_context(request)

    async def analysis_input(
        self,
        request: ContextRequest,
        candidates: CandidateSet | Sequence[Candidate],
        *,
        candidate_set_version: str = "caller-candidates-1",
    ) -> ContextAnalysisInput:
        """Pair a resolved ContextBundle with caller-owned candidates, locally.

        Core calls no model and sends nothing: the result is one serialisable DTO the
        caller hands to its own LLM, ranker or recommender.
        """

        bundle = await self.resolve(request)
        candidate_set = (
            candidates
            if isinstance(candidates, CandidateSet)
            else CandidateSet(
                version=candidate_set_version, candidates=list(candidates)
            )
        )
        return ContextAnalysisInput(bundle=bundle, candidates=candidate_set)

    async def resolve_context(self, request: ContextRequest) -> ContextBundle:
        return await self.resolve(request)

    async def explain(
        self, subject: SubjectRef, dimension: str, value_key: str
    ) -> PreferenceExplanation:
        self._engine._ensure_open()
        return await self._service.explain_preference(subject, dimension, value_key)


class FeedbackOperations:
    def __init__(
        self,
        engine: PersonalizationEngine,
        service: FeedbackService,
        projection_service: FeedbackProjectionService,
        online_service: OnlineEvaluationService,
    ) -> None:
        self._engine = engine
        self._service = service
        self._projection_service = projection_service
        self._online = online_service

    async def record_feedback(
        self, subject: SubjectRef, payload: FeedbackEventPayload
    ) -> EventIngestionResult:
        self._engine._ensure_open()
        if payload.change is not None:
            projected = await self._projection_service.record(subject, payload)
            return EventIngestionResult(
                status=projected.ingestion_status,
                event=projected.event,
                evidence=projected.evidence,
            )
        return await self._service.record(subject, payload)

    async def feedback_summary(
        self,
        subject: SubjectRef,
        *,
        window_start: datetime,
        window_end: datetime,
    ) -> OnlineFeedbackSummary:
        self._engine._ensure_open()
        return await self._online.feedback_summary(
            subject, window_start=window_start, window_end=window_end
        )


class TraceOperations:
    def __init__(self, engine: PersonalizationEngine, service: TraceService) -> None:
        self._engine = engine
        self._service = service

    async def record_context_trace(
        self,
        subject: SubjectRef,
        trace: ContextUsageTrace,
        *,
        source: str = "caller",
    ) -> EventIngestionResult:
        self._engine._ensure_open()
        return await self._service.record_context_trace(subject, trace, source=source)

    async def record_provider_trace(
        self,
        subject: SubjectRef,
        trace: ProviderExecutionTrace,
        *,
        source: str = "caller",
    ) -> EventIngestionResult:
        self._engine._ensure_open()
        return await self._service.record_provider_trace(subject, trace, source=source)

    async def list_context_traces(
        self,
        subject: SubjectRef,
        *,
        occurred_from: datetime | None = None,
        occurred_until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ContextUsageTrace]:
        self._engine._ensure_open()
        return await self._service.list_context_traces(
            subject,
            occurred_from=occurred_from,
            occurred_until=occurred_until,
            limit=limit,
            offset=offset,
        )

    async def list_provider_traces(
        self,
        subject: SubjectRef,
        *,
        occurred_from: datetime | None = None,
        occurred_until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ProviderExecutionTrace]:
        self._engine._ensure_open()
        return await self._service.list_provider_traces(
            subject,
            occurred_from=occurred_from,
            occurred_until=occurred_until,
            limit=limit,
            offset=offset,
        )

    async def get_trace(
        self, subject: SubjectRef, event_id: UUID
    ) -> ContextUsageTrace | ProviderExecutionTrace | None:
        self._engine._ensure_open()
        return await self._service.get_trace(subject, event_id)


class SubjectOperations:
    def __init__(self, engine: PersonalizationEngine, service: SubjectService) -> None:
        self._engine = engine
        self._service = service

    async def export(self, subject: SubjectRef) -> SubjectExport:
        self._engine._ensure_open()
        return await self._service.export_subject(subject)

    async def delete(self, subject: SubjectRef) -> Subject:
        self._engine._ensure_open()
        return await self._service.soft_delete_subject(subject)

    async def issue_purge_token(self, subject: SubjectRef) -> PurgeToken:
        self._engine._ensure_open()
        return await self._service.issue_purge_token(subject)

    async def purge(self, subject: SubjectRef, token: str) -> PurgeResult:
        self._engine._ensure_open()
        return await self._service.purge_subject(subject, token)


_T = TypeVar("_T")


def _job_accepted(job: DurableJob) -> JobAccepted:
    return JobAccepted(
        id=job.id,
        kind=job.kind,
        status=job.status,
        created_at=job.created_at,
    )


def _job_status_view(job: DurableJob) -> JobStatusView:
    return JobStatusView(
        id=job.id,
        kind=job.kind,
        status=job.status,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        available_at=job.available_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        finished_at=job.finished_at,
        last_error_code=job.last_error_code,
    )


class PersonalizationEngine:
    """Async embedded facade over the existing application services."""

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subject_service: SubjectService,
        event_service: EventService,
        memory_service: MemoryService,
        profile_service: ProfileService,
        context_service: ContextService,
        feature_service: FeatureService | None = None,
        engine: AsyncEngine | None = None,
        owns_engine: bool = False,
        schema_initializer: _SchemaInitializer | None = None,
        job_service: JobService | None = None,
        job_worker: JobWorker | None = None,
        metrics: MetricsRegistry | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subject_service = subject_service
        self._engine = engine
        self._owns_engine = owns_engine
        self._schema_initializer = schema_initializer
        self._job_service = job_service
        self._job_worker = job_worker
        self._job_worker_task: asyncio.Task[None] | None = None
        self._metrics = metrics or MetricsRegistry()
        self._initialized = False
        self._closed = False
        self.events = EventOperations(self, event_service)
        self.features = FeatureOperations(
            self,
            feature_service
            or FeatureService(
                uow_factory,
                clock,
                subject_service,
                FeatureExtractorRegistry.with_builtins(),
            ),
        )
        self.memories = MemoryOperations(self, memory_service)
        self.profiles = ProfileOperations(self, profile_service)
        self.jobs = JobOperations(self)
        self.context = ContextOperations(self, context_service)
        self.subjects = SubjectOperations(self, subject_service)
        self._feedback_service = FeedbackService(uow_factory, clock, event_service)
        self._feedback_projection_service = FeedbackProjectionService(
            self._feedback_service, memory_service
        )
        self._trace_service = TraceService(uow_factory, clock, event_service)
        self._online_evaluation_service = OnlineEvaluationService(uow_factory, clock)
        self.feedback = FeedbackOperations(
            self,
            self._feedback_service,
            self._feedback_projection_service,
            self._online_evaluation_service,
        )
        self.traces = TraceOperations(self, self._trace_service)

    @classmethod
    def from_components(
        cls,
        *,
        uow_factory: UnitOfWorkFactory,
        clock: Clock | None = None,
        engine: AsyncEngine | None = None,
        memory_extractor: MemoryExtractor | None = None,
        full_text_index: FullTextIndex | None = None,
        vector_index: VectorIndex | None = None,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        audit_sink: AuditSink | None = None,
        purge_token_store: PurgeTokenStore | None = None,
        retention_hook: RetentionHook | None = None,
        metrics: MetricsRegistry | None = None,
        feature_registry: FeatureExtractorRegistry | None = None,
        pipeline_config: InferencePipelineConfig | None = None,
        token_estimator: TokenBudgetEstimator | None = None,
    ) -> PersonalizationEngine:
        active_clock = clock or SystemClock()
        job_service = JobService(active_clock, uow_factory)
        active_metrics = metrics or MetricsRegistry()
        active_token_store = purge_token_store or InMemoryPurgeTokenStore()
        active_full_text_index = full_text_index or SimpleFullTextIndex()
        active_token_estimator = token_estimator or Utf8CharEstimator()
        active_audit_sink = audit_sink
        session_factory = getattr(uow_factory, "session_factory", None)
        if active_audit_sink is None and session_factory is not None:
            from personalization_core.infrastructure.observability.audit import (
                SQLAlchemyAuditSink,
            )

            active_audit_sink = SQLAlchemyAuditSink(session_factory)
        subject_service = SubjectService(
            uow_factory,
            active_clock,
            token_store=active_token_store,
            full_text_index=active_full_text_index,
            vector_index=vector_index,
            audit_sink=active_audit_sink,
            retention_hook=retention_hook,
        )
        event_service = EventService(
            uow_factory,
            active_clock,
            subject_service,
            audit_sink=active_audit_sink,
            retention_hook=retention_hook,
            job_service=job_service,
        )
        memory_service = MemoryService(
            uow_factory,
            active_clock,
            subject_service,
            extractor=memory_extractor,
            audit_sink=active_audit_sink,
            retention_hook=retention_hook,
            job_service=job_service,
        )
        profile_service = ProfileService(uow_factory, active_clock, subject_service)
        context_service = ContextService(
            uow_factory,
            active_clock,
            subject_service,
            full_text_index=active_full_text_index,
            vector_index=vector_index,
            embedder=embedder,
            reranker=reranker,
            audit_sink=active_audit_sink,
            metrics=active_metrics,
            token_estimator=active_token_estimator,
        )
        feature_service = FeatureService(
            uow_factory,
            active_clock,
            subject_service,
            feature_registry or FeatureExtractorRegistry.with_builtins(),
            metrics=active_metrics,
            pipeline_config=pipeline_config,
            job_service=job_service,
        )
        memory_consolidation_service = MemoryConsolidationService(
            uow_factory, active_clock, subject_service
        )
        pipeline_resolver = None
        if pipeline_config is not None:
            active_pipeline = pipeline_config

            def resolve_pipeline(
                name: str, version: str
            ) -> InferencePipelineConfig | None:
                if (name, version) == (
                    active_pipeline.name,
                    active_pipeline.version,
                ):
                    return active_pipeline
                return None

            pipeline_resolver = resolve_pipeline
        job_handlers = InferenceJobHandlers(
            feature_service=feature_service,
            profile_service=profile_service,
            memory_consolidation_service=memory_consolidation_service,
            pipeline_resolver=pipeline_resolver,
        )
        job_worker = JobWorker(
            uow_factory,
            active_clock,
            job_handlers.handlers,
            metrics=active_metrics,
        )
        return cls(
            uow_factory=uow_factory,
            clock=active_clock,
            subject_service=subject_service,
            event_service=event_service,
            memory_service=memory_service,
            profile_service=profile_service,
            context_service=context_service,
            feature_service=feature_service,
            engine=engine,
            job_service=job_service,
            job_worker=job_worker,
            metrics=active_metrics,
        )

    @classmethod
    def from_sqlite(
        cls,
        path: str | Path = ":memory:",
        *,
        feature_registry: FeatureExtractorRegistry | None = None,
        pipeline_config: InferencePipelineConfig | None = None,
        token_estimator: TokenBudgetEstimator | None = None,
    ) -> PersonalizationEngine:
        path_text = str(path)
        if path_text not in {":memory:", ""}:
            Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)

        db_engine = create_sqlite_engine(path)
        session_factory = create_session_factory(db_engine)
        uow_factory = create_uow_factory(db_engine, session_factory=session_factory)

        async def initialize_schema() -> None:
            await initialize_sqlite_engine(
                db_engine,
                enable_wal=path_text not in {":memory:", ""},
            )
            async with db_engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)

        active_clock = SystemClock()
        sdk = cls.from_components(
            uow_factory=uow_factory,
            clock=active_clock,
            engine=db_engine,
            feature_registry=feature_registry,
            pipeline_config=pipeline_config,
        )
        sdk._owns_engine = True
        sdk._schema_initializer = initialize_schema
        return sdk

    @classmethod
    def from_database(
        cls,
        url: str,
        *,
        settings: DatabaseSettings | None = None,
        feature_registry: FeatureExtractorRegistry | None = None,
        **kwargs: Any,
    ) -> PersonalizationEngine:
        """Create a Server engine using the same application services as SQLite."""

        db_engine = create_async_engine_for_url(url, settings=settings)
        session_factory = create_session_factory(db_engine)
        uow_factory = create_uow_factory(db_engine, session_factory=session_factory)
        sdk = cls.from_components(
            uow_factory=uow_factory,
            engine=db_engine,
            feature_registry=feature_registry,
            **kwargs,
        )
        sdk._owns_engine = True
        return sdk

    @classmethod
    def from_postgres(
        cls,
        url: str,
        *,
        settings: DatabaseSettings | None = None,
        feature_registry: FeatureExtractorRegistry | None = None,
        **kwargs: Any,
    ) -> PersonalizationEngine:
        if not url.startswith("postgresql+asyncpg://"):
            raise ValueError("PostgreSQL URL must use the postgresql+asyncpg driver")
        return cls.from_database(
            url,
            settings=settings,
            feature_registry=feature_registry,
            **kwargs,
        )

    @property
    def subject_service(self) -> SubjectService:
        return self._subject_service

    @property
    def event_service(self) -> EventService:
        return self.events._service

    @property
    def feedback_service(self) -> FeedbackService:
        return self._feedback_service

    @property
    def trace_service(self) -> TraceService:
        return self._trace_service

    @property
    def memory_service(self) -> MemoryService:
        return self.memories._service

    @property
    def profile_service(self) -> ProfileService:
        return self.profiles._service

    @property
    def context_service(self) -> ContextService:
        return self.context._service

    @property
    def feature_service(self) -> FeatureService:
        return self.features._service

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def uow_factory(self) -> UnitOfWorkFactory:
        return self._uow_factory

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def database_engine(self) -> AsyncEngine | None:
        return self._engine

    async def initialize(self) -> None:
        self._ensure_open()
        if self._initialized:
            return
        if self._schema_initializer is not None:
            await self._schema_initializer()
        self._initialized = True

    async def close(self) -> None:
        if self._closed:
            return
        await self.stop_job_worker(timeout=5.0)
        self._closed = True
        if self._owns_engine and self._engine is not None:
            await self._engine.dispose()

    async def run_pending_jobs(
        self, limit: int = 1, *, worker_id: str | None = None
    ) -> JobExecutionResult:
        self._ensure_open()
        if self._job_worker is None:
            raise RuntimeError("job worker is not configured")
        result = await self._job_worker.run_once(
            worker_id or f"embedded-{uuid4()}", limit
        )
        await self.refresh_job_metrics()
        return result

    async def enqueue_profile_rebuild(
        self,
        subject: SubjectRef,
        options: ProfileRefreshOptions | None = None,
    ) -> JobAccepted:
        self._ensure_open()
        if self._job_service is None:
            raise RuntimeError("job service is not configured")
        active_options = options or ProfileRefreshOptions()
        job = await self._job_service.enqueue_profile_rebuild(
            subject,
            as_of=active_options.as_of,
            horizon=active_options.horizon,
        )
        return _job_accepted(job)

    async def get_job(self, subject: SubjectRef, job_id: UUID) -> JobStatusView | None:
        self._ensure_open()
        if self._job_service is None:
            raise RuntimeError("job service is not configured")
        job = await self._job_service.get_job(subject, job_id)
        return None if job is None else _job_status_view(job)

    async def start_job_worker(
        self,
        *,
        worker_id: str | None = None,
        limit: int = 1,
        poll_interval: float | None = None,
    ) -> None:
        self._ensure_open()
        if self._job_worker is None:
            raise RuntimeError("job worker is not configured")
        if self._job_worker_task is not None and not self._job_worker_task.done():
            return
        self._job_worker_task = asyncio.create_task(
            self._job_worker.run_forever(
                worker_id or f"server-{uuid4()}",
                limit=limit,
                poll_interval=poll_interval,
            )
        )
        await asyncio.sleep(0)

    async def stop_job_worker(self, *, timeout: float = 5.0) -> None:
        task = self._job_worker_task
        if task is None:
            return
        if self._job_worker is not None:
            self._job_worker.stop()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            self._job_worker_task = None

    async def refresh_job_metrics(self) -> None:
        async with self._uow_factory() as uow:
            queue_metrics = getattr(uow.job_queue, "queue_metrics", None)
            if not callable(queue_metrics):
                await uow.commit()
                return
            values = await cast(
                Awaitable[dict[str, float]], queue_metrics(now=self._clock.now())
            )
            await uow.commit()
        self._metrics.set_job_queue_metrics(**values)

    @property
    def metrics(self) -> MetricsRegistry:
        return self._metrics

    async def __aenter__(self) -> PersonalizationEngine:
        await self.initialize()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: object | None,
    ) -> None:
        await self.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("PersonalizationEngine is closed")


def from_components(
    *,
    uow_factory: UnitOfWorkFactory,
    clock: Clock | None = None,
    engine: AsyncEngine | None = None,
    memory_extractor: MemoryExtractor | None = None,
    full_text_index: FullTextIndex | None = None,
    vector_index: VectorIndex | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    audit_sink: AuditSink | None = None,
    purge_token_store: PurgeTokenStore | None = None,
    retention_hook: RetentionHook | None = None,
    metrics: MetricsRegistry | None = None,
    feature_registry: FeatureExtractorRegistry | None = None,
    pipeline_config: InferencePipelineConfig | None = None,
    token_estimator: TokenBudgetEstimator | None = None,
) -> PersonalizationEngine:
    return PersonalizationEngine.from_components(
        uow_factory=uow_factory,
        clock=clock,
        engine=engine,
        memory_extractor=memory_extractor,
        full_text_index=full_text_index,
        vector_index=vector_index,
        embedder=embedder,
        reranker=reranker,
        audit_sink=audit_sink,
        purge_token_store=purge_token_store,
        retention_hook=retention_hook,
        metrics=metrics,
        feature_registry=feature_registry,
        pipeline_config=pipeline_config,
        token_estimator=token_estimator,
    )
