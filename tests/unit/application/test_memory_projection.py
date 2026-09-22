from __future__ import annotations

from datetime import UTC, datetime

import pytest

from personalization_core.application.dto import MemoryCreateInput, MemoryPatchInput
from personalization_core.application.memory_projection_service import (
    MemoryProjectionService,
)
from personalization_core.application.memory_service import MemoryService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.enums import MemoryKind
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, 4, 0, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("projection-user"),
)


async def test_explicit_memory_assertions_replay_the_latest_projection() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    service = MemoryService(factory, clock, subjects)
    created = await service.add_memory(
        SUBJECT,
        MemoryCreateInput(key="language", kind=MemoryKind.PREFERENCE, content="Python"),
    )
    patched = await service.patch_memory(
        SUBJECT,
        created.id,
        MemoryPatchInput(expected_revision=1, content="Python 3"),
    )
    assert patched.revision == 2

    async with factory() as uow:
        assertions = await uow.memory_assertions.list(SUBJECT, created.id)
    assert [item.revision for item in assertions] == [1, 2]
    assert all(item.evidence_id for item in assertions)

    factory.store.memories.clear()
    projection = MemoryProjectionService(factory, clock, subjects)
    result = await projection.rebuild(SUBJECT, memory_id=created.id)
    assert result.assertion_count == 2
    async with factory() as uow:
        rebuilt = await uow.memories.get(SUBJECT, created.id)
    assert rebuilt is not None
    assert rebuilt.content == "Python 3"
    assert rebuilt.revision == 2


async def test_v02_memory_gets_one_visible_imported_baseline() -> None:
    factory = InMemoryUnitOfWorkFactory()
    clock = FakeClock(NOW)
    subjects = SubjectService(factory, clock)
    service = MemoryService(factory, clock, subjects)
    memory = await service.add_memory(
        SUBJECT,
        MemoryCreateInput(key="theme", kind=MemoryKind.PREFERENCE, content="dark"),
    )
    factory.store.memory_assertions.clear()
    projection = MemoryProjectionService(factory, clock, subjects)

    first = await projection.rebuild(SUBJECT, memory_id=memory.id)
    second = await projection.rebuild(SUBJECT, memory_id=memory.id)
    assert first.imported_baseline_count == 1
    assert second.imported_baseline_count == 0
    async with factory() as uow:
        assertions = await uow.memory_assertions.list(SUBJECT, memory.id)
    assert len(assertions) == 1
    assert assertions[0].imported_baseline is True
