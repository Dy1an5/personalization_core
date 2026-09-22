from datetime import UTC, datetime, timedelta, timezone
from math import inf, nan

import pytest
from pydantic import ValidationError

import personalization_core.public as public
from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.enums import Polarity
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)

pytestmark = pytest.mark.contract


def subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("app-a"),
        subject_id=SubjectId("user-1"),
    )


def minimum_event() -> EventCreate:
    return EventCreate(
        event_type="content.viewed",
        source="contract",
        idempotency_key="view-1",
        occurred_at=datetime(2026, 9, 22, 10, tzinfo=UTC),
        schema_version="1",
    )


def test_minimum_event_uses_required_and_optional_fields() -> None:
    event = minimum_event()
    input_value = EventIngestionInput(event=event)

    assert subject().model_dump(mode="json") == {
        "tenant_id": "tenant-a",
        "namespace": "app-a",
        "subject_id": "user-1",
    }
    assert input_value.event is event
    assert event.entity is None
    assert event.value is None
    assert event.polarity is Polarity.UNKNOWN
    assert event.properties == {}


def test_complete_event_preserves_optional_values_and_normalizes_utc() -> None:
    event = EventCreate(
        event_type="content.viewed",
        source="contract",
        idempotency_key="view-2",
        occurred_at=datetime(2026, 9, 22, 18, 0, tzinfo=timezone(timedelta(hours=8))),
        schema_version="1",
        value=1.7976931348623157e308,
        polarity=Polarity.POSITIVE,
        properties={"topic": "rag", "rank": 1},
    )

    assert event.occurred_at == datetime(2026, 9, 22, 10, tzinfo=UTC)
    assert event.value == 1.7976931348623157e308
    assert event.polarity is Polarity.POSITIVE
    assert event.properties == {"topic": "rag", "rank": 1}


@pytest.mark.parametrize(
    "missing",
    ["event_type", "source", "idempotency_key", "occurred_at", "schema_version"],
)
def test_required_event_field_is_not_optional(missing: str) -> None:
    payload = minimum_event().model_dump()
    del payload[missing]

    with pytest.raises(ValidationError) as exc_info:
        EventCreate.model_validate(payload)

    assert exc_info.value.errors()[0]["type"] == "missing"


@pytest.mark.parametrize("field", ["event_type", "source", "idempotency_key"])
def test_event_identity_fields_reject_blank_strings(field: str) -> None:
    payload = minimum_event().model_dump()
    payload[field] = "   "

    with pytest.raises(ValidationError):
        EventCreate.model_validate(payload)


def test_naive_occurred_at_is_rejected() -> None:
    payload = minimum_event().model_dump()
    payload["occurred_at"] = datetime(2026, 9, 22, 10)

    with pytest.raises(ValidationError) as exc_info:
        EventCreate.model_validate(payload)

    assert "timezone-aware" in str(exc_info.value)


@pytest.mark.parametrize("value", [nan, inf, -inf])
def test_non_finite_event_value_is_rejected(value: float) -> None:
    payload = minimum_event().model_dump()
    payload["value"] = value

    with pytest.raises(ValidationError):
        EventCreate.model_validate(payload)


@pytest.mark.parametrize("value", [nan, inf, -inf])
def test_non_finite_nested_json_value_is_rejected(value: float) -> None:
    payload = minimum_event().model_dump()
    payload["properties"] = {"nested": {"value": value}}

    with pytest.raises(ValidationError):
        EventCreate.model_validate(payload)


def test_non_json_object_and_unknown_fields_are_rejected() -> None:
    payload = minimum_event().model_dump()
    payload["properties"] = {"invalid": object()}
    with pytest.raises(ValidationError):
        EventCreate.model_validate(payload)

    with pytest.raises(ValidationError) as exc_info:
        EventCreate.model_validate({**minimum_event().model_dump(), "derived_score": 1})

    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


def test_public_exports_reuse_the_same_minimum_contract() -> None:
    assert public.EventCreate is EventCreate
    assert public.EventIngestionInput is EventIngestionInput
    assert public.SubjectRef is SubjectRef
    assert "EventCreate" in public.PUBLIC_API_EXPORTS
    assert "EventIngestionInput" in public.PUBLIC_API_EXPORTS
