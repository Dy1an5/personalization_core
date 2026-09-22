"""Validated, declarative input-mapping configuration.

This module defines configuration only. It deliberately does not read payloads
or construct ingestion DTOs; execution belongs to the following plan step.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, TypeVar, cast

from pydantic import (
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.errors import (
    InvalidArgumentError,
    build_input_mapping_error,
)
from personalization_core.domain.events import EventCreate
from personalization_core.domain.evidence import EvidenceCreate
from personalization_core.domain.identifiers import EntityRef, SubjectRef
from personalization_core.domain.types import JsonValue, NonEmptyString

from .dto import EventIngestionInput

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

    @field_validator("source", mode="before")
    @classmethod
    def parse_source(cls, value: object) -> ScopeSource:
        try:
            return ScopeSource(value)
        except ValueError as exc:
            raise ValueError("source must be caller, payload, or fixed") from exc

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

    @field_validator("value_type", mode="before")
    @classmethod
    def parse_value_type(cls, value: object) -> InputValueType:
        try:
            return InputValueType(value)
        except ValueError as exc:
            raise ValueError("unsupported value_type") from exc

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

    @field_validator("fields", mode="before")
    @classmethod
    def normalize_serialized_fields(cls, value: object) -> object:
        if isinstance(value, list):
            return tuple(cast(list[object], value))
        return value

    @model_validator(mode="after")
    def reject_duplicate_targets(self) -> InputMappingConfig:
        targets = [field.target for field in self.fields]
        if len(targets) != len(set(targets)):
            raise ValueError("mapping targets must be unique")
        return self


_MISSING = object()


def _mapping_get(value: object, segment: str) -> object:
    if not isinstance(value, Mapping):
        return _MISSING
    mapping = cast(Mapping[str, object], value)
    return mapping.get(segment, _MISSING)


def _read_path(payload: Mapping[str, object], path: str) -> object:
    """Read dictionary keys only; never evaluate attributes or expressions."""

    current: object = payload
    for segment in path.split("."):
        current = _mapping_get(current, segment)
        if current is _MISSING:
            return _MISSING
    return current


def _convert_value(value: object, value_type: InputValueType) -> object:
    if value_type is InputValueType.STRING:
        if not isinstance(value, str):
            raise ValueError("expected string")
        return value
    if value_type is InputValueType.INTEGER:
        if isinstance(value, bool):
            raise ValueError("expected integer")
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            return int(value.strip())
        raise ValueError("expected integer")
    if value_type is InputValueType.NUMBER:
        if isinstance(value, bool):
            raise ValueError("expected number")
        if isinstance(value, (int, float)):
            result = float(value)
        elif isinstance(value, str):
            result = float(value.strip())
        else:
            raise ValueError("expected number")
        if not math.isfinite(result):
            raise ValueError("number must be finite")
        return result
    if value_type is InputValueType.BOOLEAN:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return value.strip().lower() == "true"
        raise ValueError("expected boolean")
    if value_type is InputValueType.DATETIME:
        if isinstance(value, datetime):
            result = value
        elif isinstance(value, str):
            result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        else:
            raise ValueError("expected ISO-8601 datetime")
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError("datetime must be timezone-aware")
        return result
    if value_type is InputValueType.JSON:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
        return value
    raise ValueError("unsupported conversion")


def _mapping_error(
    config: InputMappingConfig,
    *,
    target: str,
    path: str,
    reason: str,
) -> InvalidArgumentError:
    return build_input_mapping_error(
        config_name=config.name,
        config_version=config.version,
        target=target,
        path=path,
        reason=reason,
    )


def _scope_value(subject: SubjectRef, field: str) -> str:
    value = getattr(subject, field)
    return cast(str, value.root)


def _validate_scope(
    subject: SubjectRef,
    payload: Mapping[str, object],
    config: InputMappingConfig,
) -> None:
    for field in ("tenant_id", "namespace", "subject_id"):
        binding = getattr(config.scope, field)
        target = f"subject.{field}"
        expected = _scope_value(subject, field)
        if binding.source is ScopeSource.CALLER:
            continue
        if binding.source is ScopeSource.FIXED:
            actual = cast(str, binding.value)
            path = "<fixed>"
        else:
            path = cast(str, binding.path)
            raw = _read_path(payload, path)
            if raw is _MISSING:
                raise _mapping_error(
                    config,
                    target=target,
                    path=path,
                    reason="required scope path is missing",
                )
            try:
                actual = cast(str, _convert_value(raw, InputValueType.STRING))
            except (TypeError, ValueError) as exc:
                raise _mapping_error(
                    config, target=target, path=path, reason=str(exc)
                ) from exc
        if actual != expected:
            raise _mapping_error(
                config,
                target=target,
                path=path,
                reason="scope value does not match the caller SubjectRef",
            )


_ModelT = TypeVar("_ModelT", EventCreate, EvidenceCreate)


def _build_model(
    model: type[_ModelT],
    values: dict[str, object],
    *,
    config: InputMappingConfig,
    section: str,
    paths: Mapping[str, str],
) -> _ModelT:
    try:
        return model.model_validate(values)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = str(first.get("loc", (section,))[0])
        target = f"{section}.{field}"
        raise _mapping_error(
            config,
            target=target,
            path=paths.get(target, "<model>"),
            reason=str(first.get("msg", "invalid value")),
        ) from exc


def map_input(
    subject: SubjectRef,
    payload: Mapping[str, object],
    config: InputMappingConfig,
) -> EventIngestionInput:
    """Purely map one payload to a validated ``EventIngestionInput``.

    The function only reads mappings, applies declared conversions, and invokes
    Domain model validation. It has no persistence, provider, feature, or audit
    side effects.
    """

    _validate_scope(subject, payload, config)
    values: dict[str, dict[str, object]] = {
        "event": {},
        "entity": {},
        "evidence": {},
    }
    paths: dict[str, str] = {}

    for rule in config.fields:
        section, field = rule.target.split(".", maxsplit=1)
        path = rule.path or "<constant>"
        raw = rule.constant if rule.path is None else _read_path(payload, path)
        if raw is _MISSING or raw is None:
            if rule.required:
                raise _mapping_error(
                    config,
                    target=rule.target,
                    path=path,
                    reason="required value is missing",
                )
            if rule.default is None:
                continue
            raw = rule.default
        try:
            values[section][field] = _convert_value(raw, rule.value_type)
        except (TypeError, ValueError, OverflowError) as exc:
            raise _mapping_error(
                config, target=rule.target, path=path, reason=str(exc)
            ) from exc
        paths[rule.target] = path

    event = _build_model(
        EventCreate,
        values["event"],
        config=config,
        section="event",
        paths=paths,
    )
    evidence = (
        _build_model(
            EvidenceCreate,
            values["evidence"],
            config=config,
            section="evidence",
            paths=paths,
        )
        if values["evidence"]
        else None
    )
    if values["entity"]:
        unsupported = set(values["entity"]) - {"entity_type", "external_id"}
        if unsupported:
            field = sorted(unsupported)[0]
            raise _mapping_error(
                config,
                target=f"entity.{field}",
                path=paths.get(f"entity.{field}", "<model>"),
                reason="EntityCreate fields require a separate upsert before ingest",
            )
        try:
            entity_ref = EntityRef.model_validate(
                {
                    "subject": subject,
                    "entity_type": values["entity"].get("entity_type"),
                    "external_id": values["entity"].get("external_id"),
                }
            )
        except ValidationError as exc:
            first = exc.errors()[0]
            field = str(first.get("loc", ("entity",))[0])
            target = f"entity.{field}"
            raise _mapping_error(
                config,
                target=target,
                path=paths.get(target, "<model>"),
                reason=str(first.get("msg", "invalid value")),
            ) from exc
        event = event.model_copy(update={"entity": entity_ref})
    return EventIngestionInput(event=event, evidence=evidence)
