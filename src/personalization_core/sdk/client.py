from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID

import httpx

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
    ProfileRefreshOptions,
    PurgeResult,
    SubjectExport,
)
from personalization_core.application.online_evaluation_service import (
    OnlineFeedbackSummary,
)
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
from personalization_core.domain.jobs import ProcessingRun
from personalization_core.domain.memory import MemoryRecord
from personalization_core.domain.profile import ProfileDiff, ProfileSnapshot
from personalization_core.domain.subjects import Subject
from personalization_core.domain.traces import (
    ContextUsageTrace,
    ProviderExecutionTrace,
)
from personalization_core.ports.memory_extractor import ConversationMessage
from personalization_core.ports.purge_tokens import PurgeToken
from personalization_core.ports.repositories import (
    EventFilter,
    FeatureStateFilter,
    MemoryFilter,
    Page,
)

from .async_client import PersonalizationEngine
from .errors import SyncClientInAsyncContextError
from .remote_client import AsyncPersonalizationClient

# pyright: reportPrivateUsage=false

_T = TypeVar("_T")
_CoroutineFactory = Callable[[], Coroutine[Any, Any, _T]]


class _SyncRemoteGroup:
    """Small synchronous facade for one remote async operation group."""

    def __init__(self, client: PersonalizationClient, group: Any) -> None:
        self._client = client
        self._group = group

    def __getattr__(self, name: str) -> Any:
        async_method = getattr(self._group, name)

        def call(*args: Any, **kwargs: Any) -> Any:
            return self._client._run(lambda: async_method(*args, **kwargs))

        return call


class SyncEventOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def ingest_batch(
        self,
        subject: SubjectRef,
        events: Sequence[EventIngestionInput],
        *,
        mode: BatchMode = BatchMode.ATOMIC,
    ) -> BatchIngestionResult:
        """Synchronous wrapper for the Embedded EventService batch flow."""

        return self._client._run(
            lambda: self._client.engine.events.ingest_batch(subject, events, mode=mode)
        )

    def ingest_event(
        self, subject: SubjectRef, event: EventIngestionInput
    ) -> EventIngestionResult:
        """Synchronous wrapper returning created/replayed Event results."""

        return self._client._run(
            lambda: self._client.engine.events.ingest_event(subject, event)
        )

    def upsert_entity(self, subject: SubjectRef, entity: EntityCreate) -> Entity:
        return self._client._run(
            lambda: self._client.engine.events.upsert_entity(subject, entity)
        )

    def list_events(
        self,
        subject: SubjectRef,
        filters: EventFilter | None = None,
        page: Page | None = None,
    ) -> EventPage:
        return self._client._run(
            lambda: self._client.engine.events.list_events(subject, filters, page)
        )

    def list(
        self,
        subject: SubjectRef,
        filters: EventFilter | None = None,
        page: Page | None = None,
    ) -> EventPage:
        return self.list_events(subject, filters, page)


class SyncFeatureOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def process_event(
        self, subject: SubjectRef, event_id: UUID
    ) -> FeatureProcessingResult:
        return self._client._run(
            lambda: self._client.engine.features.process_event(subject, event_id)
        )

    def process_pending(self, subject: SubjectRef, limit: int = 50) -> ProcessingRun:
        return self._client._run(
            lambda: self._client.engine.features.process_pending(subject, limit)
        )

    def rebuild_dimension(self, subject: SubjectRef, dimension: str) -> ProcessingRun:
        return self._client._run(
            lambda: self._client.engine.features.rebuild_dimension(subject, dimension)
        )

    def list_states(
        self,
        subject: SubjectRef,
        filters: FeatureStateFilter | None = None,
    ) -> list[FeatureState]:
        return self._client._run(
            lambda: self._client.engine.features.list_states(subject, filters)
        )


class SyncMemoryOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def add(self, subject: SubjectRef, input: MemoryCreateInput) -> MemoryRecord:
        return self._client._run(
            lambda: self._client.engine.memories.add(subject, input)
        )

    def list(
        self,
        subject: SubjectRef,
        filters: MemoryFilter | None = None,
        page: Page | None = None,
    ) -> MemoryPage:
        return self._client._run(
            lambda: self._client.engine.memories.list(subject, filters, page)
        )

    def patch(
        self, subject: SubjectRef, memory_id: UUID, patch: MemoryPatchInput
    ) -> MemoryRecord:
        return self._client._run(
            lambda: self._client.engine.memories.patch(subject, memory_id, patch)
        )

    def confirm(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        return self._client._run(
            lambda: self._client.engine.memories.confirm(
                subject, memory_id, expected_revision, actor, reason
            )
        )

    def delete(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        return self._client._run(
            lambda: self._client.engine.memories.delete(
                subject, memory_id, expected_revision, actor, reason
            )
        )

    def restore(
        self,
        subject: SubjectRef,
        memory_id: UUID,
        expected_revision: int,
        actor: str,
        reason: str,
    ) -> MemoryRecord:
        return self._client._run(
            lambda: self._client.engine.memories.restore(
                subject, memory_id, expected_revision, actor, reason
            )
        )

    def extract(
        self, subject: SubjectRef, messages: Sequence[ConversationMessage]
    ) -> MemoryExtractionResult:
        return self._client._run(
            lambda: self._client.engine.memories.extract(subject, messages)
        )

    def search(
        self,
        subject: SubjectRef,
        filters: MemoryFilter | None = None,
        page: Page | None = None,
    ) -> MemoryPage:
        return self._client._run(
            lambda: self._client.engine.memories.search(subject, filters, page)
        )


class SyncProfileOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def refresh(
        self, subject: SubjectRef, options: ProfileRefreshOptions | None = None
    ) -> ProfileSnapshot:
        return self._client._run(
            lambda: self._client.engine.profiles.refresh(subject, options)
        )

    def rebuild(
        self, subject: SubjectRef, options: ProfileRefreshOptions | None = None
    ) -> JobAccepted:
        return self._client._run(
            lambda: self._client.engine.profiles.rebuild(subject, options)
        )

    def get_latest(self, subject: SubjectRef) -> ProfileSnapshot | None:
        return self._client._run(
            lambda: self._client.engine.profiles.get_latest(subject)
        )

    def get_version(self, subject: SubjectRef, version: int) -> ProfileSnapshot | None:
        return self._client._run(
            lambda: self._client.engine.profiles.get_version(subject, version)
        )

    def compare(self, subject: SubjectRef, left: int, right: int) -> ProfileDiff:
        return self._client._run(
            lambda: self._client.engine.profiles.compare(subject, left, right)
        )


class SyncContextOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def resolve(self, request: ContextRequest) -> ContextBundle:
        return self._client._run(lambda: self._client.engine.context.resolve(request))

    def analysis_input(
        self,
        request: ContextRequest,
        candidates: CandidateSet | Sequence[Candidate],
        *,
        candidate_set_version: str = "caller-candidates-1",
    ) -> ContextAnalysisInput:
        """Compose a ContextBundle with caller-owned candidates; local only."""

        return self._client._run(
            lambda: self._client.engine.context.analysis_input(
                request, candidates, candidate_set_version=candidate_set_version
            )
        )


class SyncJobOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def get(self, subject: SubjectRef, job_id: UUID) -> JobStatusView | None:
        return self._client._run(lambda: self._client.engine.jobs.get(subject, job_id))


class SyncSubjectOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def export(self, subject: SubjectRef) -> SubjectExport:
        return self._client._run(lambda: self._client.engine.subjects.export(subject))

    def delete(self, subject: SubjectRef) -> Subject:
        return self._client._run(lambda: self._client.engine.subjects.delete(subject))

    def issue_purge_token(self, subject: SubjectRef) -> PurgeToken:
        return self._client._run(
            lambda: self._client.engine.subjects.issue_purge_token(subject)
        )

    def issue_token(self, subject: SubjectRef) -> PurgeToken:
        return self.issue_purge_token(subject)

    def purge(self, subject: SubjectRef, token: str) -> PurgeResult:
        return self._client._run(
            lambda: self._client.engine.subjects.purge(subject, token)
        )


class SyncFeedbackOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def record_feedback(
        self, subject: SubjectRef, payload: FeedbackEventPayload
    ) -> EventIngestionResult:
        return self._client._run(
            lambda: self._client.engine.feedback.record_feedback(subject, payload)
        )

    def feedback_summary(
        self,
        subject: SubjectRef,
        *,
        window_start: datetime,
        window_end: datetime,
    ) -> OnlineFeedbackSummary:
        return self._client._run(
            lambda: self._client.engine.feedback.feedback_summary(
                subject, window_start=window_start, window_end=window_end
            )
        )


class SyncTraceOperations:
    def __init__(self, client: PersonalizationClient) -> None:
        self._client = client

    def record_context_trace(
        self,
        subject: SubjectRef,
        trace: ContextUsageTrace,
        *,
        source: str = "caller",
    ) -> EventIngestionResult:
        return self._client._run(
            lambda: self._client.engine.traces.record_context_trace(
                subject, trace, source=source
            )
        )

    def record_provider_trace(
        self,
        subject: SubjectRef,
        trace: ProviderExecutionTrace,
        *,
        source: str = "caller",
    ) -> EventIngestionResult:
        return self._client._run(
            lambda: self._client.engine.traces.record_provider_trace(
                subject, trace, source=source
            )
        )

    def list_context_traces(
        self, subject: SubjectRef, *, limit: int = 50, offset: int = 0
    ) -> list[ContextUsageTrace]:
        return self._client._run(
            lambda: self._client.engine.traces.list_context_traces(
                subject, limit=limit, offset=offset
            )
        )

    def list_provider_traces(
        self, subject: SubjectRef, *, limit: int = 50, offset: int = 0
    ) -> list[ProviderExecutionTrace]:
        return self._client._run(
            lambda: self._client.engine.traces.list_provider_traces(
                subject, limit=limit, offset=offset
            )
        )

    def get_trace(
        self, subject: SubjectRef, event_id: UUID
    ) -> ContextUsageTrace | ProviderExecutionTrace | None:
        return self._client._run(
            lambda: self._client.engine.traces.get_trace(subject, event_id)
        )


class PersonalizationClient:
    """Synchronous Embedded/Remote wrapper for applications without an event loop."""

    def __init__(
        self,
        engine: PersonalizationEngine | None = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        tenant_id: str | None = None,
        namespace: str = "default",
        timeout: float | httpx.Timeout = 10.0,
        max_retries: int = 2,
        retry_backoff: float | Callable[[int], float] = 0.1,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if engine is not None and any(
            value is not None for value in (base_url, api_key, tenant_id)
        ):
            raise ValueError("engine and remote connection settings are exclusive")
        if engine is None:
            if not base_url or api_key is None or tenant_id is None:
                raise ValueError(
                    "base_url, api_key, and tenant_id are required for remote mode"
                )
            remote = AsyncPersonalizationClient(
                base_url=base_url,
                api_key=api_key,
                tenant_id=tenant_id,
                namespace=namespace,
                timeout=timeout,
                max_retries=max_retries,
                retry_backoff=retry_backoff,
                http_client=http_client,
                transport=transport,
            )
            self.engine: Any = remote
            self.events = _SyncRemoteGroup(self, remote.events)
            self.memories = _SyncRemoteGroup(self, remote.memories)
            self.profiles = _SyncRemoteGroup(self, remote.profiles)
            self.jobs = _SyncRemoteGroup(self, remote.jobs)
            self.context = _SyncRemoteGroup(self, remote.context)
            self.health = _SyncRemoteGroup(self, remote.health)
            self.preferences = _SyncRemoteGroup(self, remote.preferences)
            self.subjects = _SyncRemoteGroup(self, remote.subjects)
            self.feedback = _SyncRemoteGroup(self, remote.feedback)
            self.traces = _SyncRemoteGroup(self, remote.traces)
            return

        self.engine = engine
        self.events = SyncEventOperations(self)
        self.features = SyncFeatureOperations(self)
        self.memories = SyncMemoryOperations(self)
        self.profiles = SyncProfileOperations(self)
        self.jobs = SyncJobOperations(self)
        self.context = SyncContextOperations(self)
        self.subjects = SyncSubjectOperations(self)
        self.feedback = SyncFeedbackOperations(self)
        self.traces = SyncTraceOperations(self)

    @classmethod
    def from_sqlite(cls, path: str | Path = ":memory:") -> PersonalizationClient:
        client = cls(PersonalizationEngine.from_sqlite(path))
        try:
            client.initialize()
        except BaseException:
            client.close()
            raise
        return client

    def initialize(self) -> None:
        self._run(self.engine.initialize)

    def run_pending_jobs(self, limit: int = 1):
        """Drain a bounded batch of Embedded durable inference jobs."""

        return self._run(lambda: self.engine.run_pending_jobs(limit))

    def close(self) -> None:
        self._run(self.engine.close)

    def _run(self, operation: _CoroutineFactory[_T]) -> _T:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(operation())
        raise SyncClientInAsyncContextError(
            "PersonalizationClient cannot be used inside a running event loop; "
            "use AsyncPersonalizationClient instead"
        )


SyncPersonalizationClient = PersonalizationClient
