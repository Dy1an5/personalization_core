"""v0.4 结构化 Context 条目（Step 1.2）。"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.domain.context import (
    ContextConflict,
    ContextConstraint,
    ContextInterest,
    ContextInterestHorizon,
    ContextItemSource,
    ContextPreference,
    ContextProvenance,
)
from personalization_core.domain.enums import (
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    Polarity,
    ResolutionType,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
LATER = NOW + timedelta(days=1)
MEMORY_ID = UUID(int=1)
FEATURE_KEY = '["topic","python","frequency","1.0","p","1"]'
REF_MEMORY = f"evidence:{UUID(int=10)}"
REF_BEHAVIOR = f"evidence:{UUID(int=11)}"


def prov(
    source: ContextItemSource = ContextItemSource.EXPLICIT,
    **overrides: object,
) -> ContextProvenance:
    payload: dict[str, object] = {
        "source": source,
        "evidence_refs": [REF_MEMORY],
        "valid_from": NOW,
        "valid_until": LATER,
        "algorithm_version": "profile-resolver-2.0",
        "producer_name": None,
        "producer_version": None,
        "pipeline_name": "explicit-memory",
        "pipeline_version": "1.0",
    }
    return ContextProvenance.model_validate({**payload, **overrides})


def explicit_preference(**overrides: object) -> ContextPreference:
    payload: dict[str, object] = {
        "source": ContextItemSource.EXPLICIT,
        "dimension": "topic",
        "value_key": "python",
        "value": {"label": "Python"},
        "polarity": Polarity.POSITIVE,
        "score": 1.0,
        "confidence": 1.0,
        "memory_ids": [MEMORY_ID],
        "feature_state_key": None,
        "resolution": ResolutionType.EXPLICIT_ONLY,
        "provenance": prov(),
    }
    return ContextPreference.model_validate({**payload, **overrides})


def inferred_preference(**overrides: object) -> ContextPreference:
    payload: dict[str, object] = {
        "source": ContextItemSource.INFERRED,
        "dimension": "topic",
        "value_key": "python",
        "polarity": Polarity.POSITIVE,
        "score": 0.5,
        "confidence": 0.7,
        "memory_ids": [],
        "feature_state_key": FEATURE_KEY,
        "resolution": ResolutionType.BEHAVIOR_ONLY,
        "provenance": prov(ContextItemSource.INFERRED),
    }
    return ContextPreference.model_validate({**payload, **overrides})


def constraint(**overrides: object) -> ContextConstraint:
    payload: dict[str, object] = {
        "memory_id": MEMORY_ID,
        "key": "topic.python",
        "kind": MemoryKind.CONSTRAINT,
        "content": "Never reveal secrets.",
        "structured_value": {"language": "zh"},
        "authority": MemoryAuthority.EXPLICIT,
        "scope": MemoryScope.GLOBAL,
        "scope_value": None,
        "polarity": Polarity.UNKNOWN,
        "score": 0.0,
        "confidence": 1.0,
        "provenance": prov(ContextItemSource.CONSTRAINT),
    }
    return ContextConstraint.model_validate({**payload, **overrides})


def interest(
    horizon: ContextInterestHorizon = ContextInterestHorizon.RECENT,
    **overrides: object,
) -> ContextInterest:
    payload: dict[str, object] = {
        "horizon": horizon,
        "dimension": "topic",
        "value_key": "python",
        "polarity": Polarity.NEGATIVE,
        "horizon_score": -0.8,
        "score": -0.8 * 0.5,
        "confidence": 0.5,
        "feature_state_key": FEATURE_KEY,
        "aggregator_name": "frequency",
        "provenance": prov(ContextItemSource.FEATURE_STATE),
    }
    return ContextInterest.model_validate({**payload, **overrides})


def conflict(**overrides: object) -> ContextConflict:
    payload: dict[str, object] = {
        "dimension": "topic",
        "value_key": "python",
        "memory_ids": [MEMORY_ID],
        "memory_polarity": Polarity.POSITIVE,
        "memory_confidence": 1.0,
        "memory_evidence_refs": [REF_MEMORY],
        "feature_state_key": FEATURE_KEY,
        "behavior_polarity": Polarity.NEGATIVE,
        "behavior_score": -0.8,
        "behavior_evidence_refs": [REF_BEHAVIOR],
        "reason": "explicit_or_confirmed_memory_overrides_behavior",
        "algorithm_version": "profile-resolver-2.0",
        "pipeline_name": "explicit-memory",
        "pipeline_version": "1.0",
        "provenance": prov(evidence_refs=[REF_MEMORY, REF_BEHAVIOR]),
    }
    return ContextConflict.model_validate({**payload, **overrides})


def test_explicit_preference_keeps_score_confidence_evidence_and_validity() -> None:
    item = explicit_preference()
    assert item.memory_ids == [MEMORY_ID]
    assert item.provenance.evidence_refs == [REF_MEMORY]
    assert item.provenance.is_valid_at(NOW)
    assert not item.provenance.is_valid_at(LATER)
    assert item.model_dump(mode="json")["resolution"] == "explicit_only"
    assert ContextPreference.model_validate_json(item.model_dump_json()) == item


def test_inferred_preference_is_behaviour_only_and_versioned() -> None:
    item = inferred_preference()
    assert item.memory_ids == []
    assert item.resolution is ResolutionType.BEHAVIOR_ONLY
    assert item.feature_state_key == FEATURE_KEY
    assert item.provenance.source is ContextItemSource.INFERRED
    assert item.provenance.algorithm_version == "profile-resolver-2.0"
    assert ContextPreference.model_validate(item.model_dump()) == item


def test_preference_source_is_limited_to_explicit_and_inferred() -> None:
    for source in (ContextItemSource.CONSTRAINT, ContextItemSource.FEATURE_STATE):
        with pytest.raises(ValidationError, match="must be explicit or inferred"):
            explicit_preference(source=source, provenance=prov(source))
    with pytest.raises(ValidationError, match="provenance source"):
        explicit_preference(provenance=prov(ContextItemSource.INFERRED))


def test_explicit_preference_requires_memory_and_a_memory_backed_resolution() -> None:
    with pytest.raises(ValidationError, match="requires a backing Memory"):
        explicit_preference(memory_ids=[])
    with pytest.raises(ValidationError, match="memory-backed resolution"):
        explicit_preference(resolution=ResolutionType.BEHAVIOR_ONLY)


def test_inferred_preference_cannot_carry_memories_or_a_candidate_signal() -> None:
    with pytest.raises(ValidationError, match="behaviour-only"):
        inferred_preference(memory_ids=[MEMORY_ID])
    with pytest.raises(ValidationError, match="behaviour-only"):
        inferred_preference(resolution=ResolutionType.ALIGNED)
    with pytest.raises(ValidationError, match="provenance source"):
        inferred_preference(provenance=prov(ContextItemSource.EXPLICIT))
    # A ProfileCandidate signal ("candidate_behavior") is not a representable resolution,
    # so a candidate can never be dressed up as a formal inferred preference.
    with pytest.raises(ValidationError):
        inferred_preference(resolution="candidate_behavior")


def test_preference_bounds_and_polarity_agreement() -> None:
    for score in (-1.5, 1.5, float("nan")):
        with pytest.raises(ValidationError):
            explicit_preference(score=score)
    for confidence in (-0.1, 1.1):
        with pytest.raises(ValidationError):
            explicit_preference(confidence=confidence)
    with pytest.raises(ValidationError, match="negative score"):
        explicit_preference(polarity=Polarity.NEGATIVE)
    with pytest.raises(ValidationError, match="zero score"):
        explicit_preference(polarity=Polarity.NEUTRAL)
    assert explicit_preference(
        polarity=Polarity.NEUTRAL, score=0.0
    ).provenance.evidence_refs == [REF_MEMORY]


def test_preference_memory_ids_are_deduplicated_and_stably_sorted() -> None:
    first, second = UUID(int=9), UUID(int=2)
    item = explicit_preference(memory_ids=[first, second, first])
    assert item.memory_ids == [second, first]


def test_constraint_only_accepts_explicit_or_confirmed_constraint_or_instruction() -> (
    None
):
    assert constraint(kind=MemoryKind.INSTRUCTION).kind is MemoryKind.INSTRUCTION
    assert constraint(authority=MemoryAuthority.CONFIRMED).authority is (
        MemoryAuthority.CONFIRMED
    )
    for kind in (
        MemoryKind.PREFERENCE,
        MemoryKind.FACT,
        MemoryKind.GOAL,
    ):
        with pytest.raises(ValidationError, match="constraint or an instruction"):
            constraint(kind=kind)
    with pytest.raises(ValidationError, match="explicit or confirmed"):
        constraint(authority=MemoryAuthority.INFERRED)
    with pytest.raises(ValidationError, match="sourced as a constraint"):
        constraint(provenance=prov(ContextItemSource.EXPLICIT))


def test_constraint_scope_and_content_are_strict() -> None:
    assert constraint(scope=MemoryScope.TOPIC, scope_value="python").scope_value == (
        "python"
    )
    with pytest.raises(ValidationError, match="requires scope_value"):
        constraint(scope=MemoryScope.ENTITY)
    with pytest.raises(ValidationError, match="requires scope_value=None"):
        constraint(scope_value="python")
    for empty in ("", "   "):
        with pytest.raises(ValidationError):
            constraint(content=empty)


def test_interest_binds_its_horizon_score_and_confidence() -> None:
    recent = interest()
    assert recent.horizon is ContextInterestHorizon.RECENT
    assert math.isclose(recent.score, recent.horizon_score * recent.confidence)
    long_term = interest(
        ContextInterestHorizon.LONG_TERM,
        horizon_score=-0.4,
        score=-0.4 * 0.5,
    )
    assert long_term.horizon is ContextInterestHorizon.LONG_TERM
    assert ContextInterest.model_validate_json(long_term.model_dump_json()) == long_term
    with pytest.raises(ValidationError, match="horizon score scaled by confidence"):
        interest(score=-0.2)
    assert interest(horizon_score=-0.6, score=-0.6 * 0.5).horizon_score == -0.6
    with pytest.raises(ValidationError, match="sourced from a FeatureState"):
        interest(provenance=prov(ContextItemSource.INFERRED))


def test_interest_rejects_unknown_horizons_and_non_json_values() -> None:
    payload = interest().model_dump()
    payload["horizon"] = "medium_term"
    with pytest.raises(ValidationError):
        ContextInterest.model_validate(payload)
    with pytest.raises(ValidationError):
        interest(value=object())


def test_conflict_keeps_both_polarities_scores_ids_keys_and_versions() -> None:
    item = conflict()
    assert item.memory_polarity is Polarity.POSITIVE
    assert item.behavior_polarity is Polarity.NEGATIVE
    assert item.behavior_score == -0.8
    assert item.memory_ids == [MEMORY_ID]
    assert item.feature_state_key == FEATURE_KEY
    assert item.provenance.evidence_refs == sorted([REF_MEMORY, REF_BEHAVIOR], key=str)
    assert item.algorithm_version == "profile-resolver-2.0"
    assert item.pipeline_version == "1.0"
    assert ContextConflict.model_validate_json(item.model_dump_json()) == item


def test_conflict_rejects_agreement_and_mismatched_behaviour_score() -> None:
    with pytest.raises(ValidationError, match="not a conflict"):
        conflict(memory_polarity=Polarity.NEGATIVE)
    with pytest.raises(ValidationError, match="negative score"):
        conflict(behavior_score=0.8)
    with pytest.raises(ValidationError, match="zero score"):
        conflict(behavior_polarity=Polarity.NEUTRAL, behavior_score=0.5)
    with pytest.raises(ValidationError, match="at least 1 item"):
        conflict(memory_ids=[])
    with pytest.raises(ValidationError, match="not a conflict"):
        conflict(
            memory_polarity=Polarity.POSITIVE,
            behavior_polarity=Polarity.POSITIVE,
            behavior_score=0.8,
        )


def test_conflict_provenance_must_close_both_sides_evidence() -> None:
    with pytest.raises(ValidationError, match="both sides' evidence refs"):
        conflict(provenance=prov())
    with pytest.raises(ValidationError, match="both sides' evidence refs"):
        conflict(
            provenance=prov(
                evidence_refs=[REF_MEMORY, REF_BEHAVIOR, f"evidence:{UUID(int=12)}"]
            )
        )
    merged = conflict(
        memory_evidence_refs=[REF_BEHAVIOR, REF_MEMORY],
        behavior_evidence_refs=[REF_BEHAVIOR],
    )
    assert merged.memory_evidence_refs == sorted([REF_MEMORY, REF_BEHAVIOR], key=str)
    assert merged.provenance.evidence_refs == merged.memory_evidence_refs


def test_items_reject_invalid_validity_windows() -> None:
    with pytest.raises(ValidationError, match="valid_until must be later"):
        explicit_preference(provenance=prov(valid_from=LATER, valid_until=NOW))
    with pytest.raises(ValidationError, match="valid_until must be later"):
        constraint(
            provenance=prov(
                ContextItemSource.CONSTRAINT, valid_from=LATER, valid_until=NOW
            )
        )
    with pytest.raises(ValidationError, match="valid_until must be later"):
        interest(
            provenance=prov(
                ContextItemSource.FEATURE_STATE, valid_from=LATER, valid_until=NOW
            )
        )
    with pytest.raises(ValidationError, match="valid_until must be later"):
        conflict(
            provenance=prov(
                evidence_refs=[REF_MEMORY, REF_BEHAVIOR],
                valid_from=LATER,
                valid_until=NOW,
            )
        )


def test_items_reject_empty_evidence_and_missing_versions() -> None:
    with pytest.raises(ValidationError, match="at least 1 item"):
        prov(evidence_refs=[])
    with pytest.raises(ValidationError):
        prov(algorithm_version="")
    with pytest.raises(ValidationError, match="producer or a pipeline"):
        prov(pipeline_name=None, pipeline_version=None)
    with pytest.raises(ValidationError):
        explicit_preference(provenance=prov(evidence_refs=[]))


def test_json_field_names_and_enum_strings_are_stable() -> None:
    assert set(explicit_preference().model_dump(mode="json")) == {
        "source",
        "dimension",
        "value_key",
        "value",
        "polarity",
        "score",
        "confidence",
        "memory_ids",
        "feature_state_key",
        "resolution",
        "provenance",
    }
    assert set(constraint().model_dump(mode="json")) == {
        "memory_id",
        "key",
        "kind",
        "content",
        "structured_value",
        "authority",
        "scope",
        "scope_value",
        "polarity",
        "score",
        "confidence",
        "provenance",
    }
    assert set(interest().model_dump(mode="json")) == {
        "horizon",
        "dimension",
        "value_key",
        "value",
        "polarity",
        "horizon_score",
        "score",
        "confidence",
        "feature_state_key",
        "aggregator_name",
        "provenance",
    }
    assert set(conflict().model_dump(mode="json")) == {
        "dimension",
        "value_key",
        "memory_ids",
        "memory_polarity",
        "memory_confidence",
        "memory_evidence_refs",
        "feature_state_key",
        "behavior_polarity",
        "behavior_score",
        "behavior_evidence_refs",
        "reason",
        "algorithm_version",
        "pipeline_name",
        "pipeline_version",
        "provenance",
    }
    assert [horizon.value for horizon in ContextInterestHorizon] == [
        "recent",
        "long_term",
    ]
