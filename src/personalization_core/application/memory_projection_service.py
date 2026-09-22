"""Replayable Memory assertion projection and its transaction helpers."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID, uuid4

from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryAuthority,
    MemoryKind,
    MemoryState,
    Polarity,
)
from personalization_core.domain.errors import SubjectNotFoundError
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureState
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.memory import (
    MemoryAssertion,
    MemoryRecord,
    MemoryRevision,
    PreferenceTarget,
    create_inferred_memory,
    expire_memory,
    to_revision_snapshot,
)
from personalization_core.domain.types import UtcDatetime
from personalization_core.ports.clock import Clock
from personalization_core.ports.repositories import (
    FeatureStateFilter,
    MemoryFilter,
    Page,
)
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory

from .dto import MemoryConsolidationResult, MemoryProjectionResult
from .subject_service import SubjectService


async def ensure_assertion_evidence(
    uow: UnitOfWork,
    subject: SubjectRef,
    memory: MemoryRecord,
    *,
    revision: int,
    assertion_type: str,
    actor: str,
    occurred_at: UtcDatetime,
    imported_baseline: bool = False,
) -> Evidence:
    source_type = (
        EvidenceSourceType.IMPORT if imported_baseline else EvidenceSourceType.SYSTEM
    )
    source_ref = f"memory:{memory.id}:assertion:{revision}"
    existing = await uow.evidence.get_by_source(subject, source_type.value, source_ref)
    if existing is not None:
        return existing
    evidence = Evidence(
        id=uuid4(),
        subject=subject,
        source_type=source_type,
        source_ref=source_ref,
        event_id=None,
        excerpt=None,
        metadata={
            "assertion_type": assertion_type,
            "actor": actor,
            "imported_baseline": imported_baseline,
        },
        occurred_at=occurred_at,
        created_at=occurred_at,
    )
    await uow.evidence.add(subject, evidence)
    return evidence


async def append_memory_assertion(
    uow: UnitOfWork,
    memory: MemoryRecord,
    *,
    actor: str,
    reason: str,
    assertion_type: str,
    occurred_at: UtcDatetime,
    evidence: Evidence | None = None,
    imported_baseline: bool = False,
) -> Evidence:
    """Append assertion metadata before the Memory projection write."""

    assertion_evidence = evidence or await ensure_assertion_evidence(
        uow,
        memory.subject,
        memory,
        revision=memory.revision,
        assertion_type=assertion_type,
        actor=actor,
        occurred_at=occurred_at,
        imported_baseline=imported_baseline,
    )
    normalized = json.dumps(
        {
            "key": memory.key,
            "kind": memory.kind.value,
            "content": memory.content,
            "target": memory.target.model_dump(mode="json") if memory.target else None,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    await uow.memory_assertions.add(
        memory.subject,
        MemoryAssertion(
            id=uuid4(),
            subject=memory.subject,
            logical_memory_id=memory.id,
            revision=memory.revision,
            assertion_type=assertion_type,
            normalized_content=normalized,
            snapshot=to_revision_snapshot(memory),
            actor=actor,
            reason=reason,
            occurred_at=occurred_at,
            evidence_id=assertion_evidence.id,
            imported_baseline=imported_baseline,
        ),
    )
    return assertion_evidence


class MemoryProjectionService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subject_service: SubjectService,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subject_service = subject_service

    async def rebuild(
        self,
        subject: SubjectRef,
        *,
        memory_id: UUID | None = None,
        as_of: UtcDatetime | None = None,
    ) -> MemoryProjectionResult:
        effective_as_of = as_of or self._clock.now()
        async with self._uow_factory() as uow:
            await self._require_subject(uow, subject)
            assertions = list(await uow.memory_assertions.list_all(subject))
            current = list(await uow.memories.list(subject, MemoryFilter(), Page(200)))
            current_by_id = {item.id: item for item in current}
            logical_ids = set(current_by_id) | {
                assertion.logical_memory_id for assertion in assertions
            }
            if memory_id is not None:
                logical_ids &= {memory_id}

            imported_count = 0
            for logical_id in sorted(logical_ids, key=str):
                memory = current_by_id.get(logical_id)
                history = [
                    assertion
                    for assertion in assertions
                    if assertion.logical_memory_id == logical_id
                ]
                if memory is not None and not history:
                    evidence = await ensure_assertion_evidence(
                        uow,
                        subject,
                        memory,
                        revision=memory.revision,
                        assertion_type="imported_baseline",
                        actor="memory-projection",
                        occurred_at=effective_as_of,
                        imported_baseline=True,
                    )
                    await append_memory_assertion(
                        uow,
                        memory,
                        actor="memory-projection",
                        reason="import v0.2 Memory baseline",
                        assertion_type="imported_baseline",
                        occurred_at=effective_as_of,
                        evidence=evidence,
                        imported_baseline=True,
                    )
                    await uow.memories.bind_evidence(subject, memory.id, evidence.id)
                    history = list(
                        await uow.memory_assertions.list(subject, logical_id)
                    )
                    assertions.extend(history)
                    imported_count += 1
                history = [
                    item for item in history if item.occurred_at <= effective_as_of
                ]
                history.sort(
                    key=lambda item: (item.revision, item.occurred_at, str(item.id))
                )
                for assertion in history:
                    snapshot = MemoryRecord.model_validate(
                        assertion.snapshot, strict=False
                    )
                    if memory is None:
                        await uow.memories.add(subject, snapshot)
                        memory = snapshot
                        current_by_id[logical_id] = snapshot
                    elif assertion.revision > memory.revision:
                        if assertion.revision != memory.revision + 1:
                            continue
                        await uow.memories.update(subject, snapshot, memory.revision)
                        memory = snapshot
                        current_by_id[logical_id] = snapshot
            await uow.commit()

        digest_payload = [
            {
                "id": str(item.id),
                "revision": item.revision,
                "snapshot": item.snapshot,
            }
            for item in sorted(
                assertions,
                key=lambda value: (str(value.logical_memory_id), value.revision),
            )
            if item.logical_memory_id in logical_ids
            and item.occurred_at <= effective_as_of
        ]
        digest = hashlib.sha256(
            json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return MemoryProjectionResult(
            memory_count=len(logical_ids),
            assertion_count=len(digest_payload),
            imported_baseline_count=imported_count,
            applied_revision_count=len(digest_payload),
            as_of=effective_as_of,
            projection_digest=digest,
        )

    async def _require_subject(self, uow: UnitOfWork, subject: SubjectRef) -> None:
        if await uow.subjects.get_by_ref(subject) is None:
            raise SubjectNotFoundError("subject does not exist")


class MemoryConsolidationService:
    """Turn established Feature states into governed inferred Memory candidates."""

    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subject_service: SubjectService,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subject_service = subject_service

    async def consolidate(
        self,
        subject: SubjectRef,
        *,
        pipeline_name: str,
        pipeline_version: str,
        as_of: UtcDatetime | None = None,
    ) -> MemoryConsolidationResult:
        effective_as_of = as_of or self._clock.now()
        producer = f"feature-consolidation:{pipeline_name}"
        source_prefix = f"{pipeline_name}@{pipeline_version}"
        created = updated = skipped = expired = 0
        async with self._uow_factory() as uow:
            await self._require_subject(uow, subject)
            states = await uow.features.list_states(
                subject,
                FeatureStateFilter(
                    pipeline_name=pipeline_name,
                    pipeline_version=pipeline_version,
                ),
            )
            eligible: dict[str, FeatureState] = {}
            for state in states:
                key = self._memory_key(state)
                if (
                    state.status is FeatureStateStatus.ESTABLISHED
                    and (state.valid_from or state.first_evidence_at) <= effective_as_of
                    and (
                        state.valid_until is None or state.valid_until > effective_as_of
                    )
                ):
                    eligible[key] = state

            existing = list(
                await uow.memories.list(
                    subject,
                    MemoryFilter(
                        authority=MemoryAuthority.INFERRED,
                        states=frozenset({MemoryState.CANDIDATE, MemoryState.EXPIRED}),
                    ),
                    Page(200),
                )
            )
            by_key = {
                self._memory_key_from_record(item): item
                for item in existing
                if item.target is not None
            }
            for feature_key, state in sorted(eligible.items()):
                prior = by_key.get(feature_key)
                if prior is not None and prior.state is MemoryState.EXPIRED:
                    prior = None
                if prior is None:
                    candidate = create_inferred_memory(
                        subject=subject,
                        candidate=self._candidate(state),
                        evidence_count=len(state.evidence_ids),
                        now=effective_as_of,
                        producer_name=producer,
                        producer_version=pipeline_version,
                        source_feature_keys=[f"{source_prefix}:{feature_key}"],
                    )
                    evidence = await ensure_assertion_evidence(
                        uow,
                        subject,
                        candidate,
                        revision=1,
                        assertion_type="feature_consolidation",
                        actor=producer,
                        occurred_at=effective_as_of,
                    )
                    await append_memory_assertion(
                        uow,
                        candidate,
                        actor=producer,
                        reason="established Feature consolidation",
                        assertion_type="feature_consolidation",
                        occurred_at=effective_as_of,
                        evidence=evidence,
                    )
                    await uow.memories.add(subject, candidate)
                    await uow.memories.bind_evidence(subject, candidate.id, evidence.id)
                    for evidence_id in state.evidence_ids:
                        await uow.memories.bind_evidence(
                            subject, candidate.id, evidence_id
                        )
                    await uow.memory_revisions.add(
                        subject,
                        MemoryRevision(
                            id=uuid4(),
                            subject=subject,
                            memory_id=candidate.id,
                            revision=1,
                            snapshot=to_revision_snapshot(candidate),
                            actor=producer,
                            reason="established Feature consolidation",
                            created_at=effective_as_of,
                        ),
                    )
                    created += 1
                else:
                    evidence_ids = set(
                        await uow.memories.list_evidence_ids(subject, prior.id)
                    )
                    missing = [
                        item for item in state.evidence_ids if item not in evidence_ids
                    ]
                    changed = (
                        bool(missing)
                        or prior.confidence != state.confidence
                        or prior.valid_until != state.valid_until
                    )
                    if not changed:
                        skipped += 1
                        continue
                    updated_memory = prior.model_copy(
                        update={
                            "confidence": state.confidence,
                            "valid_from": state.valid_from or state.first_evidence_at,
                            "valid_until": state.valid_until,
                            "evidence_count": prior.evidence_count + len(missing),
                            "revision": prior.revision + 1,
                            "updated_at": effective_as_of,
                        }
                    )
                    updated_memory = MemoryRecord.model_validate(
                        updated_memory.model_dump()
                    )
                    evidence = await ensure_assertion_evidence(
                        uow,
                        subject,
                        updated_memory,
                        revision=updated_memory.revision,
                        assertion_type="feature_consolidation",
                        actor=producer,
                        occurred_at=effective_as_of,
                    )
                    await append_memory_assertion(
                        uow,
                        updated_memory,
                        actor=producer,
                        reason="updated established Feature consolidation",
                        assertion_type="feature_consolidation",
                        occurred_at=effective_as_of,
                        evidence=evidence,
                    )
                    await uow.memories.update(subject, updated_memory, prior.revision)
                    await uow.memories.bind_evidence(subject, prior.id, evidence.id)
                    for evidence_id in missing:
                        await uow.memories.bind_evidence(subject, prior.id, evidence_id)
                    updated += 1

            for feature_key, prior in by_key.items():
                if feature_key in eligible or prior.state is not MemoryState.CANDIDATE:
                    continue
                transitioned = expire_memory(
                    prior,
                    expected_revision=prior.revision,
                    actor=producer,
                    reason="source Feature downgraded or expired",
                    now=effective_as_of,
                )
                evidence = await ensure_assertion_evidence(
                    uow,
                    subject,
                    transitioned.memory,
                    revision=transitioned.memory.revision,
                    assertion_type="feature_expiry",
                    actor=producer,
                    occurred_at=effective_as_of,
                )
                await append_memory_assertion(
                    uow,
                    transitioned.memory,
                    actor=producer,
                    reason="source Feature downgraded or expired",
                    assertion_type="feature_expiry",
                    occurred_at=effective_as_of,
                    evidence=evidence,
                )
                await uow.memories.update(subject, transitioned.memory, prior.revision)
                await uow.memories.bind_evidence(subject, prior.id, evidence.id)
                expired += 1
            await uow.commit()
        return MemoryConsolidationResult(
            pipeline_name=pipeline_name,
            pipeline_version=pipeline_version,
            as_of=effective_as_of,
            created_count=created,
            updated_count=updated,
            expired_count=expired,
            skipped_count=skipped,
        )

    @staticmethod
    def _memory_key(state: FeatureState) -> str:
        return f"{state.dimension}:{state.value_key}"

    @staticmethod
    def _memory_key_from_record(memory: MemoryRecord) -> str:
        return (
            f"{memory.target.dimension}:{memory.target.value_key}"
            if memory.target
            else memory.key
        )

    @staticmethod
    def _candidate(state: FeatureState):
        from personalization_core.domain.memory import MemoryCandidate

        return MemoryCandidate(
            key=f"feature:{state.dimension}:{state.value_key}",
            kind=MemoryKind.PREFERENCE,
            content=f"prefers {state.value_key}",
            structured_value={
                "dimension": state.dimension,
                "value_key": state.value_key,
            },
            target=PreferenceTarget(
                dimension=state.dimension, value_key=state.value_key
            ),
            polarity=(
                Polarity.POSITIVE
                if state.long_term_score > 0
                else Polarity.NEGATIVE
                if state.long_term_score < 0
                else Polarity.UNKNOWN
            ),
            confidence=state.confidence,
            valid_from=state.valid_from or state.first_evidence_at,
            valid_until=state.valid_until,
        )

    async def _require_subject(self, uow: UnitOfWork, subject: SubjectRef) -> None:
        if await uow.subjects.get_by_ref(subject) is None:
            raise SubjectNotFoundError("subject does not exist")


RebuildMemoryService = MemoryProjectionService
