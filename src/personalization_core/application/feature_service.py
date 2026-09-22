from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import ValidationError

from personalization_core.application.feature_governance import govern_feature_state
from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    promotion_policy_for,
)
from personalization_core.domain.entities import Entity
from personalization_core.domain.enums import FeatureStateStatus
from personalization_core.domain.errors import (
    DomainError,
    ErrorCode,
    InvalidArgumentError,
    ProcessingFailedError,
    ProviderInvalidResponseError,
)
from personalization_core.domain.events import Event
from personalization_core.domain.features import (
    FeatureObservation,
    FeatureObservationDraft,
    FeatureState,
    FeatureStateDraft,
)
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.jobs import ProcessingRun, ProcessingStatus
from personalization_core.plugins.contracts import FeatureAggregator, FeatureExtractor
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.ports.clock import Clock
from personalization_core.ports.metrics import MetricsSink
from personalization_core.ports.repositories import (
    EventFilter,
    FeatureStateFilter,
    Page,
)
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .dto import FeatureProcessingResult, FeatureRebuildResult
from .job_service import JobService
from .subject_service import SubjectService

ALGORITHM_VERSION = "feature-engine-1.0"


class FeatureService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subject_service: SubjectService,
        registry: FeatureExtractorRegistry,
        metrics: MetricsSink | None = None,
        pipeline_config: InferencePipelineConfig | None = None,
        job_service: JobService | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subject_service = subject_service
        self._registry = registry
        self._metrics = metrics
        self._pipeline_config = pipeline_config
        self._job_service = job_service

    async def process_event(
        self,
        subject: SubjectRef,
        event_id: UUID,
        *,
        pipeline: InferencePipelineConfig | None = None,
        enqueue_followups: bool = False,
    ) -> FeatureProcessingResult:
        effective_pipeline = self._effective_pipeline(pipeline)
        run = await self._start_run(
            subject, "feature.process_event", effective_pipeline
        )
        try:
            async with self._uow_factory() as uow:
                await self._subject_service.ensure_in_uow(uow, subject)
                created, replayed, updated = await self._process_event_in_uow(
                    uow, subject, event_id, effective_pipeline
                )
                completed = run.model_copy(
                    update={
                        "status": ProcessingStatus.SUCCEEDED,
                        "finished_at": self._clock.now(),
                        "processed_count": 1,
                    }
                )
                await uow.processing_runs.update(subject, completed)
                if enqueue_followups and self._job_service is not None:
                    await self._job_service.enqueue_feature_followups(
                        uow, subject, pipeline=effective_pipeline
                    )
                await uow.commit()
                return FeatureProcessingResult(
                    event_id=event_id,
                    created_observation_count=created,
                    replayed_observation_count=replayed,
                    updated_state_count=updated,
                    run=completed,
                )
        except Exception as error:
            await self._mark_failed(subject, run, error)
            raise

    async def process_pending(
        self,
        subject: SubjectRef,
        limit: int = 50,
        *,
        pipeline: InferencePipelineConfig | None = None,
    ) -> ProcessingRun:
        if isinstance(limit, bool) or not 1 <= limit <= 200:
            raise InvalidArgumentError("limit must be between 1 and 200")

        effective_pipeline = self._effective_pipeline(pipeline)
        run = await self._start_run(
            subject, "feature.process_pending", effective_pipeline
        )
        try:
            async with self._uow_factory() as uow:
                await self._subject_service.ensure_in_uow(uow, subject)
                events = await uow.events.list(
                    subject, EventFilter(), Page(limit=limit)
                )
                if self._metrics is not None:
                    self._metrics.set_processing_backlog(len(events))
                await uow.commit()
        except Exception as error:
            await self._mark_failed(subject, run, error)
            raise

        processed_count = 0
        failed_count = 0
        first_error: Exception | None = None
        for event in events:
            try:
                async with self._uow_factory() as uow:
                    await self._subject_service.ensure_in_uow(uow, subject)
                    await self._process_event_in_uow(
                        uow, subject, event.id, effective_pipeline
                    )
                    await uow.commit()
                processed_count += 1
            except Exception as error:
                failed_count += 1
                if first_error is None:
                    first_error = error
            if self._metrics is not None:
                self._metrics.set_processing_backlog(
                    max(len(events) - processed_count - failed_count, 0)
                )

        status = (
            ProcessingStatus.SUCCEEDED if failed_count == 0 else ProcessingStatus.FAILED
        )
        completed = run.model_copy(
            update={
                "status": status,
                "finished_at": self._clock.now(),
                "processed_count": processed_count,
                "failed_count": failed_count,
                "error_code": (
                    None if first_error is None else self._error_code(first_error)
                ),
            }
        )
        await self._update_run(subject, completed)
        if self._metrics is not None:
            self._metrics.set_processing_backlog(0)
        return completed

    async def rebuild_dimension(
        self,
        subject: SubjectRef,
        dimension: str,
        *,
        pipeline: InferencePipelineConfig | None = None,
    ) -> ProcessingRun:
        dimension = dimension.strip()
        if not dimension:
            raise InvalidArgumentError("dimension must not be blank")

        effective_pipeline = self._effective_pipeline(pipeline)
        run = await self._start_run(
            subject, "feature.rebuild_dimension", effective_pipeline
        )
        try:
            async with self._uow_factory() as uow:
                await self._subject_service.ensure_in_uow(uow, subject)
                observations = self._observations_for_pipeline(
                    list(await uow.features.list_observations(subject, dimension)),
                    effective_pipeline,
                )
                await self._rebuild_dimension_in_uow(
                    uow, subject, dimension, observations, effective_pipeline
                )
                completed = run.model_copy(
                    update={
                        "status": ProcessingStatus.SUCCEEDED,
                        "finished_at": self._clock.now(),
                        "processed_count": len(observations),
                    }
                )
                await uow.processing_runs.update(subject, completed)
                await uow.commit()
                return completed
        except Exception as error:
            await self._mark_failed(subject, run, error)
            raise

    async def rebuild(
        self,
        subject: SubjectRef,
        *,
        pipeline: InferencePipelineConfig | None = None,
        as_of: datetime,
        dimension: str | None = None,
        enqueue_followups: bool = False,
    ) -> FeatureRebuildResult:
        """Rebuild one exact pipeline projection from the subject's events."""

        as_of = self._validated_as_of(as_of)
        normalized_dimension = None if dimension is None else dimension.strip()
        if dimension is not None and not normalized_dimension:
            raise InvalidArgumentError("dimension must not be blank")

        effective_pipeline = self._effective_pipeline(pipeline)
        run = await self._start_run(
            subject, "feature.rebuild_subject", effective_pipeline
        )
        try:
            async with self._uow_factory() as uow:
                await self._subject_service.ensure_in_uow(uow, subject)
                events: list[Event] = []
                offset = 0
                while True:
                    page = list(
                        await uow.events.list(
                            subject, EventFilter(), Page(limit=200, offset=offset)
                        )
                    )
                    if not page:
                        break
                    events.extend(page)
                    if len(page) < 200:
                        break
                    offset += len(page)

                created_count = 0
                replayed_count = 0
                for event in events:
                    created, replayed, _ = await self._process_event_in_uow(
                        uow,
                        subject,
                        event.id,
                        effective_pipeline,
                        as_of=as_of,
                        aggregate=False,
                    )
                    created_count += created
                    replayed_count += replayed

                all_observations = list(
                    await uow.features.list_observations(subject, normalized_dimension)
                )
                selected_observations = self._observations_for_pipeline(
                    all_observations, effective_pipeline
                )
                dimensions = (
                    [normalized_dimension]
                    if normalized_dimension is not None
                    else sorted({item.dimension for item in selected_observations})
                )
                states: list[FeatureState] = []
                for current_dimension in dimensions:
                    dimension_observations = [
                        item
                        for item in selected_observations
                        if item.dimension == current_dimension
                    ]
                    states.extend(
                        self._build_states_for_dimension(
                            subject,
                            current_dimension,
                            dimension_observations,
                            effective_pipeline,
                            as_of=as_of,
                            updated_at=as_of,
                        )
                    )

                pipeline_name = self._state_pipeline_name(effective_pipeline)
                pipeline_version = self._state_pipeline_version(effective_pipeline)
                existing_states = list(
                    await uow.features.list_states(
                        subject,
                        FeatureStateFilter(
                            dimension=normalized_dimension,
                            pipeline_name=pipeline_name,
                            pipeline_version=pipeline_version,
                        ),
                    )
                )
                existing_keys = {
                    (
                        state.dimension,
                        state.value_key,
                        state.aggregator_name,
                        state.algorithm_version,
                    )
                    for state in existing_states
                }
                state_keys = {
                    (
                        state.dimension,
                        state.value_key,
                        state.aggregator_name,
                        state.algorithm_version,
                    )
                    for state in states
                }
                expired_count = len(existing_keys - state_keys)
                await uow.features.replace_states(
                    subject,
                    states,
                    pipeline_name=pipeline_name,
                    pipeline_version=pipeline_version,
                    dimension=normalized_dimension,
                )

                completed = run.model_copy(
                    update={
                        "status": ProcessingStatus.SUCCEEDED,
                        "finished_at": self._clock.now(),
                        "processed_count": len(events),
                    }
                )
                await uow.processing_runs.update(subject, completed)
                if enqueue_followups and self._job_service is not None:
                    await self._job_service.enqueue_feature_followups(
                        uow, subject, pipeline=effective_pipeline
                    )
                await uow.commit()
                return FeatureRebuildResult(
                    dimension=normalized_dimension,
                    pipeline_name=pipeline_name,
                    pipeline_version=pipeline_version,
                    as_of=as_of,
                    processed_event_count=len(events),
                    created_observation_count=created_count,
                    replayed_observation_count=replayed_count,
                    updated_state_count=len(states),
                    candidate_count=sum(
                        state.status is FeatureStateStatus.CANDIDATE for state in states
                    ),
                    established_count=sum(
                        state.status is FeatureStateStatus.ESTABLISHED
                        for state in states
                    ),
                    expired_count=expired_count,
                    source_watermark=(
                        max((event.occurred_at for event in events), default=None)
                    ),
                    projection_digest=_projection_digest(states),
                    run=completed,
                )
        except Exception as error:
            await self._mark_failed(subject, run, error)
            raise

    async def list_feature_states(
        self,
        subject: SubjectRef,
        filters: FeatureStateFilter | None = None,
    ) -> list[FeatureState]:
        async with self._uow_factory() as uow:
            await self._subject_service.ensure_in_uow(uow, subject)
            states = list(
                await uow.features.list_states(subject, filters or FeatureStateFilter())
            )
            await uow.commit()
            return states

    async def _start_run(
        self,
        subject: SubjectRef,
        operation: str,
        pipeline: InferencePipelineConfig | None,
    ) -> ProcessingRun:
        async with self._uow_factory() as uow:
            await self._subject_service.ensure_in_uow(uow, subject)
            run = ProcessingRun(
                id=uuid4(),
                subject=subject,
                operation=operation,
                status=ProcessingStatus.RUNNING,
                algorithm_version=self._run_algorithm_version(pipeline),
                started_at=self._clock.now(),
            )
            await uow.processing_runs.add(subject, run)
            await uow.commit()
            return run

    async def _update_run(self, subject: SubjectRef, run: ProcessingRun) -> None:
        async with self._uow_factory() as uow:
            await self._subject_service.ensure_in_uow(uow, subject)
            await uow.processing_runs.update(subject, run)
            await uow.commit()

    async def _mark_failed(
        self,
        subject: SubjectRef,
        run: ProcessingRun,
        error: Exception,
    ) -> ProcessingRun:
        failed = run.model_copy(
            update={
                "status": ProcessingStatus.FAILED,
                "finished_at": self._clock.now(),
                "error_code": self._error_code(error),
            }
        )
        await self._update_run(subject, failed)
        return failed

    @staticmethod
    def _error_code(error: Exception) -> str:
        if isinstance(error, DomainError):
            return error.code.value
        if isinstance(error, ValidationError):
            return ErrorCode.PROCESSING_FAILED.value
        return ErrorCode.PROCESSING_FAILED.value

    async def _process_event_in_uow(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        event_id: UUID,
        pipeline: InferencePipelineConfig | None,
        *,
        as_of: datetime | None = None,
        aggregate: bool = True,
    ) -> tuple[int, int, int]:
        event = await uow.events.get(subject, event_id)
        if event is None:
            raise InvalidArgumentError("event does not exist")

        entity: Entity | None = None
        if event.entity is not None:
            entity = await uow.entities.get_by_ref(event.entity)
            if entity is None:
                raise InvalidArgumentError(
                    "event entity does not exist in subject scope"
                )
        evidence = list(await uow.evidence.list_for_event(subject, event.id))
        if not evidence:
            raise InvalidArgumentError("event has no evidence")
        if any(
            item.subject != subject or item.event_id != event.id for item in evidence
        ):
            raise InvalidArgumentError("event evidence does not belong to subject")

        created_count = 0
        replayed_count = 0
        dimensions: set[str] = set()
        for extractor in self._extractors_for(event.event_type, pipeline):
            try:
                drafts = list(await extractor.extract(event, entity))
            except Exception as error:
                raise ProcessingFailedError(
                    "feature extractor failed",
                    details={
                        "extractor_name": extractor.name,
                        "extractor_version": extractor.version,
                    },
                ) from error
            for raw_draft in drafts:
                try:
                    draft = FeatureObservationDraft.model_validate(
                        raw_draft, strict=True
                    )
                except ValidationError as error:
                    raise ProviderInvalidResponseError(
                        "feature extractor returned invalid observation",
                        details={
                            "extractor_name": extractor.name,
                            "extractor_version": extractor.version,
                        },
                    ) from error
                dimensions.add(draft.dimension)
                observation = FeatureObservation(
                    id=uuid4(),
                    subject=subject,
                    source_event_id=event.id,
                    evidence_id=evidence[0].id,
                    extractor_name=extractor.name,
                    extractor_version=extractor.version,
                    created_at=as_of or self._clock.now(),
                    **draft.model_dump(),
                )
                created = await self._save_observation_idempotently(
                    uow, subject, observation
                )
                if created:
                    created_count += 1
                else:
                    replayed_count += 1

        if not aggregate:
            return created_count, replayed_count, 0

        aggregation_as_of = as_of or self._clock.now()
        updated_count = 0
        for dimension in sorted(dimensions):
            observations = self._observations_for_pipeline(
                list(await uow.features.list_observations(subject, dimension)),
                pipeline,
            )
            updated_count += await self._rebuild_dimension_in_uow(
                uow,
                subject,
                dimension,
                observations,
                pipeline,
                as_of=aggregation_as_of,
                updated_at=aggregation_as_of,
            )
        return created_count, replayed_count, updated_count

    async def _save_observation_idempotently(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        observation: FeatureObservation,
    ) -> bool:
        existing = await self._find_observation(
            uow, subject, observation.dimension, observation.identity_key
        )
        if existing is not None:
            return False
        try:
            await uow.features.add_observation(subject, observation)
            return True
        except InvalidArgumentError:
            existing = await self._find_observation(
                uow, subject, observation.dimension, observation.identity_key
            )
            if existing is not None:
                return False
            raise

    @staticmethod
    async def _find_observation(
        uow: UnitOfWork,
        subject: SubjectRef,
        dimension: str,
        identity_key: tuple[UUID, str, str, str, str],
    ) -> FeatureObservation | None:
        observations = await uow.features.list_observations(subject, dimension)
        return next(
            (item for item in observations if item.identity_key == identity_key),
            None,
        )

    async def _rebuild_dimension_in_uow(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        dimension: str,
        observations: Sequence[FeatureObservation],
        pipeline: InferencePipelineConfig | None,
        *,
        as_of: datetime | None = None,
        updated_at: datetime | None = None,
    ) -> int:
        projection_as_of = as_of or self._clock.now()
        projection_updated_at = updated_at or self._clock.now()
        states = self._build_states_for_dimension(
            subject,
            dimension,
            observations,
            pipeline,
            as_of=projection_as_of,
            updated_at=projection_updated_at,
        )
        for state in states:
            await uow.features.upsert_state(subject, state)
        return len(states)

    def _build_states_for_dimension(
        self,
        subject: SubjectRef,
        dimension: str,
        observations: Sequence[FeatureObservation],
        pipeline: InferencePipelineConfig | None,
        *,
        as_of: datetime,
        updated_at: datetime,
    ) -> list[FeatureState]:
        grouped: defaultdict[str, list[FeatureObservation]] = defaultdict(list)
        for observation in observations:
            grouped[observation.value_key].append(observation)

        states: list[FeatureState] = []
        for value_key in sorted(grouped):
            grouped_observations = grouped[value_key]
            valid_from = min(
                observation.valid_from or observation.occurred_at
                for observation in grouped_observations
            )
            valid_until_values = [
                observation.valid_until for observation in grouped_observations
            ]
            defined_valid_untils: list[datetime] = [
                value for value in valid_until_values if value is not None
            ]
            valid_until: datetime | None = (
                max(defined_valid_untils)
                if len(defined_valid_untils) == len(valid_until_values)
                else None
            )
            for aggregator in self._aggregators_for(dimension, pipeline):
                try:
                    draft = aggregator.aggregate(grouped_observations, as_of)
                except ValueError as error:
                    if str(error) == "no observations are valid at the requested as_of":
                        continue
                    raise
                state_draft = self._validate_state_draft(draft, dimension, value_key)
                state = FeatureState(
                    subject=subject,
                    aggregator_name=aggregator.name,
                    algorithm_version=aggregator.version,
                    pipeline_name=self._state_pipeline_name(pipeline),
                    pipeline_version=self._state_pipeline_version(pipeline),
                    as_of=as_of,
                    updated_at=updated_at,
                    valid_from=valid_from,
                    valid_until=valid_until,
                    **state_draft.model_dump(exclude_none=True),
                )
                states.append(
                    govern_feature_state(
                        state,
                        promotion_policy_for(pipeline),
                        as_of=as_of,
                    )
                )
        return states

    @staticmethod
    def _validated_as_of(as_of: datetime) -> datetime:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise InvalidArgumentError("as_of must be timezone-aware")
        return as_of

    def _effective_pipeline(
        self, pipeline: InferencePipelineConfig | None
    ) -> InferencePipelineConfig | None:
        return self._pipeline_config if pipeline is None else pipeline

    def _extractors_for(
        self, event_type: str, pipeline: InferencePipelineConfig | None
    ) -> tuple[FeatureExtractor, ...]:
        if pipeline is None:
            return self._registry.extractors_for(event_type)
        return tuple(
            extractor
            for extractor in pipeline.resolve_extractors(self._registry)
            if event_type in extractor.supported_event_types
        )

    def _aggregators_for(
        self, dimension: str, pipeline: InferencePipelineConfig | None
    ) -> tuple[FeatureAggregator, ...]:
        if pipeline is None:
            return self._registry.aggregators_for(dimension)
        return pipeline.resolve_aggregators(self._registry, dimension)

    @staticmethod
    def _observations_for_pipeline(
        observations: Sequence[FeatureObservation],
        pipeline: InferencePipelineConfig | None,
    ) -> list[FeatureObservation]:
        if pipeline is None:
            return list(observations)
        allowed = {(ref.name, ref.version) for ref in pipeline.extractors}
        return [
            observation
            for observation in observations
            if (observation.extractor_name, observation.extractor_version) in allowed
        ]

    @staticmethod
    def _run_algorithm_version(pipeline: InferencePipelineConfig | None) -> str:
        if pipeline is None:
            return ALGORITHM_VERSION
        return f"{pipeline.name}@{pipeline.version}"

    @staticmethod
    def _state_pipeline_name(pipeline: InferencePipelineConfig | None) -> str:
        return "legacy" if pipeline is None else pipeline.name

    @staticmethod
    def _state_pipeline_version(pipeline: InferencePipelineConfig | None) -> str:
        return "0.2.0" if pipeline is None else pipeline.version

    @staticmethod
    def _validate_state_draft(
        draft: FeatureStateDraft,
        dimension: str,
        value_key: str,
    ) -> FeatureStateDraft:
        if draft.dimension != dimension or draft.value_key != value_key:
            raise InvalidArgumentError(
                "aggregator returned a state for a different dimension or value"
            )
        return draft


def _projection_digest(states: Sequence[FeatureState]) -> str:
    payload = [
        state.model_dump(mode="json")
        for state in sorted(
            states,
            key=lambda item: (
                item.dimension,
                item.value_key,
                item.aggregator_name,
                item.algorithm_version,
                item.pipeline_name,
                item.pipeline_version,
            ),
        )
    ]
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
