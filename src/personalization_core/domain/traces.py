"""Privacy-safe Context usage and Provider execution trace payloads.

Traces record only ids, controlled enums, counts and canonical digests — never a
candidate body, prompt, raw provider response or natural-language answer. The
whitelist is enforced structurally: models are ``extra="forbid"`` and every field is
bounded, so a caller cannot smuggle a body through an unknown key or an oversized
value. Canonical digests are computed over key-sorted JSON with order-normalized id
lists, so the same logical trace hashes identically across processes.

Contract source: ``docs/feedback-contract-v0.5.md`` §2, §5, §6, §7.
"""

import hashlib
import re
from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .base import FrozenDomainModel
from .enums import TraceStatus
from .events import canonical_json_bytes
from .identifiers import BiggerStr, SmallerStr
from .types import JsonValue, NonEmptyString, UtcDatetime

TRACE_CONTEXT_EVENT_TYPE: str = "trace.context_usage"
CONTEXT_USAGE_TRACE_SCHEMA_VERSION: Literal["context-usage-trace-1.0"] = (
    "context-usage-trace-1.0"
)
TRACE_PROVIDER_EVENT_TYPE: str = "trace.provider_execution"
PROVIDER_EXECUTION_TRACE_SCHEMA_VERSION: Literal["provider-execution-trace-1.0"] = (
    "provider-execution-trace-1.0"
)

_MAX_TRACE_PROPERTIES_BYTES = 8192
_MAX_ID_LIST_ITEMS = 100
_MAX_SECTION_COUNT_KEYS = 10
_MAX_SUMMARY_KEYS = 16
_MAX_SUMMARY_KEY_CHARS = 40
_MAX_SUMMARY_VALUE_CHARS = 120
_MAX_ID_CHARS = 36

