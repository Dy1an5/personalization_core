"""Versioned, non-destructive replay contracts (Step 2.1).

A replay rebuilds Feature/Profile/Context from raw Events at a fixed pipeline /
context-policy version and a fixed ``as_of``. ``subject`` is intentionally **not** a
request field — the service injects the authenticated ``SubjectRef``, so a caller can
never forge a cross-subject replay. The report carries only counts, canonical digests
and error metadata: never a candidate body, prompt or derived content.

Contract source: ``docs/feedback-contract-v0.5.md`` §8.
"""

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .base import FrozenDomainModel
from .context import ContextRequest
from .enums import ReplayMode, ReplayStage
from .identifiers import SubjectRef
from .types import JsonValue, NonEmptyString, UtcDatetime

REPLAY_REQUEST_SCHEMA_VERSION: Literal["replay-request-1.0"] = "replay-request-1.0"
REPLAY_REPORT_SCHEMA_VERSION: Literal["replay-report-1.0"] = "replay-report-1.0"

_MAX_DIMENSIONS = 50
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def _validate_digest(value: str | None) -> str | None:
    if value is None:
        return value
    if not _DIGEST_RE.fullmatch(value):
        raise ValueError("digest must be 64 lowercase hex characters")
    return value


class ReplayRequest(FrozenDomainModel):
    """A single-subject, version-pinned replay request (service supplies subject)."""

    schema_version: Literal["replay-request-1.0"] = REPLAY_REQUEST_SCHEMA_VERSION
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    context_policy_version: NonEmptyString
    as_of: UtcDatetime
    mode: ReplayMode = ReplayMode.DRY_RUN
    event_from: UtcDatetime | None = None
    event_to: UtcDatetime | None = None
    dimensions: list[NonEmptyString] | None = None
    context_request: ContextRequest | None = None

    @field_validator("dimensions")
    @classmethod
    def _bound_dimensions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("dimensions must contain at least one dimension")
        if len(value) > _MAX_DIMENSIONS:
            raise ValueError(f"dimensions must not exceed {_MAX_DIMENSIONS} entries")
        if len(set(value)) != len(value):
            raise ValueError("dimensions must be unique")
        return sorted(value)

    @model_validator(mode="after")
    def _window(self) -> "ReplayRequest":
        if (
            self.event_from is not None
            and self.event_to is not None
            and self.event_from > self.event_to
        ):
            raise ValueError("event_from must not be after event_to")
        return self


class ReplayStageError(FrozenDomainModel):
    """A per-stage failure that names no subject and carries no body."""

    stage: ReplayStage
    code: NonEmptyString
    message: NonEmptyString


class ReplayReport(FrozenDomainModel):
    """Outcome of a replay: inputs, versions, stage digests and errors."""

    schema_version: Literal["replay-report-1.0"] = REPLAY_REPORT_SCHEMA_VERSION
    subject: SubjectRef
    mode: ReplayMode
    pipeline_name: NonEmptyString
    pipeline_version: NonEmptyString
    context_policy_version: NonEmptyString
    as_of: UtcDatetime
    event_from: UtcDatetime | None = None
    event_to: UtcDatetime | None = None
    dimensions: list[NonEmptyString] | None = None
    event_count: int = Field(ge=0)
    input_digest: str
    feature_count: int = Field(ge=0)
    feature_digest: str | None = None
    profile_count: int = Field(ge=0)
    profile_digest: str | None = None
    context_count: int = Field(ge=0)
    context_digest: str | None = None
    started_at: UtcDatetime
    finished_at: UtcDatetime
    replayable: bool = True
    replayability: NonEmptyString = "replayed from raw events at the pinned versions"
    errors: list[ReplayStageError] = Field(default_factory=list[ReplayStageError])

    @field_validator("input_digest")
    @classmethod
    def _input_digest(cls, value: str) -> str:
        validated = _validate_digest(value)
        assert validated is not None
        return validated

    @field_validator("feature_digest", "profile_digest", "context_digest")
    @classmethod
    def _optional_digest(cls, value: str | None) -> str | None:
        return _validate_digest(value)

    @model_validator(mode="after")
    def _timing(self) -> "ReplayReport":
        if self.started_at > self.finished_at:
            raise ValueError("started_at must not be after finished_at")
        return self

    def to_properties(self) -> dict[str, JsonValue]:
        return self.model_dump(mode="json")
