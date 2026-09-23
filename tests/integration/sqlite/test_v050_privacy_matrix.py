"""v0.5 跨租户 / 跨 namespace 隐私矩阵（Step 5.5）。

在单个真实 SQLite store 上铺设四个互不相同 scope 的 Subject
（tenant-a/default、tenant-a/other-ns、tenant-a/default 第二主体、tenant-b/default），
每个都跑一遍 signal → context trace → provider trace → accepted/corrected feedback →
显式 Memory。系统核验每条读路径只见授权 scope：online 汇总、context 解析、确定性重放、
export、purge、以及跨 scope trace 引用的“与缺失不可区分”（不泄露存在性）；并确认所有
报告/汇总/审计均不含正文 sentinel。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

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
from personalization_core.infrastructure.persistence.sqlalchemy_models import EventRow
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.sdk import PersonalizationEngine
from tests.e2e.test_v030_inference_pipeline import (
    E2E_PIPELINE,
    TopicExtractor,
    build_engine,
    drain_engine,
)
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

HEX = "a" * 64
CTX_POLICY = "context-policy-2.0"
NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


def _ref(name: str, tenant: str, namespace: str) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace(namespace),
        subject_id=SubjectId(name),
    )


# Four distinct scopes; sentinels are unique per subject so any leak is visible.
SCOPES: list[tuple[str, str, str]] = [
    ("alpha", "tenant-a", "default"),
    ("beta", "tenant-a", "default"),
    ("gamma", "tenant-a", "other-ns"),
    ("delta", "tenant-b", "default"),
]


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


async def _seed(engine: PersonalizationEngine, ref: SubjectRef) -> str:
    """Write one full fact chain for a scope; return its unique sentinel id."""
    sentinel = f"SENTINEL-{ref.subject_id.root}"
    await engine.events.ingest_event(
        ref,
        EventIngestionInput(
            event=EventCreate(
                event_type="topic.signal",
                source="matrix",
                idempotency_key=f"{sentinel}-signal",
                occurred_at=NOW,
                schema_version="1",
                polarity=Polarity.POSITIVE,
                properties={"topic": sentinel},
            )
        ),
    )
    ctx = ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version=CTX_POLICY,
        as_of=NOW,
        bundle_digest=HEX,
        occurred_at=NOW,
    )
    ctx_record = await engine.traces.record_context_trace(ref, ctx)
    await engine.traces.record_provider_trace(
        ref,
        ProviderExecutionTrace(
            trace_id=str(uuid4()),
            context_trace_id=ctx.trace_id,
            provider_name="reranker",
            provider_version="1.0",
            input_contract_version="context-usage-trace-1.0",
            status=TraceStatus.OK,
            decision_id=sentinel,
            result_digest=HEX,
            occurred_at=NOW,
        ),
    )
    await engine.feedback.record_feedback(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.ACCEPTED,
            source="app-ui",
            idempotency_key=f"{sentinel}-accept",
            occurred_at=NOW,
        ),
    )
    projection = FeedbackProjectionService(
        engine.feedback_service, engine.memory_service
    )
    await projection.record(
        ref,
        FeedbackEventPayload(
            feedback_kind=FeedbackKind.CORRECTED,
            source="app-ui",
            idempotency_key=f"{sentinel}-correct",
            target_type="decision",
            target_id=sentinel,
            change=FeedbackChange(
                slot_dimension="topic",
                slot_value_key=f"corrected-{ref.subject_id.root}",
                assertion=FeedbackAssertion.AFFIRM,
                value=True,
                polarity=Polarity.POSITIVE,
            ),
            occurred_at=NOW,
        ),
    )
    return str(ctx_record.event.id)


@pytest.mark.asyncio
async def test_every_read_path_is_limited_to_its_own_scope(tmp_path: Path) -> None:
    engine = build_engine(tmp_path / "matrix.sqlite")
    await engine.initialize()
    try:
        refs = [_ref(name, tenant, ns) for name, tenant, ns in SCOPES]
        trace_ids = {ref.subject_id.root: await _seed(engine, ref) for ref in refs}
        for ref in refs:
            await drain_engine(engine)
            await engine.profiles.refresh(ref, ProfileRefreshOptions(as_of=NOW))

        window = (NOW - timedelta(hours=1), NOW + timedelta(hours=1))

        # online summary: each scope sees only its own one accepted + one corrected.
        for ref in refs:
            summary = await engine.feedback.feedback_summary(
                ref, window_start=window[0], window_end=window[1]
            )
            assert summary.counts["accepted"] == 1
            assert summary.counts["corrected"] == 1
            assert summary.counts["rejected"] == 0

        # context: every derived hit belongs to the requested scope only.
        for ref in refs:
            bundle = await engine.context.resolve(ContextRequest(subject=ref))
            memory_keys = {hit.memory.key for hit in bundle.memories}
            assert f"explicit:topic:corrected-{ref.subject_id.root}" in memory_keys
            assert all(hit.memory.subject == ref for hit in bundle.memories)
            assert all(state.subject == ref for state in bundle.recent_interests)

        # replay: the isolated copy holds exactly this scope's 5 events, never 20.
        replay = _replay_service(engine)
        digests: set[str] = set()
        for ref in refs:
            report = await replay.replay(
                ref,
                ReplayRequest(
                    pipeline_name=E2E_PIPELINE.name,
                    pipeline_version=E2E_PIPELINE.version,
                    context_policy_version=CTX_POLICY,
                    as_of=NOW,
                ),
            )
            assert report.subject == ref
            assert report.event_count == 5
            assert report.replayable is True
            digests.add(report.input_digest)
        assert len(digests) == len(refs)
        # A replay report never carries caller body/sentinel text.
        one = await replay.replay(
            refs[0],
            ReplayRequest(
                pipeline_name=E2E_PIPELINE.name,
                pipeline_version=E2E_PIPELINE.version,
                context_policy_version=CTX_POLICY,
                as_of=NOW,
            ),
        )
        assert "SENTINEL" not in json.dumps(one.to_properties())

        # export: disjoint event-id sets and no cross-scope sentinel text.
        exports = {
            ref.subject_id.root: await engine.subjects.export(ref) for ref in refs
        }
        id_sets = {
            key: {event.id for event in exp.events} for key, exp in exports.items()
        }
        keys = list(id_sets)
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                assert id_sets[keys[i]].isdisjoint(id_sets[keys[j]])
        for key, exp in exports.items():
            text = json.dumps(
                [event.properties for event in exp.events], ensure_ascii=False
            )
            for other in ("alpha", "beta", "gamma", "delta"):
                if other != key:
                    assert f"SENTINEL-{other}" not in text
            assert f"SENTINEL-{key}" in text

        # cross-scope trace reference is indistinguishable from a missing one.
        victim = refs[0]
        stolen = trace_ids["alpha"]
        missing = str(uuid4())
        for ref in refs[1:]:
            for bad_trace in (stolen, missing):
                with pytest.raises(InvalidArgumentError) as raised:
                    await engine.feedback.record_feedback(
                        ref,
                        FeedbackEventPayload(
                            feedback_kind=FeedbackKind.SKIPPED,
                            source="app-ui",
                            idempotency_key=f"probe-{ref.subject_id.root}-{bad_trace[:6]}",
                            trace_id=bad_trace,
                            occurred_at=NOW,
                        ),
                    )
                assert "trace reference is not available" in str(raised.value)
        # victim still owns its trace (nothing was mutated by the probes).
        assert len(await engine.traces.list_context_traces(victim)) == 1
    finally:
        await engine.close()


@pytest.mark.asyncio
async def test_purge_is_scope_bounded_and_leaves_bodyless_audit(
    tmp_path: Path,
) -> None:
    engine = build_engine(tmp_path / "matrix-purge.sqlite")
    await engine.initialize()
    try:
        refs = [_ref(name, tenant, ns) for name, tenant, ns in SCOPES]
        for ref in refs:
            await _seed(engine, ref)
        await drain_engine(engine)

        target = refs[0]
        token = await engine.subjects.issue_purge_token(target)
        purged = await engine.subjects.purge(target, token.token)
        assert purged.purged is True

        # purged subject: every read path now reports "not found".
        with pytest.raises(SubjectNotFoundError):
            await engine.subjects.export(target)
        with pytest.raises(SubjectNotFoundError):
            await engine.feedback.feedback_summary(
                target,
                window_start=NOW - timedelta(hours=1),
                window_end=NOW + timedelta(hours=1),
            )
        with pytest.raises(SubjectNotFoundError):
            await engine.memories.list(target)

        # the other three scopes are completely intact.
        for ref in refs[1:]:
            summary = await engine.feedback.feedback_summary(
                ref,
                window_start=NOW - timedelta(hours=1),
                window_end=NOW + timedelta(hours=1),
            )
            assert summary.counts["accepted"] == 1
            assert len(await engine.traces.list_context_traces(ref)) == 1
            assert (await engine.subjects.export(ref)).events

        # 15 events remain for the three untouched scopes (5 each).
        remaining = await _event_count(engine.database_engine)
        assert remaining == 15
        assert "SENTINEL-alpha" not in await _purge_audit_text(engine.database_engine)
    finally:
        await engine.close()


async def _event_count(engine: AsyncEngine | None) -> int:
    assert engine is not None
    async with engine.connect() as conn:
        return int(await conn.scalar(select(func.count()).select_from(EventRow)) or 0)


async def _purge_audit_text(engine: AsyncEngine | None) -> str:
    assert engine is not None
    from personalization_core.infrastructure.persistence.sqlalchemy_models import (
        PurgeAuditLogRow,
    )

    async with engine.connect() as conn:
        rows = (
            (await conn.execute(select(PurgeAuditLogRow.metadata_json))).scalars().all()
        )
    return json.dumps([dict(r) for r in rows], ensure_ascii=False, default=str)
