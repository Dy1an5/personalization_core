"""Application service that stores Context/Provider traces as append-only Events.

Traces reuse the existing Event table, idempotency and transaction; no dedicated
trace table or migration is introduced. Reads are always scoped to a
``SubjectRef`` and go through the ``EventFilter`` / ``Page`` port surface only, so a
caller cannot query outside their subject. Returned summaries are re-validated
against the trace schema, and no ``properties`` text is ever logged.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TypeVar
from uuid import UUID

from pydantic import ValidationError

from personalization_core.domain.enums import Polarity
from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.traces import (
    TRACE_CONTEXT_EVENT_TYPE,
    TRACE_PROVIDER_EVENT_TYPE,
    ContextUsageTrace,
    ProviderExecutionTrace,
)
from personalization_core.ports.clock import Clock
from personalization_core.ports.repositories import EventFilter, Page
from personalization_core.ports.unit_of_work import UnitOfWorkFactory

from .dto import EventIngestionInput, EventIngestionResult
from .event_service import EventService

_FEEDBACK_EVENT_TYPE = "feedback.recorded"

_TraceModel = TypeVar("_TraceModel", ContextUsageTrace, ProviderExecutionTrace)


class TraceService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        event_service: EventService,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._event_service = event_service

    async def record_context_trace(
        self,
        subject: SubjectRef,
        trace: ContextUsageTrace,
        *,
        source: str = "caller",
    ) -> EventIngestionResult:
        """Persist a Context usage trace, idempotent on its stable ``trace_id``."""
        return await self._event_service.ingest_event(
            subject,
            EventIngestionInput(event=_context_event_create(trace, source)),
        )

    async def record_provider_trace(
        self,
        subject: SubjectRef,
        trace: ProviderExecutionTrace,
        *,
        source: str = "caller",
    ) -> EventIngestionResult:
        """Persist a provider execution trace, idempotent on its stable ``trace_id``."""
        return await self._event_service.ingest_event(
            subject,
            EventIngestionInput(event=_provider_event_create(trace, source)),
        )

    async def list_context_traces(
        self,
        subject: SubjectRef,
        *,
        occurred_from: datetime | None = None,
        occurred_until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ContextUsageTrace]:
        events = await self._list(
            subject,
            TRACE_CONTEXT_EVENT_TYPE,
            occurred_from,
            occurred_until,
            limit,
            offset,
        )
        return [
            _validated(ContextUsageTrace, e, TRACE_CONTEXT_EVENT_TYPE) for e in events
        ]

    async def list_provider_traces(
        self,
        subject: SubjectRef,
        *,
        occurred_from: datetime | None = None,
        occurred_until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ProviderExecutionTrace]:
        events = await self._list(
            subject,
            TRACE_PROVIDER_EVENT_TYPE,
            occurred_from,
            occurred_until,
            limit,
            offset,
        )
        return [
            _validated(ProviderExecutionTrace, e, TRACE_PROVIDER_EVENT_TYPE)
            for e in events
        ]

    async def list_feedback_events(
        self,
        subject: SubjectRef,
        *,
        occurred_from: datetime | None = None,
        occurred_until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Event]:
        events = await self._list(
            subject,
            _FEEDBACK_EVENT_TYPE,
            occurred_from,
            occurred_until,
            limit,
            offset,
        )
        return list(events)

    async def get_trace(
        self, subject: SubjectRef, event_id: UUID
    ) -> ContextUsageTrace | ProviderExecutionTrace | None:
        """Return the validated trace for an Event id, or ``None`` if out of scope."""
        async with self._uow_factory() as uow:
            event = await uow.events.get(subject, event_id)
        if event is None:
            return None
        if event.event_type == TRACE_CONTEXT_EVENT_TYPE:
            return _validated(ContextUsageTrace, event, TRACE_CONTEXT_EVENT_TYPE)
        if event.event_type == TRACE_PROVIDER_EVENT_TYPE:
            return _validated(ProviderExecutionTrace, event, TRACE_PROVIDER_EVENT_TYPE)
        return None

    async def _list(
        self,
        subject: SubjectRef,
        event_type: str,
        occurred_from: datetime | None,
        occurred_until: datetime | None,
        limit: int,
        offset: int,
    ) -> Sequence[Event]:
        filters = EventFilter(
            event_type=event_type,
            occurred_from=occurred_from,
            occurred_until=occurred_until,
        )
        async with self._uow_factory() as uow:
            return list(await uow.events.list(subject, filters, Page(limit, offset)))


def _context_event_create(trace: ContextUsageTrace, source: str) -> EventCreate:
    return EventCreate(
        event_type=TRACE_CONTEXT_EVENT_TYPE,
        source=source,
        idempotency_key=f"{TRACE_CONTEXT_EVENT_TYPE}:{trace.trace_id}",
        value=None,
        polarity=Polarity.UNKNOWN,
        properties=trace.to_properties(),
        occurred_at=trace.occurred_at,
        schema_version=trace.schema_version,
    )


def _provider_event_create(trace: ProviderExecutionTrace, source: str) -> EventCreate:
    return EventCreate(
        event_type=TRACE_PROVIDER_EVENT_TYPE,
        source=source,
        idempotency_key=f"{TRACE_PROVIDER_EVENT_TYPE}:{trace.trace_id}",
        value=None,
        polarity=Polarity.UNKNOWN,
        properties=trace.to_properties(),
        occurred_at=trace.occurred_at,
        schema_version=trace.schema_version,
    )


def _validated(
    model: type[_TraceModel], event: Event, expected_type: str
) -> _TraceModel:
    if event.event_type != expected_type:
        raise InvalidArgumentError("event is not the expected trace type")
    try:
        return model.model_validate(event.properties)
    except ValidationError as exc:
        raise InvalidArgumentError(
            "stored trace does not satisfy its schema version"
        ) from exc


__all__ = ["TraceService"]
