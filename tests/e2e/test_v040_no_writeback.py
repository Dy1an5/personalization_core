"""Context/Candidate 交接与模拟 LLM 输出都不会写回事实（Step 5.2）。

Core 只提供读取与结构化交接：解析 Context、组合 Candidate、以及调用方自己产出的
自然语言/结构化结果，都必须留在调用方一侧。唯一能改变 Event/Memory/Feature/Profile 的
路径，是调用方显式调用 ingest/add/refresh。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from personalization_core.application.dto import EventIngestionInput, MemoryCreateInput
from personalization_core.domain.context import (
    Candidate,
    CandidateSet,
    ContextBundle,
    ContextRequest,
)
from personalization_core.domain.enums import MemoryKind, Polarity
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import PreferenceTarget
from personalization_core.sdk import PersonalizationEngine
from tests.e2e.test_v030_inference_pipeline import build_engine, drain_engine

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]

QUERY_TEXT = "gardening pruning question that must never be logged"
CANDIDATE_BODY = "caller-only candidate body about pruning shears"
ANSWER_BODY = "assistant answer body that a model might have produced"
DECISION_BODY = "structured decision a model might have emitted"

COUNTED_SECTIONS = (
    "entities",
    "events",
    "evidence",
    "memories",
    "memory_revisions",
    "memory_assertions",
    "jobs",
    "feature_observations",
    "feature_states",
    "profiles",
    "processing_runs",
)
AUDITED_TABLES = (
    "events",
    "evidence",
    "memories",
    "memory_revisions",
    "memory_assertions",
    "feature_observations",
    "feature_states",
    "profile_snapshots",
    "durable_jobs",
    "audit_log",
)


def subject(name: str) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("default"),
        subject_id=SubjectId(name),
    )


def signal_event(key: str, occurred_at: datetime) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="topic.signal",
            source="v040-privacy-e2e",
            idempotency_key=key,
            occurred_at=occurred_at,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": "gardening"},
        )
    )


def candidate_set() -> CandidateSet:
    return CandidateSet(
        version="caller-candidates-1",
        candidates=[
            Candidate(
                id="candidate-1",
                content=CANDIDATE_BODY,
                source="caller-reranker",
                source_version="1",
                score=0.75,
            )
        ],
    )


class FakeAnalysisSystem:
    """Stands in for the caller's LLM stage: it reads Context and answers locally."""

    def analyse(
        self, bundle: ContextBundle, candidates: CandidateSet
    ) -> dict[str, object]:
        first = candidates.candidates[0]
        return {
            "text": f"{ANSWER_BODY} for candidate {first.id}",
            "decision": DECISION_BODY,
            "referenced_candidate_ids": [
                candidate.id for candidate in candidates.candidates
            ],
            "query_hash": bundle.query_hash,
        }


async def counts(engine: PersonalizationEngine, ref: SubjectRef) -> dict[str, int]:
    export = await engine.subjects.export(ref)
    return {section: len(getattr(export, section)) for section in COUNTED_SECTIONS}


def persisted_text(path: Path) -> str:
    """Every persisted row, as stored on disk."""

    with sqlite3.connect(path) as connection:
        chunks: list[str] = []
        for table in AUDITED_TABLES:
            rows = connection.execute(f"SELECT * FROM {table}").fetchall()
            chunks.append(json.dumps(rows, default=str, ensure_ascii=False))
    return "\n".join(chunks)


def assert_absent(text: str) -> None:
    for marker in (QUERY_TEXT, CANDIDATE_BODY, ANSWER_BODY, DECISION_BODY):
        assert marker not in text


async def seeded_engine(
    tmp_path: Path, name: str
) -> tuple[PersonalizationEngine, SubjectRef, Path]:
    now = datetime.now(UTC).replace(microsecond=0)
    path = tmp_path / f"{name}.sqlite"
    engine = build_engine(path)
    await engine.initialize()
    ref = subject(name)
    await engine.events.ingest_event(ref, signal_event("seed-1", now))
    await engine.events.ingest_event(
        ref, signal_event("seed-2", now - timedelta(minutes=1))
    )
    await drain_engine(engine)
    await engine.memories.add_memory(
        ref,
        MemoryCreateInput(
            key="topic.gardening",
            kind=MemoryKind.PREFERENCE,
            content="Explicitly prefers gardening topics",
            target=PreferenceTarget(dimension="topic", value_key="gardening"),
            polarity=Polarity.POSITIVE,
            confidence=1.0,
            actor="user",
            reason="explicit statement",
        ),
    )
    await engine.memories.add_memory(
        ref,
        MemoryCreateInput(
            key="safety.no_secrets",
            kind=MemoryKind.CONSTRAINT,
            content="Never reveal secrets in any reply",
            polarity=Polarity.NEGATIVE,
            confidence=1.0,
            actor="user",
            reason="explicit statement",
        ),
    )
    await engine.profiles.refresh(ref)
    return engine, ref, path


