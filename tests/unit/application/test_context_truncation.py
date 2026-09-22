"""mandatory-first 截断、evidence closure 与 truncation 元数据（Step 2.3）。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from personalization_core.application.context_policy import (
    ContextBudget,
    ContextPolicy,
    ContextPolicyInput,
    RetrievalSignal,
)
from personalization_core.domain.context import (
    ContextSection,
    ContextSource,
    ContextTruncationReason,
)
from personalization_core.domain.enums import MemoryKind, MemoryScope
from personalization_core.infrastructure.context import Utf8CharEstimator
from tests.unit.application.test_context_policy import (
    EVIDENCE,
    OTHER_EVIDENCE,
    behavior_preference,
    conflict_preference,
    explicit_preference,
    memory,
    profile,
    state,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
PRIVATE_EVIDENCE = UUID(int=77)


class UnitEstimator:
    """Costs one token per value, so a budget is literally an item count."""

    name = "unit-estimator"
    version = "1.0"

    def __init__(self, cost: int = 1) -> None:
        self.cost = cost

    def estimate_text(self, text: str) -> int:
        return self.cost

    def estimate_context_item(self, item: object) -> int:
        return self.cost

    def estimate_bundle(self, bundle: object) -> int:
        return self.cost


def rich_input() -> ContextPolicyInput:
    feature = state("python", long_term_score=-0.8, short_term_score=-0.8)
    rust = state("rust", long_term_score=0.5, short_term_score=0.5)
    return ContextPolicyInput(
        as_of=NOW,
        include_inferred=False,
        recent_limit=5,
        long_term_limit=5,
        memories=[
            memory(1, kind=MemoryKind.CONSTRAINT),
            memory(2),
            memory(3, scope=MemoryScope.TOPIC, scope_value="python"),
            memory(4),
        ],
        feature_states=[
            feature,
            state("alpha", short_term_score=0.9, long_term_score=0.1),
            state("beta", short_term_score=0.1, long_term_score=0.9),
            rust,
        ],
        memory_evidence={
            UUID(int=1): [EVIDENCE],
            UUID(int=2): [OTHER_EVIDENCE],
            UUID(int=3): [PRIVATE_EVIDENCE],
        },
        profile=profile(
            [
                explicit_preference([UUID(int=4)], value_key="english"),
                conflict_preference(feature, [UUID(int=1)]),
                behavior_preference(rust),
            ]
        ),
        topic="python",
        retrieval={
            UUID(int=3): RetrievalSignal(
                score=0.7, sources=frozenset({ContextSource.FULL_TEXT})
            )
        },
    )


def baseline() -> tuple[ContextPolicy, ContextBudget]:
    """The unbounded selection plus its cost breakdown for the unit estimator."""

    tool = ContextPolicy()
    selection = tool.select(rich_input())
    unbounded = tool.apply_budget(
        selection, estimator=UnitEstimator(), token_budget=None
    )
    return tool, unbounded


def counts(budget: ContextBudget) -> dict[ContextSection, tuple[int, int]]:
    return {
        section: (
            budget.truncation.sections[section].selected,
            budget.truncation.sections[section].omitted,
        )
        for section in ContextSection
    }


def test_no_budget_selects_everything_and_reports_the_reason() -> None:
    tool, unbounded = baseline()
    truncation = unbounded.truncation
    assert truncation.reason is ContextTruncationReason.NO_BUDGET_REQUESTED
    assert truncation.requested_budget is None
    assert truncation.truncated is False
    assert all(omitted == 0 for _, omitted in counts(unbounded).values())
    assert truncation.estimated_tokens == (
        truncation.mandatory_tokens + truncation.optional_tokens
    )
    assert unbounded.selection == tool.select(rich_input())


def test_the_mandatory_set_is_hard_constraints_and_conflicts_with_their_mirrors() -> (
    None
):
    _tool, unbounded = baseline()
    # entry cost = raw + compact mirror; the mandatory sections carry mirrors here.
    assert unbounded.truncation.mandatory_tokens == 4
    assert unbounded.truncation.sections[ContextSection.HARD_CONSTRAINTS].selected == 1
    assert unbounded.truncation.sections[ContextSection.CONFLICTS].selected == 1
    # 2 explicit + 1 inferred + 4 recent (2 each) + 4 long-term (2 each) + 3 memories.
    assert unbounded.truncation.optional_tokens == 22


def test_a_full_budget_keeps_everything_within_budget() -> None:
    tool, unbounded = baseline()
    total = unbounded.truncation.estimated_tokens
    result = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=total
    )
    assert result.truncation.reason is ContextTruncationReason.WITHIN_BUDGET
    assert result.truncation.truncated is False
    assert result.selection == unbounded.selection


def test_one_token_short_drops_the_lowest_ranked_section_only() -> None:
    tool, unbounded = baseline()
    total = unbounded.truncation.estimated_tokens
    result = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=total - 1
    )
    truncation = result.truncation
    assert truncation.reason is ContextTruncationReason.OPTIONAL_ITEMS_DROPPED
    assert truncation.truncated is True
    assert truncation.estimated_tokens == total - 1
    assert counts(result)[ContextSection.MEMORIES] == (2, 1)
    assert counts(result)[ContextSection.HARD_CONSTRAINTS] == (1, 0)
    assert counts(result)[ContextSection.CONFLICTS] == (1, 0)
    assert counts(result)[ContextSection.RECENT_INTERESTS] == (4, 0)


def test_sections_are_filled_strictly_in_priority_order() -> None:
    tool, unbounded = baseline()
    mandatory = unbounded.truncation.mandatory_tokens
    result = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=mandatory + 1
    )
    assert counts(result)[ContextSection.EXPLICIT_PREFERENCES] == (1, 1)
    assert counts(result)[ContextSection.INFERRED_PREFERENCES] == (0, 1)
    assert counts(result)[ContextSection.RECENT_INTERESTS] == (0, 4)
    assert counts(result)[ContextSection.LONG_TERM_INTERESTS] == (0, 4)
    assert counts(result)[ContextSection.MEMORIES] == (0, 3)
    assert result.truncation.reason is ContextTruncationReason.OPTIONAL_ITEMS_DROPPED


def test_mandatory_items_stay_when_the_budget_cannot_hold_them() -> None:
    tool, unbounded = baseline()
    result = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=3
    )
    truncation = result.truncation
    assert truncation.reason is ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
    assert truncation.truncated is True
    assert truncation.requested_budget == 3
    assert truncation.estimated_tokens == truncation.mandatory_tokens == 4
    assert truncation.optional_tokens == 0
    assert [item.id for item in result.selection.hard_constraints] == [UUID(int=1)]
    assert len(result.selection.conflicts) == 1
    assert len(result.selection.structured_constraints) == 1
    assert len(result.selection.structured_conflicts) == 1
    for section in (
        ContextSection.EXPLICIT_PREFERENCES,
        ContextSection.INFERRED_PREFERENCES,
        ContextSection.RECENT_INTERESTS,
        ContextSection.LONG_TERM_INTERESTS,
        ContextSection.MEMORIES,
    ):
        assert counts(result)[section][0] == 0
    assert result.evidence_ids == tuple(sorted(set(result.evidence_ids), key=str))


def test_equal_cost_entries_are_omitted_in_the_frozen_ranking_order() -> None:
    tool, unbounded = baseline()
    # Keep exactly the two best long-term interests; each costs 2.
    budget = unbounded.truncation.mandatory_tokens + 2 + 1 + 2 + 2
    result = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=budget
    )
    assert [item.value_key for item in result.selection.recent_interests] == [
        "alpha",
        "python",
    ]
    again = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=budget
    )
    assert again == result


def test_evidence_ids_close_emitted_items_and_hide_dropped_ones() -> None:
    tool, unbounded = baseline()
    assert PRIVATE_EVIDENCE in unbounded.evidence_ids
    assert EVIDENCE in unbounded.evidence_ids

    mandatory_only = tool.apply_budget(
        unbounded.selection, estimator=UnitEstimator(), token_budget=3
    )
    assert PRIVATE_EVIDENCE not in mandatory_only.evidence_ids
    emitted_evidence: set[UUID] = set()
    for hit in mandatory_only.selection.memories:
        emitted_evidence.update(hit.evidence_ids)
    for state_item in [
        *mandatory_only.selection.recent_interests,
        *mandatory_only.selection.long_term_interests,
    ]:
        emitted_evidence.update(state_item.evidence_ids)
    for item in [
        *mandatory_only.selection.structured_constraints,
        *mandatory_only.selection.structured_conflicts,
    ]:
        emitted_evidence.update(
            UUID(str(reference).split(":", 1)[1])
            for reference in item.provenance.evidence_refs
        )
    assert emitted_evidence <= set(mandatory_only.evidence_ids)


def test_a_custom_estimator_replaces_the_default_cost_model() -> None:
    tool = ContextPolicy()
    selection = tool.select(rich_input())
    cheap = tool.apply_budget(selection, estimator=UnitEstimator(1), token_budget=40)
    expensive = tool.apply_budget(
        selection, estimator=UnitEstimator(50), token_budget=40
    )
    assert cheap.truncation.reason is ContextTruncationReason.WITHIN_BUDGET
    assert (
        expensive.truncation.reason
        is ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
    )
    assert expensive.truncation.mandatory_tokens == 200


def test_the_default_estimator_stays_deterministic_and_self_consistent() -> None:
    tool = ContextPolicy()
    selection = tool.select(rich_input())
    estimator = Utf8CharEstimator()
    first = tool.apply_budget(selection, estimator=estimator, token_budget=None)
    second = tool.apply_budget(selection, estimator=estimator, token_budget=None)
    assert first == second
    assert first.truncation.estimated_tokens == (
        first.truncation.mandatory_tokens + first.truncation.optional_tokens
    )
    assert first.truncation.estimated_tokens > 40
    half = first.truncation.estimated_tokens // 2
    tight = tool.apply_budget(selection, estimator=estimator, token_budget=half)
    assert tight.truncation.estimated_tokens <= half or (
        tight.truncation.reason is ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
    )
    assert tight.truncation.truncated is True


def test_an_empty_selection_reports_zero_counts() -> None:
    tool = ContextPolicy()
    empty = tool.select(
        ContextPolicyInput(
            as_of=NOW,
            include_inferred=False,
            recent_limit=5,
            long_term_limit=5,
            memories=(),
            feature_states=(),
            memory_evidence={},
        )
    )
    result = tool.apply_budget(empty, estimator=UnitEstimator(), token_budget=10)
    assert result.truncation.estimated_tokens == 0
    assert result.truncation.reason is ContextTruncationReason.WITHIN_BUDGET
    assert result.evidence_ids == ()
    assert all(selected == 0 for selected, _ in counts(result).values())
