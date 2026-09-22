from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application.dto import (
    EventIngestionInput,
    MemoryCreateInput,
    ProfileRefreshOptions,
)
from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.domain.enums import MemoryKind, Polarity, ResolutionType
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import PreferenceTarget
from personalization_core.plugins.registry import FeatureExtractorRegistry
from personalization_core.sdk import AsyncPersonalizationClient, PersonalizationEngine

pytestmark = pytest.mark.e2e


class TopicExtractor:
    name = "e2e-topic"
    version = "1.0"
    supported_event_types = frozenset({"topic.signal"})

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        topic = event.properties.get("topic", "python")
        assert isinstance(topic, str)
        polarity = event.polarity
        score = 1.0 if polarity is Polarity.POSITIVE else -1.0
        valid_until = (
            event.occurred_at + timedelta(days=1)
            if event.properties.get("expires") is True
            else None
        )
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key=topic,
                value={"label": topic.title()},
                score=score,
                polarity=polarity,
                confidence=1.0,
                occurred_at=event.occurred_at,
                valid_until=valid_until,
            )
        ]


E2E_PIPELINE = InferencePipelineConfig(
    name="e2e-pipeline",
    version="1.0",
    extractors=(PluginRef(name="e2e-topic", version="1.0"),),
)


def _subject(subject_id: str) -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("default"),
        subject_id=SubjectId(subject_id),
    )


def _event(
    key: str,
    occurred_at: datetime,
    *,
    polarity: Polarity = Polarity.POSITIVE,
    topic: str = "python",
    expires: bool = False,
) -> EventIngestionInput:
    return EventIngestionInput(
        event=EventCreate(
            event_type="topic.signal",
            source="v030-e2e",
            idempotency_key=key,
            occurred_at=occurred_at,
            schema_version="1",
            polarity=polarity,
            properties={"topic": topic, "expires": expires},
        )
    )


def build_engine(path: Path) -> PersonalizationEngine:
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor())
    return PersonalizationEngine.from_sqlite(
        path,
        feature_registry=registry,
        pipeline_config=E2E_PIPELINE,
    )


async def drain_engine(engine: PersonalizationEngine) -> None:
    for _ in range(30):
        result = await engine.run_pending_jobs(limit=20)
        if result.claimed == 0:
            return
    raise AssertionError("durable inference chain did not drain")


def test_embedded_pipeline_covers_candidate_established_feedback_expiry_and_conflict(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        now = datetime.now(UTC).replace(microsecond=0)
        engine = build_engine(tmp_path / "pipeline.sqlite")
        await engine.initialize()
        try:
            candidate_subject = _subject("candidate")
            await engine.events.ingest_event(
                candidate_subject, _event("candidate-1", now)
            )
            await drain_engine(engine)
            candidate_states = await engine.features.list_states(candidate_subject)
            candidate_profile = await engine.profiles.get_latest(candidate_subject)
            assert candidate_states
            assert all(state.status.value == "candidate" for state in candidate_states)
            assert candidate_profile is not None
            assert len(candidate_profile.candidates) == 1
            assert not candidate_profile.preferences
            assert candidate_profile.candidates[0].evidence_refs

            established_subject = _subject("established")
            for index in range(3):
                await engine.events.ingest_event(
                    established_subject,
                    _event(f"established-{index}", now - timedelta(minutes=index)),
                )
            await drain_engine(engine)
            established_states = await engine.features.list_states(established_subject)
            established_profile = await engine.profiles.get_latest(established_subject)
            assert established_states
            assert any(
                state.status.value == "established" for state in established_states
            )
            assert established_profile is not None
            assert (
                established_profile.preferences[0].resolution
                is ResolutionType.BEHAVIOR_ONLY
            )

            feedback_subject = _subject("feedback")
            for index in range(3):
                await engine.events.ingest_event(
                    feedback_subject,
                    _event(
                        f"feedback-positive-{index}",
                        now - timedelta(days=30) + timedelta(minutes=index),
                    ),
                )
            await engine.events.ingest_event(
                feedback_subject,
                _event("feedback-negative", now, polarity=Polarity.NEGATIVE),
            )
            await drain_engine(engine)
            feedback_states = await engine.features.list_states(feedback_subject)
            assert feedback_states
            assert any(state.negative_evidence_count == 1 for state in feedback_states)
            assert any(
                state.short_term_score < state.long_term_score
                for state in feedback_states
            )

            expired_subject = _subject("expired")
            await engine.events.ingest_event(
                expired_subject,
                _event("expired-1", now - timedelta(hours=1), expires=True),
            )
            await drain_engine(engine)
            expired_profile = await engine.profiles.refresh(
                expired_subject,
                ProfileRefreshOptions(
                    as_of=now + timedelta(days=2), force_new_snapshot=True
                ),
            )
            expired_states = await engine.features.list_states(expired_subject)
            assert expired_states
            assert all(
                state.valid_until is not None
                and state.valid_until <= now + timedelta(days=2)
                for state in expired_states
            )
            assert not expired_profile.candidates

            conflict_subject = _subject("conflict")
            for index in range(3):
                await engine.events.ingest_event(
                    conflict_subject,
                    _event(
                        f"conflict-negative-{index}",
                        now - timedelta(minutes=index),
                        polarity=Polarity.NEGATIVE,
                    ),
                )
            await drain_engine(engine)
            await engine.memories.add(
                conflict_subject,
                MemoryCreateInput(
                    key="preference.topic.python",
                    kind=MemoryKind.PREFERENCE,
                    content="The user explicitly prefers Python.",
                    target=PreferenceTarget(dimension="topic", value_key="python"),
                    polarity=Polarity.POSITIVE,
                ),
            )
            await drain_engine(engine)
            conflict_profile = await engine.profiles.get_latest(conflict_subject)
            assert conflict_profile is not None
            preference = conflict_profile.preferences[0]
            assert preference.effective_polarity is Polarity.POSITIVE
            assert preference.resolution is ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR
            assert preference.conflicts
            assert preference.conflicts[0].behavior_polarity is Polarity.NEGATIVE
            assert len(preference.evidence_refs) >= 2
        finally:
            await engine.close()

    asyncio.run(run())


def test_http_remote_path_completes_event_to_profile(tmp_path: Path) -> None:
    async def run() -> None:
        engine = build_engine(tmp_path / "remote.sqlite")
        app = create_app(
            engine=engine,
            authenticator=TokenAuthenticator({"token": "tenant-a"}),
            initialize_engine=False,
        )
        await engine.initialize()
        try:
            async with AsyncPersonalizationClient(
                base_url="http://test",
                api_key="token",
                tenant_id="tenant-a",
                namespace="default",
                transport=httpx.ASGITransport(app=app),
            ) as client:
                await client.events.ingest_event(
                    "remote-user", _event("remote-1", datetime.now(UTC))
                )
                await drain_engine(engine)
                profile = await client.profiles.get_latest("remote-user")
                assert profile is not None
                assert profile.candidates or profile.preferences
        finally:
            await engine.close()

    asyncio.run(run())