_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def _iso_utc(value: UtcDatetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _as_uuid_str(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError) as exc:
        raise ValueError("trace id must be a UUID string") from exc


def _normalize_digest(value: str | None) -> str | None:
    if value is None:
        return None
    if not _DIGEST_RE.fullmatch(value):
        raise ValueError("digest must be 64 lowercase hex characters")
    return value


def _bound_id_list(items: list[str], *, uuid_like: bool) -> list[str]:
    if len(items) > _MAX_ID_LIST_ITEMS:
        raise ValueError(f"id list must not exceed {_MAX_ID_LIST_ITEMS} items")
    if len(set(items)) != len(items):
        raise ValueError("id list must not contain duplicates")
    normalized = sorted(items)
    if uuid_like:
        return [_as_uuid_str(item) for item in normalized]
    for item in normalized:
        if not 1 <= len(item) <= 200:
            raise ValueError("id must be 1..200 characters")
    return normalized


class _TraceBase(FrozenDomainModel):
    """Shared bounds and helpers for trace payloads."""

    @model_validator(mode="after")
    def _check_size(self) -> "_TraceBase":
        serialized = canonical_json_bytes(self.to_properties())
        if len(serialized) > _MAX_TRACE_PROPERTIES_BYTES:
            raise ValueError(
                f"trace properties must not exceed {_MAX_TRACE_PROPERTIES_BYTES} bytes"
            )
        return self

    def canonical_digest(self) -> str:
        canonical = canonical_json_bytes(self.to_properties())
        return hashlib.sha256(canonical).hexdigest()

    def to_properties(self) -> dict[str, JsonValue]:
        raise NotImplementedError


class ContextUsageTrace(_TraceBase):
    """Which Memory / FeatureState / Evidence a build consumed, without bodies."""

    schema_version: Literal["context-usage-trace-1.0"] = (
        CONTEXT_USAGE_TRACE_SCHEMA_VERSION
    )
    trace_id: NonEmptyString = Field(max_length=_MAX_ID_CHARS)
    context_algorithm_version: SmallerStr
    context_policy_version: SmallerStr
    as_of: UtcDatetime
    memory_ids: list[NonEmptyString] = Field(default_factory=list)
    feature_state_keys: list[BiggerStr] = Field(default_factory=list)
    evidence_ids: list[NonEmptyString] = Field(default_factory=list)
    section_counts: dict[SmallerStr, int] = Field(default_factory=dict)
    bundle_digest: str
    occurred_at: UtcDatetime

    @field_validator("trace_id")
    @classmethod
    def _trace_uuid(cls, value: str) -> str:
        return _as_uuid_str(value)

    @field_validator("memory_ids")
    @classmethod
    def _memory_ids(cls, items: list[str]) -> list[str]:
        return _bound_id_list(items, uuid_like=True)

    @field_validator("evidence_ids")
    @classmethod
    def _evidence_ids(cls, items: list[str]) -> list[str]:
        return _bound_id_list(items, uuid_like=True)

    @field_validator("feature_state_keys")
    @classmethod
    def _state_keys(cls, items: list[str]) -> list[str]:
        return _bound_id_list(items, uuid_like=False)

    @field_validator("section_counts")
    @classmethod
    def _counts(cls, value: dict[str, int]) -> dict[str, int]:
        if len(value) > _MAX_SECTION_COUNT_KEYS:
            raise ValueError(
                f"section_counts must not exceed {_MAX_SECTION_COUNT_KEYS} keys"
            )
        if any(count < 0 for count in value.values()):
            raise ValueError("section_counts values must be non-negative")
        return dict(sorted(value.items()))

    @field_validator("bundle_digest")
    @classmethod
    def _digest(cls, value: str) -> str:
        normalized = _normalize_digest(value)
        assert normalized is not None
        return normalized

    def to_properties(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "trace_id": self.trace_id,
            "context_algorithm_version": self.context_algorithm_version,
            "context_policy_version": self.context_policy_version,
            "as_of": _iso_utc(self.as_of),
            "memory_ids": list(self.memory_ids),
            "feature_state_keys": list(self.feature_state_keys),
            "evidence_ids": list(self.evidence_ids),
            "section_counts": dict(self.section_counts),
            "bundle_digest": self.bundle_digest,
            "occurred_at": _iso_utc(self.occurred_at),
        }


class ProviderExecutionTrace(_TraceBase):
    """A caller-executed provider decision, summarized without any raw payloads."""

    schema_version: Literal["provider-execution-trace-1.0"] = (
        PROVIDER_EXECUTION_TRACE_SCHEMA_VERSION
    )
    trace_id: NonEmptyString = Field(max_length=_MAX_ID_CHARS)
    context_trace_id: NonEmptyString | None = Field(
        default=None, max_length=_MAX_ID_CHARS
    )
    provider_name: SmallerStr
    provider_version: SmallerStr
    input_contract_version: SmallerStr
    decision_id: SmallerStr | None = None
    status: TraceStatus
    error_code: SmallerStr | None = None
    result_digest: str | None = None
    result_summary: dict[str, str | int | float | bool | None] = Field(
        default_factory=dict
    )
    occurred_at: UtcDatetime

    @field_validator("trace_id", "context_trace_id")
    @classmethod
    def _trace_uuid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _as_uuid_str(value)

    @field_validator("result_digest")
    @classmethod
    def _digest(cls, value: str | None) -> str | None:
        return _normalize_digest(value)

    @field_validator("result_summary")
    @classmethod
    def _summary(
        cls, value: dict[str, str | int | float | bool | None]
    ) -> dict[str, str | int | float | bool | None]:
        if len(value) > _MAX_SUMMARY_KEYS:
            raise ValueError(f"result_summary must not exceed {_MAX_SUMMARY_KEYS} keys")
        for key, item in value.items():
            if not 1 <= len(key) <= _MAX_SUMMARY_KEY_CHARS:
                raise ValueError(
                    f"result_summary keys must be 1..{_MAX_SUMMARY_KEY_CHARS} "
                    "characters"
                )
            if isinstance(item, str) and len(item) > _MAX_SUMMARY_VALUE_CHARS:
                raise ValueError(
                    f"result_summary string values must not exceed "
                    f"{_MAX_SUMMARY_VALUE_CHARS} characters"
                )
        return value

    @model_validator(mode="after")
    def _status_consistency(self) -> "ProviderExecutionTrace":
        if self.error_code is not None and self.status is not TraceStatus.ERROR:
            raise ValueError("error_code is only allowed when status is error")
        if self.status is TraceStatus.ERROR and self.error_code is None:
            raise ValueError("error status requires an error_code")
        return self

    def to_properties(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "trace_id": self.trace_id,
            "context_trace_id": self.context_trace_id,
            "provider_name": self.provider_name,
            "provider_version": self.provider_version,
            "input_contract_version": self.input_contract_version,
            "decision_id": self.decision_id,
            "status": self.status.value,
            "error_code": self.error_code,
            "result_digest": self.result_digest,
            "result_summary": dict(self.result_summary),
            "occurred_at": _iso_utc(self.occurred_at),
        }
