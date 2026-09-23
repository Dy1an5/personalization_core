"""Application service that records validated feedback as append-only Events.

Feedback is stored as a fact only: it never mutates Feature, Profile or Context.
Scope comes from the authenticated ``SubjectRef`` argument, never from the payload.
Referenced ``trace_id`` values must resolve to an Event inside the same subject
scope; a cross-scope or missing reference fails identically so the caller cannot
probe whether the target exists elsewhere.
"""

from __future__ import annotations

from uuid import UUID

from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.ports.clock import Clock
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .dto import EventIngestionInput, EventIngestionResult
from .event_service import EventService


class FeedbackService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        event_service: EventService,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._event_service = event_service

    @property
    def unit_of_work_factory(self) -> UnitOfWorkFactory:
        return self._uow_factory

    async def record(
        self,
        subject: SubjectRef,
        payload: FeedbackEventPayload,
    ) -> EventIngestionResult:
        """Persist one feedback fact, reusing Event idempotency and transaction."""
        event_input = EventIngestionInput(event=payload.to_event_create())
        if payload.trace_id is not None:
            await self._assert_trace_in_scope(subject, payload.trace_id)
        return await self._event_service.ingest_event(subject, event_input)

    async def record_in_uow(
        self,
        uow: UnitOfWork,
        subject: SubjectRef,
        payload: FeedbackEventPayload,
    ) -> EventIngestionResult:
        """Record feedback in a caller-owned transaction."""
        if payload.trace_id is not None:
            try:
                trace_uuid = UUID(payload.trace_id)
            except (ValueError, TypeError) as exc:  # pragma: no cover
                raise InvalidArgumentError(
                    "trace_id must reference a trace event"
                ) from exc
            referenced = await uow.events.get(subject, trace_uuid)
            if referenced is None:
                raise InvalidArgumentError(
                    "trace reference is not available within this subject scope"
                )
        return await self._event_service.ingest_event_in_uow(
            uow,
            subject,
            EventIngestionInput(event=payload.to_event_create()),
        )

    async def after_record(
        self,
        subject: SubjectRef,
        result: EventIngestionResult,
        *,
        created_subject: bool = False,
    ) -> None:
        """Run Event side effects after a caller-owned transaction commits."""
        await self._event_service.after_ingest(
            subject, result, created_subject=created_subject
        )

    async def _assert_trace_in_scope(self, subject: SubjectRef, trace_id: str) -> None:
        try:
            trace_uuid = UUID(trace_id)
        except (ValueError, TypeError) as exc:  # pragma: no cover - payload validated
            raise InvalidArgumentError("trace_id must reference a trace event") from exc
        async with self._uow_factory() as uow:
            referenced = await uow.events.get(subject, trace_uuid)
        if referenced is None:
            raise InvalidArgumentError(
                "trace reference is not available within this subject scope"
            )
