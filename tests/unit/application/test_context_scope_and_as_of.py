"""策略层的 as_of、selector、conflict 与 scope 隔离（Step 3.2）。"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest

from personalization_core.application.context_policy import (
    ContextPolicy,
    ContextPolicyInput,
)
from personalization_core.domain.enums import FeatureStateStatus, MemoryScope
from tests.unit.application.test_context_policy import (
    conflict_preference,
    explicit_preference,
    memory,
    profile,
)
from tests.unit.application.test_context_preference_mapping import (
    EVIDENCE_A,
    EVIDENCE_C,
    NOW,
    explicit_memory,
    feature_state,
)

pytestmark = pytest.mark.unit

DAY = timedelta(days=1)
BASE: dict[str, Any] = {
    "as_of": NOW,
    "include_inferred": False,
    "recent_limit": 5,
    "long_term_limit": 5,
    "memories": (),
    "feature_states": (),
    "memory_evidence": {},
}


def policy_input(**overrides: Any) -> ContextPolicyInput:
    return ContextPolicyInput(**{**BASE, **overrides})


def test_the_policy_input_cannot_express_a_foreign_scope() -> None:
    fields = {field.name for field in dataclasses.fields(ContextPolicyInput)}
    assert fields == {
        "as_of",
        "include_inferred",
        "recent_limit",
        "long_term_limit",
        "memories",
        "feature_states",
        "memory_evidence",
        "profile",
        "use_case",
        "topic",
        "entity",
        "retrieval",
        "retrieval_matched",
    }
    # No tenant/namespace/subject input at all: the caller must already have scoped the
    # data it hands over, so the policy cannot widen it.
    assert not {"subject", "tenant_id", "namespace", "subject_id"} & fields
    assert ContextPolicy.name == "context-policy"


def test_memory_selector_matrix() -> None:
    memories = [
        memory(1),
        memory(2, scope=MemoryScope.USE_CASE, scope_value="chat"),
        memory(3, scope=MemoryScope.TOPIC, scope_value="python"),
        memory(4, scope=MemoryScope.ENTITY, scope_value="article:1"),
    ]
    tool = ContextPolicy()
    cases: dict[tuple[str, ...], set[UUID]] = {
        (): {UUID(int=1)},
        ("use_case",): {UUID(int=1), UUID(int=2)},
        ("topic",): {UUID(int=1), UUID(int=3)},
        ("entity",): {UUID(int=1), UUID(int=4)},
        (
            "use_case",
            "topic",
            "entity",
        ): {UUID(int=1), UUID(int=2), UUID(int=3), UUID(int=4)},
    }
    for selectors, expected in cases.items():
        kwargs: dict[str, Any] = {
            "memories": memories,
            "use_case": "chat" if "use_case" in selectors else None,
            "topic": "python" if "topic" in selectors else None,
            "entity": "article:1" if "entity" in selectors else None,
        }
        selection = tool.select(policy_input(**kwargs))
        assert {hit.memory.id for hit in selection.memories} == expected


def test_as_of_boundaries_on_memories_and_feature_states() -> None:
    selection = ContextPolicy().select(
        policy_input(
            memories=[
                memory(1),
                memory(2, valid_until=NOW),
                memory(3, valid_from=NOW + timedelta(microseconds=1)),
            ],
            feature_states=[
                feature_state("open"),
                feature_state("starts_now", valid_from=NOW),
            ],
        )
    )
    assert {hit.memory.id for hit in selection.memories} == {UUID(int=1)}
    assert sorted(state.value_key for state in selection.recent_interests) == [
        "open",
        "starts_now",
    ]
    assert {item.horizon.value for item in selection.structured_interests} == {
        "recent",
        "long_term",
    }

    before = ContextPolicy().select(
        policy_input(
            as_of=NOW - timedelta(microseconds=1),
            memories=[memory(1), memory(3, valid_from=NOW)],
            feature_states=[feature_state("starts_now", valid_from=NOW)],
        )
    )
    # Memory 1 has no window and stays; memory 3 has not started yet.
    assert {hit.memory.id for hit in before.memories} == {UUID(int=1)}
    assert before.hard_constraints == ()
    assert before.recent_interests == ()
    assert before.long_term_interests == ()
    assert before.structured_interests == ()


def test_expired_feature_state_and_its_compact_interest_both_disappear() -> None:
    selection = ContextPolicy().select(
        policy_input(
            feature_states=[
                feature_state(
                    "gone",
                    status=FeatureStateStatus.EXPIRED,
                    valid_until=NOW - timedelta(seconds=1),
                )
            ]
        )
    )
    assert selection.recent_interests == ()
    assert selection.long_term_interests == ()
    assert selection.structured_interests == ()


def test_a_conflict_disappears_when_either_side_leaves_the_scope_or_window() -> None:
    feature = feature_state("python", long_term_score=-0.7, short_term_score=-0.4)
    scoped = explicit_memory(
        1,
        dimension="topic",
        value_key="python",
        scope=MemoryScope.TOPIC,
        scope_value="python",
    )
    snapshot = profile([conflict_preference(feature, [UUID(int=1)])])
    tool = ContextPolicy()

    inside = tool.select(
        policy_input(
            memories=[scoped],
            feature_states=[feature],
            memory_evidence={UUID(int=1): [EVIDENCE_A]},
            profile=snapshot,
            topic="python",
        )
    )
    assert len(inside.conflicts) == 1
    assert len(inside.structured_conflicts) == 1

    outside = tool.select(
        policy_input(
            memories=[scoped],
            feature_states=[feature],
            memory_evidence={UUID(int=1): [EVIDENCE_A]},
            profile=snapshot,
            topic="news",
        )
    )
    assert outside.conflicts == ()
    assert outside.structured_conflicts == ()

    expired_behavior = tool.select(
        policy_input(
            memories=[scoped],
            feature_states=[
                feature_state(
                    "python",
                    long_term_score=-0.7,
                    short_term_score=-0.4,
                    status=FeatureStateStatus.EXPIRED,
                    valid_until=NOW - timedelta(seconds=1),
                )
            ],
            memory_evidence={UUID(int=1): [EVIDENCE_A]},
            profile=snapshot,
            topic="python",
        )
    )
    assert expired_behavior.conflicts == ()

    expired_memory = tool.select(
        policy_input(
            memories=[
                explicit_memory(
                    1,
                    dimension="topic",
                    value_key="python",
                    valid_until=NOW - timedelta(seconds=1),
                )
            ],
            feature_states=[feature],
            memory_evidence={UUID(int=1): [EVIDENCE_A]},
            profile=snapshot,
        )
    )
    assert expired_memory.conflicts == ()


def test_conflict_does_not_reveal_a_hidden_supporting_memory() -> None:
    feature = feature_state("python", long_term_score=-0.7, short_term_score=-0.4)
    hidden_evidence = UUID(int=404)
    public = explicit_memory(1, dimension="topic", value_key="python")
    hidden = explicit_memory(
        2,
        dimension="topic",
        value_key="python",
        scope=MemoryScope.TOPIC,
        scope_value="private",
    )
    selection = ContextPolicy().select(
        policy_input(
            memories=[public, hidden],
            feature_states=[feature],
            memory_evidence={public.id: [EVIDENCE_A], hidden.id: [hidden_evidence]},
            profile=profile([conflict_preference(feature, [public.id, hidden.id])]),
            topic="public",
        )
    )
    assert selection.conflicts == ()
    assert selection.structured_conflicts == ()
    assert hidden_evidence not in ContextPolicy().evidence_ids(selection)


def test_future_computed_feature_state_is_not_visible_at_past_as_of() -> None:
    future = feature_state("python")
    selection = ContextPolicy().select(
        policy_input(
            as_of=NOW - DAY,
            feature_states=[future],
        )
    )
    assert selection.recent_interests == ()
    assert selection.long_term_interests == ()


def test_memory_backed_preferences_follow_the_same_as_of_and_selectors() -> None:
    scoped = explicit_memory(
        1,
        dimension="topic",
        value_key="python",
        scope=MemoryScope.TOPIC,
        scope_value="python",
    )
    snapshot = profile([explicit_preference([UUID(int=1)], value_key="python")])
    tool = ContextPolicy()

    matched = tool.select(
        policy_input(memories=[scoped], profile=snapshot, topic="python")
    )
    assert [item.value_key for item in matched.explicit_preferences] == ["python"]

    unmatched = tool.select(
        policy_input(memories=[scoped], profile=snapshot, topic="news")
    )
    assert unmatched.explicit_preferences == ()

    expired = tool.select(
        policy_input(
            memories=[
                explicit_memory(
                    1,
                    dimension="topic",
                    value_key="python",
                    valid_until=NOW - timedelta(seconds=1),
                )
            ],
            profile=snapshot,
            topic="python",
        )
    )
    assert expired.explicit_preferences == ()


def test_behaviour_only_sections_keep_their_own_evidence_without_any_memory() -> None:
    selection = ContextPolicy().select(
        policy_input(feature_states=[feature_state("solo", evidence_ids=[EVIDENCE_C])])
    )
    assert selection.explicit_preferences == ()
    assert selection.memories == ()
    assert selection.hard_constraints == ()
    assert {
        reference
        for interest in selection.structured_interests
        for reference in interest.provenance.evidence_refs
    } == {f"evidence:{EVIDENCE_C}"}
    assert selection.structured_interests[0].provenance.evidence_refs == [
        f"evidence:{EVIDENCE_C}"
    ]
