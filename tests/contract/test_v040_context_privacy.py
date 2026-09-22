"""v0.4 Context/Candidate 交接的隐私与边界契约（Step 5.2）。

审计、metrics、错误响应、Job 与 export 都不允许携带 query 正文、Memory 正文、evidence
摘录、candidate 内容或凭据；Context/Candidate 也不提供任何写回入口。
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast, get_type_hints
from uuid import UUID

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.application.context_service import ContextService
from personalization_core.application.dto import MemoryCreateInput
from personalization_core.application.event_service import EventService
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    Candidate,
    CandidateSet,
    ContextAnalysisInput,
    ContextRequest,
)
from personalization_core.domain.enums import MemoryKind, Polarity
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import PreferenceTarget, create_explicit_memory
from personalization_core.infrastructure.context import Utf8CharEstimator
from personalization_core.infrastructure.observability.metrics import MetricsRegistry
from personalization_core.ports.audit_sink import AuditEvent
from personalization_core.public import PUBLIC_API_EXPORTS
from personalization_core.sdk import PersonalizationEngine
from personalization_core.sdk.async_client import ContextOperations
from tests.contract.repositories.suite import make_subject
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 23, tzinfo=UTC)
QUERY_TEXT = "quantum gardening query body"
MEMORY_BODY = "Prefers an explicit body that must never be logged"
CONSTRAINT_BODY = "Never reveal secrets such as this one"
CANDIDATE_BODY = "candidate body that belongs to the caller only"
BODY_MARKERS = (QUERY_TEXT, MEMORY_BODY, CONSTRAINT_BODY, CANDIDATE_BODY)

CONTEXT_AUDIT_KEYS = {
    "algorithm_version",
    "candidate_count",
    "conflict_count",
    "estimated_tokens",
    "evidence_count",
    "explicit_preference_count",
    "full_text_index_version",
    "hard_constraint_count",
    "inferred_preference_count",
    "interest_count",
    "memory_count",
    "policy_version",
    "profile_version",
    "query_hash",
    "query_length",
    "request_digest",
    "reranker_version",
    "token_budget",
    "token_estimator",
    "token_estimator_version",
    "truncated",
    "use_case",
    "vector_index_version",
}
EXPORT_KEYS = {
    "subject",
    "exported_at",
    "export_version",
    "entities",
    "events",
    "evidence",
    "memories",
    "memory_revisions",
    "memory_evidence",
    "memory_assertions",
    "jobs",
    "feature_observations",
    "feature_states",
    "profiles",
    "processing_runs",
}


def subject_ref(name: str = "privacy-user") -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant-a"),
        namespace=Namespace("default"),
        subject_id=SubjectId(name),
    )


def assert_no_body(value: object) -> None:
    text = json.dumps(value, ensure_ascii=False, default=str)
    for marker in BODY_MARKERS:
        assert marker not in text


class AuditRecorder:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def emit(self, event: AuditEvent) -> None:
        self.events.append(event)


class Harness:
    """An in-memory subject holding an explicit preference and constraint."""

    def __init__(self) -> None:
        self.factory = InMemoryUnitOfWorkFactory()
        self.ref = subject_ref()
        self.audit = AuditRecorder()
        self.metrics = MetricsRegistry()
        clock = FakeClock(NOW)
        self.subjects = SubjectService(self.factory, clock)
        self.contexts = ContextService(
            self.factory,
            clock,
            self.subjects,
            audit_sink=self.audit,
            metrics=self.metrics,
            token_estimator=Utf8CharEstimator(),
        )

    async def seed(self) -> None:
        async with self.factory() as uow:
            await uow.subjects.add(make_subject(self.ref, 1))
            await uow.memories.add(
                self.ref,
                create_explicit_memory(
                    subject=self.ref,
                    key="topic.python",
                    kind=MemoryKind.PREFERENCE,
                    content=MEMORY_BODY,
                    target=PreferenceTarget(dimension="topic", value_key="python"),
                    polarity=Polarity.POSITIVE,
                    now=NOW,
                    memory_id=UUID(int=1),
                ),
            )
            await uow.memories.add(
                self.ref,
                create_explicit_memory(
                    subject=self.ref,
                    key="safety.no_secrets",
                    kind=MemoryKind.CONSTRAINT,
                    content=CONSTRAINT_BODY,
                    polarity=Polarity.NEGATIVE,
                    now=NOW,
                    memory_id=UUID(int=2),
                ),
            )
            await uow.commit()


async def seeded() -> Harness:
    active = Harness()
    await active.seed()
    return active


def candidate_set() -> CandidateSet:
    return CandidateSet(
        version="caller-candidates-1",
        candidates=[
            Candidate(
                id="candidate-1",
                content=CANDIDATE_BODY,
                source="caller-reranker",
                source_version="1",
                score=0.5,
            )
        ],
    )


def signature_text(func: object) -> str:
    function = cast("Callable[..., object]", func)
    try:
        hints: dict[str, object] = dict(get_type_hints(function))
    except (TypeError, NameError):
        hints = dict(getattr(function, "__annotations__", {}))
    try:
        parameters = list(inspect.signature(function).parameters.values())
    except (TypeError, ValueError):
        parameters = []
    parts = [str(value) for value in hints.values()]
    parts.extend(str(parameter.annotation) for parameter in parameters)
    return " ".join(parts)


def public_functions(holder: object) -> list[tuple[str, object]]:
    return [
        (name, member)
        for name, member in inspect.getmembers(holder, inspect.isfunction)
        if not name.startswith("_")
    ]


def memory_input() -> MemoryCreateInput:
    return MemoryCreateInput(
        key="safety.no_secrets",
        kind=MemoryKind.CONSTRAINT,
        content=CONSTRAINT_BODY,
        polarity=Polarity.NEGATIVE,
        confidence=1.0,
        actor="user",
        reason="explicit statement",
    )


@pytest.mark.asyncio
async def test_context_audit_carries_only_the_frozen_whitelist() -> None:
    active = await seeded()
    await active.contexts.resolve_context(
        ContextRequest(subject=active.ref, query=QUERY_TEXT, token_budget=64)
    )

    assert [event.action for event in active.audit.events] == ["context.resolve"]
    event = active.audit.events[0]
    assert set(event.metadata) == CONTEXT_AUDIT_KEYS
    assert_no_body(event.model_dump(mode="json"))
    assert event.metadata["query_length"] == len(QUERY_TEXT)
    assert event.metadata["query_hash"] != QUERY_TEXT
    assert len(str(event.metadata["request_digest"])) == 64

    snapshot = active.metrics.snapshot()
    # token_budget=64 cannot hold this bundle, so the only label value that varies is
    # the boolean truncation flag; both stay inside the fixed label vocabulary.
    assert set(snapshot["counters"]) == {
        "context_builds_total{status=success,truncated=true}"
    }
    assert_no_body(snapshot)


@pytest.mark.asyncio
async def test_audit_sink_drops_body_and_credential_keys() -> None:
    event = AuditEvent(
        subject=subject_ref(),
        action="context.resolve",
        occurred_at=NOW,
        metadata={
            "query": QUERY_TEXT,
            "content": MEMORY_BODY,
            "nested": [{"excerpt": CONSTRAINT_BODY}, {"apiKey": CANDIDATE_BODY}],
            "token": CANDIDATE_BODY,
            "kept_count": 3,
        },
    )
    # Body/credential keys are dropped at every nesting level, and the surviving keys
    # keep only non-text values.
    assert set(event.metadata) == {"kept_count", "nested"}
    assert event.metadata["nested"] == [{}, {}]
    assert_no_body(event.model_dump(mode="json"))


@pytest.mark.asyncio
async def test_failed_context_build_records_nothing() -> None:
    clock = FakeClock(NOW)
    factory = InMemoryUnitOfWorkFactory()
    metrics = MetricsRegistry()
    audit = AuditRecorder()
    service = ContextService(
        factory,
        clock,
        SubjectService(factory, clock),
        audit_sink=audit,
        metrics=metrics,
    )
    with pytest.raises(Exception, match="subject does not exist"):
        await service.resolve_context(
            ContextRequest(subject=subject_ref("never-created"), query=QUERY_TEXT)
        )
    assert metrics.snapshot()["counters"] == {}
    assert audit.events == []


def test_handoff_types_are_data_only_and_frozen() -> None:
    assert set(ContextAnalysisInput.model_fields) == {"bundle", "candidates"}
    assert set(Candidate.model_fields) == {
        "id",
        "content",
        "metadata",
        "score",
        "source",
        "source_version",
    }
    assert set(CandidateSet.model_fields) == {"version", "candidates"}
    for model in (ContextAnalysisInput, Candidate, CandidateSet):
        assert model.model_config.get("frozen") is True
        assert model.model_config.get("extra") == "forbid"
        own_callables = {
            name for name, member in vars(model).items() if callable(member)
        }
        forbidden = {
            name
            for name in own_callables
            if any(
                token in name.casefold()
                for token in ("apply", "persist", "write", "ingest", "record", "save")
            )
        }
        assert forbidden == set()


def test_no_core_service_signature_mentions_the_handoff_or_candidates() -> None:
    for service in (ContextService, MemoryService, EventService, ProfileService):
        for name, member in public_functions(service):
            rendered = signature_text(member)
            for token in ("Candidate", "ContextAnalysisInput"):
                assert token not in rendered, f"{service.__name__}.{name}"
    # The only Core-side touch point is the SDK helper, which builds the payload
    # locally and returns it; nothing on that group can consume or store it.
    handoff_members = [
        name
        for name, member in public_functions(ContextOperations)
        if "ContextAnalysisInput" in signature_text(member)
    ]
    assert handoff_members == ["analysis_input"]
    write_back_like = [
        name
        for name in dict(public_functions(ContextOperations))
        if any(
            token in name.casefold()
            for token in (
                "add",
                "ingest",
                "save",
                "persist",
                "record",
                "apply",
                "write",
            )
        )
    ]
    assert write_back_like == []


def test_public_api_exports_no_llm_or_prompt_surface() -> None:
    names = set(PUBLIC_API_EXPORTS)
    for token in ("llm", "prompt", "generate", "completion", "write_back", "apply"):
        assert {name for name in names if token in name.casefold()} == set()
    assert {"ContextAnalysisInput", "CandidateSet", "Candidate"} <= names


@pytest.mark.asyncio
async def test_export_and_job_records_stay_free_of_context_artifacts() -> None:
    active = await seeded()
    bundle = await active.contexts.resolve_context(
        ContextRequest(subject=active.ref, query=QUERY_TEXT)
    )
    analysis = ContextAnalysisInput(bundle=bundle, candidates=candidate_set())
    export = await active.subjects.export_subject(active.ref)

    payload = export.model_dump(mode="json")
    assert set(payload) == EXPORT_KEYS
    assert not {key for key in payload if "context" in key or "candidate" in key}
    # Export is the subject's own data portability surface, so memory bodies belong
    # there; what must never appear is anything the Context/Candidate handoff produced.
    assert CANDIDATE_BODY not in json.dumps(payload, ensure_ascii=False)
    assert QUERY_TEXT not in json.dumps(payload, ensure_ascii=False)
    assert MEMORY_BODY in json.dumps(payload, ensure_ascii=False)
    assert export.memories
    assert export.jobs == []
    # The candidate text exists only in the caller-owned handoff payload.
    assert CANDIDATE_BODY in json.dumps(
        analysis.candidates.model_dump(mode="json"), ensure_ascii=False
    )


@pytest.mark.asyncio
async def test_http_error_bodies_do_not_echo_submitted_text(tmp_path: Path) -> None:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "privacy.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token-a": "tenant-a"}),
        initialize_engine=False,
    )
    await engine.initialize()
    try:
        headers = {"Authorization": "Bearer token-a"}
        seeded_memory = await engine.memories.add(subject_ref(), memory_input())
        assert seeded_memory.id is not None
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            responses = [
                await client.post(
                    "/v1/subjects/privacy-user/context:resolve",
                    headers=headers,
                    json={
                        "query": QUERY_TEXT,
                        "token_budget": f"not-an-int {CANDIDATE_BODY}",
                    },
                ),
                await client.post(
                    "/v1/subjects/privacy-user/context:resolve",
                    headers=headers,
                    json={"recent_limit": 0, "topic": CONSTRAINT_BODY},
                ),
                await client.post(
                    "/v1/subjects/privacy-user/context:resolve",
                    headers=headers,
                    json={"query": QUERY_TEXT, "unexpected_field": CANDIDATE_BODY},
                ),
                await client.post(
                    "/v1/subjects/privacy-user/context:resolve",
                    headers=headers,
                    json={"query": QUERY_TEXT, "as_of": "2026-09-23T00:00:00"},
                ),
                await client.post(
                    "/v1/subjects/never-created/context:resolve",
                    headers=headers,
                    json={"query": QUERY_TEXT},
                ),
            ]
    finally:
        await engine.close()

    assert [response.status_code for response in responses] == [
        400,
        400,
        400,
        400,
        404,
    ]
    for response in responses:
        assert_no_body(response.json())
        for marker in BODY_MARKERS:
            assert marker not in response.text
