from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.dto import EventIngestionInput
from personalization_core.application.event_service import EventService
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import (
    EvidenceSourceType,
    MemoryAuthority,
    MemoryKind,
    MemoryState,
    Polarity,
    ResolutionType,
)
from personalization_core.domain.events import Event, EventCreate
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import (
    FeatureConfidence,
    FeatureObservation,
    FeatureObservationDraft,
    FeatureState,
)
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.jobs import ProcessingRun, ProcessingStatus
from personalization_core.domain.memory import (
    MemoryCandidate,
    PreferenceTarget,
    confirm_memory,
    create_explicit_memory,
    create_inferred_memory,
)
from personalization_core.domain.profile import feature_state_key
from personalization_core.plugins import FeatureExtractorRegistry
from personalization_core.plugins.builtins import (
    FrequencyAggregator,
    RecencyDecayAggregator,
)
from personalization_core.ports.job_runner import Job, JobRunner
from tests.contract.repositories.suite import make_subject
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 18, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)


class TopicExtractor:
    name = "topic-extractor"
    supported_event_types = frozenset({"view"})

    def __init__(self, version: str = "1.0") -> None:
        self.version = version

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key="python",
                value={"label": "Python"},
                score=1.0,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            )
        ]


def _observation(
    number: int,
    occurred_at: datetime,
    polarity: Polarity,
    score: float,
) -> FeatureObservation:
    return FeatureObservation(
        id=UUID(int=number),
        subject=SUBJECT,
        dimension="topic",
        value_key="python",
        value={"label": "Python"},
        score=score,
        polarity=polarity,
        confidence=1.0,
        occurred_at=occurred_at,
        source_event_id=UUID(int=100 + number),
        evidence_id=UUID(int=200 + number),
        extractor_name="test",
        extractor_version="1",
        created_at=occurred_at,
    )


def _state(score: float = -0.8) -> FeatureState:
    return FeatureState(
        subject=SUBJECT,
        dimension="topic",
        value_key="python",
        value={"label": "Python"},
        long_term_score=score,
        short_term_score=score,
        confidence=0.8,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=0.8,
            evidence_sufficiency=0.2,
            temporal_freshness=1.0,
            model_confidence=0.8,
            consistency=1.0,
            overall=0.8,
        ),
        as_of=NOW,
        pipeline_name="legacy",
        pipeline_version="0.2.0",
        positive_evidence_count=0,
        negative_evidence_count=1,
        neutral_evidence_count=0,
        first_evidence_at=NOW,
        last_evidence_at=NOW,
        evidence_ids=[UUID(int=11)],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW,
    )


@pytest.mark.asyncio
async def test_observation_idempotency_and_extractor_version_baseline() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(TopicExtractor("1.0"))
    events = EventService(factory, clock, subjects)
    features = FeatureService(factory, clock, subjects, registry)

    ingested = await events.ingest_event(
        SUBJECT,
        EventIngestionInput(
            event=EventCreate(
                event_type="view",
                source="test",
                idempotency_key="event-1",
                occurred_at=NOW,
                schema_version="1",
                polarity=Polarity.POSITIVE,
            )
        ),
    )
    assert ingested.evidence is not None

    first = await features.process_event(SUBJECT, ingested.event.id)
    replay = await features.process_event(SUBJECT, ingested.event.id)
    assert first.created_observation_count == 1
    assert replay.created_observation_count == 0
    assert replay.replayed_observation_count == 1
    assert len(factory.store.observations) == 1

    registry.register_extractor(TopicExtractor("2.0"))
    upgraded = await features.process_event(SUBJECT, ingested.event.id)
    assert upgraded.created_observation_count == 1
    assert {item.extractor_version for item in factory.store.observations.values()} == {
        "1.0",
        "2.0",
    }


def test_builtin_state_aggregation_defaults_are_frozen() -> None:
    observations = [
        _observation(1, NOW - timedelta(days=2), Polarity.POSITIVE, 0.8),
        _observation(2, NOW, Polarity.NEGATIVE, -0.4),
    ]
    frequency = FrequencyAggregator()
    recency = RecencyDecayAggregator()

    frequency_state = frequency.aggregate(observations, NOW)
    recency_state = recency.aggregate(observations, NOW)

    assert (frequency.name, frequency.version, frequency.recent_count) == (
        "frequency",
        "2.0",
        10,
    )
    assert (recency.name, recency.version) == ("recency_decay", "2.0")
    assert (recency.short_half_life, recency.long_half_life) == (
        timedelta(days=7),
        timedelta(days=30),
    )
    assert frequency_state.long_term_score == pytest.approx(0.2)
    assert frequency_state.short_term_score == pytest.approx(0.2)
    assert recency_state.positive_evidence_count == 1
    assert recency_state.negative_evidence_count == 1
    assert recency_state.evidence_ids == [UUID(int=201), UUID(int=202)]


