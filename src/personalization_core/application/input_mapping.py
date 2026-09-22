"""Validated, declarative input-mapping configuration.

This module defines configuration only. It deliberately does not read payloads
or construct ingestion DTOs; execution belongs to the following plan step.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.types import JsonValue, NonEmptyString

InputPath = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*){0,4}$",
    ),
]

MappingTarget = Literal[
    "subject.tenant_id",
    "subject.namespace",
    "subject.subject_id",
    "event.event_type",
    "event.source",
    "event.idempotency_key",
    "event.value",
    "event.polarity",
    "event.properties",
    "event.occurred_at",
    "event.schema_version",
    "entity.entity_type",
    "entity.external_id",
    "entity.attributes",
    "entity.content_text",
    "entity.schema_version",
    "evidence.source_type",
    "evidence.source_ref",
    "evidence.excerpt",
    "evidence.metadata",
    "evidence.occurred_at",
]


class InputValueType(StrEnum):
    """Conversion requested by a future mapping executor."""

    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATETIME = "datetime"
    JSON = "json"


class ScopeSource(StrEnum):
    CALLER = "caller"
    PAYLOAD = "payload"
    FIXED = "fixed"


class ScopeBinding(StrictFrozenDomainModel):
    """One explicit SubjectRef scope source."""

    source: ScopeSource
    path: InputPath | None = None
    value: NonEmptyString | None = None

    @model_validator(mode="after")
    def validate_source_arguments(self) -> ScopeBinding:
        if self.source is ScopeSource.CALLER:
            if self.path is not None or self.value is not None:
                raise ValueError("caller scope binding cannot define path or value")
        elif self.source is ScopeSource.PAYLOAD:
            if self.path is None or self.value is not None:
                raise ValueError("payload scope binding requires path only")
        elif self.path is not None or self.value is None:
            raise ValueError("fixed scope binding requires value only")
        return self


class SubjectScopeMapping(StrictFrozenDomainModel):
    """Explicit sources for all three SubjectRef fields."""

    tenant_id: ScopeBinding
    namespace: ScopeBinding
    subject_id: ScopeBinding

    @model_validator(mode="after")
    def reject_untrusted_tenant(self) -> SubjectScopeMapping:
        if self.tenant_id.source is ScopeSource.PAYLOAD:
            raise ValueError(
                "tenant_id cannot be read from an untrusted payload; "
                "use caller or fixed"
            )
        return self


class InputMappingRule(StrictFrozenDomainModel):
    """Map one safe payload path or constant to a whitelisted Core field."""

    target: MappingTarget
    path: InputPath | None = None
    constant: JsonValue | None = None
    required: bool = False
    default: JsonValue | None = None
    value_type: InputValueType = InputValueType.STRING

    @model_validator(mode="after")
    def validate_source_and_fallback(self) -> InputMappingRule:
        if (self.path is None) == (self.constant is None):
            raise ValueError("exactly one of path or constant is required")
        if self.required and self.default is not None:
            raise ValueError("required mapping cannot define a default")
        if self.constant is not None and (self.required or self.default is not None):
            raise ValueError("constant mapping cannot define required or default")
        if self.target.startswith("subject."):
            raise ValueError("subject fields must be declared in scope, not fields")
        return self


class InputMappingConfig(StrictFrozenDomainModel):
    """Serializable schema for a bounded Subject/Event/Entity/Evidence map."""

    name: NonEmptyString
    version: NonEmptyString
    scope: SubjectScopeMapping
    fields: tuple[InputMappingRule, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def reject_duplicate_targets(self) -> InputMappingConfig:
        targets = [field.target for field in self.fields]
        if len(targets) != len(set(targets)):
            raise ValueError("mapping targets must be unique")
        return self
