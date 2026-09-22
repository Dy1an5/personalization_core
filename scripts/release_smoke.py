"""Run the smallest release smoke test using only the installed package."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from personalization_core.application.inference_policy import (
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.evaluation.runner import (
    default_context_dataset_path,
    load_context_dataset,
    run_evaluation,
)
from personalization_core.public import (
    Candidate,
    ContextRequest,
    Event,
    EventCreate,
    EventIngestionInput,
    FeatureExtractorRegistry,
    FeatureObservationDraft,
    Namespace,
    PersonalizationEngine,
    Polarity,
    SubjectId,
    SubjectRef,
    TenantId,
)


class SmokeExtractor:
    name = "release-smoke"
    version = "1.0"
    supported_event_types = frozenset({"release.smoke"})

    async def extract(
        self, event: Event, entity: object
    ) -> list[FeatureObservationDraft]:
        del entity
        return [
            FeatureObservationDraft(
                dimension="topic",
                value_key=str(event.properties.get("topic", "smoke")),
                score=1.0,
                polarity=Polarity.POSITIVE,
                confidence=1.0,
                occurred_at=event.occurred_at,
            )
        ]


async def drain(engine: PersonalizationEngine) -> None:
    for _ in range(20):
        result = await engine.run_pending_jobs(limit=20)
        if result.claimed == 0:
            return
    raise AssertionError("release smoke queue did not drain")


async def smoke() -> None:
    subject = SubjectRef(
        tenant_id=TenantId("release-tenant"),
        namespace=Namespace("release"),
        subject_id=SubjectId("user-1"),
    )
    event = EventIngestionInput(
        event=EventCreate(
            event_type="release.smoke",
            source="release-smoke",
            idempotency_key="release-event-1",
            occurred_at=datetime.now(UTC),
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": "release"},
        )
    )
    with TemporaryDirectory() as directory:
        path = Path(directory) / "release.sqlite"
        registry = FeatureExtractorRegistry.with_builtins()
        registry.register_extractor(SmokeExtractor())
        pipeline = InferencePipelineConfig(
            name="release-smoke",
            version="1.0",
            extractors=(PluginRef(name="release-smoke", version="1.0"),),
        )
        async with PersonalizationEngine.from_sqlite(
            path,
            feature_registry=registry,
            pipeline_config=pipeline,
        ) as engine:
            first = await engine.events.ingest_event(subject, event)
            replay = await engine.events.ingest_event(subject, event)
            assert first.status.value == "created"
            assert replay.status.value == "replayed"
            await drain(engine)
            profile = await engine.profiles.get_latest(subject)
            assert profile is not None
            accepted = await engine.enqueue_profile_rebuild(subject)
            await drain(engine)
            status = await engine.get_job(subject, accepted.id)
            assert status is not None and status.status.value == "succeeded"
            exported = await engine.subjects.export(subject)
            assert exported.feature_observations
            assert exported.feature_states
            assert exported.jobs
            assert exported.jobs[0].payload_digest
            await smoke_context(engine, subject)
            purge_token = await engine.subjects.issue_purge_token(subject)
            purged = await engine.subjects.purge(subject, purge_token.token)
            assert purged.purged

        async with PersonalizationEngine.from_sqlite(
            path,
            feature_registry=registry,
            pipeline_config=pipeline,
        ) as restarted:
            assert await restarted.profiles.get_latest(subject) is None


async def smoke_context(engine: PersonalizationEngine, subject: SubjectRef) -> None:
    """The v0.4 read-only Context path and its caller-side Candidate handoff."""

    as_of = datetime.now(UTC) + timedelta(minutes=5)
    request = ContextRequest(
        subject=subject, recent_limit=5, long_term_limit=5, as_of=as_of
    )
    bundle = await engine.context.resolve(request)
    replay = await engine.context.resolve(request)
    metadata = bundle.metadata
    replay_metadata = replay.metadata
    assert metadata is not None and replay_metadata is not None
    assert metadata.context_algorithm_version == "context-resolver-2.0"
    assert metadata.context_policy_version == "context-policy-2.0"
    assert metadata.token_estimator_name == "utf8-char-approx"
    assert metadata.request_digest == replay_metadata.request_digest
    assert bundle.truncation is not None
    assert bundle.truncation.reason.value == "no_budget_requested"

    analysis = await engine.context.analysis_input(
        request,
        [
            Candidate(
                id="smoke-candidate-1",
                content="a caller-owned candidate body",
                source="release-smoke",
                source_version="1",
            )
        ],
    )
    assert analysis.candidates.candidates[0].content == "a caller-owned candidate body"


def smoke_context_baseline() -> None:
    """The packaged v0.4 Context evaluation baseline runs offline and passes."""

    path = default_context_dataset_path()
    assert path.is_file()
    report = run_evaluation(load_context_dataset(), dataset_name="context_v040")
    assert report.passed
    assert report.context_algorithm_version == "context-resolver-2.0"
    assert len(report.metrics) == 9
    assert report.sample_count == 12


def main() -> None:
    asyncio.run(smoke())
    smoke_context_baseline()


if __name__ == "__main__":
    main()
