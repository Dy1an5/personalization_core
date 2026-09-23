"""Unit tests for v0.5 context quality / token efficiency metrics (Step 3.4)."""

import pytest

from personalization_core.evaluation.metrics import (
    context_conflict_exposure,
    context_constraint_compliance,
    context_relevance_ndcg,
    context_token_efficiency,
)
from personalization_core.evaluation.models import ContextQualityCase

pytestmark = pytest.mark.unit


def _case(**overrides: object) -> ContextQualityCase:
    base: dict[str, object] = {
        "case_id": "q",
        "ranked": [
            {"item_id": "a", "relevance": 3},
            {"item_id": "b", "relevance": 2},
            {"item_id": "c", "relevance": 1},
        ],
        "required_constraints": ["r1"],
        "forbidden_constraints": ["f1"],
        "retained_constraints": ["r1"],
        "violated_constraints": [],
        "expected_conflicts": ["c1"],
        "surfaced_conflicts": ["c1"],
        "relevant_item_count": 3,
        "estimated_tokens": 100,
    }
    base.update(overrides)
    return ContextQualityCase.model_validate(base)


def test_ndcg_is_one_for_ideal_ordering_and_lower_when_reversed() -> None:
    ideal = _case()
    reversed_ranking = _case(
        ranked=[
            {"item_id": "c", "relevance": 1},
            {"item_id": "b", "relevance": 2},
            {"item_id": "a", "relevance": 3},
        ]
    )
    assert context_relevance_ndcg([ideal], target=1.0).value == 1.0
    assert context_relevance_ndcg([reversed_ranking]).value < 1.0


def test_ndcg_unavailable_without_relevant_signal() -> None:
    all_zero = _case(ranked=[{"item_id": "a", "relevance": 0}], relevant_item_count=1)
    with pytest.raises(ValueError):
        context_relevance_ndcg([all_zero])
    with pytest.raises(ValueError):
        context_relevance_ndcg([])


def test_constraint_compliance_counts_retained_and_violations() -> None:
    compliant = _case()
    assert context_constraint_compliance([compliant], target=1.0).value == 1.0

    missing_and_violating = _case(
        required_constraints=["r1", "r2"],
        forbidden_constraints=["f1"],
        retained_constraints=["r1"],
        violated_constraints=["f1"],
    )
    result = context_constraint_compliance([missing_and_violating])
    # required_retained=1, forbidden not violated=0 -> numerator 1; denom 3
    assert result.numerator == 1.0
    assert result.denominator == 3.0


def test_conflict_exposure_hidden_conflict_lowers_metric() -> None:
    surfaced = _case(expected_conflicts=["c1", "c2"], surfaced_conflicts=["c1", "c2"])
    assert context_conflict_exposure([surfaced], target=1.0).value == 1.0

    hidden = _case(expected_conflicts=["c1", "c2"], surfaced_conflicts=["c1"])
    assert context_conflict_exposure([hidden]).value == 0.5

    with pytest.raises(ValueError):
        context_conflict_exposure([_case(expected_conflicts=[], surfaced_conflicts=[])])


def test_token_efficiency_is_estimate_labeled_and_version_stable() -> None:
    baseline = _case(estimated_tokens=100)  # 3 relevant items / 100 tokens
    v2 = _case(
        estimated_tokens=100, estimator_name="utf8-char-approx", estimator_version="2.0"
    )
    assert context_token_efficiency([baseline]).value == 0.03
    assert (
        context_token_efficiency([v2]).value
        == context_token_efficiency([baseline]).value
    )
    assert "estimated" in context_token_efficiency([baseline]).definition
    with pytest.raises(ValueError):
        context_token_efficiency([])
