"""Unit tests for the v0.5 replay contracts (Step 2.1)."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from personalization_core.domain.enums import ReplayMode, ReplayStage
from personalization_core.domain.replay import (
    REPLAY_REPORT_SCHEMA_VERSION,
    REPLAY_REQUEST_SCHEMA_VERSION,
    ReplayReport,
    ReplayRequest,
    ReplayStageError,
)
from tests.contract.repositories.suite import subject_ref

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)
HEX = "a" * 64
SUBJECT = subject_ref()


def _req(**overrides: Any) -> ReplayRequest:
    base: dict[str, Any] = {
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
    }
    base.update(overrides)
    return ReplayRequest(**base)


def _report(**overrides: Any) -> ReplayReport:
    base: dict[str, Any] = {
        "subject": SUBJECT,
        "mode": ReplayMode.DRY_RUN,
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "event_count": 3,
        "input_digest": HEX,
        "feature_count": 1,
        "feature_digest": HEX,
        "profile_count": 0,
        "context_count": 0,
        "started_at": NOW,
        "finished_at": NOW,
    }
    base.update(overrides)
    return ReplayReport(**base)


def test_defaults_are_dry_run_and_current_schema() -> None:
    assert _req().mode is ReplayMode.DRY_RUN
    assert _req().schema_version == REPLAY_REQUEST_SCHEMA_VERSION
    assert _report().schema_version == REPLAY_REPORT_SCHEMA_VERSION
    assert _report().replayable is True


def test_request_forbids_subject_and_tenant_fields() -> None:
    for forged in ("subject", "tenant_id", "namespace"):
        with pytest.raises(ValidationError):
            _req(**{forged: "x"})  # type: ignore[arg-type]


def test_dimensions_sorted_unique_and_bounded() -> None:
    assert _req(dimensions=["topic", "genre"]).dimensions == ["genre", "topic"]
    with pytest.raises(ValidationError):
        _req(dimensions=["a", "a"])
    with pytest.raises(ValidationError):
        _req(dimensions=[])
    with pytest.raises(ValidationError):
        _req(dimensions=[f"d{i}" for i in range(51)])


def test_event_window_order_enforced() -> None:
    with pytest.raises(ValidationError):
        _req(event_from=NOW, event_to=datetime(2026, 9, 22, tzinfo=UTC))


def test_naive_datetime_rejected() -> None:
    with pytest.raises(ValidationError):
        _req(as_of=datetime(2026, 9, 23, 12))


def test_unknown_schema_version_rejected() -> None:
    with pytest.raises(ValidationError):
        _req(schema_version="replay-request-2.0")  # type: ignore[arg-type]


def test_report_digest_format_and_counts() -> None:
    with pytest.raises(ValidationError):
        _report(input_digest="nope")
    with pytest.raises(ValidationError):
        _report(feature_digest="Z" * 64)
    with pytest.raises(ValidationError):
        _report(event_count=-1)


def test_report_timing_order_enforced() -> None:
    with pytest.raises(ValidationError):
        _report(started_at=NOW, finished_at=datetime(2026, 9, 22, tzinfo=UTC))


def test_report_rejects_unknown_mode_and_extra_field() -> None:
    with pytest.raises(ValidationError):
        _report(mode="force")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        _report(bundle_text="candidate body")  # type: ignore[call-arg]


def test_stage_error_has_no_subject_field() -> None:
    error = ReplayStageError(
        stage=ReplayStage.CONTEXT, code="UNREPLAYABLE", message="policy missing"
    )
    assert error.stage is ReplayStage.CONTEXT
    with pytest.raises(ValidationError):
        ReplayStageError.model_validate(
            {
                "stage": "feature",
                "code": "c",
                "message": "m",
                "subject": "tenant-1",
            }
        )


def test_report_subject_must_be_valid_ref() -> None:
    assert _report().subject == SUBJECT
    with pytest.raises(ValidationError):
        _report(subject={"tenant_id": "t"})  # type: ignore[arg-type]


def test_optional_digests_may_be_none() -> None:
    report = _report(feature_digest=None, profile_digest=None, context_digest=None)
    assert report.profile_digest is None
    assert isinstance(report.input_digest, str)
