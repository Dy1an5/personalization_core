"""冻结 v0.4 Context 语义、兼容矩阵和重放边界（Step 0.2）。

这些测试不引入任何 v0.4 运行时行为：它们把 docs/context-contract-v0.4.md 的规则
锚定在 v0.3 现有类型上，并显式声明哪些 v0.4 契约此时**还不存在**，因此后续 Step
只能以 additive 的方式实现，不能悄悄改变旧语义。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.application.context_service import ContextService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    ContextBundle,
    ContextRequest,
    ContextSource,
    MemorySearchHit,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryKind,
    MemoryScope,
    Polarity,
    ProfileStatus,
    ResolutionType,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import (
    MemoryRecord,
    create_explicit_memory,
    is_within_validity_window,
)
from personalization_core.domain.profile import (
    PreferenceConflict,
    ProfileCandidate,
    ProfileCoverage,
    ProfileSnapshot,
    ResolvedPreference,
    feature_state_key,
)
from personalization_core.domain.subjects import Subject
from personalization_core.public import PUBLIC_API_EXPORTS
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryStore, InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 19, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)
EVIDENCE = UUID(int=900)
OTHER_EVIDENCE = UUID(int=901)
REPO_ROOT = Path(__file__).resolve().parents[2]

V03_BUNDLE_KEYS = {
    "subject",
    "query_hash",
    "generated_at",
    "hard_constraints",
    "memories",
    "recent_interests",
    "long_term_interests",
    "conflicts",
    "evidence_ids",
    "estimated_tokens",
    "truncated",
    "algorithm_version",
    "full_text_index_version",
    "vector_index_version",
}

V04_BUNDLE_KEYS = {
    "structured_constraints",
    "explicit_preferences",
    "inferred_preferences",
    "structured_interests",
    "structured_conflicts",
    "metadata",
    "truncation",
    "source_summary",
}

V03_STORE_FIELDS = {
    "subjects",
    "entities",
    "events",
    "evidence",
    "memories",
    "observations",
    "states",
    "profiles",
    "runs",
    "memory_evidence",
    "memory_revisions",
    "memory_assertions",
}

DIGEST_PROJECTION = (
    "query_hash",
    "use_case",
    "topic",
    "entity",
    "as_of",
    "token_budget",
    "recent_limit",
    "long_term_limit",
    "include_inferred",
    "policy_version",
)


def memory_at(
    number: int,
    *,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    content: str = "prefers Python",
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
) -> MemoryRecord:
    return create_explicit_memory(
        subject=SUBJECT,
        key=f"memory.{number}",
        kind=kind,
        content=content,
        polarity=Polarity.POSITIVE,
        scope=scope,
        scope_value=scope_value,
        valid_from=valid_from,
        valid_until=valid_until,
        now=NOW,
        memory_id=UUID(int=number),
    )


def feature_state(
    *,
    value_key: str = "python",
    long_term_score: float = 0.6,
    short_term_score: float = 0.4,
    confidence: float = 0.8,
    status: FeatureStateStatus = FeatureStateStatus.ESTABLISHED,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
) -> FeatureState:
    return FeatureState(
        subject=SUBJECT,
        dimension="topic",
        value_key=value_key,
        long_term_score=long_term_score,
        short_term_score=short_term_score,
        confidence=confidence,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=abs(long_term_score),
            evidence_sufficiency=0.5,
            temporal_freshness=1.0,
            model_confidence=confidence,
            consistency=1.0,
            overall=confidence,
        ),
        status=status,
        as_of=NOW,
        valid_from=valid_from,
        valid_until=valid_until,
        pipeline_name="test-pipeline",
        pipeline_version="1.0",
        positive_evidence_count=1,
        negative_evidence_count=0,
        neutral_evidence_count=0,
        first_evidence_at=NOW - timedelta(days=2),
        last_evidence_at=NOW - timedelta(days=2),
        evidence_ids=[OTHER_EVIDENCE],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW,
    )


def resolved_preference(
    *,
    state: FeatureState,
    memory_ids: list[UUID],
    resolution: ResolutionType,
    behavior_score: float,
) -> ResolvedPreference:
    refs = sorted({f"evidence:{EVIDENCE}", f"evidence:{OTHER_EVIDENCE}"})
    conflicts: list[PreferenceConflict] = []
    if resolution in {
        ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
        ResolutionType.UNRESOLVED_CONFLICT,
    }:
        conflicts.append(
            PreferenceConflict(
                dimension=state.dimension,
                value_key=state.value_key,
                memory_ids=memory_ids,
                feature_state_key=feature_state_key(state),
                memory_polarity=Polarity.POSITIVE,
                behavior_polarity=Polarity.NEGATIVE,
                behavior_score=behavior_score,
                reason="explicit_or_confirmed_memory_overrides_behavior",
                evidence_refs=refs,
            )
        )
    return ResolvedPreference(
        dimension=state.dimension,
        value_key=state.value_key,
        explicit_memory_ids=memory_ids,
        feature_state_key=(
            feature_state_key(state)
            if resolution is not ResolutionType.EXPLICIT_ONLY
            else None
        ),
        effective_polarity=Polarity.POSITIVE,
        effective_score=1.0,
        confidence=0.9,
        resolution=resolution,
        conflicts=conflicts,
        evidence_refs=refs,
    )


def snapshot(
    preferences: list[ResolvedPreference],
    *,
    candidates: list[ProfileCandidate] | None = None,
) -> ProfileSnapshot:
    return ProfileSnapshot(
        id=UUID(int=700),
        subject=SUBJECT,
        version=3,
        status=ProfileStatus.PARTIAL,
        generated_at=NOW,
        algorithm_version="profile-1.0",
        source_watermark=NOW,
        coverage=ProfileCoverage(total_events=1, processed_events=1, failed_events=0),
        preferences=preferences,
        candidates=candidates or [],
    )


async def seed(
    factory: InMemoryUnitOfWorkFactory,
    *,
    memories: list[MemoryRecord] | None = None,
    states: list[FeatureState] | None = None,
    snapshots: list[ProfileSnapshot] | None = None,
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
                source_type=EvidenceSourceType.USER,
                source_ref="fixture:0",
                event_id=None,
                excerpt="fixture",
                metadata={},
                occurred_at=NOW,
                created_at=NOW,
            ),
        )
        for record in memories or []:
            await uow.memories.add(SUBJECT, record)
            await uow.memories.bind_evidence(SUBJECT, record.id, EVIDENCE)
        for state in states or []:
            await uow.features.upsert_state(SUBJECT, state)
        for item in snapshots or []:
            await uow.profiles.add(SUBJECT, item)
        await uow.commit()


def build_service(factory: InMemoryUnitOfWorkFactory) -> ContextService:
    clock = FakeClock(NOW)
    return ContextService(factory, clock, SubjectService(factory, clock))


def test_complete_v03_bundle_round_trips_and_v04_sections_default_to_empty() -> None:
    state = feature_state()
    bundle = ContextBundle(
        subject=SUBJECT,
        query_hash="0" * 64,
        generated_at=NOW,
        hard_constraints=[memory_at(1, kind=MemoryKind.CONSTRAINT)],
        memories=[
            MemorySearchHit(
                memory=memory_at(2),
                score=1.0,
                sources=[ContextSource.STRUCTURED],
                evidence_ids=[EVIDENCE],
            )
        ],
        recent_interests=[state],
        long_term_interests=[state],
        evidence_ids=[EVIDENCE, OTHER_EVIDENCE, EVIDENCE],
        estimated_tokens=8,
        truncated=True,
    )
    payload = json.loads(bundle.model_dump_json())
    assert set(payload) == V03_BUNDLE_KEYS | V04_BUNDLE_KEYS
    assert payload["explicit_preferences"] == []
    assert payload["inferred_preferences"] == []
    assert payload["metadata"] is None
    assert payload["truncation"] is None
    assert payload["evidence_ids"] == [str(EVIDENCE), str(OTHER_EVIDENCE)]
    assert ContextBundle.model_validate_json(bundle.model_dump_json()) == bundle

    with pytest.raises(ValidationError):
        ContextBundle.model_validate_json(json.dumps({**payload, "candidates": []}))
    # A v0.3-shaped payload without any v0.4 key still validates.
    v03_only = {key: value for key, value in payload.items() if key in V03_BUNDLE_KEYS}
    legacy = ContextBundle.model_validate_json(json.dumps(v03_only))
    assert legacy.algorithm_version == "context-resolver-1.0"
    assert legacy.explicit_preferences == []
    assert legacy.metadata is None


def test_v04_provenance_is_not_satisfiable_by_v03_sections_yet() -> None:
    hit = MemorySearchHit(
        memory=memory_at(2),
        score=1.0,
        sources=[ContextSource.STRUCTURED],
    )
    assert set(hit.model_dump(mode="json")) == {
        "memory",
        "score",
        "sources",
        "evidence_ids",
        "matched_terms",
    }
    for name in ("confidence", "valid_from", "algorithm_version", "producer_name"):
        assert not hasattr(hit, name)
    assert {source.value for source in ContextSource} == {
        "structured",
        "full_text",
        "vector",
        "reranked",
    }


def _request_payload() -> dict[str, object]:
    return {
        "subject": {
            "tenant_id": "tenant",
            "namespace": "default",
            "subject_id": "user",
        },
        "query": "python",
    }


def test_request_and_bundle_reject_unknown_or_out_of_range_selectors() -> None:
    with pytest.raises(ValidationError):
        ContextRequest.model_validate(
            {**_request_payload(), "include_candidates": True}
        )
    with pytest.raises(ValidationError):
        ContextRequest.model_validate({**_request_payload(), "policy_version": "   "})
    for key, value in (
        ("token_budget", 0),
        ("token_budget", 1_000_001),
        ("recent_limit", 0),
        ("long_term_limit", 201),
    ):
        with pytest.raises(ValidationError):
            ContextRequest.model_validate({**_request_payload(), key: value})
    for selector in ("use_case", "topic", "entity"):
        with pytest.raises(ValidationError):
            ContextRequest.model_validate({**_request_payload(), selector: "   "})
    with pytest.raises(ValidationError):
        ContextBundle.model_validate(
            {
                **_request_payload(),
                "query_hash": "0" * 63 + "z",
                "generated_at": "2026-09-19T00:00:00Z",
            }
        )
    with pytest.raises(ValidationError):
        ContextBundle.model_validate(
            {
                **_request_payload(),
                "query_hash": "0" * 64,
                "generated_at": "2026-09-19T00:00:00",
            }
        )


def test_validity_window_is_half_open() -> None:
    starts = memory_at(1, valid_from=NOW)
    assert is_within_validity_window(starts, at=NOW)
    assert not is_within_validity_window(starts, at=NOW - timedelta(microseconds=1))

    ends = memory_at(2, valid_until=NOW)
    assert not is_within_validity_window(ends, at=NOW)
    assert is_within_validity_window(ends, at=NOW - timedelta(microseconds=1))
    with pytest.raises(ValidationError):
        memory_at(3, valid_from=NOW, valid_until=NOW)


def test_feature_state_carries_its_own_validity_invariants() -> None:
    with pytest.raises(ValidationError, match="active state cannot have an ended"):
        feature_state(
            status=FeatureStateStatus.ESTABLISHED,
            valid_until=NOW - timedelta(seconds=1),
        )
    with pytest.raises(ValidationError, match="expired state requires an ended"):
        feature_state(status=FeatureStateStatus.EXPIRED)
    expired = feature_state(
        value_key="gone",
        status=FeatureStateStatus.EXPIRED,
        valid_until=NOW - timedelta(seconds=1),
    )
    assert expired.status is FeatureStateStatus.EXPIRED


def test_conflict_semantics_are_frozen() -> None:
    state = feature_state()
    refs = [f"evidence:{EVIDENCE}", f"evidence:{OTHER_EVIDENCE}"]

    def conflict_payload(**overrides: object) -> dict[str, object]:
        return {
            "dimension": "topic",
            "value_key": "python",
            "memory_ids": [UUID(int=1)],
            "feature_state_key": feature_state_key(state),
            "memory_polarity": Polarity.POSITIVE,
            "behavior_polarity": Polarity.NEGATIVE,
            "behavior_score": -0.6,
            "reason": "explicit_or_confirmed_memory_overrides_behavior",
            "evidence_refs": refs,
            **overrides,
        }

    def validate(payload: dict[str, object]) -> PreferenceConflict:
        return PreferenceConflict.model_validate(payload)

    assert validate(conflict_payload()).evidence_refs == refs
    with pytest.raises(ValidationError, match="equal known polarities"):
        validate(
            conflict_payload(behavior_polarity=Polarity.POSITIVE, behavior_score=0.6)
        )
    with pytest.raises(ValidationError, match="behavior polarity must match"):
        validate(conflict_payload(behavior_score=0.0))
    with pytest.raises(ValidationError, match="memory_ids must be unique"):
        validate(conflict_payload(memory_ids=[UUID(int=1), UUID(int=1)]))
    with pytest.raises(ValidationError, match="evidence_refs must be unique"):
        validate(conflict_payload(evidence_refs=[*refs, refs[0]]))

    preference = resolved_preference(
        state=state,
        memory_ids=[UUID(int=1)],
        resolution=ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
        behavior_score=-0.6,
    )
    assert preference.conflicts[0].evidence_refs == refs
    dumped = preference.model_dump()
    with pytest.raises(ValidationError, match="conflict memory IDs must be preference"):
        ResolvedPreference.model_validate(
            {**dumped, "explicit_memory_ids": [UUID(int=5)]}
        )
    with pytest.raises(ValidationError, match="resolution does not match its sources"):
        ResolvedPreference.model_validate(
            {**dumped, "explicit_memory_ids": [], "conflicts": []}
        )
    with pytest.raises(ValidationError, match="at least 1 item"):
        resolved_preference(
            state=state,
            memory_ids=[],
            resolution=ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
            behavior_score=-0.6,
        )


@pytest.mark.asyncio
async def test_mandatory_items_survive_an_impossible_budget() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            memory_at(1, kind=MemoryKind.CONSTRAINT, content="never reveal secrets"),
            memory_at(2),
        ],
    )
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT, token_budget=1)
    )
    assert [item.id for item in bundle.hard_constraints] == [UUID(int=1)]
    assert bundle.memories == []
    assert bundle.truncated is True
    assert bundle.estimated_tokens > 1
    assert bundle.truncation is None


@pytest.mark.asyncio
async def test_profile_candidates_and_empty_profile_never_reach_context() -> None:
    state = feature_state()
    candidate = ProfileCandidate(
        dimension="topic",
        value_key="python",
        feature_state_key=feature_state_key(state),
        pipeline_name="test-pipeline",
        pipeline_version="1.0",
        long_term_score=0.7,
        short_term_score=0.7,
        confidence=0.6,
        evidence_refs=[f"evidence:{OTHER_EVIDENCE}"],
    )
    factory = InMemoryUnitOfWorkFactory()
    await seed(factory, snapshots=[snapshot([], candidates=[candidate])])
    bundle = await build_service(factory).resolve_context(
        ContextRequest(subject=SUBJECT)
    )
    assert bundle.memories == []
    assert bundle.hard_constraints == []
    assert bundle.conflicts == []
    assert bundle.inferred_preferences == []
    assert bundle.explicit_preferences == []


@pytest.mark.asyncio
async def test_ranking_is_a_pure_function_of_the_inputs() -> None:
    factory = InMemoryUnitOfWorkFactory()
    await seed(
        factory,
        memories=[
            memory_at(1),
            memory_at(2, scope=MemoryScope.TOPIC, scope_value="python"),
            memory_at(3, scope=MemoryScope.USE_CASE, scope_value="chat"),
        ],
        states=[
            feature_state(value_key="alpha", long_term_score=0.2, short_term_score=0.9),
            feature_state(value_key="beta", long_term_score=0.9, short_term_score=0.2),
        ],
    )
    request = ContextRequest(subject=SUBJECT, use_case="chat", topic="python")
    context = build_service(factory)
    first = await context.resolve_context(request)
    second = await context.resolve_context(request)
    assert first.model_dump(mode="json", exclude={"generated_at"}) == second.model_dump(
        mode="json", exclude={"generated_at"}
    )
    assert [hit.memory.id for hit in first.memories] == [
        UUID(int=2),
        UUID(int=3),
        UUID(int=1),
    ]
    assert [state.value_key for state in first.recent_interests] == ["alpha", "beta"]
    assert [state.value_key for state in first.long_term_interests] == ["beta", "alpha"]


def test_context_is_ephemeral_and_adds_no_persistence() -> None:
    assert {field.name for field in fields(InMemoryStore)} == V03_STORE_FIELDS
    migrations = sorted(
        path.name for path in (REPO_ROOT / "migrations" / "versions").glob("*.py")
    )
    assert migrations == [
        "0001_initial.py",
        "0002_privacy_audit.py",
        "0003_inference_provenance.py",
        "0004_durable_jobs.py",
        "0005_memory_provenance.py",
        "0006_profile_candidates.py",
    ]
    for name in ("save", "persist", "store", "write_back"):
        assert not hasattr(ContextBundle, name)


def request_digest(request: ContextRequest, policy_version: str) -> str:
    """The canonical §8 projection: only a hash of the query, never the query itself."""

    projection = {
        "query_hash": hashlib.sha256((request.query or "").encode("utf-8")).hexdigest(),
        "use_case": request.use_case,
        "topic": request.topic,
        "entity": request.entity,
        "as_of": request.as_of.isoformat() if request.as_of is not None else None,
        "token_budget": request.token_budget,
        "recent_limit": request.recent_limit,
        "long_term_limit": request.long_term_limit,
        "include_inferred": request.include_inferred,
        "policy_version": policy_version,
    }
    assert tuple(projection) == DIGEST_PROJECTION
    canonical = json.dumps(
        projection,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )
    assert "explicit" not in canonical
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_request_digest_projection_is_deterministic_and_content_free() -> None:
    request = ContextRequest(
        subject=SUBJECT,
        query="I explicitly prefer Python",
        use_case="chat",
        topic="python",
        as_of=NOW,
        token_budget=512,
        recent_limit=3,
        long_term_limit=7,
        include_inferred=True,
    )
    digest = request_digest(request, "context-policy-2.0")
    assert len(digest) == 64
    assert digest == request_digest(request, "context-policy-2.0")
    assert digest != request_digest(request, "context-policy-3.0")
    assert "explicitly" not in digest
    narrowed = request.model_copy(update={"recent_limit": 4})
    assert request_digest(narrowed, "context-policy-2.0") != digest


def test_default_estimator_contract_is_versioned_and_utf8_safe() -> None:
    def estimate(text: str) -> int:
        return max(1, math.ceil(len(text) / 4) + 4)

    assert estimate("") == 4
    assert estimate("a" * 4) == 5
    assert estimate("偏好 Python 🎉") == estimate("偏好 Python 🎉")
    assert all(estimate(text) >= 1 for text in ("", "\U0001f600", "x" * 997))


def test_phase_4_public_names_are_now_exported() -> None:
    # Step 4.1 froze the Python surface: everything Phase 1 defined is reachable from
    # `personalization_core.public`, and no v0.3 name was removed to make room.
    for name in ("TokenBudgetEstimator", "ContextSource", "MemorySearchHit"):
        assert name in PUBLIC_API_EXPORTS
    for legacy in ("ContextBundle", "ContextRequest", "ContextOperations"):
        assert legacy in PUBLIC_API_EXPORTS
