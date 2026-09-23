"""Deterministic Feature/Profile replay in an isolated store (Step 2.2).

A dry-run replay copies the subject's windowed raw Events into a fresh, isolated
unit of work and runs the *existing* :class:`FeatureService.rebuild` and
:class:`ProfileService.refresh_profile` there. Because those services only derive
state from Events plus the pinned pipeline version and ``as_of``, the isolated run
produces exactly the projection the live pipeline would, while the live database is
only ever **read** — so dry-run leaves every persisted derived row byte-identical.

``commit_projection`` is an explicit opt-in that runs the same services against the
live unit of work and follows the existing rebuild write semantics unchanged. Only
the pipeline registered in this engine can be replayed; any other requested
pipeline version is reported as unreplayable rather than silently mixing versions.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any, cast

from personalization_core.application.inference_policy import InferencePipelineConfig
from personalization_core.domain.entities import Entity, EntityCreate
from personalization_core.domain.enums import ReplayStage
from personalization_core.domain.errors import DomainError
from personalization_core.domain.events import (
    Event,
    EventCreate,
    canonical_json_bytes,
    event_content_digest,
)
from personalization_core.domain.features import FeatureState
from personalization_core.domain.identifiers import SubjectRef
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
    Page,
)
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .dto import EventIngestionInput, ProfileRefreshOptions
from .event_service import EventService
from .feature_service import FeatureService
from .profile_service import ProfileService
from .subject_service import SubjectService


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
        events, entities = await self._read_window(subject, request)
        input_digest = self._input_digest(events)

        errors: list[ReplayStageError] = []
        if (
            request.pipeline_name != self._pipeline.name
            or request.pipeline_version != self._pipeline.version
        ):
            errors.append(
                ReplayStageError(
                    stage=ReplayStage.FEATURE,
                    code="UNKNOWN_PIPELINE",
                    message="requested pipeline version is not registered for replay",
                )
            )
            return self._report(
                subject,
                request,
                len(events),
                input_digest,
                0,
                None,
                0,
                None,
                started_at,
                replayable=False,
                errors=errors,
            )

        dimension = (
            request.dimensions[0]
            if request.dimensions and len(request.dimensions) == 1
            else None
        )
        try:
            (
                feature_digest,
                feature_count,
                profile_digest,
                profile_count,
            ) = await self._run_projection(
                subject, events, entities, request.as_of, dimension, request
            )
        except DomainError as error:
            errors.append(
                ReplayStageError(
                    stage=ReplayStage.FEATURE,
                    code=str(error.code),
                    message=error.message,
                )
            )
            feature_digest, feature_count = None, 0
            profile_digest, profile_count = None, 0
            return self._report(
                subject,
                request,
                len(events),
                input_digest,
                feature_count,
                feature_digest,
                profile_count,
                profile_digest,
                started_at,
                replayable=False,
                errors=errors,
            )

        return self._report(
            subject,
            request,
            len(events),
            input_digest,
            feature_count,
            feature_digest,
            profile_count,
            profile_digest,
            started_at,
            replayable=True,
            errors=errors,
        )

    async def _run_projection(
        self,
        subject: SubjectRef,
        events: list[Event],
        entities: list[Entity],
        as_of: datetime,
        dimension: str | None,
        request: ReplayRequest,
    ) -> tuple[str | None, int, str | None, int]:
        if request.mode.value == "commit_projection":
            factory = self._uow_factory
            subject_service = self._subject_service
        else:
            factory = self._replay_store_factory()
            subject_service = SubjectService(factory, self._clock)
            await self._seed(factory, subject_service, subject, entities, events)

        feature_service = FeatureService(
            factory,
            self._clock,
            subject_service,
            self._registry,
            pipeline_config=self._pipeline,
        )
        feature_result = await feature_service.rebuild(
            subject, pipeline=self._pipeline, as_of=as_of, dimension=dimension
        )
        profile_service = ProfileService(factory, self._clock, subject_service)
        snapshot = await profile_service.refresh_profile(
            subject, ProfileRefreshOptions(as_of=as_of)
        )
        async with factory() as uow:
            states = list(await uow.features.list_states(subject, FeatureStateFilter()))
        return (
            _feature_digest(states),
            feature_result.updated_state_count,
            _profile_digest(snapshot),
            len(snapshot.preferences),
        )

    async def _seed(
        self,
        factory: UnitOfWorkFactory,
        subject_service: SubjectService,
        subject: SubjectRef,
        entities: list[Entity],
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

    async def _read_window(
        self, subject: SubjectRef, request: ReplayRequest
    ) -> tuple[list[Event], list[Entity]]:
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
        return collected, entities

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
        started_at: datetime,
        *,
        replayable: bool,
        errors: list[ReplayStageError],
    ) -> ReplayReport:
        finished_at = self._clock.now()
        replayability = (
            "Feature and Profile replayed from raw events in an isolated store; "
            "Context replay and explicit-Memory re-projection are reported separately."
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
            context_count=0,
            context_digest=None,
            started_at=started_at,
            finished_at=finished_at,
            replayable=replayable,
            replayability=replayability,
            errors=errors,
        )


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
    # Content-only digest: volatile provenance ids (which differ per store) are
    # dropped so the same logical events + pipeline + as_of hash identically
    # across isolated replays and runs.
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


__all__ = ["ReplayService"]
