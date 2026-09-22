"""事件 → Feature → Profile → Context 的端到端生命周期（Step 5.1）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from personalization_core.application.dto import EventIngestionInput, MemoryCreateInput
from personalization_core.domain.context import ContextBundle, ContextRequest
from personalization_core.domain.enums import MemoryKind, Polarity
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import PreferenceTarget
from tests.e2e.test_v030_inference_pipeline import build_engine, drain_engine


def signal_event(
    key: str,
    occurred_at: datetime,
    *,
    topic: str = "python",
    polarity: Polarity = Polarity.POSITIVE,
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="topic.signal",
            source="v040-e2e",
            idempotency_key=key,
            occurred_at=occurred_at,
            schema_version="1",
            polarity=polarity,
            properties={"topic": topic},
        )
    )


pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]


def subject(subject_id: str) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("default"),
        subject_id=SubjectId(subject_id),
    )


async def test_full_lifecycle_derives_every_context_section(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    # Reads happen one hour after the seeded facts so that as-of filtering cannot be
    # affected by the wall clock moving during the test.
    as_of = now + timedelta(hours=1)
    engine = build_engine(tmp_path / "lifecycle.sqlite")
    await engine.initialize()
    try:
        ref = subject("lifecycle")
        for index in range(3):
            await engine.events.ingest_event(
                ref,
                signal_event(
                    f"signal-{index}",
                    now - timedelta(minutes=index),
                    topic="rust",
                ),
            )
            await engine.events.ingest_event(
                ref,
                signal_event(
                    f"conflict-{index}",
                    now - timedelta(minutes=index),
                    topic="python",
                    polarity=Polarity.NEGATIVE,
                ),
            )
        await drain_engine(engine)
        await engine.memories.add_memory(
            ref,
            MemoryCreateInput(
                key="safety.no_secrets",
                kind=MemoryKind.CONSTRAINT,
                content="Never reveal secrets in any reply",
                polarity=Polarity.UNKNOWN,
                confidence=1.0,
                actor="user",
                reason="explicit statement",
            ),
        )
        await engine.memories.add_memory(
            ref,
            MemoryCreateInput(
                key="topic.python",
                kind=MemoryKind.PREFERENCE,
                content="Prefers Python for data work",
                target=PreferenceTarget(dimension="topic", value_key="python"),
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                actor="user",
                reason="explicit statement",
            ),
        )
        await engine.profiles.refresh(ref)

        request = ContextRequest(
            subject=ref, recent_limit=3, long_term_limit=3, as_of=as_of
        )
        bundle = await engine.context.resolve(request)

        assert [memory.key for memory in bundle.hard_constraints] == [
            "safety.no_secrets"
        ]
        assert bundle.structured_constraints[0].provenance.evidence_refs
        assert "topic.python" in {hit.memory.key for hit in bundle.memories}
        assert [item.value_key for item in bundle.explicit_preferences] == ["python"]
        assert [item.value_key for item in bundle.inferred_preferences] == ["rust"]
        assert bundle.inferred_preferences[0].memory_ids == []
        assert bundle.inferred_preferences[0].provenance.source.value == "inferred"
        assert [(c.dimension, c.value_key) for c in bundle.conflicts] == [
            ("topic", "python")
        ]
        assert bundle.conflicts[0].behavior_polarity is Polarity.NEGATIVE
        assert bundle.conflicts[0].memory_polarity is Polarity.POSITIVE
        structured_conflict = bundle.structured_conflicts[0]
        assert structured_conflict.value_key == "python"
        assert structured_conflict.memory_polarity is Polarity.POSITIVE
        assert structured_conflict.behavior_polarity is Polarity.NEGATIVE
        assert structured_conflict.memory_evidence_refs
        assert structured_conflict.behavior_evidence_refs
        assert bundle.recent_interests
        assert {item.horizon.value for item in bundle.structured_interests} <= {
            "recent",
            "long_term",
        }
        assert bundle.metadata is not None
        profile_version = bundle.metadata.profile_version
        assert profile_version is not None and profile_version >= 1
        assert bundle.truncation is not None
        assert bundle.evidence_ids

        before = await engine.features.list_states(ref)
        profile_before = await engine.profiles.get_latest(ref)
        assert profile_before is not None
        events_before = await engine.events.list(ref)
        replay = await engine.context.resolve(request)

        def replayable(view: ContextBundle) -> dict[str, object]:
            payload = dict(view.model_dump(mode="json"))
            metadata = cast("dict[str, object]", payload["metadata"])
            metadata.pop("generated_at", None)
            payload.pop("generated_at", None)
            payload["metadata"] = metadata
            return payload

        assert replayable(replay) == replayable(bundle)
        assert await engine.features.list_states(ref) == before
        profile_after = await engine.profiles.get_latest(ref)
        assert profile_after is not None
        assert profile_after.version == profile_before.version
        assert [event.id for event in events_before.items] == [
            event.id for event in (await engine.events.list(ref)).items
        ]

        tiny = await engine.context.resolve(
            ContextRequest(subject=ref, token_budget=1, recent_limit=3, as_of=as_of)
        )
        assert tiny.truncated is True
        assert tiny.truncation is not None
        assert tiny.truncation.reason in {
            "mandatory_items_exceed_budget",
            "optional_items_dropped",
        }
        assert [memory.key for memory in tiny.hard_constraints] == ["safety.no_secrets"]
    finally:
        await engine.close()


async def test_two_subjects_never_share_context_content(tmp_path: Path) -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    as_of = now + timedelta(hours=1)
    engine = build_engine(tmp_path / "isolation.sqlite")
    await engine.initialize()
    try:
        left, right = subject("left"), subject("right")
        for index in range(3):
            await engine.events.ingest_event(
                left,
                signal_event(f"left-{index}", now - timedelta(minutes=index)),
            )
            await engine.events.ingest_event(
                right,
                signal_event(
                    f"right-{index}",
                    now - timedelta(minutes=index),
                    topic="gardening",
                    polarity=Polarity.NEGATIVE,
                ),
            )
        await drain_engine(engine)
        for ref, marker in ((left, "left"), (right, "right")):
            await engine.memories.add_memory(
                ref,
                MemoryCreateInput(
                    key=f"fact.{marker}",
                    kind=MemoryKind.FACT,
                    content=f"Only the {marker} subject owns this body text",
                    polarity=Polarity.UNKNOWN,
                    confidence=1.0,
                    actor="user",
                    reason="explicit statement",
                ),
            )
        await engine.profiles.refresh(left)
        await engine.profiles.refresh(right)

        left_bundle = await engine.context.resolve(
            ContextRequest(subject=left, as_of=as_of)
        )
        right_bundle = await engine.context.resolve(
            ContextRequest(subject=right, as_of=as_of)
        )
        assert left_bundle.query_hash == right_bundle.query_hash
        assert left_bundle.memories and right_bundle.memories
        assert all(hit.memory.subject == left for hit in left_bundle.memories)
        assert all(hit.memory.subject == right for hit in right_bundle.memories)
        assert all(state.subject == left for state in left_bundle.recent_interests)
        assert all(state.subject == right for state in right_bundle.recent_interests)

        left_payload = left_bundle.model_dump_json()
        right_payload = right_bundle.model_dump_json()
        assert "left subject owns this body text" in left_payload
        assert "left subject owns this body text" not in right_payload
        assert "right subject owns this body text" in right_payload
        assert "right subject owns this body text" not in left_payload

        left_ids = {hit.memory.id for hit in left_bundle.memories}
        right_ids = {hit.memory.id for hit in right_bundle.memories}
        assert left_ids and right_ids
        assert left_ids & right_ids == set()
        assert set(left_bundle.evidence_ids) & set(right_bundle.evidence_ids) == set()
        assert left_bundle.metadata is not None
        assert right_bundle.metadata is not None
        # A digest projects the request shape only, so it is identical for both
        # subjects and never carries an identity or body text.
        assert (
            left_bundle.metadata.request_digest == right_bundle.metadata.request_digest
        )
        counts = left_bundle.metadata.input_summary.model_dump(mode="json")
        assert counts
        assert all(isinstance(value, int) for value in counts.values())
    finally:
        await engine.close()
