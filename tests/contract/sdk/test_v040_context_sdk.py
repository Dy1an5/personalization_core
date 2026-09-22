"""Embedded Python 入口的 v0.4 Context 契约（Step 4.1）。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

import pytest
from pydantic import ValidationError

import personalization_core.public as public
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    Candidate,
    CandidateSet,
    ContextAnalysisInput,
    ContextRequest,
    MemorySearchHit,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    MemoryKind,
    Polarity,
    ProfileStatus,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import create_explicit_memory
from personalization_core.domain.profile import (
    ProfileCoverage,
    ProfileSnapshot,
)
from personalization_core.domain.subjects import Subject
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.ports.repositories import MemoryFilter, Page
from personalization_core.sdk import PersonalizationClient
from personalization_core.sdk.async_client import PersonalizationEngine
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant-a"),
    namespace=Namespace("demo"),
    subject_id=SubjectId("user-1"),
)
EVIDENCE = UUID(int=901)
MEMORY_ID = UUID(int=11)


def candidate(number: int = 1) -> Candidate:
    return Candidate(
        id=f"article-{number}",
        content=f"candidate body {number}",
        metadata={"rank": number},
        source="caller-index",
        source_version="2026.09",
    )


async def build_engine() -> PersonalizationEngine:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    async with factory() as uow:
        await uow.subjects.add(
            Subject(
                id=UUID(int=5),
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
        await uow.memories.add(
            SUBJECT,
            create_explicit_memory(
                subject=SUBJECT,
                key="safety.no_secrets",
                kind=MemoryKind.CONSTRAINT,
                content="Never reveal secrets in any reply",
                polarity=Polarity.UNKNOWN,
                now=NOW,
                memory_id=MEMORY_ID,
            ),
        )
        await uow.memories.bind_evidence(SUBJECT, MEMORY_ID, EVIDENCE)
        await uow.profiles.add(
            SUBJECT,
            ProfileSnapshot(
                id=UUID(int=77),
                subject=SUBJECT,
                version=4,
                status=ProfileStatus.PARTIAL,
                generated_at=NOW,
                algorithm_version="profile-resolver-2.0",
                source_watermark=NOW,
                coverage=ProfileCoverage(
                    total_events=0, processed_events=0, failed_events=0
                ),
                preferences=[],
            ),
        )
        await uow.commit()
    return PersonalizationEngine.from_components(
        uow_factory=factory,
        clock=clock,
        full_text_index=SimpleFullTextIndex(),
    )


@pytest.mark.asyncio
async def test_embedded_engine_returns_the_full_v04_bundle_by_default() -> None:
    engine = await build_engine()
    bundle = await engine.context.resolve(ContextRequest(subject=SUBJECT))

    assert [memory.id for memory in bundle.hard_constraints] == [MEMORY_ID]
    assert [item.memory_id for item in bundle.structured_constraints] == [MEMORY_ID]
    assert [hit.memory.id for hit in bundle.memories] == []
    assert bundle.metadata is not None
    assert bundle.metadata.token_estimator_name == "utf8-char-approx"
    assert bundle.metadata.profile_version == 4
    assert bundle.truncation is not None
    assert bundle.truncation.estimated_tokens == bundle.estimated_tokens
    assert bundle.evidence_ids == [EVIDENCE]


@pytest.mark.asyncio
async def test_analysis_input_pairs_the_bundle_with_caller_candidates() -> None:
    engine = await build_engine()
    handoff = await engine.context.analysis_input(
        ContextRequest(subject=SUBJECT), [candidate(), candidate(2)]
    )
    assert isinstance(handoff, ContextAnalysisInput)
    assert [item.id for item in handoff.candidates.candidates] == [
        "article-1",
        "article-2",
    ]
    assert handoff.candidates.version == "caller-candidates-1"
    assert handoff.candidates.candidates[0].metadata == {"rank": 1}
    assert handoff.bundle.hard_constraints
    assert set(handoff.model_dump(mode="json")) == {"bundle", "candidates"}


def test_the_sync_facade_returns_the_same_structure_and_errors() -> None:
    engine = asyncio.run(build_engine())
    client = PersonalizationClient(engine)
    request = ContextRequest(subject=SUBJECT)
    bundle = client.context.resolve(request)
    handoff = client.context.analysis_input(
        request, CandidateSet(version="v1", candidates=[candidate()])
    )
    assert bundle.model_dump(mode="json") == asyncio.run(
        engine.context.resolve(request)
    ).model_dump(mode="json")
    assert [item.id for item in handoff.candidates.candidates] == ["article-1"]
    assert handoff.candidates.version == "v1"
    with pytest.raises(ValidationError):
        ContextRequest.model_validate({**request.model_dump(), "recent_limit": 500})


@pytest.mark.asyncio
async def test_legacy_call_shapes_still_work() -> None:
    engine = await build_engine()
    request = ContextRequest(subject=SUBJECT)
    via_alias = await engine.context.resolve_context(request)
    via_resolve = await engine.context.resolve(request)
    assert via_alias.subject == SUBJECT
    assert via_alias.model_dump(exclude={"generated_at"}) == via_resolve.model_dump(
        exclude={"generated_at"}
    )
    assert [MemorySearchHit] == [MemorySearchHit]


@pytest.mark.asyncio
async def test_invalid_requests_keep_raising_the_domain_validation_error() -> None:
    engine = await build_engine()
    with pytest.raises(ValidationError):
        await engine.context.resolve(ContextRequest(subject=SUBJECT, token_budget=0))
    with pytest.raises(ValidationError):
        await engine.context.analysis_input(
            ContextRequest(subject=SUBJECT),
            cast(Any, [Candidate(id="", content="x", source="s", source_version="1")]),
        )


@pytest.mark.asyncio
async def test_candidates_never_reach_the_bundle_or_any_persistence() -> None:
    engine = await build_engine()
    handoff = await engine.context.analysis_input(
        ContextRequest(subject=SUBJECT), [candidate()]
    )
    assert "candidate body 1" not in handoff.bundle.model_dump_json()
    assert "article-1" not in handoff.bundle.model_dump_json()

    factory = cast(Any, engine.context_service)._uow_factory
    async with factory() as uow:
        stored = await uow.memories.list(
            SUBJECT, MemoryFilter(), Page(limit=50, offset=0)
        )
    assert [memory.id for memory in stored] == [MEMORY_ID]


@pytest.mark.asyncio
async def test_public_surface_exposes_the_v04_contracts() -> None:
    for name in (
        "Candidate",
        "CandidateSet",
        "ContextAnalysisInput",
        "ContextBundle",
        "ContextRequest",
        "ContextSource",
        "MemorySearchHit",
        "TokenBudgetEstimator",
        "context_request_digest",
    ):
        assert name in public.PUBLIC_API_EXPORTS
        assert getattr(public, name) is not None
    assert SubjectService is not None
