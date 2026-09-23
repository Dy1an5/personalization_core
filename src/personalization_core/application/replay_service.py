"""Deterministic Feature/Profile/Context replay in an isolated store (Steps 2.2-2.3).

A dry-run replay copies the subject's windowed raw Events, their referenced Entities
and the subject's active explicit Memories (with their evidence bindings) into a
fresh, isolated unit of work, then runs the *existing*
:class:`FeatureService.rebuild`, :class:`ProfileService.refresh_profile` and
:class:`ContextService.resolve_context` there. Those services derive only from the
copied facts plus the pinned pipeline / context-policy versions and a fixed ``as_of``,
so the isolated run reproduces the live projection while the live database is only ever
**read** — dry-run leaves every persisted derived row byte-identical.

Report digests are content-only (volatile per-store provenance ids are excluded), so
the same logical inputs hash identically across isolated stores and repeated runs. A
requested pipeline / policy version that is not registered is reported as unreplayable
with a localized stage error rather than silently mixed. Nothing here persists a
ContextBundle, candidate body or query text.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any, cast

from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextBundle,
)
from personalization_core.domain.entities import Entity, EntityCreate
from personalization_core.domain.enums import MemoryState, ReplayStage
from personalization_core.domain.errors import DomainError, InvalidArgumentError
from personalization_core.domain.events import (
    Event,
    EventCreate,
    canonical_json_bytes,
    event_content_digest,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureState
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.memory import MemoryRecord
from personalization_core.domain.profile import ProfileSnapshot
from personalization_core.domain.replay import (
    ReplayReport,
    ReplayRequest,
    ReplayStageError,
)
from personalization_core.domain.types import JsonValue
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.ports.clock import Clock
from personalization_core.ports.repositories import (
    EventFilter,
    FeatureStateFilter,
    MemoryFilter,
    Page,
)
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .context_service import ContextService
from .dto import EventIngestionInput, ProfileRefreshOptions
from .event_service import EventService
from .feature_service import FeatureService
from .profile_service import ProfileService
from .subject_service import SubjectService

_ACTIVE = frozenset({MemoryState.ACTIVE})

MemoryCopy = tuple[MemoryRecord, list[Evidence]]


class ReplayService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        registry: FeatureExtractorRegistry,
        *,
        replay_store_factory: Callable[[], UnitOfWorkFactory],
        pipeline: InferencePipelineConfig | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._registry = registry
        self._replay_store_factory = replay_store_factory
        self._pipeline = pipeline or InferencePipelineConfig.default()
        self._subject_service = SubjectService(uow_factory, clock)

    async def replay(self, subject: SubjectRef, request: ReplayRequest) -> ReplayReport:
        started_at = self._clock.now()
        events, entities, memories, history_errors = await self._read_window(
            subject, request
        )
        input_digest = self._input_digest(events)

        if (
            request.pipeline_name != self._pipeline.name
            or request.pipeline_version != self._pipeline.version
        ):
            return self._report(
                subject,
                request,
                len(events),
                input_digest,
                0,
                None,
                0,
                None,
                0,
                None,
                started_at,
                replayable=False,
                errors=[
                    ReplayStageError(
                        stage=ReplayStage.FEATURE,
                        code="UNKNOWN_PIPELINE",
                        message="pipeline version is not registered for replay",
                    )
                ],
            )

        try:
            stage = await self._replay_stages(
                subject, request, events, entities, memories
            )
        except DomainError as error:
            return self._report(
                subject,
                request,
                len(events),
                input_digest,
                0,
                None,
                0,
                None,
                0,
                None,
                started_at,
                replayable=False,
                errors=[
                    ReplayStageError(
                        stage=ReplayStage.FEATURE,
                        code=str(error.code),
                        message=error.message,
                    )
                ],
            )

        errors = [*history_errors, *stage.errors]
        return self._report(
            subject,
            request,
            len(events),
            input_digest,
            stage.feature_count,
            stage.feature_digest,
            stage.profile_count,
            stage.profile_digest,
            stage.context_count,
            stage.context_digest,
            started_at,
            replayable=not errors,
            errors=errors,
        )

    async def _replay_stages(
        self,
        subject: SubjectRef,
        request: ReplayRequest,
        events: list[Event],
        entities: list[Entity],
        memories: list[MemoryCopy],
    ) -> _StageResult:
        if request.mode.value == "commit_projection":
            factory = self._uow_factory
            subject_service = self._subject_service
        else:
            factory = self._replay_store_factory()
            subject_service = SubjectService(factory, self._clock)
            await self._seed(
                factory, subject_service, subject, entities, memories, events
            )

        feature_service = FeatureService(
            factory,
            self._clock,
            subject_service,
            self._registry,
            pipeline_config=self._pipeline,
        )
        dimensions = request.dimensions
        rebuild_dimensions = dimensions if dimensions else [None]
        feature_count = 0
        for dimension in rebuild_dimensions:
            feature_result = await feature_service.rebuild(
                subject,
                pipeline=self._pipeline,
                as_of=request.as_of,
                dimension=dimension,
            )
            feature_count += feature_result.updated_state_count
        profile_service = ProfileService(factory, self._clock, subject_service)
        snapshot = await profile_service.refresh_profile(
            subject, ProfileRefreshOptions(as_of=request.as_of)
        )
        async with factory() as uow:
            states = list(await uow.features.list_states(subject, FeatureStateFilter()))

        errors: list[ReplayStageError] = []
        context_digest: str | None = None
        context_count = 0
        if request.context_request is not None:
            if request.context_policy_version != CONTEXT_POLICY_VERSION:
                errors.append(
                    ReplayStageError(
                        stage=ReplayStage.CONTEXT,
                        code="UNKNOWN_CONTEXT_POLICY",
                        message="context policy version is not registered for replay",
                    )
                )
                context_service = None
            else:
                context_service = ContextService(factory, self._clock, subject_service)
            if context_service is not None:
                context_request = request.context_request.model_copy(
                    update={"subject": subject, "as_of": request.as_of}
                )
                try:
                    bundle = await context_service.resolve_context(context_request)
                except InvalidArgumentError as error:
                    errors.append(
                        ReplayStageError(
                            stage=ReplayStage.CONTEXT,
                            code="UNREPLAYABLE",
                            message=error.message,
                        )
                    )
                else:
                    context_digest = _context_digest(bundle)
                    context_count = _context_count(bundle)

        return _StageResult(
            feature_digest=_feature_digest(states),
            feature_count=feature_count,
            profile_digest=_profile_digest(snapshot),
            profile_count=len(snapshot.preferences),
            context_digest=context_digest,
            context_count=context_count,
            errors=errors,
        )

    async def _seed(
        self,
        factory: UnitOfWorkFactory,
        subject_service: SubjectService,
        subject: SubjectRef,
        entities: list[Entity],
        memories: list[MemoryCopy],
        events: list[Event],
    ) -> None:
        await subject_service.create_or_get_subject(subject)
        event_service = EventService(factory, self._clock, subject_service)
        for entity in entities:
            await event_service.upsert_entity(
                subject,
                EntityCreate(
                    entity_type=entity.entity_type,
                    external_id=entity.external_id,
                    attributes=dict(entity.attributes),
                    content_text=entity.content_text,
                    schema_version=entity.schema_version,
                ),
            )
        for event in events:
            await event_service.ingest_event(
                subject, EventIngestionInput(event=_as_create(event))
            )
        async with factory() as uow:
            for memory, evidence in memories:
                for item in evidence:
                    await uow.evidence.add(subject, item)
                await uow.memories.add(subject, memory)
                for item in evidence:
                    await uow.memories.bind_evidence(subject, memory.id, item.id)
            await uow.commit()

    async def _read_window(
        self, subject: SubjectRef, request: ReplayRequest
    ) -> tuple[list[Event], list[Entity], list[MemoryCopy], list[ReplayStageError]]:
        filters = EventFilter(
            occurred_from=request.event_from, occurred_until=request.event_to
        )
        collected: list[Event] = []
        offset = 0
        async with self._uow_factory() as uow:
            while True:
                page = list(
                    await uow.events.list(
                        subject, filters, Page(limit=200, offset=offset)
                    )
                )
                if not page:
                    break
                collected.extend(page)
                if len(page) < 200:
                    break
                offset += len(page)
            entities = await self._collect_entities(uow, collected)
            memories, history_errors = await self._collect_memories(
                uow, subject, request.as_of
            )
        return collected, entities, memories, history_errors

    @staticmethod
    async def _collect_entities(uow: UnitOfWork, events: list[Event]) -> list[Entity]:
        seen: set[tuple[str, str]] = set()
        entities: list[Entity] = []
        for event in events:
            if event.entity is None:
                continue
            key = (event.entity.entity_type, event.entity.external_id)
            if key in seen:
                continue
            seen.add(key)
            entity = await uow.entities.get_by_ref(event.entity)
            if entity is not None:
                entities.append(entity)
        return entities

    @staticmethod
    async def _collect_memories(
        uow: UnitOfWork, subject: SubjectRef, as_of: datetime
    ) -> tuple[list[MemoryCopy], list[ReplayStageError]]:
        collected: list[MemoryCopy] = []
        errors: list[ReplayStageError] = []
        offset = 0
        while True:
            page = list(
                await uow.memories.list(
                    subject, MemoryFilter(states=_ACTIVE), Page(200, offset)
                )
            )
            if not page:
                break
            for memory in page:
                if memory.created_at > as_of:
                    continue
                if memory.updated_at > as_of:
                    errors.append(
                        ReplayStageError(
                            stage=ReplayStage.PROFILE,
                            code="HISTORY_UNAVAILABLE",
                            message=(
                                "memory history at the requested as_of is unavailable"
                            ),
                        )
                    )
                    continue
                evidence_ids = await uow.memories.list_evidence_ids(subject, memory.id)
                evidence: list[Evidence] = []
                for evidence_id in evidence_ids:
                    found = await uow.evidence.get(subject, evidence_id)
                    if found is not None:
                        evidence.append(found)
                collected.append((memory, evidence))
            if len(page) < 200:
                break
            offset += len(page)
        return collected, errors

    @staticmethod
    def _input_digest(events: list[Event]) -> str:
        digests = sorted(event_content_digest(event) for event in events)
        canonical = canonical_json_bytes(cast(list[JsonValue], digests))
        return hashlib.sha256(canonical).hexdigest()

    def _report(
        self,
        subject: SubjectRef,
        request: ReplayRequest,
        event_count: int,
        input_digest: str,
        feature_count: int,
        feature_digest: str | None,
        profile_count: int,
        profile_digest: str | None,
        context_count: int,
        context_digest: str | None,
        started_at: datetime,
        *,
        replayable: bool,
        errors: list[ReplayStageError],
    ) -> ReplayReport:
        finished_at = self._clock.now()
        replayability = (
            "Feature, Profile and (when requested) Context replayed from copied "
            "facts in an isolated store at the pinned versions."
            if replayable
            else "Replay could not be completed at the requested versions."
        )
        return ReplayReport(
            subject=subject,
            mode=request.mode,
            pipeline_name=request.pipeline_name,
            pipeline_version=request.pipeline_version,
            context_policy_version=request.context_policy_version,
            as_of=request.as_of,
            event_from=request.event_from,
            event_to=request.event_to,
            dimensions=request.dimensions,
            event_count=event_count,
            input_digest=input_digest,
            feature_count=feature_count,
            feature_digest=feature_digest,
            profile_count=profile_count,
            profile_digest=profile_digest,
            context_count=context_count,
            context_digest=context_digest,
            started_at=started_at,
            finished_at=finished_at,
            replayable=replayable,
            replayability=replayability,
            errors=errors,
        )


class _StageResult:
    def __init__(
        self,
        *,
        feature_digest: str | None,
        feature_count: int,
        profile_digest: str | None,
        profile_count: int,
        context_digest: str | None,
        context_count: int,
        errors: list[ReplayStageError],
    ) -> None:
        self.feature_digest = feature_digest
        self.feature_count = feature_count
        self.profile_digest = profile_digest
        self.profile_count = profile_count
        self.context_digest = context_digest
        self.context_count = context_count
        self.errors = errors


def _as_create(event: Event) -> EventCreate:
    return EventCreate(
        event_type=event.event_type,
        entity=event.entity,
        source=event.source,
        idempotency_key=event.idempotency_key,
        value=event.value,
        polarity=event.polarity,
        properties=dict(event.properties),
        occurred_at=event.occurred_at,
        schema_version=event.schema_version,
    )


_VOLATILE_STATE_KEYS = ("evidence_ids", "id")


def _feature_digest(states: list[FeatureState]) -> str:
    projected: list[Any] = []
    for state in states:
        dumped = state.model_dump(mode="json")
        for key in _VOLATILE_STATE_KEYS:
            dumped.pop(key, None)
        projected.append(dumped)
    ordered = sorted(projected, key=lambda item: json.dumps(item, sort_keys=True))
    return hashlib.sha256(canonical_json_bytes(ordered)).hexdigest()


def _profile_digest(snapshot: ProfileSnapshot) -> str:
    preferences = sorted(
        [
            preference.dimension,
            preference.value_key,
            preference.resolution.value,
            preference.effective_polarity.value,
            str(preference.effective_score),
        ]
        for preference in snapshot.preferences
    )
    candidates = sorted(
        [
            candidate.dimension,
            candidate.value_key,
            str(candidate.feature_state_key),
            candidate.pipeline_name,
            candidate.pipeline_version,
        ]
        for candidate in snapshot.candidates
    )
    payload: dict[str, Any] = {
        "preferences": preferences,
        "candidates": candidates,
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _context_digest(bundle: ContextBundle) -> str:
    def pref(item: Any) -> list[str]:
        return [
            item.source.value,
            item.dimension,
            item.value_key,
            item.polarity.value,
            item.resolution.value if item.resolution else "",
        ]

    sections: dict[str, list[Any]] = {
        "explicit_preferences": sorted(pref(p) for p in bundle.explicit_preferences),
        "inferred_preferences": sorted(pref(p) for p in bundle.inferred_preferences),
        "structured_interests": sorted(
            [i.horizon.value, i.dimension, i.value_key, i.polarity.value]
            for i in bundle.structured_interests
        ),
        "structured_conflicts": sorted(
            [
                c.dimension,
                c.value_key,
                c.memory_polarity.value,
                c.behavior_polarity.value,
            ]
            for c in bundle.structured_conflicts
        ),
        "structured_constraints": sorted(
            [c.kind.value, c.scope.value, c.polarity.value, c.authority.value]
            for c in bundle.structured_constraints
        ),
    }
    metadata = bundle.metadata
    meta: dict[str, Any] = {}
    if metadata is not None:
        meta = {
            "context_algorithm_version": metadata.context_algorithm_version,
            "context_policy_version": metadata.context_policy_version,
            "as_of": metadata.as_of.isoformat(),
            "request_digest": metadata.request_digest,
            "source_watermark": (
                metadata.source_watermark.isoformat()
                if metadata.source_watermark
                else ""
            ),
            "token_estimator_name": metadata.token_estimator_name,
            "token_estimator_version": metadata.token_estimator_version,
            "full_text_index_version": metadata.full_text_index_version,
            "vector_index_version": metadata.vector_index_version,
            "reranker_version": metadata.reranker_version,
        }
    truncation: dict[str, Any] = {}
    if bundle.truncation is not None:
        truncation = {
            "reason": bundle.truncation.reason.value,
            "estimated_tokens": bundle.truncation.estimated_tokens,
            "mandatory_tokens": bundle.truncation.mandatory_tokens,
            "optional_tokens": bundle.truncation.optional_tokens,
            "requested_budget": bundle.truncation.requested_budget,
            "truncated": bundle.truncation.truncated,
            "sections": [
                [name, count.selected, count.omitted]
                for name, count in sorted(
                    bundle.truncation.sections.items(), key=lambda kv: str(kv[0])
                )
            ],
        }
    payload: dict[str, Any] = {
        "sections": sections,
        "query_hash": bundle.query_hash,
        "truncated": bundle.truncated,
        "estimated_tokens": bundle.estimated_tokens,
        "metadata": meta,
        "truncation": truncation,
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _context_count(bundle: ContextBundle) -> int:
    return (
        len(bundle.explicit_preferences)
        + len(bundle.inferred_preferences)
        + len(bundle.structured_interests)
        + len(bundle.structured_conflicts)
        + len(bundle.structured_constraints)
    )


__all__ = ["ReplayService"]
