"""端到端 Context + Candidate 交接与"不回写"验证（Step 4.3）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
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
from personalization_core.domain.memory import PreferenceTarget
from personalization_core.ports.repositories import MemoryFilter, Page
from personalization_core.sdk import (
    AsyncPersonalizationClient,
    PersonalizationEngine,
)
from tests.fixtures.in_memory import InMemoryStore, InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant-a"),
    namespace=Namespace("demo"),
    subject_id=SubjectId("user-1"),
)
MEMORY_ID = UUID(int=31)
CANDIDATE_BODY = "an unrelated candidate document about gardening"


async def _seed(factory: InMemoryUnitOfWorkFactory) -> None:
    from personalization_core.domain.memory import create_explicit_memory
    from personalization_core.domain.subjects import Subject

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
        await uow.memories.add(
            SUBJECT,
            create_explicit_memory(
                subject=SUBJECT,
                key="topic.python",
                kind=MemoryKind.PREFERENCE,
                content="prefers Python for data work",
                target=PreferenceTarget(dimension="topic", value_key="python"),
                polarity=Polarity.POSITIVE,
                now=NOW,
                memory_id=MEMORY_ID,
            ),
        )
        await uow.commit()


def _store_sizes(store: InMemoryStore) -> dict[str, int]:
    return {
        "events": len(store.events),
        "evidence": len(store.evidence),
        "memories": len(store.memories),
        "states": len(store.states),
        "profiles": len(store.profiles),
        "runs": len(store.runs),
    }


async def test_embedded_handoff_composes_locally_and_writes_nothing() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await _seed(factory)
    clock_engine = PersonalizationEngine.from_components(uow_factory=factory)
    request = ContextRequest(subject=SUBJECT, topic="python")
    bundle = await clock_engine.context.resolve(request)
    before = _store_sizes(factory.store)

    handoff = await clock_engine.context.analysis_input(
        request,
        [
            Candidate(
                id="doc-1",
                content=CANDIDATE_BODY,
                metadata={"rank": 1},
                source="caller-index",
                source_version="2026.09",
            )
        ],
    )
    assert isinstance(handoff, ContextAnalysisInput)
    assert [hit.memory.id for hit in handoff.bundle.memories] == [
        hit.memory.id for hit in bundle.memories
    ]
    assert handoff.bundle.query_hash == bundle.query_hash
    assert handoff.bundle.evidence_ids == bundle.evidence_ids
    assert _store_sizes(factory.store) == before
    stored_contents = [memory.content for memory in factory.store.memories.values()]
    assert CANDIDATE_BODY not in stored_contents
    assert CANDIDATE_BODY not in json.dumps(stored_contents)
    restored = ContextAnalysisInput.model_validate_json(handoff.model_dump_json())
    assert restored == handoff
    assert set(restored.model_dump(mode="json")) == {"bundle", "candidates"}
    await clock_engine.close()


async def test_http_and_remote_entry_points_share_the_handoff(tmp_path: Path) -> None:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "handoff.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator({"token-a": "tenant-a"}),
        initialize_engine=False,
    )
    await engine.initialize()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as http:
            headers = {
                "Authorization": "Bearer token-a",
                "x-namespace": "demo",
            }
            created = await http.post(
                "/v1/subjects/user-1/memories",
                headers=headers,
                json={
                    "key": "topic.python",
                    "kind": "preference",
                    "content": "prefers Python for data work",
                    "polarity": "positive",
                    "scope": "global",
                    "confidence": 1.0,
                },
            )
            assert created.status_code == 201
            resolved = await http.post(
                "/v1/subjects/user-1/context:resolve",
                headers=headers,
                json={"recent_limit": 5, "long_term_limit": 10},
            )
            assert resolved.status_code == 200
            server_bundle: dict[str, Any] = resolved.json()["data"]
            assert server_bundle["memories"][0]["memory"]["id"]

        async with AsyncPersonalizationClient(
            base_url="http://test",
            api_key="token-a",
            tenant_id="tenant-a",
            namespace="demo",
            transport=httpx.ASGITransport(app=app),
        ) as remote:
            handoff = await remote.context.analysis_input(
                "user-1",
                CandidateSet(
                    version="v1",
                    candidates=[
                        Candidate(
                            id="doc-1",
                            content=CANDIDATE_BODY,
                            metadata={"rank": 1},
                            source="caller-index",
                            source_version="2026.09",
                        )
                    ],
                ),
                recent_limit=5,
                long_term_limit=10,
            )
        assert handoff.candidates.version == "v1"
        remote_dump = handoff.bundle.model_dump(mode="json")
        server_dump = dict(server_bundle)
        for key in ("generated_at", "metadata"):
            remote_dump.pop(key)
            server_dump.pop(key)
        assert remote_dump == server_dump
        assert handoff.bundle.metadata is not None
        assert handoff.bundle.metadata.token_estimator_name == "utf8-char-approx"
        assert CANDIDATE_BODY not in handoff.bundle.model_dump_json()
    finally:
        await engine.close()


async def test_structured_candidate_decisions_need_an_explicit_write_path() -> None:
    """A model answer never becomes a fact by building Context."""

    factory = InMemoryUnitOfWorkFactory()
    await _seed(factory)
    engine = PersonalizationEngine.from_components(uow_factory=factory)
    request = ContextRequest(subject=SUBJECT)
    before = _store_sizes(factory.store)
    handoff = await engine.context.analysis_input(request, [])
    assert handoff.candidates.candidates == []
    assert _store_sizes(factory.store) == before

    async with factory() as uow:
        memories = await uow.memories.list(
            SUBJECT, MemoryFilter(), Page(limit=50, offset=0)
        )
    assert [memory.id for memory in memories] == [MEMORY_ID]
    await engine.close()
