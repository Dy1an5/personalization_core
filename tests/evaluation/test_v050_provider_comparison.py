"""Offline provider-comparison executor tests (Step 4.2)."""

from datetime import UTC, datetime

import pytest

from personalization_core.evaluation.models import (
    ProviderComparisonSpec,
    ProviderRunRecord,
)
from personalization_core.evaluation.report import render_provider_comparison_markdown
from personalization_core.evaluation.runner import compare_providers

pytestmark = pytest.mark.unit

RAN = datetime(2026, 9, 23, 12, tzinfo=UTC)
GOLD = {"c1": ["topic:cooking"], "c2": ["topic:travel"]}


def _spec(**overrides: object) -> ProviderComparisonSpec:
    base: dict[str, object] = {
        "dataset_version": "v1",
        "contract_version": "eval-1",
        "metric": "feature_extraction_f1",
        "case_ids": ["c1", "c2"],
        "target": 0.9,
    }
    base.update(overrides)
    return ProviderComparisonSpec.model_validate(base)


def _record(
    provider: str,
    case_id: str,
    predicted: list[str],
    status: str = "ok",
    **over: object,
) -> ProviderRunRecord:  # noqa: E501
    base: dict[str, object] = {
        "case_id": case_id,
        "input_contract_version": "eval-1",
        "provider_name": provider,
        "provider_version": "1.0",
        "status": status,
        "predicted": predicted,
        "ran_at": RAN,
    }
    if status == "error":
        base["error_code"] = "timeout"
    base.update(over)
    return ProviderRunRecord.model_validate(base)


def test_perfect_and_partial_providers_are_scored_offline() -> None:
    records = [
        _record("alpha", "c1", ["topic:cooking"]),
        _record("alpha", "c2", ["topic:travel"]),
        _record("beta", "c1", ["topic:cooking"]),
        _record("beta", "c2", [], status="error"),
    ]
    report = compare_providers(_spec(), GOLD, records)
    by_name = {s.provider_name: s for s in report.scores}
    assert by_name["alpha"].score == 1.0
    assert by_name["alpha"].passed is True
    # beta: tp=1, fn=1 (failed c2), fp=0 -> F1 = 2/(2+0+1)
    assert by_name["beta"].score == round(2 / 3, 12)
    assert by_name["beta"].cases_failed == 1
    assert report.ranking[0] == "alpha@1.0"


def test_ranking_tie_break_is_stable_by_name() -> None:
    records = [
        _record("zeta", "c1", ["topic:cooking"]),
        _record("zeta", "c2", ["topic:travel"]),
        _record("alpha", "c1", ["topic:cooking"]),
        _record("alpha", "c2", ["topic:travel"]),
    ]
    report = compare_providers(_spec(), GOLD, records)
    assert report.ranking == ["alpha@1.0", "zeta@1.0"]


def test_missing_case_counts_as_miss_but_provider_is_kept() -> None:
    records = [
        _record("solo", "c1", ["topic:cooking"]),  # no record for c2
    ]
    report = compare_providers(_spec(), GOLD, records)
    score = report.scores[0]
    assert score.cases_missing == 1
    # tp=1 (c1 ok), fn=1 (c2 missing); F1 = 2/(2+0+1)
    assert score.score == round(2 / 3, 12)


def test_record_for_unknown_case_is_rejected() -> None:
    records = [_record("alpha", "cX", ["topic:cooking"])]
    with pytest.raises(ValueError):
        compare_providers(_spec(), GOLD, records)


def test_duplicate_record_for_same_case_is_rejected() -> None:
    records = [
        _record("alpha", "c1", ["topic:cooking"]),
        _record("alpha", "c1", ["topic:travel"]),
    ]
    with pytest.raises(ValueError):
        compare_providers(_spec(), GOLD, records)


def test_report_never_leaks_predicted_labels() -> None:
    secret = "SENSITIVE-CANDIDATE-BODY"
    gold = {"c1": [secret], "c2": []}
    records = [_record("alpha", "c1", [secret]), _record("alpha", "c2", [])]
    report = compare_providers(_spec(), gold, records)
    assert secret not in report.model_dump_json()
    assert secret not in render_provider_comparison_markdown(report)
