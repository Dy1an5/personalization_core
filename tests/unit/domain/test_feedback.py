"""Unit tests for the v0.5 feedback domain DTO (Step 1.1)."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from personalization_core.domain import (
    FeedbackAssertion,
    FeedbackChange,
    FeedbackEventPayload,
    FeedbackKind,
    Polarity,
)
from personalization_core.domain.feedback import (
    FEEDBACK_EVENT_TYPE,
    FEEDBACK_SCHEMA_VERSION,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 10, 0, 0, tzinfo=UTC)


def _payload(**overrides: Any) -> FeedbackEventPayload:
    base: dict[str, Any] = {
        "feedback_kind": FeedbackKind.REJECTED,
        "source": "app-ui",
        "idempotency_key": "fb-1",
        "occurred_at": NOW,
    }
    base.update(overrides)
    return FeedbackEventPayload(**base)


def _change(**overrides: Any) -> FeedbackChange:
    base: dict[str, Any] = {
        "slot_dimension": "topic",
        "slot_value_key": "horror",
        "assertion": FeedbackAssertion.AFFIRM,
        "value": True,
        "polarity": Polarity.POSITIVE,
    }
    base.update(overrides)
    return FeedbackChange(**base)


@pytest.mark.parametrize("kind", list(FeedbackKind))
def test_every_feedback_kind_is_accepted(kind: FeedbackKind) -> None:
    payload = _payload(feedback_kind=kind)
    assert payload.feedback_kind is kind


def test_correction_carries_structured_change() -> None:
    payload = _payload(
        feedback_kind=FeedbackKind.CORRECTED,
        target_type="memory_slot",
        target_id="topic:horror",
        change=_change(),
    )
    event = payload.to_event_create()
    assert event.event_type == FEEDBACK_EVENT_TYPE
    assert event.schema_version == FEEDBACK_SCHEMA_VERSION
    assert event.properties["feedback_kind"] == "corrected"
    change = event.properties["change"]
    assert isinstance(change, dict)
    assert change["assertion"] == "affirm"


def test_to_event_create_matches_envelope() -> None:
    event = _payload().to_event_create()
    assert event.source == "app-ui"
    assert event.idempotency_key == "fb-1"
    assert event.value is None
    assert event.polarity is Polarity.UNKNOWN
    assert event.occurred_at == NOW
    assert "source" not in event.properties
    assert "idempotency_key" not in event.properties


def test_idempotency_key_is_derived_when_absent() -> None:
    payload = _payload(idempotency_key=None)
    event = payload.to_event_create()
    assert event.idempotency_key == payload.derive_idempotency_key()
    assert len(event.idempotency_key) == 64


def test_derived_key_is_stable_and_ignores_metadata() -> None:
    a = _payload(idempotency_key=None, metadata={"surface": "home"})
    b = _payload(idempotency_key=None, metadata={"surface": "search"})
    assert a.derive_idempotency_key() == b.derive_idempotency_key()


def test_derived_key_changes_for_different_statement() -> None:
    a = _payload(idempotency_key=None, feedback_kind=FeedbackKind.REJECTED)
    b = _payload(idempotency_key=None, feedback_kind=FeedbackKind.ACCEPTED)
    assert a.derive_idempotency_key() != b.derive_idempotency_key()


def test_trace_id_is_normalized_to_canonical_uuid() -> None:
    raw = uuid4()
    payload = _payload(trace_id=str(raw))
    assert payload.trace_id == str(raw)


@pytest.mark.parametrize("bad", ["not-a-uuid", "3fa8", ""])
def test_invalid_trace_id_rejected(bad: str) -> None:
    with pytest.raises(ValidationError):
        _payload(trace_id=bad)


def test_change_forbidden_on_non_correction_kind() -> None:
    with pytest.raises(ValidationError):
        _payload(feedback_kind=FeedbackKind.ACCEPTED, change=_change())


def test_target_type_and_id_must_cooccur() -> None:
    with pytest.raises(ValidationError):
        _payload(target_type="item")
    with pytest.raises(ValidationError):
        _payload(target_id="item-1")


def test_change_polarity_rejects_neutral() -> None:
    with pytest.raises(ValidationError):
        _change(polarity=Polarity.NEUTRAL)


def test_unknown_schema_version_rejected() -> None:
    with pytest.raises(ValidationError):
        _payload(schema_version="feedback-2.0")  # type: ignore[arg-type]


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        _payload(unknown_field="x")  # type: ignore[call-arg]


def test_empty_required_field_rejected() -> None:
    with pytest.raises(ValidationError):
        _payload(source="")


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError):
        _payload(occurred_at=datetime(2026, 9, 23, 10, 0, 0))


def test_non_finite_float_value_rejected() -> None:
    with pytest.raises(ValidationError):
        _payload(change=_change(value=float("nan")))


def test_non_finite_metadata_value_rejected() -> None:
    with pytest.raises(ValidationError):
        _payload(metadata={"score": float("inf")})


def test_change_value_string_length_bounded() -> None:
    with pytest.raises(ValidationError):
        _change(value="x" * 513)


def test_metadata_key_count_bounded() -> None:
    big = {f"k{i}": i for i in range(17)}
    with pytest.raises(ValidationError):
        _payload(metadata=big)


def test_metadata_value_string_length_bounded() -> None:
    with pytest.raises(ValidationError):
        _payload(metadata={"k": "x" * 121})


def test_maximal_payload_stays_within_size_budget() -> None:
    # Individual field caps already bound the serialized properties well under the
    # 8192-byte ceiling; the size validator is defense-in-depth, so a maximal valid
    # payload must still build a valid Event.
    payload = _payload(
        feedback_kind=FeedbackKind.CORRECTED,
        trace_id=str(uuid4()),
        decision_id="d" * 100,
        target_type="memory_slot",
        target_id="topic:" + "h" * 193,
        change=_change(value="x" * 512),
        metadata={f"key{i}": "v" * 120 for i in range(16)},
    )
    size = len(
        json.dumps(
            payload.to_properties(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    assert size <= 8192
    assert payload.to_event_create().properties is not None


def test_change_requires_target_only_when_present_is_consistent() -> None:
    # corrected with a change but no target is still a valid fact event.
    payload = _payload(feedback_kind=FeedbackKind.CORRECTED, change=_change())
    assert payload.to_event_create().properties["change"] is not None


def test_occurred_at_is_serialized_with_z_suffix() -> None:
    props = _payload(occurred_at=NOW + timedelta(microseconds=1)).to_properties()
    occurred = props["occurred_at"]
    assert isinstance(occurred, str)
    assert occurred.endswith("Z")
    assert "+00:00" not in occurred
