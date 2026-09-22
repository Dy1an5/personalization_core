from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.enums import EvidenceSourceType
from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.events import EventCreate
from personalization_core.domain.evidence import EvidenceCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.ports.input_adapter import GenericEventAdapter


class ExampleAdapter:
    name = "example"
    version = "1"

    def adapt(
        self,
        subject: SubjectRef,
        payload: Mapping[str, object],
    ) -> EventIngestionInput:
        text = payload.get("text")
        if not isinstance(text, str):
            raise InvalidArgumentError("payload.text must be a string")
        return EventIngestionInput(
            event=EventCreate(
                event_type="example.message",
                source="example",
                schema_version="1",
                occurred_at=datetime.now(UTC),
                idempotency_key=f"example:{text}",
                properties={"text": text},
            ),
            evidence=EvidenceCreate(
                source_type=EvidenceSourceType.EVENT,
                source_ref="example",
                excerpt=text,
                occurred_at=datetime.now(UTC),
            ),
        )


def _subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant"),
        namespace=Namespace("default"),
        subject_id=SubjectId("subject"),
    )


def test_minimal_fake_satisfies_protocol_and_returns_validated_dto() -> None:
    adapter = ExampleAdapter()

    assert isinstance(adapter, GenericEventAdapter)
    result = adapter.adapt(_subject(), {"text": "hello"})

    assert isinstance(result, EventIngestionInput)
    assert result.event.source == "example"
    assert result.event.schema_version == "1"
    assert result.event.idempotency_key == "example:hello"


def test_adapter_reports_structured_input_error_for_malformed_payload() -> None:
    with pytest.raises(InvalidArgumentError) as raised:
        ExampleAdapter().adapt(_subject(), {"text": 42})

    assert raised.value.code.value == "INVALID_ARGUMENT"
    assert raised.value.details == {}
