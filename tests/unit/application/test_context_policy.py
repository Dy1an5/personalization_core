"""ContextPolicy 的过滤、来源映射和稳定排序（Step 2.2）。"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from personalization_core.application.context_policy import (
    ContextPolicy,
    ContextPolicyInput,
    RetrievalSignal,
)
from personalization_core.domain.context import ContextSource
from personalization_core.domain.enums import (
    FeatureStateStatus,
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    Polarity,
    ProfileStatus,
    ResolutionType,
)
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import MemoryRecord, create_explicit_memory
from personalization_core.domain.profile import (
    PreferenceConflict,
    ProfileCandidate,
    ProfileCoverage,
    ProfileSnapshot,
    ResolvedPreference,
    feature_state_key,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)
EVIDENCE = UUID(int=900)
OTHER_EVIDENCE = UUID(int=901)


def memory(
    number: int,
    *,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    authority: MemoryAuthority = MemoryAuthority.EXPLICIT,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    confidence: float = 1.0,
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
    updated_at: datetime = NOW,
) -> MemoryRecord:
    record = create_explicit_memory(
        subject=SUBJECT,
        key=f"memory.{number}",
        kind=kind,
        content=f"content {number}",
        polarity=Polarity.POSITIVE,
        scope=scope,
        scope_value=scope_value,
        confidence=confidence,
        valid_from=valid_from,
        valid_until=valid_until,
        now=updated_at,
        memory_id=UUID(int=number),
    )
    if authority is not MemoryAuthority.EXPLICIT:
        record = record.model_copy(update={"authority": authority})
    return record


def state(
    value_key: str = "python",
    *,
    dimension: str = "topic",
    long_term_score: float = 0.6,
    short_term_score: float = 0.4,
    confidence: float = 0.8,
    status: FeatureStateStatus = FeatureStateStatus.ESTABLISHED,
    valid_until: datetime | None = None,
    evidence_ids: list[UUID] | None = None,
) -> FeatureState:
    return FeatureState(
        subject=SUBJECT,
        dimension=dimension,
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
        valid_until=valid_until,
        pipeline_name="test-pipeline",
        pipeline_version="1.0",
        positive_evidence_count=1,
        negative_evidence_count=0,
        neutral_evidence_count=0,
        first_evidence_at=NOW - timedelta(days=2),
        last_evidence_at=NOW - timedelta(days=2),
        evidence_ids=evidence_ids or [OTHER_EVIDENCE],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW,
    )


def explicit_preference(
    memory_ids: list[UUID],
    *,
    value_key: str = "python",
    with_behavior: bool = False,
    state_key: str | None = None,
) -> ResolvedPreference:
    refs = sorted({f"evidence:{EVIDENCE}", f"evidence:{OTHER_EVIDENCE}"})
    resolution = (
        ResolutionType.ALIGNED if with_behavior else ResolutionType.EXPLICIT_ONLY
    )
    return ResolvedPreference(
        dimension="topic",
        value_key=value_key,
        explicit_memory_ids=memory_ids,
        feature_state_key=state_key if with_behavior else None,
        effective_polarity=Polarity.POSITIVE,
        effective_score=1.0,
        confidence=0.9,
        resolution=resolution,
        conflicts=[],
        evidence_refs=refs,
    )


def behavior_preference(
    feature: FeatureState,
    *,
    resolution: ResolutionType = ResolutionType.BEHAVIOR_ONLY,
    score: float = 0.5,
) -> ResolvedPreference:
    return ResolvedPreference(
        dimension=feature.dimension,
        value_key=feature.value_key,
        feature_state_key=feature_state_key(feature),
        effective_polarity=Polarity.POSITIVE if score > 0 else Polarity.NEGATIVE,
        effective_score=score,
        confidence=feature.confidence,
        resolution=resolution,
        evidence_refs=[f"evidence:{reference}" for reference in feature.evidence_ids],
    )


def conflict_preference(
    feature: FeatureState, memory_ids: list[UUID]
) -> ResolvedPreference:
    refs = sorted({f"evidence:{EVIDENCE}", f"evidence:{OTHER_EVIDENCE}"})
    conflict = PreferenceConflict(
        dimension=feature.dimension,
        value_key=feature.value_key,
        memory_ids=memory_ids,
        feature_state_key=feature_state_key(feature),
        memory_polarity=Polarity.POSITIVE,
        behavior_polarity=Polarity.NEGATIVE,
        behavior_score=feature.long_term_score,
        reason="explicit_or_confirmed_memory_overrides_behavior",
        evidence_refs=refs,
    )
    return ResolvedPreference(
        dimension=feature.dimension,
        value_key=feature.value_key,
        explicit_memory_ids=memory_ids,
        feature_state_key=feature_state_key(feature),
        effective_polarity=Polarity.POSITIVE,
        effective_score=1.0,
        confidence=0.9,
        resolution=ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
        conflicts=[conflict],
        evidence_refs=refs,
    )


def profile(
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
        algorithm_version="profile-resolver-2.0",
        source_watermark=NOW,
        coverage=ProfileCoverage(total_events=1, processed_events=1, failed_events=0),
        preferences=preferences,
        candidates=candidates or [],
    )


def request(
    *,
    memories: list[MemoryRecord] | None = None,
    states: list[FeatureState] | None = None,
    evidence: dict[UUID, list[UUID]] | None = None,
    snapshot: ProfileSnapshot | None = None,
    as_of: datetime = NOW,
    include_inferred: bool = False,
    recent_limit: int = 5,
    long_term_limit: int = 10,
    use_case: str | None = None,
    topic: str | None = None,
    entity: str | None = None,
    retrieval: dict[UUID, RetrievalSignal] | None = None,
) -> ContextPolicyInput:
    return ContextPolicyInput(
        as_of=as_of,
        include_inferred=include_inferred,
        recent_limit=recent_limit,
        long_term_limit=long_term_limit,
        memories=tuple(memories or []),
        feature_states=tuple(states or []),
        memory_evidence=evidence or {},
        profile=snapshot,
        use_case=use_case,
        topic=topic,
        entity=entity,
        retrieval=retrieval or {},
    )


def policy() -> ContextPolicy:
    return ContextPolicy()


def test_policy_is_versioned_and_takes_no_runtime_dependencies() -> None:
    tool = policy()
    assert (tool.name, tool.version) == ("context-policy", "context-policy-2.0")
    source_file = inspect.getsourcefile(tool.__class__) or ""
    assert "context_policy" in source_file
    assert "repositories" not in source_file
    assert list(inspect.signature(tool.select).parameters) == ["request"]
    module = inspect.getmodule(tool.__class__)
    assert module is not None
    source = inspect.getsource(module)
    for forbidden in ("UnitOfWork", "uow", "Embedder", "FullTextIndex", "VectorIndex"):
        assert forbidden not in source


def test_scope_matrix_and_global_visibility() -> None:
    memories = [
        memory(1),
        memory(2, scope=MemoryScope.USE_CASE, scope_value="chat"),
        memory(3, scope=MemoryScope.TOPIC, scope_value="python"),
        memory(4, scope=MemoryScope.ENTITY, scope_value="article:1"),
    ]
    selection = policy().select(request(memories=memories))
    assert [hit.memory.id for hit in selection.memories] == [UUID(int=1)]

    everything = policy().select(
        request(
            memories=memories,
            use_case="chat",
            topic="python",
            entity="article:1",
        )
    )
    assert [hit.memory.id for hit in everything.memories] == [
        UUID(int=4),
        UUID(int=3),
        UUID(int=2),
        UUID(int=1),
    ]


def test_validity_and_inferred_visibility_filters() -> None:
    selection = policy().select(
        request(
            memories=[
                memory(1),
                memory(2, valid_until=NOW),
                memory(3, valid_until=NOW - timedelta(microseconds=1)),
                memory(4, authority=MemoryAuthority.INFERRED),
                memory(5, authority=MemoryAuthority.CONFIRMED),
            ],
        )
    )
    assert [hit.memory.id for hit in selection.memories] == [
        UUID(int=1),
        UUID(int=5),
    ]

    lenient = policy().select(
        request(
            memories=[memory(1), memory(4, authority=MemoryAuthority.INFERRED)],
            include_inferred=True,
        )
    )
    assert [hit.memory.id for hit in lenient.memories] == [UUID(int=1), UUID(int=4)]


def test_hard_constraints_are_separated_and_keep_their_evidence() -> None:
    selection = policy().select(
        request(
            memories=[
                memory(1, kind=MemoryKind.CONSTRAINT),
                memory(2, kind=MemoryKind.INSTRUCTION),
                memory(
                    3, kind=MemoryKind.CONSTRAINT, authority=MemoryAuthority.INFERRED
                ),
                memory(4),
            ],
            evidence={
                UUID(int=1): [EVIDENCE],
                UUID(int=2): [OTHER_EVIDENCE],
            },
            include_inferred=True,
        )
    )
    assert [item.id for item in selection.hard_constraints] == [
        UUID(int=1),
        UUID(int=2),
    ]
    assert [item.memory_id for item in selection.structured_constraints] == [
        UUID(int=1),
        UUID(int=2),
    ]
    assert selection.structured_constraints[0].provenance.evidence_refs == [
        f"evidence:{EVIDENCE}"
    ]
    # An inferred constraint is not a hard constraint and never joins the mandatory set.
    assert UUID(int=3) not in {item.id for item in selection.hard_constraints}
    assert [hit.memory.id for hit in selection.memories] == [UUID(int=4), UUID(int=3)]


def test_retrieval_scores_and_sources_drive_memory_ordering() -> None:
    selection = policy().select(
        request(
            memories=[memory(1), memory(2), memory(3)],
            retrieval={
                UUID(int=2): RetrievalSignal(
                    score=0.9,
                    sources=frozenset({ContextSource.FULL_TEXT}),
                    matched_terms=frozenset({"python", "python"}),
                ),
                UUID(int=3): RetrievalSignal(
                    score=0.4,
                    sources=frozenset({ContextSource.VECTOR}),
                ),
            },
        )
    )
    assert [hit.memory.id for hit in selection.memories] == [
        UUID(int=2),
        UUID(int=3),
        UUID(int=1),
    ]
    assert selection.memories[0].sources == ["full_text"]
    assert selection.memories[0].matched_terms == ["python"]
    assert selection.memories[0].score == 0.9
    assert selection.memories[2].score == 0.0


def test_tie_breakers_use_confidence_freshness_authority_scope_then_id() -> None:
    first, second = UUID(int=6), UUID(int=7)
    selection = policy().select(
        request(
            memories=[
                memory(
                    6,
                    scope=MemoryScope.TOPIC,
                    scope_value="python",
                    confidence=0.5,
                    updated_at=NOW - timedelta(days=1),
                ),
                memory(
                    7,
                    scope=MemoryScope.TOPIC,
                    scope_value="python",
                    confidence=0.5,
                    updated_at=NOW - timedelta(days=1),
                ),
                memory(8, confidence=0.9),
            ],
            topic="python",
        )
    )
    assert [hit.memory.id for hit in selection.memories] == [
        UUID(int=8),
        first,
        second,
    ]


def test_interests_are_ranked_limited_and_expired_states_dropped() -> None:
    selection = policy().select(
        request(
            states=[
                state("alpha", short_term_score=0.9, long_term_score=0.1),
                state("beta", short_term_score=0.1, long_term_score=0.9),
                state(
                    "gone",
                    short_term_score=1.0,
                    long_term_score=1.0,
                    status=FeatureStateStatus.EXPIRED,
                    valid_until=NOW - timedelta(days=1),
                ),
            ],
            recent_limit=1,
            long_term_limit=1,
        )
    )
    assert [item.value_key for item in selection.recent_interests] == ["alpha"]
    assert [item.value_key for item in selection.long_term_interests] == ["beta"]
    assert [item.horizon.value for item in selection.structured_interests] == [
        "recent",
        "long_term",
    ]
    recent, long_term = selection.structured_interests
    assert recent.horizon_score == 0.9
    assert long_term.horizon_score == 0.9
    assert recent.score == pytest.approx(0.9 * recent.confidence)
    assert long_term.provenance.pipeline_name == "test-pipeline"


def test_negative_interest_scores_keep_their_magnitude_and_polarity() -> None:
    selection = policy().select(
        request(states=[state("dislikes", short_term_score=-0.8, long_term_score=-0.2)])
    )
    item = selection.structured_interests[0]
    assert item.polarity is Polarity.NEGATIVE
    assert item.horizon_score == -0.8
    assert item.score == pytest.approx(-0.8 * item.confidence)


def test_explicit_and_inferred_preferences_come_from_real_profile_objects() -> None:
    behavior = state("rust", long_term_score=0.5, short_term_score=0.5)
    selection = policy().select(
        request(
            memories=[memory(1)],
            states=[behavior],
            snapshot=profile(
                [
                    explicit_preference([UUID(int=1)]),
                    behavior_preference(behavior),
                ]
            ),
        )
    )
    explicit = selection.explicit_preferences[0]
    assert explicit.memory_ids == [UUID(int=1)]
    assert explicit.resolution is ResolutionType.EXPLICIT_ONLY
    assert explicit.provenance.algorithm_version == "profile-resolver-2.0"
    assert explicit.provenance.source.value == "explicit"
    inferred = selection.inferred_preferences[0]
    assert inferred.value_key == "rust"
    assert inferred.memory_ids == []
    assert inferred.feature_state_key == feature_state_key(behavior)
    assert inferred.provenance.pipeline_name == "test-pipeline"


def test_explicit_preference_requires_its_memory_to_stay_visible() -> None:
    snapshot = profile([explicit_preference([UUID(int=1)])])
    hidden = policy().select(
        request(
            memories=[memory(1, valid_until=NOW - timedelta(seconds=1))],
            snapshot=snapshot,
        )
    )
    assert hidden.explicit_preferences == ()
    present = policy().select(request(memories=[memory(1)], snapshot=snapshot))
    assert [item.value_key for item in present.explicit_preferences] == ["python"]


def test_profile_candidates_never_become_inferred_preferences() -> None:
    candidate = ProfileCandidate(
        dimension="topic",
        value_key="python",
        feature_state_key=feature_state_key(state("python")),
        pipeline_name="test-pipeline",
        pipeline_version="1.0",
        long_term_score=0.9,
        short_term_score=0.9,
        confidence=0.6,
        evidence_refs=[f"evidence:{OTHER_EVIDENCE}"],
    )
    selection = policy().select(
        request(
            states=[state("python")],
            snapshot=profile([], candidates=[candidate]),
        )
    )
    assert selection.explicit_preferences == ()
    assert selection.inferred_preferences == ()


def test_inferred_preference_requires_an_established_and_valid_feature_state() -> None:
    feature = state("rust")
    snapshot = profile([behavior_preference(feature)])
    assert (
        policy()
        .select(request(states=[feature], snapshot=snapshot))
        .inferred_preferences
        != ()
    )

    expired = state(
        "rust", status=FeatureStateStatus.EXPIRED, valid_until=NOW - timedelta(1)
    )
    missing = policy().select(request(states=[expired], snapshot=snapshot))
    assert missing.inferred_preferences == ()
    absent = policy().select(request(states=[], snapshot=snapshot))
    assert absent.inferred_preferences == ()


def test_conflicts_are_kept_and_stale_behaviour_sides_are_dropped() -> None:
    feature = state("python", long_term_score=-0.8, short_term_score=-0.8)
    snapshot = profile([conflict_preference(feature, [UUID(int=1)])])
    selection = policy().select(
        request(
            memories=[memory(1)],
            states=[feature],
            evidence={UUID(int=1): [EVIDENCE]},
            snapshot=snapshot,
        )
    )
    assert [conflict.memory_ids for conflict in selection.conflicts] == [[UUID(int=1)]]
    item = selection.structured_conflicts[0]
    assert item.memory_polarity is Polarity.POSITIVE
    assert item.behavior_polarity is Polarity.NEGATIVE
    assert item.memory_evidence_refs == [f"evidence:{EVIDENCE}"]
    assert item.behavior_evidence_refs == [f"evidence:{OTHER_EVIDENCE}"]
    assert item.provenance.evidence_refs == sorted(
        [f"evidence:{EVIDENCE}", f"evidence:{OTHER_EVIDENCE}"], key=str
    )

    stale = policy().select(
        request(
            memories=[memory(1)],
            evidence={UUID(int=1): [EVIDENCE]},
            states=[
                state(
                    "python",
                    long_term_score=-0.8,
                    short_term_score=-0.8,
                    status=FeatureStateStatus.EXPIRED,
                    valid_until=NOW - timedelta(days=1),
                )
            ],
            snapshot=snapshot,
        )
    )
    assert stale.conflicts == ()
    assert stale.structured_conflicts == ()


def test_conflicts_without_memory_evidence_stay_in_the_raw_section_only() -> None:
    feature = state("python", long_term_score=-0.8, short_term_score=-0.8)
    snapshot = profile([conflict_preference(feature, [UUID(int=1)])])
    selection = policy().select(
        request(memories=[memory(1)], states=[feature], snapshot=snapshot)
    )
    assert len(selection.conflicts) == 1
    assert selection.structured_conflicts == ()


def test_selection_is_a_pure_function_of_the_input() -> None:
    feature = state("python", long_term_score=-0.8, short_term_score=-0.8)
    inputs = request(
        memories=[memory(1), memory(2, kind=MemoryKind.CONSTRAINT)],
        states=[feature, state("alpha", short_term_score=0.95)],
        evidence={UUID(int=1): [EVIDENCE], UUID(int=2): [OTHER_EVIDENCE]},
        snapshot=profile(
            [conflict_preference(feature, [UUID(int=1)])],
        ),
        include_inferred=True,
        topic=None,
    )
    tool = policy()
    first = tool.select(inputs)
    second = tool.select(inputs)
    assert first == second
    reordered = request(
        memories=list(reversed(inputs.memories)),
        states=list(reversed(inputs.feature_states)),
        evidence={UUID(int=1): [EVIDENCE], UUID(int=2): [OTHER_EVIDENCE]},
        snapshot=inputs.profile,
        include_inferred=True,
    )
    assert tool.select(reordered) == first


def test_no_profile_yields_no_preference_or_conflict_sections() -> None:
    selection = policy().select(request(memories=[memory(1)], states=[state()]))
    assert selection.explicit_preferences == ()
    assert selection.inferred_preferences == ()
    assert selection.conflicts == ()
    assert len(selection.structured_interests) == 2
