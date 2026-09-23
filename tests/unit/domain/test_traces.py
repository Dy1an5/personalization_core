"""Unit tests for the v0.5 privacy-safe trace DTOs (Step 1.3)."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from personalization_core.domain import ContextUsageTrace, ProviderExecutionTrace
from personalization_core.domain.enums import TraceStatus
from personalization_core.domain.traces import (
    CONTEXT_USAGE_TRACE_SCHEMA_VERSION,
    PROVIDER_EXECUTION_TRACE_SCHEMA_VERSION,
)

pytestmark = pytest.mark.unit

AS_OF = datetime(2026, 9, 23, 12, tzinfo=UTC)
_HEX = "a" * 64


def _ctx(**overrides: Any) -> ContextUsageTrace:
    base: dict[str, Any] = {
        "trace_id": str(uuid4()),
        "context_algorithm_version": "context-resolver-2.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": AS_OF,
        "bundle_digest": _HEX,
        "occurred_at": AS_OF,
    }
    base.update(overrides)
    return ContextUsageTrace(**base)


def _prov(**overrides: Any) -> ProviderExecutionTrace:
    base: dict[str, Any] = {
        "trace_id": str(uuid4()),
        "provider_name": "example-ranker",
        "provider_version": "1.4.0",
        "input_contract_version": "context-usage-trace-1.0",
        "status": TraceStatus.OK,
        "result_digest": _HEX,
        "occurred_at": AS_OF,
    }
    base.update(overrides)
    return ProviderExecutionTrace(**base)


def _uuids(count: int) -> list[str]:
    return [str(UUID(int=i)) for i in range(1, count + 1)]


def test_context_digest_is_independent_of_id_order() -> None:
    ids = _uuids(5)
    trace_id = str(uuid4())
    a = _ctx(trace_id=trace_id, memory_ids=ids, evidence_ids=list(ids))
    b = _ctx(
        trace_id=trace_id,
        memory_ids=list(reversed(ids)),
        evidence_ids=list(reversed(ids)),
    )
    assert a.memory_ids == b.memory_ids == sorted(ids)
    assert a.canonical_digest() == b.canonical_digest()


def test_digest_is_stable_and_content_sensitive() -> None:
    a = _ctx()
    assert (
        a.canonical_digest()
        == _ctx(
            trace_id=a.trace_id,
            context_algorithm_version=a.context_algorithm_version,
            context_policy_version=a.context_policy_version,
            as_of=a.as_of,
            bundle_digest=a.bundle_digest,
            occurred_at=a.occurred_at,
        ).canonical_digest()
    )
    assert a.canonical_digest() != _ctx(bundle_digest="b" * 64).canonical_digest()


def test_empty_reference_lists_are_allowed() -> None:
    assert _ctx().to_properties()["memory_ids"] == []


def test_section_counts_are_sorted_and_nonnegative() -> None:
    trace = _ctx(section_counts={"recent_interests": 2, "hard_constraints": 1})
    assert list(trace.section_counts) == ["hard_constraints", "recent_interests"]


def test_trace_id_must_be_uuid() -> None:
    with pytest.raises(ValidationError):
        _ctx(trace_id="not-a-uuid")


def test_digest_must_be_64_lowercase_hex() -> None:
    with pytest.raises(ValidationError):
        _ctx(bundle_digest="ABC123")
    with pytest.raises(ValidationError):
        _prov(result_digest="z" * 64)


def test_memory_id_list_is_bounded() -> None:
    with pytest.raises(ValidationError):
        _ctx(memory_ids=_uuids(101))


def test_duplicate_ids_are_rejected() -> None:
    dup = _uuids(3) * 2
    with pytest.raises(ValidationError):
        _ctx(memory_ids=dup)


def test_section_count_keys_are_bounded() -> None:
    with pytest.raises(ValidationError):
        _ctx(section_counts={f"s{i}": 1 for i in range(11)})


def test_negative_section_count_rejected() -> None:
    with pytest.raises(ValidationError):
        _ctx(section_counts={"hard_constraints": -1})


def test_unknown_version_rejected() -> None:
    with pytest.raises(ValidationError):
        _ctx(schema_version="context-usage-trace-2.0")  # type: ignore[arg-type]
    assert _ctx().schema_version == CONTEXT_USAGE_TRACE_SCHEMA_VERSION
    assert _prov().schema_version == PROVIDER_EXECUTION_TRACE_SCHEMA_VERSION


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        _prov(raw_response="the whole LLM answer")  # type: ignore[call-arg]


def test_status_error_code_consistency() -> None:
    with pytest.raises(ValidationError):
        _prov(status=TraceStatus.OK, error_code="boom")
    with pytest.raises(ValidationError):
        _prov(status=TraceStatus.ERROR)
    ok = _prov(status=TraceStatus.ERROR, error_code="timeout")
    assert ok.error_code == "timeout"


def test_skipped_needs_no_digest_or_summary() -> None:
    trace = _prov(status=TraceStatus.SKIPPED, result_digest=None)
    assert trace.result_digest is None
    assert trace.to_properties()["status"] == "skipped"


def test_result_summary_rejects_non_finite_and_bodies() -> None:
    with pytest.raises(ValidationError):
        _prov(result_summary={"score": float("nan")})
    with pytest.raises(ValidationError):
        _prov(result_summary={"k": "v" * 121})
    with pytest.raises(ValidationError):
        _prov(result_summary={f"k{i}": i for i in range(17)})


def test_context_trace_id_must_be_uuid_for_provider_link() -> None:
    with pytest.raises(ValidationError):
        _prov(context_trace_id="nope")


def test_to_properties_has_no_body_keys() -> None:
    props = _prov().to_properties()
    for forbidden in ("prompt", "response", "text", "answer", "raw"):
        assert forbidden not in props
