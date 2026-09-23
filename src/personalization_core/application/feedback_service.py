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
from personalization_core.ports.unit_of_work import UnitOfWorkFactory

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
