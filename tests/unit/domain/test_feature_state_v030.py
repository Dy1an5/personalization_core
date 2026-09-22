from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.domain.enums import FeatureStateStatus
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.profile import feature_state_key

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 22, tzinfo=UTC)


def _state_payload() -> dict[str, object]:
    return {
        "subject": {
            "tenant_id": "tenant",
            "namespace": "default",
            "subject_id": "user",
        },
        "dimension": "topic",
        "value_key": "python",
        "long_term_score": 0.8,
        "short_term_score": 0.4,
        "confidence": 0.7,
        "positive_evidence_count": 2,
        "negative_evidence_count": 0,
        "neutral_evidence_count": 0,
        "first_evidence_at": NOW - timedelta(days=1),
        "last_evidence_at": NOW,
        "evidence_ids": [UUID(int=1), UUID(int=2)],
        "aggregator_name": "frequency",
        "algorithm_version": "1.0",
        "updated_at": NOW,
    }


def _factors(overall: float = 0.7) -> FeatureConfidence:
    return FeatureConfidence(
        source_reliability=1.0,
        behavior_strength=0.8,
        evidence_sufficiency=0.4,
        temporal_freshness=0.9,
        model_confidence=0.7,
        consistency=1.0,
        overall=overall,
    )


def test_legacy_state_defaults_populate_v030_fields_and_round_trip() -> None:
    state = FeatureState.model_validate(_state_payload())

    assert state.status is FeatureStateStatus.CANDIDATE
    assert state.confidence_factors is not None
    assert state.confidence_factors.overall == state.confidence
    assert state.as_of == NOW
    assert state.valid_from == NOW - timedelta(days=1)
    assert state.valid_until is None
    assert state.pipeline_name == "legacy"
    assert state.pipeline_version == "0.2.0"
    assert FeatureState.model_validate_json(state.model_dump_json()) == state


@pytest.mark.parametrize(
    "status",
    [FeatureStateStatus.CANDIDATE, FeatureStateStatus.ESTABLISHED],
)
def test_active_status_requires_an_open_validity_window(
    status: FeatureStateStatus,
) -> None:
    state = FeatureState.model_validate(
        {
            **_state_payload(),
            "status": status,
            "confidence_factors": _factors(),
            "as_of": NOW,
            "valid_from": NOW - timedelta(days=1),
            "valid_until": NOW + timedelta(days=1),
            "pipeline_name": "default",
            "pipeline_version": "0.3.0",
        }
    )

    assert state.status is status

    with pytest.raises(ValidationError, match="ended validity"):
        FeatureState.model_validate(
            {
                **state.model_dump(),
                "valid_until": NOW,
            }
        )


def test_expired_state_requires_an_ended_validity_window() -> None:
    state = FeatureState.model_validate(
        {
            **_state_payload(),
            "status": FeatureStateStatus.EXPIRED,
            "confidence_factors": _factors(),
            "as_of": NOW,
            "valid_from": NOW - timedelta(days=2),
            "valid_until": NOW - timedelta(days=1),
            "pipeline_name": "default",
            "pipeline_version": "0.3.0",
        }
    )
    assert state.status is FeatureStateStatus.EXPIRED

    with pytest.raises(ValidationError, match="ended validity"):
        FeatureState.model_validate(
            {
                **_state_payload(),
                "status": FeatureStateStatus.EXPIRED,
                "confidence_factors": _factors(),
                "as_of": NOW,
                "valid_from": NOW - timedelta(days=1),
                "valid_until": NOW + timedelta(days=1),
                "pipeline_name": "default",
                "pipeline_version": "0.3.0",
            }
        )


def test_confidence_mirror_and_provenance_are_validated() -> None:
    with pytest.raises(ValidationError, match="confidence"):
        FeatureState.model_validate(
            {
                **_state_payload(),
                "confidence_factors": _factors(overall=0.6),
            }
        )

    with pytest.raises(ValidationError):
        FeatureState.model_validate(
            {
                **_state_payload(),
                "pipeline_name": "",
            }
        )

    state = FeatureState.model_validate(
        {
            **_state_payload(),
            "confidence_factors": _factors(),
            "pipeline_name": "default",
            "pipeline_version": "0.3.0",
        }
    )
    key = feature_state_key(state)
    assert key == '["topic","python","frequency","1.0","default","0.3.0"]'


def test_evidence_count_is_derived_from_non_empty_breakdown() -> None:
    state = FeatureState.model_validate(_state_payload())
    assert state.evidence_count == 2

    with pytest.raises(ValidationError, match="at least one"):
        FeatureState.model_validate(
            {
                **_state_payload(),
                "positive_evidence_count": 0,
                "negative_evidence_count": 0,
                "neutral_evidence_count": 0,
                "evidence_ids": [UUID(int=1)],
            }
        )
