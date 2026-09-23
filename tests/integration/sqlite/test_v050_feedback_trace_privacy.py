"""v0.5 privacy lifecycle: feedback & trace Events export/purge (Step 1.5).

These events reuse the generic ``events`` store, so export must include their
versioned properties automatically and purge must remove them without leaving
orphan rows — while the retained purge audit stays free of event bodies. No new
table, field or migration is introduced; this test proves the existing paths.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from personalization_core.application.dto import SubjectExport
from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.subject_service import SubjectService
from personalization_core.application.trace_service import TraceService
from personalization_core.domain.enums import (
    FeedbackAssertion,
    FeedbackKind,
    Polarity,
    TraceStatus,
)
from personalization_core.domain.errors import SubjectNotFoundError
from personalization_core.domain.events import Event
from personalization_core.domain.feedback import (
    FeedbackChange,
    FeedbackEventPayload,
)
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.traces import ContextUsageTrace, ProviderExecutionTrace
from personalization_core.infrastructure.observability.audit import (
    SQLAlchemyAuditSink,
)
from personalization_core.infrastructure.persistence.database import (
    create_session_factory,
    create_sqlite_engine,
    initialize_sqlite_engine,
)
from personalization_core.infrastructure.persistence.sqlalchemy_models import (
    Base,
    EventRow,
    PurgeAuditLogRow,
)
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64


def _ref(name: str, tenant: str = "tenant") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace("default"),
        subject_id=SubjectId(name),
    )


async def _setup(
    tmp_path: Path,
) -> tuple[
    AsyncEngine,
    TraceService,
    FeedbackService,
    SubjectService,
]:
    engine = create_sqlite_engine(tmp_path / "core.sqlite")
    await initialize_sqlite_engine(engine, enable_wal=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = SQLAlchemyUnitOfWorkFactory(create_session_factory(engine))
    clock = FakeClock(NOW)
    subjects = SubjectService(
        factory, clock, audit_sink=SQLAlchemyAuditSink(create_session_factory(engine))
    )
    events = EventService(factory, clock, subjects)
    return (
        engine,
        TraceService(factory, clock, events),
        FeedbackService(factory, clock, events),
        subjects,
    )


async def _record_all(
    trace_service: TraceService,
    feedback_service: FeedbackService,
    ref: SubjectRef,
    sentinel: str,
) -> None:
    ctx = ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=NOW,
        memory_ids=[str(uuid4())],
        bundle_digest=HEX,
        occurred_at=NOW,
    )
    await trace_service.record_context_trace(ref, ctx)
    await trace_service.record_provider_trace(
        ref,
        ProviderExecutionTrace(
            trace_id=str(uuid4()),
            context_trace_id=ctx.trace_id,
            provider_name="example-ranker",
            provider_version="1.0",
            input_contract_version="context-usage-trace-1.0",
            status=TraceStatus.OK,
            result_digest=HEX,
            decision_id=sentinel,
            occurred_at=NOW,
        ),
    )
    await feedback_service.record(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.CORRECTED,
            source="app-ui",
            idempotency_key=f"fb-{sentinel}",
            target_type="memory_slot",
            target_id=sentinel,
            change=FeedbackChange(
                slot_dimension="topic",
                slot_value_key="horror",
                assertion=FeedbackAssertion.AFFIRM,
                value=True,
                polarity=Polarity.POSITIVE,
            ),
            occurred_at=NOW,
        ),
    )


@pytest.mark.asyncio
async def test_export_includes_feedback_and_trace_event_properties(
    tmp_path: Path,
) -> None:
    engine, trace_service, feedback_service, subjects = await _setup(tmp_path)
    ref = _ref("v050-export")
    await _record_all(trace_service, feedback_service, ref, "SENTINEL-exp")

    export = await subjects.export_subject(ref)
    by_type: dict[str, list[Event]] = {}
    for event in export.events:
        by_type.setdefault(event.event_type, []).append(event)

    assert set(by_type) >= {
        "feedback.recorded",
        "trace.context_usage",
        "trace.provider_execution",
    }
    feedback_event = by_type["feedback.recorded"][0]
    assert feedback_event.schema_version == "feedback-1.0"
    assert feedback_event.properties["target_id"] == "SENTINEL-exp"
    prov = by_type["trace.provider_execution"][0]
    assert prov.properties["decision_id"] == "SENTINEL-exp"
    # Every event carries event-backed evidence in the export.
    assert export.evidence
    await engine.dispose()


@pytest.mark.asyncio
async def test_purge_removes_events_and_keeps_bodyless_audit(tmp_path: Path) -> None:
    engine, trace_service, feedback_service, subjects = await _setup(tmp_path)
    ref = _ref("v050-purge")
    await _record_all(trace_service, feedback_service, ref, "SENTINEL-purge")
    assert await _event_count(engine) == 3

    result = await subjects.purge_subject(ref, confirmation=ref.subject_id.root)
    assert result.purged is True
    assert await _event_count(engine) == 0

    async with engine.connect() as conn:
        audits = (
            (await conn.execute(select(PurgeAuditLogRow.metadata_json))).scalars().all()
        )
    assert len(audits) == 1
    assert "SENTINEL-purge" not in json.dumps(audits[0])

    with pytest.raises(SubjectNotFoundError):
        await subjects.export_subject(ref)
    await engine.dispose()


@pytest.mark.asyncio
async def test_export_does_not_mix_across_subjects(tmp_path: Path) -> None:
    engine, trace_service, feedback_service, subjects = await _setup(tmp_path)
    ref_a = _ref("a", tenant="tenant-a")
    ref_b = _ref("b", tenant="tenant-b")
    await _record_all(trace_service, feedback_service, ref_a, "AAA")
    await _record_all(trace_service, feedback_service, ref_b, "BBB")

    exp_a = await subjects.export_subject(ref_a)
    ids_a = {e.id for e in exp_a.events}
    exp_b = await subjects.export_subject(ref_b)
    ids_b = {e.id for e in exp_b.events}

    assert ids_a.isdisjoint(ids_b)
    dumped_b = _dump_tokens(exp_b)
    assert "AAA" not in dumped_b
    assert "BBB" in dumped_b
    await engine.dispose()


def _dump_tokens(export: SubjectExport) -> str:
    return "".join(
        str(event.properties.get("target_id", ""))
        + str(event.properties.get("decision_id", ""))
        for event in export.events
    )


async def _event_count(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(await conn.scalar(select(func.count()).select_from(EventRow)) or 0)
