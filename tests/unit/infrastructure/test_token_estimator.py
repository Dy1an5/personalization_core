"""默认确定性 token 估算器（Step 2.1）。"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError

from personalization_core.domain.context import (
    ContextBundle,
    ContextItemSource,
    ContextProvenance,
    ContextSource,
    MemorySearchHit,
)
from personalization_core.domain.enums import MemoryKind, Polarity
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import create_explicit_memory
from personalization_core.infrastructure.context.token_estimator import (
    BUNDLE_ENVELOPE_OVERHEAD,
    CHARS_PER_TOKEN,
    ITEM_ENVELOPE_OVERHEAD,
    Utf8CharEstimator,
)
from personalization_core.ports.token_budget import TokenBudgetEstimator

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)


class CustomEstimator:
    name = "caller-estimator"
    version = "3.1"

    def estimate_text(self, text: str) -> int:
        return len(text) * 2

    def estimate_context_item(self, item: object) -> int:
        return len(repr(item))

    def estimate_bundle(self, bundle: object) -> int:
        return len(repr(bundle))


def memory(number: int, content: str = "prefers Python") -> object:
    return create_explicit_memory(
        subject=SUBJECT,
        key=f"memory.{number}",
        kind=MemoryKind.PREFERENCE,
        content=content,
        polarity=Polarity.POSITIVE,
        now=NOW,
        memory_id=UUID(int=number),
    )


def hit(number: int, refs: list[UUID] | None = None) -> MemorySearchHit:
    return MemorySearchHit(
        memory=memory(number),  # type: ignore[arg-type]
        score=1.0,
        sources=list(ContextSource),
        evidence_ids=refs or [],
    )


def estimator() -> Utf8CharEstimator:
    return Utf8CharEstimator()


def test_estimator_satisfies_the_injectable_protocol() -> None:
    assert isinstance(estimator(), TokenBudgetEstimator)
    assert isinstance(CustomEstimator(), TokenBudgetEstimator)
    default = estimator()
    assert (default.name, default.version) == ("utf8-char-approx", "1.0")
    assert (default.name, default.version) != (CustomEstimator.name, "1.0")


def test_text_estimate_is_a_utf8_approximation_never_below_one() -> None:
    tool = estimator()
    assert tool.estimate_text("") == 1
    assert tool.estimate_text("a") == 1
    assert tool.estimate_text("a" * CHARS_PER_TOKEN) == 1
    assert tool.estimate_text("a" * (CHARS_PER_TOKEN + 1)) == 2
    assert tool.estimate_text("偏好") == max(
        1, math.ceil(len("偏好".encode("utf-8")) / CHARS_PER_TOKEN)
    )
    assert tool.estimate_text("\U0001f600" * 4) == tool.estimate_text("\U0001f600" * 4)
    for text in ("", "x", "中文 🎉", "y" * 4_000):
        assert tool.estimate_text(text) >= 1
        assert math.isfinite(tool.estimate_text(text))


def test_text_estimate_rejects_non_strings() -> None:
    tool = estimator()
    for value in (None, 12, b"bytes", ["a"]):
        with pytest.raises(ValueError, match="requires a string"):
            tool.estimate_text(value)  # type: ignore[arg-type]


def test_item_estimate_covers_field_names_values_and_evidence() -> None:
    tool = estimator()
    plain = tool.estimate_context_item(memory(1, content="short"))
    longer = tool.estimate_context_item(memory(1, content="a much longer statement"))
    assert longer > plain

    without_refs = tool.estimate_context_item(hit(2))
    with_refs = tool.estimate_context_item(hit(2, [UUID(int=10), UUID(int=11)]))
    assert with_refs > without_refs

    payload = {"content": "prefers Python"}
    canonical_units = len('{"content":"prefers Python"}'.encode("utf-8"))
    assert tool.estimate_context_item(payload) == (
        math.ceil(canonical_units / CHARS_PER_TOKEN) + ITEM_ENVELOPE_OVERHEAD
    )


def test_item_estimate_is_canonical_regardless_of_key_order() -> None:
    tool = estimator()
    first = {"dimension": "topic", "value_key": "python", "score": 0.5}
    second = {"score": 0.5, "value_key": "python", "dimension": "topic"}
    assert tool.estimate_context_item(first) == tool.estimate_context_item(second)


def test_repeated_runs_are_identical_and_depend_only_on_the_value() -> None:
    tool = estimator()
    item = memory(3)
    assert tool.estimate_context_item(item) == tool.estimate_context_item(item)
    assert tool.estimate_text("python") == tool.estimate_text("python")
    assert tool.estimate_context_item(item) != tool.estimate_context_item(
        memory(4, content="prefers Rust")
    )


def test_bundle_estimate_adds_the_envelope_once_and_covers_every_section() -> None:
    tool = estimator()
    empty = ContextBundle(subject=SUBJECT, query_hash="0" * 64, generated_at=NOW)
    assert tool.estimate_bundle(empty) >= BUNDLE_ENVELOPE_OVERHEAD
    assert tool.estimate_bundle(empty) > tool.estimate_context_item(
        {"subject": "small"}
    )
    filled = ContextBundle.model_validate(
        {
            **empty.model_dump(),
            "memories": [hit(5).model_dump(), hit(6).model_dump()],
        }
    )
    assert tool.estimate_bundle(filled) > tool.estimate_bundle(empty)
    assert tool.estimate_bundle(filled) == tool.estimate_bundle(filled)


def test_bundle_estimate_keeps_provenance_and_metadata_in_the_cost() -> None:
    tool = estimator()
    base = ContextBundle(subject=SUBJECT, query_hash="0" * 64, generated_at=NOW)
    provenance = ContextProvenance.model_validate(
        {
            "source": ContextItemSource.EXPLICIT,
            "evidence_refs": [f"evidence:{UUID(int=10)}"],
            "algorithm_version": "profile-resolver-2.0",
            "pipeline_name": "explicit-memory",
            "pipeline_version": "1.0",
        }
    )
    with_evidence = ContextBundle.model_validate(
        {
            **base.model_dump(),
            "metadata": {
                "context_algorithm_version": "context-resolver-2.0",
                "context_policy_version": "context-policy-2.0",
                "as_of": NOW,
                "generated_at": NOW,
                "request_digest": "d" * 64,
                "token_estimator_name": "utf8-char-approx",
                "token_estimator_version": "1.0",
                "input_summary": {
                    "memory_count": 0,
                    "feature_state_count": 0,
                    "preference_count": 0,
                    "conflict_count": 0,
                    "retrieval_candidate_count": 0,
                },
            },
            "evidence_ids": [UUID(int=10)],
        }
    )
    assert tool.estimate_bundle(with_evidence) > tool.estimate_bundle(base)
    assert tool.estimate_context_item(provenance) >= 1
    assert tool.estimate_context_item(provenance.model_dump(mode="json")) == (
        tool.estimate_context_item(provenance)
    )


def test_estimator_rejects_unrepresentable_and_non_structured_inputs() -> None:
    tool = estimator()
    with pytest.raises(ValueError, match="requires a structured item"):
        tool.estimate_context_item("just text")
    with pytest.raises(ValueError, match="requires a structured item"):
        tool.estimate_context_item(None)
    with pytest.raises(ValueError, match="requires a context bundle"):
        tool.estimate_bundle(["not", "a", "bundle"])
    with pytest.raises(ValueError, match="not JSON representable"):
        tool.estimate_context_item({"value": object()})
    with pytest.raises(ValueError, match="not JSON representable"):
        tool.estimate_context_item({"value": float("nan")})
    with pytest.raises(ValueError, match="not JSON representable"):
        tool.estimate_context_item({"value": {1, 2}})


def test_estimator_costs_a_pydantic_model_and_its_mapping_form_equally() -> None:
    tool = estimator()

    class Point(BaseModel):
        x: int
        y: int

    point = Point(x=1, y=2)
    assert tool.estimate_context_item(point) == tool.estimate_context_item(
        point.model_dump(mode="json")
    )


def test_custom_estimator_is_a_drop_in_replacement() -> None:
    custom: TokenBudgetEstimator = CustomEstimator()
    assert custom.estimate_text("abc") == 6
    assert custom.estimate_context_item({"a": 1}) == len(repr({"a": 1}))
    assert custom.name == "caller-estimator"
    assert custom.version == "3.1"
    assert estimator().estimate_text("abc") != custom.estimate_text("abc")


def test_context_bundle_still_validates_after_estimation() -> None:
    tool = estimator()
    bundle = ContextBundle(
        subject=SUBJECT,
        query_hash="0" * 64,
        generated_at=NOW,
        memories=[],
    )
    assert tool.estimate_bundle(bundle) >= 1
    with pytest.raises(ValidationError):
        ContextBundle.model_validate({"subject": SUBJECT, "query_hash": "0" * 64})
