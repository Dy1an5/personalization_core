"""Feedback facts expressed as append-only Event inputs.

This module defines the strict, privacy-bounded payload that callers hand to the
feedback service (Step 1.2). It owns the whitelist: the models are ``extra="forbid"``
so unknown keys are rejected before any Event is built, and no free-text body, prompt
or provider response can be carried. Scope is never part of the payload — the service
injects the authenticated ``(tenant_id, namespace, subject_id)``.

Contract source: ``docs/feedback-contract-v0.5.md`` §2, §4, §6, §7.
"""

import hashlib
import json
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .base import FrozenDomainModel
from .enums import FeedbackAssertion, FeedbackKind, Polarity
from .events import EventCreate
from .identifiers import BiggerStr, SmallerStr
from .types import JsonValue, NonEmptyString, UtcDatetime

FEEDBACK_EVENT_TYPE: str = "feedback.recorded"
FEEDBACK_SCHEMA_VERSION: Literal["feedback-1.0"] = "feedback-1.0"

_MAX_FEEDBACK_PROPERTIES_BYTES = 8192
_MAX_METADATA_KEYS = 16
_MAX_METADATA_KEY_CHARS = 40
_MAX_METADATA_VALUE_CHARS = 120
_MAX_CHANGE_VALUE_CHARS = 512
_MAX_ID_CHARS = 36

_KINDS_WITH_CHANGE = frozenset({FeedbackKind.MODIFIED, FeedbackKind.CORRECTED})
_ALLOWED_CHANGE_POLARITY = frozenset(
    {Polarity.POSITIVE, Polarity.NEGATIVE, Polarity.UNKNOWN}
)


def _iso_utc(value: UtcDatetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


class FeedbackChange(FrozenDomainModel):
    """A structured, user-confirmed edit — never prose.

    Present only on ``modified``/``corrected`` feedback and the sole path by which a
    correction may later project into an explicit Memory (Step 1.6).
    """

    slot_dimension: SmallerStr
    slot_value_key: BiggerStr
    assertion: FeedbackAssertion
    value: str | int | float | bool | None = None
    polarity: Polarity = Polarity.UNKNOWN

    @field_validator("value")
    @classmethod
    def _bound_value(
        cls, value: str | int | float | bool | None
    ) -> str | int | float | bool | None:
        if isinstance(value, str) and len(value) > _MAX_CHANGE_VALUE_CHARS:
            raise ValueError(
                f"change.value string must not exceed "
                f"{_MAX_CHANGE_VALUE_CHARS} characters"
            )
        return value

    @field_validator("polarity")
    @classmethod
    def _restrict_polarity(cls, polarity: Polarity) -> Polarity:
        if polarity not in _ALLOWED_CHANGE_POLARITY:
            raise ValueError("change.polarity must be positive, negative or unknown")
        return polarity


class FeedbackEventPayload(FrozenDomainModel):
    """Validated feedback fact, convertible to :class:`EventCreate`.

    ``to_event_create`` fills the Event envelope; ``properties`` is the strict
    payload dump and therefore cannot smuggle arbitrary keys.
    """

    schema_version: Literal["feedback-1.0"] = FEEDBACK_SCHEMA_VERSION
    feedback_kind: FeedbackKind
    source: SmallerStr
    idempotency_key: BiggerStr | None = None
    trace_id: NonEmptyString | None = Field(default=None, max_length=_MAX_ID_CHARS)
    decision_id: SmallerStr | None = None
    target_type: SmallerStr | None = None
    target_id: BiggerStr | None = None
    change: FeedbackChange | None = None
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    occurred_at: UtcDatetime

    @field_validator("trace_id")
    @classmethod
    def _normalize_trace_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return str(UUID(value))
        except (ValueError, TypeError) as exc:
            raise ValueError("trace_id must be a UUID string") from exc

    @field_validator("metadata")
    @classmethod
    def _bound_metadata(
        cls, value: dict[str, str | int | float | bool | None]
    ) -> dict[str, str | int | float | bool | None]:
        if len(value) > _MAX_METADATA_KEYS:
            raise ValueError(f"metadata must not exceed {_MAX_METADATA_KEYS} keys")
        for key, item in value.items():
            if not 1 <= len(key) <= _MAX_METADATA_KEY_CHARS:
                raise ValueError(
                    f"metadata keys must be 1..{_MAX_METADATA_KEY_CHARS} characters"
                )
            if isinstance(item, str) and len(item) > _MAX_METADATA_VALUE_CHARS:
                raise ValueError(
                    f"metadata string values must not exceed "
                    f"{_MAX_METADATA_VALUE_CHARS} characters"
                )
        return value

    @model_validator(mode="after")
    def _check_consistency(self) -> "FeedbackEventPayload":
        if (self.target_type is None) != (self.target_id is None):
            raise ValueError("target_type and target_id must be provided together")
        if self.change is not None and self.feedback_kind not in _KINDS_WITH_CHANGE:
            raise ValueError(
                "change is only allowed for modified or corrected feedback"
            )
        self._check_json_bounds()
        return self

    def _check_json_bounds(self) -> None:
        serialized = json.dumps(
            self.to_properties(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        if len(serialized.encode("utf-8")) > _MAX_FEEDBACK_PROPERTIES_BYTES:
            raise ValueError(
                f"feedback properties must not exceed "
                f"{_MAX_FEEDBACK_PROPERTIES_BYTES} bytes"
            )

    def to_properties(self) -> dict[str, JsonValue]:
        """Return the ``Event.properties`` payload (contract §4)."""
        dumped = self.model_dump(mode="json", exclude={"source", "idempotency_key"})
        dumped["occurred_at"] = _iso_utc(self.occurred_at)
        return dumped

    def derive_idempotency_key(self) -> str:
        """Deterministic key from stable identity fields only.

        Excludes free-form ``metadata`` so a cosmetic retry dedupes while a genuinely
        different statement does not (contract §3).
        """
        seed = {
            "feedback_kind": self.feedback_kind.value,
            "trace_id": self.trace_id,
            "decision_id": self.decision_id,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "occurred_at": _iso_utc(self.occurred_at),
        }
        canonical = json.dumps(
            seed, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_event_create(self) -> EventCreate:
        """Convert to the append-only Event envelope for the write service."""
        return EventCreate(
            event_type=FEEDBACK_EVENT_TYPE,
            source=self.source,
            idempotency_key=self.idempotency_key or self.derive_idempotency_key(),
            value=None,
            polarity=Polarity.UNKNOWN,
            properties=self.to_properties(),
            occurred_at=self.occurred_at,
            schema_version=FEEDBACK_SCHEMA_VERSION,
        )