def test_memory_authority_baseline_preserves_explicit_and_candidate_states() -> None:
    inferred = create_inferred_memory(
        subject=SUBJECT,
        candidate=MemoryCandidate(
            key="topic.python",
            kind=MemoryKind.PREFERENCE,
            content="may prefer Python",
            target=PreferenceTarget(dimension="topic", value_key="python"),
            polarity=Polarity.POSITIVE,
            confidence=0.7,
        ),
        now=NOW,
        memory_id=UUID(int=1),
    )
    explicit = create_explicit_memory(
        subject=SUBJECT,
        key="topic.python",
        kind=MemoryKind.PREFERENCE,
        content="prefers Python",
        target=PreferenceTarget(dimension="topic", value_key="python"),
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=2),
    )
    confirmed = confirm_memory(
        inferred,
        expected_revision=1,
        actor="user",
        reason="confirmed",
        now=NOW + timedelta(seconds=1),
    ).memory

    assert (inferred.authority, inferred.state) == (
        MemoryAuthority.INFERRED,
        MemoryState.CANDIDATE,
    )
    assert (confirmed.authority, confirmed.state) == (
        MemoryAuthority.CONFIRMED,
        MemoryState.ACTIVE,
    )
    assert (explicit.authority, explicit.state) == (
        MemoryAuthority.EXPLICIT,
        MemoryState.ACTIVE,
    )


@pytest.mark.asyncio
async def test_profile_conflict_keeps_explicit_value_and_behavior_evidence() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    profiles = ProfileService(factory, clock, subjects)
    evidence = Evidence(
        id=UUID(int=10),
        subject=SUBJECT,
        source_type=EvidenceSourceType.USER,
        source_ref="memory:1",
        event_id=None,
        excerpt="explicit",
        metadata={},
        occurred_at=NOW,
        created_at=NOW,
    )
    memory = create_explicit_memory(
        subject=SUBJECT,
        key="topic.python",
        kind=MemoryKind.PREFERENCE,
        content="prefers Python",
        target=PreferenceTarget(dimension="topic", value_key="python"),
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=1),
    )
    async with factory() as uow:
        await uow.subjects.add(make_subject(SUBJECT))
        await uow.evidence.add(SUBJECT, evidence)
        await uow.memories.add(SUBJECT, memory)
        await uow.memories.bind_evidence(SUBJECT, memory.id, evidence.id)
        await uow.features.upsert_state(SUBJECT, _state())
        await uow.commit()

    result = await profiles.refresh_profile(SUBJECT)
    preference = result.preferences[0]
    assert preference.resolution == ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR
    assert preference.effective_polarity == Polarity.POSITIVE
    assert preference.feature_state_key == feature_state_key(_state())
    assert preference.conflicts[0].behavior_polarity == Polarity.NEGATIVE
    assert {"evidence:" + str(UUID(int=10)), "evidence:" + str(UUID(int=11))} <= set(
        preference.evidence_refs
    )


@pytest.mark.asyncio
async def test_processing_run_and_job_runner_contracts() -> None:
    run = ProcessingRun(
        id=UUID(int=1),
        subject=SUBJECT,
        operation="feature.process_event",
        status=ProcessingStatus.RUNNING,
        algorithm_version="feature-engine-1.0",
        started_at=NOW,
    )
    completed = run.model_copy(
        update={
            "status": ProcessingStatus.SUCCEEDED,
            "finished_at": NOW,
            "processed_count": 1,
        }
    )

    class InlineJobRunner:
        async def submit(self, name: str, job: Job) -> None:
            assert name == "feature.process_event"
            await job()

    called = False

    async def job() -> None:
        nonlocal called
        called = True

    runner = InlineJobRunner()
    assert isinstance(runner, JobRunner)
    await runner.submit("feature.process_event", job)
    assert called
    assert completed.status == ProcessingStatus.SUCCEEDED
    assert completed.finished_at == NOW
    assert completed.processed_count == 1
