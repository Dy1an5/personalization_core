from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.enums import Polarity
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import DurableJob
from personalization_core.ports.repositories import EventFilter, Page
from tests.e2e.test_v030_inference_pipeline import build_engine, drain_engine

pytestmark = pytest.mark.e2e


def _subject(tenant: str, namespace: str) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId(tenant),
        namespace=Namespace(namespace),
        subject_id=SubjectId("same-user"),
    )


def _event(key: str, topic: str) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="topic.signal",
            source="v030-scope",
            idempotency_key=key,
            occurred_at=datetime.now(UTC),
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": topic, "expires": False},
        )
    )


def test_same_subject_id_isolated_across_tenant_and_namespace(tmp_path: Path) -> None:
    async def run() -> None:
        engine = build_engine(tmp_path / "scope.sqlite")
        await engine.initialize()
        scopes: tuple[tuple[SubjectRef, str], ...] = (
            (_subject("tenant-a", "default"), "python"),
            (_subject("tenant-b", "default"), "rust"),
            (_subject("tenant-a", "other"), "go"),
        )
        try:
            for index, (subject, topic) in enumerate(scopes):
                await engine.events.ingest_event(
                    subject, _event(f"scope-{index}", topic)
                )
            await drain_engine(engine)

            evidence_sets: list[set[str]] = []
            job_sets: list[set[str]] = []
            for subject, topic in scopes:
                profile = await engine.profiles.get_latest(subject)
                assert profile is not None
                values = {
                    item.value_key
                    for item in [*profile.preferences, *profile.candidates]
                }
                assert values == {topic}
                async with engine.uow_factory() as uow:
                    jobs: list[DurableJob] = await uow.job_queue.list(subject)
                    events: Sequence[Event] = await uow.events.list(
                        subject, EventFilter(), Page(limit=20)
                    )
                    evidence: list[Evidence] = []
                    for event in events:
                        evidence.extend(
                            await uow.evidence.list_for_event(subject, event.id)
                        )
                    await uow.commit()
                job_sets.append({str(job.id) for job in jobs})
                evidence_sets.append({str(item.id) for item in evidence})
                assert jobs
                assert evidence

            all_job_ids: set[str] = set()
            all_evidence_ids: set[str] = set()
            for items in job_sets:
                all_job_ids.update(items)
            for items in evidence_sets:
                all_evidence_ids.update(items)
            assert len(all_job_ids) == sum(len(items) for items in job_sets)
            assert len(all_evidence_ids) == sum(len(items) for items in evidence_sets)
        finally:
            await engine.close()

    asyncio.run(run())
