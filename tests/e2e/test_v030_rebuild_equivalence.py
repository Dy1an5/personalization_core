from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from personalization_core.application.dto import (
    EventIngestionInput,
    ProfileRefreshOptions,
)
from personalization_core.domain.enums import Polarity
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.profile import profile_content_digest
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.sdk import PersonalizationEngine
from tests.e2e.test_v030_inference_pipeline import (
    E2E_PIPELINE,
    TopicExtractor,
    drain_engine,
)

pytestmark = pytest.mark.e2e


SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant-a"),
    namespace=Namespace("default"),
    subject_id=SubjectId("rebuild-user"),
)


def _event(key: str, occurred_at: datetime) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="topic.signal",
            source="v030-rebuild",
            idempotency_key=key,
            occurred_at=occurred_at,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": "python", "expires": False},
        )
    )


def build_rebuild_engine(path: Path) -> PersonalizationEngine:
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor())
    return PersonalizationEngine.from_sqlite(
        path,
        feature_registry=registry,
        pipeline_config=E2E_PIPELINE,
    )


async def _claim_and_expire_one_job(engine: PersonalizationEngine) -> UUID:
    async with engine.uow_factory() as uow:
        jobs = await uow.job_queue.list(SUBJECT)
        assert jobs
        job = jobs[0]
        claimed = await uow.job_queue.claim_ready(
            "crashed-worker",
            now=datetime.now(UTC),
            lease_duration=timedelta(seconds=1),
            limit=1,
        )
        assert claimed and claimed[0].id == job.id
        await uow.commit()
        return job.id


def test_incremental_and_fact_rebuild_are_semantically_equivalent(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        now = datetime.now(UTC).replace(microsecond=0)
        engine = build_rebuild_engine(tmp_path / "rebuild.sqlite")
        await engine.initialize()
        try:
            for index in range(3):
                await engine.events.ingest_event(
                    SUBJECT, _event(f"rebuild-{index}", now - timedelta(minutes=index))
                )
            await drain_engine(engine)
            incremental = await engine.profiles.get_latest(SUBJECT)
            assert incremental is not None
            incremental_digest = profile_content_digest(incremental)

            rebuilt = await engine.feature_service.rebuild(SUBJECT, as_of=now)
            assert rebuilt.replayed_observation_count == 3
            rebuilt_profile = await engine.profiles.refresh(
                SUBJECT,
                ProfileRefreshOptions(as_of=now, force_new_snapshot=True),
            )
            assert profile_content_digest(rebuilt_profile) == incremental_digest
            assert rebuilt_profile.preferences == incremental.preferences
            assert rebuilt_profile.candidates == incremental.candidates
        finally:
            await engine.close()

    asyncio.run(run())


def test_restart_expiry_and_duplicate_delivery_are_idempotent(tmp_path: Path) -> None:
    async def run() -> None:
        engine = build_rebuild_engine(tmp_path / "recovery.sqlite")
        await engine.initialize()
        await engine.events.ingest_event(
            SUBJECT, _event("recovery-1", datetime.now(UTC))
        )
        try:
            job_id = await _claim_and_expire_one_job(engine)
            await engine.close()

            reopened = build_rebuild_engine(tmp_path / "recovery.sqlite")
            await reopened.initialize()
            try:
                await asyncio.sleep(1.1)
                await drain_engine(reopened)
                await drain_engine(reopened)
                profile = await reopened.profiles.get_latest(SUBJECT)
                assert profile is not None
                async with reopened.uow_factory() as uow:
                    jobs = await uow.job_queue.list(SUBJECT)
                    observations = await uow.features.list_observations(SUBJECT)
                    await uow.commit()
                assert any(
                    job.id == job_id and job.status.value == "succeeded" for job in jobs
                )
                assert len(observations) == 1
            finally:
                await reopened.close()
        finally:
            if not engine.is_closed:
                await engine.close()

    asyncio.run(run())
