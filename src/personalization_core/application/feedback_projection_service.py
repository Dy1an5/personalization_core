"""Project explicit user corrections into governed explicit Memory (Step 1.6).

Only ``corrected``/``modified`` feedback that carries a user-confirmed structured
``change`` is projected. The flow reuses existing service logic so no governance is
bypassed: the correction is appended as an immutable Feedback Event
(:class:`FeedbackService`) and :class:`MemoryService` creates or supersedes the target
slot through its normal explicit-authority path inside the same Unit of Work. The
Memory is bound to the same Event-backed ``Evidence`` (unique on
``(source_type, source_ref)``), so provenance links back without any new table.

``shown``/``accepted``/``rejected``/``skipped`` never become explicit Memory, and no
free text is ever parsed. If projection is retried, Event idempotency replays the Event
and the Memory path is content-idempotent, so no duplicate revision is created.
"""

from __future__ import annotations

from uuid import UUID

from personalization_core.application.dto import (
    EventIngestionStatus,
    MemoryCreateInput,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeedbackKind,
    MemoryKind,
    MemoryScope,
)
from personalization_core.domain.events import Event
from personalization_core.domain.evidence import Evidence, EvidenceCreate
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.memory import MemoryRecord, PreferenceTarget

from .feedback_service import FeedbackService
from .memory_service import MemoryService

_PROJECTABLE = frozenset({FeedbackKind.CORRECTED, FeedbackKind.MODIFIED})


class FeedbackProjectionResult:
    """Outcome of recording a feedback fact and, if applicable, projecting it."""

    def __init__(
        self,
        *,
        event: Event,
        evidence: Evidence | None,
        ingestion_status: EventIngestionStatus,
        projected: bool,
        memory: MemoryRecord | None,
    ) -> None:
        self.event = event
        self.evidence = evidence
        self.ingestion_status = ingestion_status
        self.projected = projected
        self.memory = memory


class FeedbackProjectionService:
    def __init__(
        self,
        feedback_service: FeedbackService,
        memory_service: MemoryService,
    ) -> None:
        self._feedback_service = feedback_service
        self._memory_service = memory_service

    async def record(
        self, subject: SubjectRef, payload: FeedbackEventPayload
    ) -> FeedbackProjectionResult:
        if not self._is_projectable(payload):
            ingestion = await self._feedback_service.record(subject, payload)
            return FeedbackProjectionResult(
                event=ingestion.event,
                evidence=ingestion.evidence,
                ingestion_status=ingestion.status,
                projected=False,
                memory=None,
            )

        factory = self._feedback_service.unit_of_work_factory
        async with factory() as uow:
            created_subject = await uow.subjects.get_by_ref(subject) is None
            ingestion = await self._feedback_service.record_in_uow(
                uow, subject, payload
            )
            memory, memory_action = await self._memory_service.add_memory_in_uow(
                uow, subject, self._to_memory_input(payload, ingestion.event.id)
            )
            await uow.commit()

        await self._feedback_service.after_record(
            subject, ingestion, created_subject=created_subject
        )
        await self._memory_service.after_add_memory(subject, memory, memory_action)
        return FeedbackProjectionResult(
            event=ingestion.event,
            evidence=ingestion.evidence,
            ingestion_status=ingestion.status,
            projected=True,
            memory=memory,
        )

    @staticmethod
    def _is_projectable(payload: FeedbackEventPayload) -> bool:
        return payload.feedback_kind in _PROJECTABLE and payload.change is not None

    @staticmethod
    def _to_memory_input(
        payload: FeedbackEventPayload, event_id: UUID
    ) -> MemoryCreateInput:
        change = payload.change
        assert change is not None  # guarded by _is_projectable
        coordinate = f"{change.slot_dimension}:{change.slot_value_key}"
        return MemoryCreateInput(
            key=f"explicit:{coordinate}",
            kind=MemoryKind.PREFERENCE,
            content=f"explicit correction: {change.assertion.value} {coordinate}",
            structured_value={
                "assertion": change.assertion.value,
                "value": change.value,
                "polarity": change.polarity.value,
            },
            target=PreferenceTarget(
                dimension=change.slot_dimension, value_key=change.slot_value_key
            ),
            polarity=change.polarity,
            scope=MemoryScope.GLOBAL,
            confidence=1.0,
            actor="user-correction",
            reason="explicit feedback correction",
            evidence=EvidenceCreate(
                source_type=EvidenceSourceType.EVENT,
                source_ref=f"event:{event_id}",
                event_id=event_id,
                occurred_at=payload.occurred_at,
            ),
        )