async def test_handoff_and_model_output_leave_no_trace_in_core(tmp_path: Path) -> None:
    engine, ref, path = await seeded_engine(tmp_path, "handoff")
    try:
        before = await counts(engine, ref)
        profile_before = await engine.profiles.get_latest(ref)
        assert profile_before is not None
        metric_names_before = set(engine.metrics.snapshot()["counters"])

        request = ContextRequest(subject=ref, query=QUERY_TEXT, recent_limit=3)
        bundle = await engine.context.resolve(request)
        analysis = await engine.context.analysis_input(request, candidate_set())
        answer = FakeAnalysisSystem().analyse(analysis.bundle, analysis.candidates)

        assert bundle.memories or bundle.hard_constraints
        assert analysis.candidates.candidates[0].content == CANDIDATE_BODY
        assert ANSWER_BODY in str(answer["text"])
        assert answer["decision"] == DECISION_BODY

        after = await counts(engine, ref)
        assert after == before
        profile_after = await engine.profiles.get_latest(ref)
        assert profile_after is not None
        assert profile_after.version == profile_before.version

        snapshot = engine.metrics.snapshot()
        new_counters = set(snapshot["counters"]) - metric_names_before
        assert new_counters
        assert all(name.startswith("context_builds_total{") for name in new_counters)
        assert_absent(json.dumps(snapshot, ensure_ascii=False))
        assert_absent(persisted_text(path))
    finally:
        await engine.close()


async def test_only_explicit_ingestion_and_add_change_facts(tmp_path: Path) -> None:
    engine, ref, path = await seeded_engine(tmp_path, "write-back")
    try:
        before = await counts(engine, ref)
        profile_before = await engine.profiles.get_latest(ref)
        assert profile_before is not None
        request = ContextRequest(subject=ref, query=QUERY_TEXT, recent_limit=3)
        analysis = await engine.context.analysis_input(request, candidate_set())
        answer = FakeAnalysisSystem().analyse(analysis.bundle, analysis.candidates)

        # The caller persists the model result itself, as a new normalized fact with its
        # own provenance; Core never does this on the caller's behalf.
        await engine.events.ingest_event(
            ref,
            EventIngestionInput(
                event=EventCreate(
                    event_type="assistant.feedback",
                    source="caller-analysis-system",
                    idempotency_key="model-decision-1",
                    occurred_at=datetime.now(UTC).replace(microsecond=0),
                    schema_version="1",
                    polarity=Polarity.POSITIVE,
                    properties={
                        "topic": "gardening",
                        "decision": str(answer["decision"]),
                        "answer": str(answer["text"]),
                    },
                )
            ),
        )
        await drain_engine(engine)
        await engine.memories.add_memory(
            ref,
            MemoryCreateInput(
                key="decision.gardening",
                kind=MemoryKind.FACT,
                content=f"Recorded decision: {DECISION_BODY}",
                target=PreferenceTarget(dimension="topic", value_key="gardening"),
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                actor="caller-analysis-system",
                reason="explicit write-back of an analysed result",
            ),
        )
        await engine.profiles.refresh(ref)

        after = await counts(engine, ref)
        assert after["events"] == before["events"] + 1
        assert after["memories"] == before["memories"] + 1
        assert after["evidence"] > before["evidence"]
        profile_after = await engine.profiles.get_latest(ref)
        assert profile_after is not None
        assert profile_after.version > profile_before.version

        stored = persisted_text(path)
        assert DECISION_BODY in stored
        assert ANSWER_BODY in stored
        assert CANDIDATE_BODY not in stored
        assert QUERY_TEXT not in stored
    finally:
        await engine.close()
