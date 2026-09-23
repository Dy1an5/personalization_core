"""v0.5 完整反馈闭环端到端验证（Step 5.5）。

单 Subject 固定时间线跑通一条完整数据流并逐段核验边界：
Event 事实 → Feature → Profile → ContextBundle → 调用方 context/provider trace
（含可解释的 error/skip）→ 用户 feedback：shown/accepted 仅计数，explicit correction
经 Step 1.6 生成 Event-backed Evidence + 显式 Memory → 再次 Profile/Context 重建体现
纠正 → 确定性非破坏重放 → 授权线上反馈汇总 → export → purge。全程确认报告/汇总不含
正文、replay 与 eval 只见授权 scope、feedback 不当作标签改写画像。跨租户/跨 namespace
的系统性隔离见 ``tests/integration/sqlite/test_v050_privacy_matrix.py``。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from personalization_core.application.dto import (
    EventIngestionInput,
    ProfileRefreshOptions,
)
from personalization_core.application.feedback_projection_service import (
    FeedbackProjectionService,
)
from personalization_core.application.replay_service import ReplayService
from personalization_core.domain.context import ContextRequest
from personalization_core.domain.enums import (
    FeedbackAssertion,
    FeedbackKind,
    Polarity,
    TraceStatus,
)
from personalization_core.domain.errors import (
    InvalidArgumentError,
    SubjectNotFoundError,
)
from personalization_core.domain.events import EventCreate
from personalization_core.domain.feedback import FeedbackChange, FeedbackEventPayload
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.replay import ReplayRequest
from personalization_core.domain.traces import (
    ContextUsageTrace,
    ProviderExecutionTrace,
)
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.sdk import PersonalizationEngine
from tests.e2e.test_v030_inference_pipeline import (
    E2E_PIPELINE,
    TopicExtractor,
    build_engine,
    drain_engine,
)
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]

HEX = "a" * 64
CTX_POLICY = "context-policy-2.0"


def _subject(name: str, tenant: str = "tenant-a") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace("default"),
        subject_id=SubjectId(name),
    )


def _replay_registry() -> FeatureExtractorRegistry:
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor())
    return registry


def _replay_service(engine: PersonalizationEngine) -> ReplayService:
    return ReplayService(
        engine.uow_factory,
        engine.clock,
        _replay_registry(),
        replay_store_factory=InMemoryUnitOfWorkFactory,
        pipeline=E2E_PIPELINE,
    )


def _signal(
    key: str, occurred_at: datetime, *, topic: str = "python"
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="topic.signal",
            source="v050-e2e",
            idempotency_key=key,
            occurred_at=occurred_at,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": topic},
        )
    )


def _replay_request(as_of: datetime, **overrides: Any) -> ReplayRequest:
    base: dict[str, Any] = {
        "pipeline_name": E2E_PIPELINE.name,
        "pipeline_version": E2E_PIPELINE.version,
        "context_policy_version": CTX_POLICY,
        "as_of": as_of,
        "context_request": ContextRequest(subject=_subject("loop"), as_of=as_of),
    }
    base.update(overrides)
    return ReplayRequest(**base)


async def test_closed_loop_correction_reaches_replay_eval_export_purge(
    tmp_path: Path,
) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    as_of = now + timedelta(hours=1)
    engine = build_engine(tmp_path / "loop.sqlite")
    await engine.initialize()
    try:
        ref = _subject("loop")
        # 1) Raw behavioral facts -> Feature -> Profile -> Context (no explicit yet).
        for index in range(3):
            await engine.events.ingest_event(
                ref, _signal(f"signal-{index}", now - timedelta(minutes=index))
            )
        await drain_engine(engine)
        await engine.profiles.refresh(ref, ProfileRefreshOptions(as_of=as_of))
        base_bundle = await engine.context.resolve(
            ContextRequest(subject=ref, as_of=as_of)
        )
        assert "horror" not in {
            item.value_key for item in base_bundle.explicit_preferences
        }

        # 2) Caller traces: one context trace, one provider error (explainable) + skip.
        ctx = ContextUsageTrace(
            trace_id=str(uuid4()),
            context_algorithm_version="context-resolver-2.0",
            context_policy_version=CTX_POLICY,
            as_of=as_of,
            bundle_digest=HEX,
            occurred_at=now,
        )
        ctx_record = await engine.traces.record_context_trace(ref, ctx)
        await engine.traces.record_provider_trace(
            ref,
            ProviderExecutionTrace(
                trace_id=str(uuid4()),
                context_trace_id=ctx.trace_id,
                provider_name="reranker-a",
                provider_version="1.0",
                input_contract_version="context-usage-trace-1.0",
                status=TraceStatus.ERROR,
                error_code="provider_unavailable",
                occurred_at=now,
            ),
        )
        await engine.traces.record_provider_trace(
            ref,
            ProviderExecutionTrace(
                trace_id=str(uuid4()),
                context_trace_id=ctx.trace_id,
                provider_name="reranker-a",
                provider_version="1.0",
                input_contract_version="context-usage-trace-1.0",
                status=TraceStatus.SKIPPED,
                occurred_at=now,
            ),
        )
        provider_traces = await engine.traces.list_provider_traces(ref)
        assert sorted(t.status.value for t in provider_traces) == ["error", "skipped"]
        errored = next(t for t in provider_traces if t.status is TraceStatus.ERROR)
        assert errored.error_code == "provider_unavailable"

        # 3) User feedback: shown + accepted are facts only (never explicit Memory).
        await engine.feedback.record_feedback(
            ref,
            FeedbackEventPayload(
                feedback_kind=FeedbackKind.SHOWN,
                source="app-ui",
                idempotency_key="shown-1",
                occurred_at=now,
            ),
        )
        await engine.feedback.record_feedback(
            ref,
            FeedbackEventPayload(
                feedback_kind=FeedbackKind.ACCEPTED,
                source="app-ui",
                idempotency_key="accept-1",
                trace_id=str(ctx_record.event.id),
                occurred_at=now,
            ),
        )

        # 4) An explicit correction projects to Event-backed Evidence + explicit Memory.
        projection = FeedbackProjectionService(
            engine.feedback_service, engine.memory_service
        )
        correction = FeedbackEventPayload(
            feedback_kind=FeedbackKind.CORRECTED,
            source="app-ui",
            idempotency_key="correct-1",
            trace_id=str(ctx_record.event.id),
            change=FeedbackChange(
                slot_dimension="topic",
                slot_value_key="horror",
                assertion=FeedbackAssertion.AFFIRM,
                value=True,
                polarity=Polarity.POSITIVE,
            ),
            occurred_at=now,
        )
        projected = await projection.record(ref, correction)
        assert projected.projected is True
        assert projected.memory is not None
        assert projected.memory.target is not None
        assert projected.memory.target.value_key == "horror"

        # Shown/accepted never created Memory; only the correction did.
        memory_keys = {memory.key for memory in (await engine.memories.list(ref)).items}
        assert "explicit:topic:horror" in memory_keys

        # 5) The correction influences a LATER Profile/Context rebuild.
        await engine.profiles.refresh(
            ref, ProfileRefreshOptions(as_of=as_of, force_new_snapshot=True)
        )
        after_bundle = await engine.context.resolve(
            ContextRequest(subject=ref, as_of=as_of)
        )
        assert "horror" in {
            item.value_key for item in after_bundle.explicit_preferences
        }

        # 6) Deterministic, non-destructive replay at the pinned versions.
        replay_service = _replay_service(engine)
        profile_before = await engine.profiles.get_latest(ref)
        assert profile_before is not None
        report = await replay_service.replay(ref, _replay_request(as_of))
        second = await replay_service.replay(ref, _replay_request(as_of))
        assert report.replayable is True
        assert report.event_count >= 3
        assert report.input_digest == second.input_digest
        assert report.feature_digest == second.feature_digest
        assert report.profile_digest == second.profile_digest
        # Dry-run never mutates persisted derived state.
        profile_after = await engine.profiles.get_latest(ref)
        assert profile_after is not None
        assert profile_after.version == profile_before.version

        # 7) Scoped online feedback summary sees this subject's facts only.
        summary = await engine.feedback.feedback_summary(
            ref,
            window_start=now - timedelta(hours=1),
            window_end=now + timedelta(hours=1),
        )
        assert summary.counts["shown"] == 1
        assert summary.counts["accepted"] == 1
        assert summary.counts["corrected"] == 1

        # 8) Replay report + online summary carry no free-text body/slot names.
        report_dump = json.dumps(report.to_properties())
        assert "horror" not in report_dump
        summary_dump = json.dumps(
            {
                "counts": summary.counts,
                "shown": summary.shown,
                "rates": {
                    "acceptance": summary.acceptance_rate,
                    "correct": summary.correct_rate,
                },
            }
        )
        assert "horror" not in summary_dump

        # 9) export includes the feedback + trace facts; purge removes them entirely.
        export = await engine.subjects.export(ref)
        exported_types = {event.event_type for event in export.events}
        assert {
            "feedback.recorded",
            "trace.context_usage",
            "trace.provider_execution",
        } <= exported_types
        assert export.evidence  # correction -> Event-backed Evidence is exported

        token = await engine.subjects.issue_purge_token(ref)
        purged = await engine.subjects.purge(ref, token.token)
        assert purged.purged is True

        with pytest.raises(SubjectNotFoundError):
            await engine.feedback.feedback_summary(
                ref,
                window_start=now - timedelta(hours=1),
                window_end=now + timedelta(hours=1),
            )
        with pytest.raises(SubjectNotFoundError):
            await engine.memories.list(ref)
        with pytest.raises(SubjectNotFoundError):
            await engine.subjects.export(ref)
    finally:
        await engine.close()


async def test_feedback_and_trace_reads_are_bounded_to_their_subject(
    tmp_path: Path,
) -> None:
    """A second subject's replay/eval/trace reads never see the first subject's data."""
    now = datetime.now(UTC).replace(microsecond=0)
    as_of = now + timedelta(hours=1)
    engine = build_engine(tmp_path / "bounded.sqlite")
    await engine.initialize()
    try:
        owner = _subject("owner")
        other = _subject("other")
        await engine.events.ingest_event(owner, _signal("own-1", now))
        ctx = ContextUsageTrace(
            trace_id=str(uuid4()),
            context_algorithm_version="context-resolver-2.0",
            context_policy_version=CTX_POLICY,
            as_of=as_of,
            bundle_digest=HEX,
            occurred_at=now,
        )
        ctx_record = await engine.traces.record_context_trace(owner, ctx)
        await engine.feedback.record_feedback(
            owner,
            FeedbackEventPayload(
                feedback_kind=FeedbackKind.ACCEPTED,
                source="app-ui",
                idempotency_key="own-acc",
                occurred_at=now,
            ),
        )

        owner_summary = await engine.feedback.feedback_summary(
            owner,
            window_start=now - timedelta(hours=1),
            window_end=now + timedelta(hours=1),
        )
        assert owner_summary.counts["accepted"] == 1
        assert len(await engine.traces.list_context_traces(owner)) == 1

        # other subject exists but has no feedback/trace of its own.
        await engine.events.ingest_event(other, _signal("oth-1", now, topic="rust"))
        other_summary = await engine.feedback.feedback_summary(
            other,
            window_start=now - timedelta(hours=1),
            window_end=now + timedelta(hours=1),
        )
        assert other_summary.counts["accepted"] == 0
        assert await engine.traces.list_context_traces(other) == []
        # owner's trace event id is invisible to `other`: rejected like a missing id.
        with pytest.raises(InvalidArgumentError):
            await engine.feedback.record_feedback(
                other,
                FeedbackEventPayload(
                    feedback_kind=FeedbackKind.ACCEPTED,
                    source="app-ui",
                    idempotency_key="steal",
                    trace_id=str(ctx_record.event.id),
                    occurred_at=now,
                ),
            )
    finally:
        await engine.close()
