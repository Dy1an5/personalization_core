"""Context 构建版本、Profile provenance、审计与 metrics（Step 3.3）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from personalization_core.application.context_policy import ContextPolicy
from personalization_core.application.context_service import (
    CONTEXT_ALGORITHM_VERSION,
    ContextService,
)
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextRequest,
    context_request_digest,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    MemoryKind,
    Polarity,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import MemoryRecord, create_explicit_memory
from personalization_core.domain.subjects import Subject
from personalization_core.infrastructure.context import Utf8CharEstimator
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.ports.audit_sink import AuditEvent
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("provenance"),
)
EVIDENCE = UUID(int=601)
ESTIMATOR = Utf8CharEstimator()

AUDIT_KEYS = {
    "query_hash",
    "query_length",
    "use_case",
    "candidate_count",
    "memory_count",
    "hard_constraint_count",
    "truncated",
    "token_budget",
    "estimated_tokens",
    "algorithm_version",
    "policy_version",
    "token_estimator",
    "token_estimator_version",
    "profile_version",
    "request_digest",
    "explicit_preference_count",
    "inferred_preference_count",
    "interest_count",
    "conflict_count",
    "evidence_count",
    "full_text_index_version",
    "vector_index_version",
    "reranker_version",
}


class AuditRecorder:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def emit(self, event: AuditEvent) -> None:
        self.events.append(event)


class MetricsRecorder:
    def __init__(self) -> None:
        self.context_builds: list[tuple[str, bool]] = []
        self.provider_calls: list[tuple[str, str, str]] = []

    def provider_call(self, provider: str, operation: str, status: str) -> None:
        self.provider_calls.append((provider, operation, status))

    def set_processing_backlog(self, value: int) -> None:
        return None

    def job_event(self, kind: str, status: str, duration_ms: float) -> None:
        return None

    def context_build(self, status: str, truncated: bool) -> None:
        self.context_builds.append((status, truncated))


def make_memory(
    number: int, *, kind: MemoryKind = MemoryKind.PREFERENCE
) -> MemoryRecord:
    return create_explicit_memory(
        subject=SUBJECT,
        key=f"memory.{number}",
        kind=kind,
        content="prefers Python",
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=number),
    )


async def seed(
    factory: InMemoryUnitOfWorkFactory,
    *,
    memories: list[MemoryRecord] | None = None,
) -> None:
    async with factory() as uow:
        await uow.subjects.add(
            Subject(
                id=UUID(int=1),
                ref=SUBJECT,
                metadata={},
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
        )
        await uow.evidence.add(
            SUBJECT,
            Evidence(
                id=EVIDENCE,
                subject=SUBJECT,
                source_type=EvidenceSourceType.EVENT,
                source_ref="fixture",
                event_id=None,
                excerpt="excerpt",
                metadata={},
                occurred_at=NOW,
                created_at=NOW,
            ),
        )
        for memory in memories or []:
            await uow.memories.add(SUBJECT, memory)
            await uow.memories.bind_evidence(SUBJECT, memory.id, EVIDENCE)
        await uow.commit()


async def resolve(
    factory: InMemoryUnitOfWorkFactory,
    request: ContextRequest,
    *,
    audit: AuditRecorder | None = None,
    metrics: MetricsRecorder | None = None,
    **kwargs: Any,
) -> Any:
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    service = ContextService(
        factory,
        clock,
        subjects,
        token_estimator=ESTIMATOR,
        audit_sink=audit,
        metrics=metrics,
        **kwargs,
    )
    return await service.resolve_context(request)


async def test_digest_projection_is_stable_content_free_and_version_aware() -> None:
    request = ContextRequest(
        subject=SUBJECT,
        query="a very private question",
        use_case="chat",
        topic="python",
        token_budget=256,
        recent_limit=3,
        long_term_limit=7,
        include_inferred=True,
    )
    digest = context_request_digest(request, NOW)
    assert digest == context_request_digest(request, NOW)
    assert len(digest) == 64 and digest == digest.lower()
    assert "private" not in digest
    assert digest != context_request_digest(request, NOW + timedelta(seconds=1))
    assert digest != context_request_digest(
        request.model_copy(update={"recent_limit": 4}), NOW
    )
    assert digest != context_request_digest(
        request.model_copy(update={"include_inferred": False}), NOW
    )
    assert digest != context_request_digest(
        request.model_copy(update={"policy_version": "context-policy-3.0"}), NOW
    )
    normalized = ContextRequest.model_validate(
        {
            **request.model_dump(),
            "query": "  a very private question  ",
        }
    )
    assert normalized.query == "a very private question"
    assert context_request_digest(normalized, NOW) == digest


async def test_bundle_reports_every_version_and_the_profile_it_was_built_from() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1, kind=MemoryKind.CONSTRAINT)])
    bundle = await resolve(factory, ContextRequest(subject=SUBJECT))
    metadata = bundle.metadata
    assert metadata is not None
    assert metadata.context_algorithm_version == CONTEXT_ALGORITHM_VERSION
    assert metadata.context_policy_version == CONTEXT_POLICY_VERSION
    assert bundle.algorithm_version == CONTEXT_ALGORITHM_VERSION
    assert metadata.as_of == NOW
    assert metadata.token_estimator_name == ESTIMATOR.name
    assert metadata.token_estimator_version == ESTIMATOR.version
    # Unconfigured optional ports are reported explicitly rather than silently absent.
    assert metadata.full_text_index_version == "none"
    assert metadata.vector_index_version == "none"
    assert metadata.reranker_version == "none"
    # No Profile snapshot exists yet for this subject.
    assert metadata.profile_id is None
    assert metadata.profile_version is None
    assert metadata.source_watermark is None
    assert metadata.input_summary.memory_count == 1
    assert metadata.input_summary.retrieval_candidate_count == 1
    assert bundle.source_summary is not None
    assert bundle.source_summary.structured == 0
    assert bundle.source_summary.full_text == 0


async def test_configured_providers_and_profile_version_are_recorded() -> None:
    from personalization_core.application.profile_service import ProfileService

    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1)])
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    snapshot = await ProfileService(factory, clock, subjects).refresh_profile(SUBJECT)
    service = ContextService(
        factory,
        clock,
        subjects,
        full_text_index=SimpleFullTextIndex(),
        token_estimator=ESTIMATOR,
    )
    bundle = await service.resolve_context(
        ContextRequest(subject=SUBJECT, query="python")
    )
    metadata = bundle.metadata
    assert metadata is not None
    assert metadata.full_text_index_version == "simple-full-text-1"
    assert metadata.profile_id == snapshot.id
    assert metadata.profile_version == snapshot.version
    assert metadata.source_watermark == snapshot.source_watermark
    assert metadata.input_summary.preference_count == len(snapshot.preferences)
    assert bundle.source_summary is not None
    assert bundle.source_summary.full_text == len(bundle.memories)


async def test_replay_metadata_is_identical_except_for_generated_at() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1), make_memory(2)])
    request = ContextRequest(subject=SUBJECT, token_budget=64)
    first = await resolve(factory, request)
    second = await resolve(factory, request)
    left = first.model_dump(mode="json", exclude={"generated_at"})
    right = second.model_dump(mode="json", exclude={"generated_at"})
    assert left == right
    assert first.metadata is not None and second.metadata is not None
    assert first.metadata.request_digest == second.metadata.request_digest
    assert first.metadata.generated_at == second.metadata.generated_at
    assert first.query_hash == second.query_hash
    assert first.evidence_ids == second.evidence_ids


async def test_audit_and_metrics_carry_only_hashes_counts_and_versions() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1)])
    audit = AuditRecorder()
    metrics = MetricsRecorder()
    bundle = await resolve(
        factory,
        ContextRequest(subject=SUBJECT, query="prefers banana", token_budget=4),
        audit=audit,
        metrics=metrics,
    )
    event = audit.events[-1]
    assert event.action == "context.resolve"
    assert set(event.metadata) == AUDIT_KEYS
    assert event.metadata["query_hash"] != "prefers banana"
    assert event.metadata["query_length"] == len("prefers banana")
    assert event.metadata["algorithm_version"] == CONTEXT_ALGORITHM_VERSION
    assert event.metadata["policy_version"] == CONTEXT_POLICY_VERSION
    assert event.metadata["token_estimator"] == ESTIMATOR.name
    assert event.metadata["truncated"] == bundle.truncated
    assert event.metadata["estimated_tokens"] == bundle.estimated_tokens
    assert event.metadata["evidence_count"] == len(bundle.evidence_ids)
    assert event.occurred_at == bundle.generated_at
    serialized = str(event.metadata)
    for secret in ("prefers", "banana", "Python"):
        assert secret not in serialized
    long_values = [
        value
        for value in event.metadata.values()
        if isinstance(value, str) and len(value) > 64
    ]
    assert long_values == []
    assert metrics.context_builds == [("success", bundle.truncated)]


async def test_the_policy_version_is_shared_between_policy_and_metadata() -> None:
    assert ContextPolicy().version == CONTEXT_POLICY_VERSION
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, memories=[make_memory(1)])
    bundle = await resolve(factory, ContextRequest(subject=SUBJECT))
    assert bundle.metadata is not None
    assert bundle.metadata.context_policy_version == ContextPolicy().version
