"""SQLite integration: traces persist through the existing Event store (Step 1.4)."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from personalization_core.application.event_service import EventService
from personalization_core.application.feedback_service import FeedbackService
from personalization_core.application.subject_service import SubjectService
from personalization_core.application.trace_service import TraceService
from personalization_core.domain.enums import FeedbackKind, TraceStatus
from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.feedback import FeedbackEventPayload
from personalization_core.domain.traces import ContextUsageTrace, ProviderExecutionTrace
from personalization_core.infrastructure.persistence.database import (
    create_session_factory,
    create_sqlite_engine,
    initialize_sqlite_engine,
)
from personalization_core.infrastructure.persistence.sqlalchemy_models import Base
from personalization_core.infrastructure.persistence.sqlalchemy_uow import (
    SQLAlchemyUnitOfWorkFactory,
)
from tests.contract.repositories.suite import subject_ref
from tests.fixtures.fakes import FakeClock

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64


async def _factory(db_path: Path, *, create: bool) -> SQLAlchemyUnitOfWorkFactory:
    engine = create_sqlite_engine(db_path)
    await initialize_sqlite_engine(engine, enable_wal=True)
    if create:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
    return SQLAlchemyUnitOfWorkFactory(create_session_factory(engine))


def _services(
    factory: SQLAlchemyUnitOfWorkFactory,
) -> tuple[TraceService, FeedbackService, EventService]:
    clock = FakeClock(NOW)
    events = EventService(factory, clock, SubjectService(factory, clock))
    return (
        TraceService(factory, clock, events),
        FeedbackService(factory, clock, events),
        events,
    )


def _ctx() -> ContextUsageTrace:
    return ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=NOW,
        memory_ids=[str(uuid4())],
        bundle_digest=HEX,
        occurred_at=NOW,
    )


def _prov(context_trace_id: str) -> ProviderExecutionTrace:
    return ProviderExecutionTrace(
        trace_id=str(uuid4()),
        context_trace_id=context_trace_id,
        provider_name="example-ranker",
        provider_version="1.0",
        input_contract_version="context-usage-trace-1.0",
        status=TraceStatus.OK,
        result_digest=HEX,
        occurred_at=NOW,
    )


@pytest.mark.asyncio
async def test_traces_survive_reopen_and_are_scope_isolated(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "core.sqlite"
    ref = subject_ref("trace-sqlite")
    foreign = subject_ref("trace-sqlite", tenant="other-tenant")

    trace_service, _, _ = _services(await _factory(db_path, create=True))
    ctx = _ctx()
    recorded = await trace_service.record_context_trace(ref, ctx)
    await trace_service.record_provider_trace(ref, _prov(ctx.trace_id))

    # Simulate a process restart: a fresh engine over the same file, no create_all.
    reopened_service, _, _ = _services(await _factory(db_path, create=False))
    fetched = await reopened_service.get_trace(ref, recorded.event.id)
    assert isinstance(fetched, ContextUsageTrace)
    assert fetched.trace_id == ctx.trace_id

    assert len(await reopened_service.list_provider_traces(ref)) == 1
    assert await reopened_service.list_context_traces(foreign) == []


@pytest.mark.asyncio
async def test_feedback_referencing_persisted_trace_scope(tmp_path: Path) -> None:
    db_path = tmp_path / "core.sqlite"
    ref = subject_ref("fb-scope")
    other = subject_ref("fb-scope", tenant="other-tenant")

    trace_service, feedback_service, _ = _services(await _factory(db_path, create=True))
    recorded = await trace_service.record_context_trace(ref, _ctx())
    trace_event_id = str(recorded.event.id)

    payload = FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key="fb-1",
        trace_id=trace_event_id,
        occurred_at=NOW,
    )
    result = await feedback_service.record(ref, payload)
    assert result.status.value == "created"

    # A different subject cannot bind the same trace reference.
    cross = FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key="fb-2",
        trace_id=trace_event_id,
        occurred_at=NOW,
    )
    with pytest.raises(InvalidArgumentError):
        await feedback_service.record(other, cross)
