"""Deterministic Context selection policy (v0.4).

The policy is a pure function of its input: it never touches a repository, an index, a
provider or a clock, so the same input always produces the same section ordering.  The
frozen rules live in ``docs/context-contract-v0.4.md`` §3–§6.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import cast
from uuid import UUID

from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextConflict,
    ContextConstraint,
    ContextInterest,
    ContextInterestHorizon,
    ContextItemSource,
    ContextPreference,
    ContextProvenance,
    ContextSection,
    ContextSectionCounts,
    ContextSource,
    ContextTruncation,
    ContextTruncationReason,
    MemorySearchHit,
)
from personalization_core.domain.enums import (
    FeatureStateStatus,
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    Polarity,
    ResolutionType,
)
from personalization_core.domain.features import FeatureState
from personalization_core.domain.memory import MemoryRecord, is_memory_effective
from personalization_core.domain.profile import (
    PreferenceConflict,
    ProfileSnapshot,
    ResolvedPreference,
    feature_state_key,
    polarity_for_score,
)
from personalization_core.ports.token_budget import TokenBudgetEstimator

PRODUCER_NAME = "personalization-core.context"
_AUTHORITY_ORDER: Mapping[MemoryAuthority, int] = {
    MemoryAuthority.INFERRED: 1,
    MemoryAuthority.CONFIRMED: 2,
    MemoryAuthority.EXPLICIT: 3,
}
_SCOPE_ORDER: Mapping[MemoryScope, int] = {
    MemoryScope.GLOBAL: 1,
    MemoryScope.USE_CASE: 2,
    MemoryScope.TOPIC: 3,
    MemoryScope.ENTITY: 4,
}
_EXPLICIT_SCORES: Mapping[Polarity, float] = {
    Polarity.POSITIVE: 1.0,
    Polarity.NEGATIVE: -1.0,
    Polarity.NEUTRAL: 0.0,
    Polarity.UNKNOWN: 0.0,
}
_CONSTRAINT_KINDS = frozenset({MemoryKind.CONSTRAINT, MemoryKind.INSTRUCTION})
_CONSTRAINT_AUTHORITIES = frozenset(
    {MemoryAuthority.EXPLICIT, MemoryAuthority.CONFIRMED}
)
_EXPLICIT_RESOLUTIONS: frozenset[ResolutionType] = frozenset(
    {
        ResolutionType.EXPLICIT_ONLY,
        ResolutionType.ALIGNED,
        ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
        ResolutionType.UNRESOLVED_CONFLICT,
    }
)


@dataclass(frozen=True, slots=True)
class RetrievalSignal:
    """How the retrieval stage scored one already-scoped Memory."""

    score: float
    sources: frozenset[ContextSource] = frozenset()
    matched_terms: frozenset[str] = frozenset()


_NO_SIGNAL = RetrievalSignal(score=0.0, sources=frozenset({ContextSource.STRUCTURED}))


@dataclass(frozen=True, slots=True)
class ContextPolicyInput:
    as_of: datetime
    include_inferred: bool
    recent_limit: int
    long_term_limit: int
    memories: Sequence[MemoryRecord]
    feature_states: Sequence[FeatureState]
    memory_evidence: Mapping[UUID, Sequence[UUID]]
    profile: ProfileSnapshot | None = None
    use_case: str | None = None
    topic: str | None = None
    entity: str | None = None
    retrieval: Mapping[UUID, RetrievalSignal] = field(
        default_factory=dict[UUID, RetrievalSignal]
    )
    retrieval_matched: frozenset[UUID] | None = None


@dataclass(frozen=True, slots=True)
class ContextSelection:
    """The six v0.4 sections plus the compatible v0.3 raw views."""

    hard_constraints: tuple[MemoryRecord, ...] = ()
    structured_constraints: tuple[ContextConstraint, ...] = ()
    explicit_preferences: tuple[ContextPreference, ...] = ()
    inferred_preferences: tuple[ContextPreference, ...] = ()
    recent_interests: tuple[FeatureState, ...] = ()
    long_term_interests: tuple[FeatureState, ...] = ()
    structured_interests: tuple[ContextInterest, ...] = ()
    conflicts: tuple[PreferenceConflict, ...] = ()
    structured_conflicts: tuple[ContextConflict, ...] = ()
    memories: tuple[MemorySearchHit, ...] = ()


SortKey = tuple[float, float, float, float, int, int, float, str]

_SELECTION_ORDER: tuple[ContextSection, ...] = (
    ContextSection.HARD_CONSTRAINTS,
    ContextSection.CONFLICTS,
    ContextSection.EXPLICIT_PREFERENCES,
    ContextSection.INFERRED_PREFERENCES,
    ContextSection.RECENT_INTERESTS,
    ContextSection.LONG_TERM_INTERESTS,
    ContextSection.MEMORIES,
)
_MANDATORY_SECTIONS = (
    ContextSection.HARD_CONSTRAINTS,
    ContextSection.CONFLICTS,
)
_OPTIONAL_SECTIONS = tuple(
    section for section in _SELECTION_ORDER if section not in _MANDATORY_SECTIONS
)


@dataclass(frozen=True, slots=True)
class _Entry:
    """One selectable unit: a raw v0.3 item plus its optional compact mirror."""

    cost: int
    raw: object
    compact: object | None = None


@dataclass(frozen=True, slots=True)
class ContextBudget:
    selection: ContextSelection
    truncation: ContextTruncation
    evidence_ids: tuple[UUID, ...]


class ContextPolicy:
    """Versioned filtering, source mapping and stable ranking for one Context build."""

    name = "context-policy"
    version = CONTEXT_POLICY_VERSION

    def select(self, request: ContextPolicyInput) -> ContextSelection:
        visible = self._visible_memories(request)
        by_id = {memory.id: memory for memory in visible}
        hits = tuple(
            MemorySearchHit(
                memory=memory,
                score=self._signal(request, memory.id).score,
                sources=sorted(
                    self._signal(request, memory.id).sources,
                    key=lambda source: source.value,
                ),
                evidence_ids=list(request.memory_evidence.get(memory.id, ())),
                matched_terms=sorted(self._signal(request, memory.id).matched_terms),
            )
            for memory in sorted(
                visible, key=lambda item: self._memory_key(request, item)
            )
        )
        hard = tuple(hit.memory for hit in hits if _is_hard_constraint(hit.memory))
        hard_ids = {memory.id for memory in hard}
        states = self._valid_states(request)
        recent, long_term = self._interests(request, states)
        interests = tuple(
            _interest_item(state, horizon)
            for horizon, selected in (
                (ContextInterestHorizon.RECENT, recent),
                (ContextInterestHorizon.LONG_TERM, long_term),
            )
            for state in selected
        )
        conflicts, structured_conflicts = self._conflicts(request, by_id, states)
        return ContextSelection(
            hard_constraints=hard,
            structured_constraints=tuple(
                item
                for item in (
                    _constraint_item(memory, request.memory_evidence.get(memory.id, ()))
                    for memory in hard
                )
                if item is not None
            ),
            explicit_preferences=self._preferences(request, by_id, explicit=True),
            inferred_preferences=self._preferences(request, by_id, explicit=False),
            recent_interests=recent,
            long_term_interests=long_term,
            structured_interests=interests,
            conflicts=conflicts,
            structured_conflicts=structured_conflicts,
            memories=tuple(
                hit
                for hit in hits
                if hit.memory.id not in hard_ids
                and (
                    request.retrieval_matched is None
                    or hit.memory.id in request.retrieval_matched
                )
            ),
        )

    def evidence_ids(self, selection: ContextSelection) -> tuple[UUID, ...]:
        """The evidence closure of exactly the emitted items (§7.4)."""

        found: set[UUID] = set()
        for item in [
            *selection.structured_constraints,
            *selection.explicit_preferences,
            *selection.inferred_preferences,
            *selection.structured_interests,
            *selection.structured_conflicts,
            *selection.conflicts,
        ]:
            found.update(_evidence_of(item))
        for state in [*selection.recent_interests, *selection.long_term_interests]:
            found.update(state.evidence_ids)
        for hit in selection.memories:
            found.update(hit.evidence_ids)
        return tuple(sorted(found, key=str))

    # --- budget ------------------------------------------------------------------

    def apply_budget(
        self,
        selection: ContextSelection,
        *,
        estimator: TokenBudgetEstimator,
        token_budget: int | None,
    ) -> ContextBudget:
        """Select mandatory sections first, then optional ones by rank (§7.2)."""

        groups = self._entry_groups(selection, estimator)
        mandatory = [
            *groups[ContextSection.HARD_CONSTRAINTS],
            *groups[ContextSection.CONFLICTS],
        ]
        mandatory_tokens = sum(entry.cost for entry in mandatory)
        selected: dict[ContextSection, list[_Entry]] = {
            section: list(entries)
            for section, entries in groups.items()
            if section in _MANDATORY_SECTIONS
        }
        omitted = dict.fromkeys(_SELECTION_ORDER, 0)
        used = mandatory_tokens
        optional_tokens = 0
        over_budget = token_budget is not None and mandatory_tokens > token_budget
        for section in _OPTIONAL_SECTIONS:
            chosen: list[_Entry] = []
            for entry in groups[section]:
                if over_budget or (
                    token_budget is not None and used + entry.cost > token_budget
                ):
                    omitted[section] += 1
                    continue
                chosen.append(entry)
                used += entry.cost
                optional_tokens += entry.cost
            selected[section] = chosen

        chosen_selection = _selection_from(selected)
        any_omitted = any(omitted.values())
        if token_budget is None:
            reason = ContextTruncationReason.NO_BUDGET_REQUESTED
            truncated = False
        elif over_budget:
            reason = ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
            truncated = True
        elif any_omitted:
            reason = ContextTruncationReason.OPTIONAL_ITEMS_DROPPED
            truncated = True
        else:
            reason = ContextTruncationReason.WITHIN_BUDGET
            truncated = False
        truncation = ContextTruncation(
            requested_budget=token_budget,
            estimated_tokens=mandatory_tokens + optional_tokens,
            mandatory_tokens=mandatory_tokens,
            optional_tokens=optional_tokens,
            truncated=truncated,
            reason=reason,
            sections={
                section: ContextSectionCounts(
                    selected=len(selected.get(section, [])),
                    omitted=omitted[section],
                )
                for section in _SELECTION_ORDER
            },
        )
        return ContextBudget(
            selection=chosen_selection,
            truncation=truncation,
            evidence_ids=self.evidence_ids(chosen_selection),
        )

    def _entry_groups(
        self, selection: ContextSelection, estimator: TokenBudgetEstimator
    ) -> dict[ContextSection, list[_Entry]]:
        constraints = {
            item.memory_id: item for item in selection.structured_constraints
        }
        conflicts = {
            (item.dimension, item.value_key): item
            for item in selection.structured_conflicts
        }
        interests = {
            (item.horizon, item.dimension, item.value_key): item
            for item in selection.structured_interests
        }

        def entry(item: object, compact: object | None) -> _Entry:
            cost = estimator.estimate_context_item(item)
            if compact is not None:
                cost += estimator.estimate_context_item(compact)
            return _Entry(cost=cost, raw=item, compact=compact)

        return {
            ContextSection.HARD_CONSTRAINTS: [
                entry(
                    memory,
                    constraints.get(memory.id),
                )
                for memory in selection.hard_constraints
            ],
            ContextSection.CONFLICTS: [
                entry(conflict, conflicts.get((conflict.dimension, conflict.value_key)))
                for conflict in selection.conflicts
            ],
            ContextSection.EXPLICIT_PREFERENCES: [
                entry(item, None) for item in selection.explicit_preferences
            ],
            ContextSection.INFERRED_PREFERENCES: [
                entry(item, None) for item in selection.inferred_preferences
            ],
            ContextSection.RECENT_INTERESTS: [
                entry(
                    state,
                    interests.get(
                        (
                            ContextInterestHorizon.RECENT,
                            state.dimension,
                            state.value_key,
                        )
                    ),
                )
                for state in selection.recent_interests
            ],
            ContextSection.LONG_TERM_INTERESTS: [
                entry(
                    state,
                    interests.get(
                        (
                            ContextInterestHorizon.LONG_TERM,
                            state.dimension,
                            state.value_key,
                        )
                    ),
                )
                for state in selection.long_term_interests
            ],
            ContextSection.MEMORIES: [entry(hit, None) for hit in selection.memories],
        }

    # --- filtering ---------------------------------------------------------------

    def _visible_memories(
        self, request: ContextPolicyInput
    ) -> tuple[MemoryRecord, ...]:
        return tuple(
            memory
            for memory in request.memories
            if is_memory_effective(memory, at=request.as_of)
            and self._matches_scope(memory, request)
            and (
                request.include_inferred
                or memory.authority is not MemoryAuthority.INFERRED
            )
        )

    @staticmethod
    def _matches_scope(memory: MemoryRecord, request: ContextPolicyInput) -> bool:
        if memory.scope is MemoryScope.GLOBAL:
            return True
        requested = {
            MemoryScope.USE_CASE: request.use_case,
            MemoryScope.TOPIC: request.topic,
            MemoryScope.ENTITY: request.entity,
        }[memory.scope]
        return requested is not None and memory.scope_value == requested

    def _valid_states(self, request: ContextPolicyInput) -> tuple[FeatureState, ...]:
        return tuple(
            state
            for state in request.feature_states
            if _state_valid_at(state, request.as_of)
        )

    @staticmethod
    def _signal(request: ContextPolicyInput, memory_id: UUID) -> RetrievalSignal:
        return request.retrieval.get(memory_id, _NO_SIGNAL)

    # --- source mapping ----------------------------------------------------------

    def _preferences(
        self,
        request: ContextPolicyInput,
        visible: Mapping[UUID, MemoryRecord],
        *,
        explicit: bool,
    ) -> tuple[ContextPreference, ...]:
        profile = request.profile
        if profile is None:
            return ()
        states = {feature_state_key(state): state for state in request.feature_states}
        items: list[ContextPreference] = []
        for preference in profile.preferences:
            item = (
                self._explicit_preference(preference, profile, visible, states)
                if explicit
                else self._inferred_preference(preference, request, states)
            )
            if item is not None:
                items.append(item)
        return tuple(
            sorted(
                items,
                key=lambda item: self._item_key(item.score, item.confidence, item),
            )
        )

    def _explicit_preference(
        self,
        preference: ResolvedPreference,
        profile: ProfileSnapshot,
        visible: Mapping[UUID, MemoryRecord],
        states: Mapping[str, FeatureState],
    ) -> ContextPreference | None:
        if preference.resolution not in _EXPLICIT_RESOLUTIONS:
            return None
        sources = [
            visible.get(memory_id) for memory_id in preference.explicit_memory_ids
        ]
        if any(memory is None for memory in sources):
            # Every explicit source must still be effective at as_of.
            return None
        valid_from = max(
            (
                memory.valid_from
                for memory in sources
                if memory is not None and memory.valid_from is not None
            ),
            default=None,
        )
        valid_until = min(
            (
                memory.valid_until
                for memory in sources
                if memory is not None and memory.valid_until is not None
            ),
            default=None,
        )
        return ContextPreference(
            source=ContextItemSource.EXPLICIT,
            dimension=preference.dimension,
            value_key=preference.value_key,
            polarity=preference.effective_polarity,
            score=preference.effective_score,
            confidence=preference.confidence,
            memory_ids=list(preference.explicit_memory_ids),
            feature_state_key=preference.feature_state_key,
            resolution=preference.resolution,
            provenance=ContextProvenance(
                source=ContextItemSource.EXPLICIT,
                evidence_refs=list(preference.evidence_refs),
                valid_from=valid_from,
                valid_until=valid_until,
                algorithm_version=profile.algorithm_version,
                producer_name=PRODUCER_NAME,
                producer_version=self.version,
            ),
        )

    def _inferred_preference(
        self,
        preference: ResolvedPreference,
        request: ContextPolicyInput,
        states: Mapping[str, FeatureState],
    ) -> ContextPreference | None:
        # A ProfileCandidate signal is not a resolution Core can represent, so a
        # candidate can never be promoted into a formal inferred preference here.
        if preference.resolution is not ResolutionType.BEHAVIOR_ONLY:
            return None
        key = preference.feature_state_key
        state = states.get(key) if key is not None else None
        if (
            state is None
            or state.status is not FeatureStateStatus.ESTABLISHED
            or not _state_valid_at(state, request.as_of)
        ):
            return None
        return ContextPreference(
            source=ContextItemSource.INFERRED,
            dimension=preference.dimension,
            value_key=preference.value_key,
            polarity=preference.effective_polarity,
            score=preference.effective_score,
            confidence=preference.confidence,
            feature_state_key=key,
            resolution=preference.resolution,
            provenance=_state_provenance(state, ContextItemSource.INFERRED),
        )

    def _conflicts(
        self,
        request: ContextPolicyInput,
        visible: Mapping[UUID, MemoryRecord],
        states: Sequence[FeatureState],
    ) -> tuple[tuple[PreferenceConflict, ...], tuple[ContextConflict, ...]]:
        profile = request.profile
        if profile is None:
            return (), ()
        by_key = {feature_state_key(state): state for state in states}
        raw: list[PreferenceConflict] = []
        structured: list[ContextConflict] = []
        for preference in profile.preferences:
            for conflict in preference.conflicts:
                if not set(conflict.memory_ids) & set(visible):
                    continue
                state = by_key.get(conflict.feature_state_key)
                if state is None:
                    # One side is no longer valid at as_of, so the conflict is stale.
                    continue
                raw.append(conflict)
                item = self._conflict_item(
                    conflict, preference, profile, request.memory_evidence, state
                )
                if item is not None:
                    structured.append(item)
        return (
            tuple(
                sorted(
                    raw,
                    key=lambda item: (
                        -abs(item.behavior_score),
                        f"{item.dimension}/{item.value_key}",
                    ),
                )
            ),
            tuple(
                sorted(
                    structured,
                    key=lambda item: self._item_key(
                        item.behavior_score, item.memory_confidence, item
                    ),
                )
            ),
        )

    def _conflict_item(
        self,
        conflict: PreferenceConflict,
        preference: ResolvedPreference,
        profile: ProfileSnapshot,
        evidence: Mapping[UUID, Sequence[UUID]],
        state: FeatureState,
    ) -> ContextConflict | None:
        memory_refs = sorted(
            {
                f"evidence:{reference}"
                for memory_id in conflict.memory_ids
                for reference in evidence.get(memory_id, ())
            },
            key=str,
        )
        behavior_refs = [f"evidence:{reference}" for reference in state.evidence_ids]
        if not memory_refs or not behavior_refs:
            return None
        algorithm = conflict.algorithm_version or profile.algorithm_version
        return ContextConflict(
            dimension=conflict.dimension,
            value_key=conflict.value_key,
            memory_ids=list(conflict.memory_ids),
            memory_polarity=conflict.memory_polarity,
            memory_confidence=preference.confidence,
            memory_evidence_refs=memory_refs,
            feature_state_key=conflict.feature_state_key,
            behavior_polarity=conflict.behavior_polarity,
            behavior_score=conflict.behavior_score,
            behavior_evidence_refs=behavior_refs,
            reason=conflict.reason,
            algorithm_version=algorithm,
            pipeline_name=conflict.pipeline_name,
            pipeline_version=conflict.pipeline_version,
            provenance=ContextProvenance(
                source=ContextItemSource.EXPLICIT,
                evidence_refs=sorted(set(memory_refs) | set(behavior_refs), key=str),
                valid_from=state.valid_from,
                valid_until=state.valid_until,
                algorithm_version=algorithm,
                producer_name=PRODUCER_NAME,
                producer_version=self.version,
            ),
        )

    # --- ranking -----------------------------------------------------------------

    def _memory_key(self, request: ContextPolicyInput, memory: MemoryRecord) -> SortKey:
        score = self._signal(request, memory.id).score
        freshness = memory.updated_at.timestamp()
        return (
            -score,
            -abs(score),
            -memory.confidence,
            -freshness,
            -_AUTHORITY_ORDER[memory.authority],
            -_SCOPE_ORDER[memory.scope],
            -freshness,
            str(memory.id),
        )

    def _item_key(self, score: float, confidence: float, item: object) -> SortKey:
        coordinate = (
            f"{getattr(item, 'dimension', '')}/{getattr(item, 'value_key', '')}"
        )
        return (0.0, -abs(score), -confidence, 0.0, 0, 0, 0.0, coordinate)

    def _interests(
        self, request: ContextPolicyInput, states: tuple[FeatureState, ...]
    ) -> tuple[tuple[FeatureState, ...], tuple[FeatureState, ...]]:
        def key(
            state: FeatureState, horizon: ContextInterestHorizon
        ) -> tuple[float, float, float, float, str, str]:
            score = (
                state.short_term_score
                if horizon is ContextInterestHorizon.RECENT
                else state.long_term_score
            )
            return (
                -abs(score) * state.confidence,
                -state.confidence,
                -state.last_evidence_at.timestamp(),
                -state.updated_at.timestamp(),
                state.dimension,
                state.value_key,
            )

        recent = sorted(
            states, key=lambda state: key(state, ContextInterestHorizon.RECENT)
        )[: request.recent_limit]
        long_term = sorted(
            states, key=lambda state: key(state, ContextInterestHorizon.LONG_TERM)
        )[: request.long_term_limit]
        return tuple(recent), tuple(long_term)


def _evidence_uuid(reference: object) -> UUID:
    if isinstance(reference, UUID):
        return reference
    return UUID(str(reference).split(":", 1)[1])


def _evidence_of(item: object) -> tuple[UUID, ...]:
    """Every evidence id an emitted item can honestly account for."""

    found: set[UUID] = set()
    provenance = getattr(item, "provenance", None)
    if isinstance(provenance, ContextProvenance):
        found.update(
            _evidence_uuid(reference) for reference in provenance.evidence_refs
        )
    for attribute in ("evidence_refs", "evidence_ids"):
        for reference in getattr(item, attribute, ()) or ():
            found.add(_evidence_uuid(reference))
    return tuple(sorted(found, key=str))


def _selection_from(
    chosen: Mapping[ContextSection, Sequence[_Entry]],
) -> ContextSelection:
    def raws(section: ContextSection) -> tuple[object, ...]:
        return tuple(entry.raw for entry in chosen.get(section, ()))

    def compacts(section: ContextSection) -> tuple[object, ...]:
        return tuple(
            entry.compact
            for entry in chosen.get(section, ())
            if entry.compact is not None
        )

    interests = tuple(
        entry.compact
        for section in (
            ContextSection.RECENT_INTERESTS,
            ContextSection.LONG_TERM_INTERESTS,
        )
        for entry in chosen.get(section, ())
        if entry.compact is not None
    )
    return ContextSelection(
        hard_constraints=cast(
            "tuple[MemoryRecord, ...]", raws(ContextSection.HARD_CONSTRAINTS)
        ),
        structured_constraints=cast(
            "tuple[ContextConstraint, ...]",
            compacts(ContextSection.HARD_CONSTRAINTS),
        ),
        explicit_preferences=cast(
            "tuple[ContextPreference, ...]",
            raws(ContextSection.EXPLICIT_PREFERENCES),
        ),
        inferred_preferences=cast(
            "tuple[ContextPreference, ...]",
            raws(ContextSection.INFERRED_PREFERENCES),
        ),
        recent_interests=cast(
            "tuple[FeatureState, ...]", raws(ContextSection.RECENT_INTERESTS)
        ),
        long_term_interests=cast(
            "tuple[FeatureState, ...]", raws(ContextSection.LONG_TERM_INTERESTS)
        ),
        structured_interests=cast("tuple[ContextInterest, ...]", interests),
        conflicts=cast(
            "tuple[PreferenceConflict, ...]", raws(ContextSection.CONFLICTS)
        ),
        structured_conflicts=cast(
            "tuple[ContextConflict, ...]", compacts(ContextSection.CONFLICTS)
        ),
        memories=cast("tuple[MemorySearchHit, ...]", raws(ContextSection.MEMORIES)),
    )


def _is_hard_constraint(memory: MemoryRecord) -> bool:
    return (
        memory.kind in _CONSTRAINT_KINDS and memory.authority in _CONSTRAINT_AUTHORITIES
    )


def _state_valid_at(state: FeatureState, at: datetime) -> bool:
    if state.status is FeatureStateStatus.EXPIRED:
        return False
    if state.valid_from is not None and at < state.valid_from:
        return False
    return state.valid_until is None or at < state.valid_until


def _state_provenance(
    state: FeatureState, source: ContextItemSource
) -> ContextProvenance:
    return ContextProvenance(
        source=source,
        evidence_refs=[f"evidence:{reference}" for reference in state.evidence_ids],
        valid_from=state.valid_from,
        valid_until=state.valid_until,
        algorithm_version=state.algorithm_version,
        pipeline_name=state.pipeline_name,
        pipeline_version=state.pipeline_version,
    )


def _producer(
    memory: MemoryRecord,
) -> tuple[str | None, str | None]:
    if memory.producer_name is not None and memory.producer_version is not None:
        return memory.producer_name, memory.producer_version
    return None, None


def _constraint_item(
    memory: MemoryRecord, evidence_ids: Sequence[UUID]
) -> ContextConstraint | None:
    if not evidence_ids:
        # Without a bound Evidence row there is no honest evidence reference to
        # publish, so the compact view is omitted and the raw Memory still stands.
        return None
    producer_name, producer_version = _producer(memory)
    return ContextConstraint(
        memory_id=memory.id,
        key=memory.key,
        kind=memory.kind,
        content=memory.content,
        structured_value=memory.structured_value,
        authority=memory.authority,
        scope=memory.scope,
        scope_value=memory.scope_value,
        polarity=memory.polarity,
        score=_EXPLICIT_SCORES[memory.polarity],
        confidence=memory.confidence,
        provenance=ContextProvenance(
            source=ContextItemSource.CONSTRAINT,
            evidence_refs=[f"evidence:{reference}" for reference in evidence_ids],
            valid_from=memory.valid_from,
            valid_until=memory.valid_until,
            algorithm_version=producer_version or CONTEXT_POLICY_VERSION,
            producer_name=producer_name,
            producer_version=producer_version,
            pipeline_name=PRODUCER_NAME,
            pipeline_version=CONTEXT_POLICY_VERSION,
        ),
    )


def _interest_item(
    state: FeatureState, horizon: ContextInterestHorizon
) -> ContextInterest:
    horizon_score = (
        state.short_term_score
        if horizon is ContextInterestHorizon.RECENT
        else state.long_term_score
    )
    return ContextInterest(
        horizon=horizon,
        dimension=state.dimension,
        value_key=state.value_key,
        polarity=polarity_for_score(horizon_score),
        horizon_score=horizon_score,
        score=horizon_score * state.confidence,
        confidence=state.confidence,
        feature_state_key=feature_state_key(state),
        aggregator_name=state.aggregator_name,
        provenance=_state_provenance(state, ContextItemSource.FEATURE_STATE),
    )
