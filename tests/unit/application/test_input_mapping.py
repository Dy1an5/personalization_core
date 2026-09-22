from datetime import UTC, datetime

import pytest

from personalization_core.application import (
    InputMappingConfig,
    InputMappingRule,
    InputValueType,
    ScopeBinding,
    ScopeSource,
    SubjectScopeMapping,
    map_input,
)
from personalization_core.application.dto import EventIngestionStatus
from personalization_core.application.event_service import EventService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory


def _subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant"),
        namespace=Namespace("default"),
        subject_id=SubjectId("subject-1"),
    )


def _config(*rules: InputMappingRule) -> InputMappingConfig:
    return InputMappingConfig(
        name="fixture",
        version="1",
        scope=SubjectScopeMapping(
            tenant_id=ScopeBinding(source=ScopeSource.CALLER),
            namespace=ScopeBinding(source=ScopeSource.FIXED, value="default"),
            subject_id=ScopeBinding(source=ScopeSource.PAYLOAD, path="user.id"),
        ),
        fields=rules,
    )


def _required_event_rules() -> tuple[InputMappingRule, ...]:
    return (
        InputMappingRule(target="event.event_type", constant="content.viewed"),
        InputMappingRule(target="event.source", constant="fixture"),
        InputMappingRule(
            target="event.idempotency_key", path="event.id", required=True
        ),
        InputMappingRule(
            target="event.occurred_at",
            path="event.time",
            required=True,
            value_type=InputValueType.DATETIME,
        ),
        InputMappingRule(target="event.schema_version", constant="1"),
    )


def test_map_input_returns_domain_validated_event_and_evidence() -> None:
    config = _config(
        *_required_event_rules(),
        InputMappingRule(
            target="event.value",
            path="metrics.score",
            value_type=InputValueType.NUMBER,
        ),
        InputMappingRule(
            target="event.properties", path="metadata", value_type=InputValueType.JSON
        ),
        InputMappingRule(target="evidence.source_ref", constant="source:1"),
        InputMappingRule(target="evidence.excerpt", path="text"),
        InputMappingRule(
            target="evidence.occurred_at",
            path="event.time",
            required=True,
            value_type=InputValueType.DATETIME,
        ),
        InputMappingRule(target="evidence.source_type", constant="event"),
    )

    result = map_input(
        _subject(),
        {
            "user": {"id": "subject-1"},
            "event": {"id": "evt-1", "time": "2026-09-22T12:00:00Z"},
            "metrics": {"score": "2.5"},
            "metadata": {"topic": "article"},
            "text": "read article",
        },
        config,
    )

    assert result.event.event_type == "content.viewed"
    assert result.event.value == 2.5
    assert result.event.occurred_at == datetime(2026, 9, 22, 12, tzinfo=UTC)
    assert result.event.properties == {"topic": "article"}
    assert result.evidence is not None
    assert result.evidence.excerpt == "read article"


def test_map_input_applies_defaults_and_scoped_entity_reference() -> None:
    result = map_input(
        _subject(),
        {
            "user": {"id": "subject-1"},
            "event": {"id": "evt-2", "time": "2026-09-22T12:00:00Z"},
        },
        _config(
            *_required_event_rules(),
            InputMappingRule(
                target="event.value",
                path="missing",
                default="3",
                value_type=InputValueType.NUMBER,
            ),
            InputMappingRule(target="entity.entity_type", constant="article"),
            InputMappingRule(
                target="entity.external_id", path="event.id", required=True
            ),
        ),
    )

    assert result.event.value == 3.0
    assert result.event.entity is not None
    assert result.event.entity.subject == _subject()
    assert result.event.entity.external_id == "evt-2"


def test_map_input_reports_missing_and_conversion_errors_without_payload() -> None:
    config = _config(*_required_event_rules())
    with pytest.raises(InvalidArgumentError) as raised:
        map_input(_subject(), {"user": {"id": "subject-1"}, "event": {}}, config)

    assert raised.value.code.value == "INVALID_ARGUMENT"
    assert raised.value.details == {
        "mapping_code": "INPUT_MAPPING_ERROR",
        "config_name": "fixture",
        "config_version": "1",
        "target": "event.idempotency_key",
        "path": "event.id",
        "reason": "required value is missing",
    }


def test_map_input_rejects_scope_mismatch() -> None:
    with pytest.raises(InvalidArgumentError, match="input mapping failed") as raised:
        map_input(
            _subject(),
            {"user": {"id": "another-subject"}},
            _config(*_required_event_rules()),
        )

    assert raised.value.details["target"] == "subject.subject_id"
    assert "another-subject" not in str(raised.value)


@pytest.mark.asyncio
async def test_mapped_input_keeps_event_service_idempotency_semantics() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(datetime(2026, 9, 22, tzinfo=UTC))
    service = EventService(factory, clock, SubjectService(factory, clock))
    config = _config(*_required_event_rules())
    payload = {
        "user": {"id": "subject-1"},
        "event": {"id": "evt-3", "time": "2026-09-22T12:00:00Z"},
    }

    first = await service.ingest_event(
        _subject(), map_input(_subject(), payload, config)
    )
    replay = await service.ingest_event(
        _subject(), map_input(_subject(), payload, config)
    )

    assert first.status is EventIngestionStatus.CREATED
    assert replay.status is EventIngestionStatus.REPLAYED
    assert len(factory.store.events) == 1
