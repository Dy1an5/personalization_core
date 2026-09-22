"""v0.4 Context provenance、来源与构建元数据类型（Step 1.1）。"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.domain.context import (
    ContextBuildMetadata,
    ContextInputSummary,
    ContextItemSource,
    ContextProvenance,
    ContextSection,
    ContextSectionCounts,
    ContextSourceSummary,
    ContextTruncation,
    ContextTruncationReason,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
LATER = NOW + timedelta(days=1)
REF_A = f"evidence:{UUID(int=2)}"
REF_B = f"evidence:{UUID(int=1)}"
DIGEST = "a" * 64
DOMAIN_CONTEXT_SOURCE = (
    Path(__file__).resolve().parents[3]
    / "src"
    / "personalization_core"
    / "domain"
    / "context.py"
)


def provenance(**overrides: object) -> ContextProvenance:
    payload: dict[str, object] = {
        "source": ContextItemSource.EXPLICIT,
        "evidence_refs": [REF_A, REF_B],
        "algorithm_version": "profile-resolver-2.0",
        "pipeline_name": "explicit-memory",
        "pipeline_version": "1.0",
    }
    return ContextProvenance.model_validate({**payload, **overrides})


def input_summary(**overrides: object) -> ContextInputSummary:
    payload: dict[str, object] = {
        "memory_count": 3,
        "feature_state_count": 2,
        "preference_count": 1,
        "conflict_count": 1,
        "retrieval_candidate_count": 4,
    }
    return ContextInputSummary.model_validate({**payload, **overrides})


def build_metadata(**overrides: object) -> ContextBuildMetadata:
    payload: dict[str, object] = {
        "context_algorithm_version": "context-resolver-2.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "generated_at": NOW,
        "request_digest": DIGEST,
        "token_estimator_name": "utf8-char-approx",
        "token_estimator_version": "1.0",
        "input_summary": input_summary(),
    }
    return ContextBuildMetadata.model_validate({**payload, **overrides})


def section_counts(**overrides: tuple[int, int]) -> dict[str, dict[str, int]]:
    base = {section.value: (0, 0) for section in ContextSection}
    base.update(overrides)
    return {
        name: {"selected": selected, "omitted": omitted}
        for name, (selected, omitted) in base.items()
    }


def truncation(
    reason: ContextTruncationReason = ContextTruncationReason.NO_BUDGET_REQUESTED,
    **overrides: object,
) -> ContextTruncation:
    payload: dict[str, object] = {
        "requested_budget": None,
        "estimated_tokens": 0,
        "mandatory_tokens": 0,
        "optional_tokens": 0,
        "truncated": False,
        "reason": reason.value,
    }
    return ContextTruncation.model_validate_json(
        json.dumps({**payload, **overrides}, default=str)
    )


def test_item_source_and_section_enum_values_are_stable() -> None:
    assert [source.value for source in ContextItemSource] == [
        "explicit",
        "inferred",
        "feature_state",
        "constraint",
    ]
    assert [section.value for section in ContextSection] == [
        "hard_constraints",
        "explicit_preferences",
        "inferred_preferences",
        "recent_interests",
        "long_term_interests",
        "conflicts",
        "memories",
    ]
    assert [reason.value for reason in ContextTruncationReason] == [
        "no_budget_requested",
        "within_budget",
        "mandatory_items_exceed_budget",
        "optional_items_dropped",
    ]


def test_provenance_sorts_deduplicates_evidence_and_round_trips() -> None:
    item = provenance(evidence_refs=[REF_A, REF_B, REF_A])
    assert item.evidence_refs == sorted([REF_A, REF_B], key=str)
    assert item.model_dump(mode="json")["evidence_refs"] == sorted(
        [REF_A, REF_B], key=str
    )
    assert ContextProvenance.model_validate_json(item.model_dump_json()) == item
    assert ContextProvenance.model_validate(item.model_dump()) == item


def test_provenance_normalizes_offsets_and_rejects_naive_timestamps() -> None:
    item = provenance(
        valid_from=datetime(2026, 9, 19, 8, tzinfo=timezone(timedelta(hours=8))),
        valid_until=LATER,
    )
    assert item.valid_from == NOW
    assert item.model_dump(mode="json")["valid_from"] == "2026-09-19T00:00:00Z"
    with pytest.raises(ValidationError):
        provenance(valid_from=datetime(2026, 9, 19))  # noqa: DTZ001


def test_provenance_validity_window_is_half_open() -> None:
    item = provenance(valid_from=NOW, valid_until=LATER)
    assert item.is_valid_at(NOW)
    assert item.is_valid_at(LATER - timedelta(microseconds=1))
    assert not item.is_valid_at(LATER)
    assert not item.is_valid_at(NOW - timedelta(microseconds=1))
    assert provenance().is_valid_at(NOW)
    with pytest.raises(ValidationError, match="valid_until must be later"):
        provenance(valid_from=NOW, valid_until=NOW)
    with pytest.raises(ValidationError, match="valid_until must be later"):
        provenance(valid_from=LATER, valid_until=NOW)


def test_provenance_requires_evidence_versions_and_identification() -> None:
    with pytest.raises(ValidationError, match="at least 1 item"):
        provenance(evidence_refs=[])
    with pytest.raises(ValidationError):
        provenance(evidence_refs=["evidence:not-a-uuid"])
    for empty in ("", "   "):
        with pytest.raises(ValidationError):
            provenance(algorithm_version=empty)
    with pytest.raises(ValidationError, match="given in pairs"):
        provenance(producer_name="memory-consolidation")
    with pytest.raises(ValidationError, match="given in pairs"):
        provenance(pipeline_name=None, pipeline_version="9.9")
    with pytest.raises(ValidationError, match="producer or a pipeline"):
        provenance(pipeline_name=None, pipeline_version=None)
    item = provenance(
        producer_name="memory-consolidation",
        producer_version="2.0",
        pipeline_name=None,
        pipeline_version=None,
    )
    assert item.producer_version == "2.0"


def test_build_metadata_round_trips_and_reports_versions_and_profile() -> None:
    metadata = build_metadata(
        profile_id=UUID(int=700),
        profile_version=3,
        source_watermark=NOW,
        full_text_index_version="simple-full-text-1",
        vector_index_version="in-memory-vector-1",
        reranker_version="none",
    )
    payload = metadata.model_dump(mode="json")
    assert payload["as_of"] == "2026-09-19T00:00:00Z"
    assert payload["profile_id"] == str(UUID(int=700))
    assert payload["input_summary"]["memory_count"] == 3
    assert (
        ContextBuildMetadata.model_validate_json(metadata.model_dump_json()) == metadata
    )
    assert ContextBuildMetadata.model_validate(metadata.model_dump()) == metadata


def test_build_metadata_rejects_unfinished_or_content_bearing_payloads() -> None:
    with pytest.raises(ValidationError, match="given in pairs"):
        build_metadata(profile_version=3)
    with pytest.raises(ValidationError, match="given in pairs"):
        build_metadata(profile_id=UUID(int=700))
    with pytest.raises(ValidationError, match="request_digest"):
        build_metadata(request_digest="z" * 64)
    with pytest.raises(ValidationError, match="request_digest"):
        build_metadata(request_digest="A" * 64)
    for leak in (
        "query",
        "content",
        "evidence_excerpt",
        "candidate_text",
        "token_text",
    ):
        with pytest.raises(ValidationError):
            build_metadata(**{leak: "secret"})
    with pytest.raises(ValidationError):
        build_metadata(input_summary=input_summary(memory_count=-1))
    with pytest.raises(ValidationError):
        build_metadata(token_estimator_name="   ")
    with pytest.raises(ValidationError):
        build_metadata(profile_version=0)


def test_source_and_input_summary_counts_are_bounded_integers() -> None:
    summary = ContextSourceSummary(structured=4, full_text=2, vector=1, reranked=1)
    assert summary.model_dump(mode="json") == {
        "structured": 4,
        "full_text": 2,
        "vector": 1,
        "reranked": 1,
    }
    for payload in (
        {"structured": -1, "full_text": 0, "vector": 0, "reranked": 0},
        {"structured": True, "full_text": 0, "vector": 0, "reranked": 0},
        {"structured": 1, "full_text": 1, "vector": 1},
    ):
        with pytest.raises(ValidationError):
            ContextSourceSummary.model_validate(payload)
    with pytest.raises(ValidationError):
        input_summary(memory_count=1.5)


def test_section_counts_bounds() -> None:
    assert ContextSectionCounts(selected=2, omitted=1).omitted == 1
    for payload in ({"selected": -1, "omitted": 0}, {"selected": 0}):
        with pytest.raises(ValidationError):
            ContextSectionCounts.model_validate(payload)


def test_truncation_default_reports_every_section_as_untouched() -> None:
    item = truncation()
    assert set(item.sections) == set(ContextSection)
    assert all(count.selected == 0 for count in item.sections.values())
    assert item.model_dump(mode="json")["reason"] == "no_budget_requested"
    assert ContextTruncation.model_validate_json(item.model_dump_json()) == item


def test_truncation_within_budget_is_reported_exactly() -> None:
    item = truncation(
        ContextTruncationReason.WITHIN_BUDGET,
        requested_budget=64,
        estimated_tokens=40,
        mandatory_tokens=16,
        optional_tokens=24,
        sections=section_counts(
            hard_constraints=(2, 0), conflicts=(1, 0), memories=(3, 0)
        ),
    )
    assert item.truncated is False
    assert item.sections[ContextSection.MEMORIES].selected == 3


def test_truncation_optional_items_dropped_counts_per_section() -> None:
    item = truncation(
        ContextTruncationReason.OPTIONAL_ITEMS_DROPPED,
        requested_budget=32,
        estimated_tokens=30,
        mandatory_tokens=10,
        optional_tokens=20,
        truncated=True,
        sections=section_counts(hard_constraints=(2, 0), memories=(4, 5)),
    )
    assert item.sections[ContextSection.MEMORIES].omitted == 5
    assert item.sections[ContextSection.HARD_CONSTRAINTS].selected == 2


def test_truncation_allows_mandatory_items_to_exceed_the_budget() -> None:
    item = truncation(
        ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET,
        requested_budget=8,
        estimated_tokens=20,
        mandatory_tokens=20,
        optional_tokens=0,
        truncated=True,
        sections=section_counts(
            hard_constraints=(2, 0), conflicts=(1, 1), memories=(0, 4)
        ),
    )
    assert item.requested_budget is not None
    assert item.estimated_tokens > item.requested_budget
    assert item.sections[ContextSection.CONFLICTS].selected == 1


def test_truncation_rejects_inconsistent_reason_and_token_combinations() -> None:
    with pytest.raises(ValidationError, match="mandatory plus optional"):
        truncation(
            ContextTruncationReason.WITHIN_BUDGET,
            requested_budget=10,
            estimated_tokens=9,
            mandatory_tokens=4,
            optional_tokens=4,
        )
    with pytest.raises(ValidationError, match="requires a budget"):
        truncation(ContextTruncationReason.WITHIN_BUDGET)
    with pytest.raises(ValidationError, match="absent budget"):
        truncation(
            ContextTruncationReason.NO_BUDGET_REQUESTED,
            requested_budget=10,
            estimated_tokens=10,
            mandatory_tokens=4,
            optional_tokens=6,
        )
    with pytest.raises(ValidationError, match="cannot exceed"):
        truncation(
            ContextTruncationReason.WITHIN_BUDGET,
            requested_budget=5,
            estimated_tokens=10,
            mandatory_tokens=4,
            optional_tokens=6,
        )


def test_truncation_rejects_inconsistent_truncated_and_omitted_flags() -> None:
    with pytest.raises(ValidationError, match="requires truncated=true"):
        truncation(
            ContextTruncationReason.OPTIONAL_ITEMS_DROPPED,
            requested_budget=5,
            estimated_tokens=10,
            mandatory_tokens=4,
            optional_tokens=6,
            sections=section_counts(memories=(1, 2)),
        )
    with pytest.raises(ValidationError, match="requires an omitted item"):
        truncation(
            ContextTruncationReason.OPTIONAL_ITEMS_DROPPED,
            requested_budget=50,
            estimated_tokens=10,
            mandatory_tokens=4,
            optional_tokens=6,
            truncated=True,
        )
    with pytest.raises(ValidationError, match="must use its own reason"):
        truncation(
            ContextTruncationReason.OPTIONAL_ITEMS_DROPPED,
            requested_budget=3,
            estimated_tokens=10,
            mandatory_tokens=4,
            optional_tokens=6,
            truncated=True,
            sections=section_counts(memories=(0, 1)),
        )
    with pytest.raises(ValidationError, match="over-budget mandatory total"):
        truncation(
            ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET,
            requested_budget=50,
            estimated_tokens=10,
            mandatory_tokens=4,
            optional_tokens=6,
            truncated=True,
            sections=section_counts(memories=(0, 1)),
        )


def test_truncation_requires_every_section_and_bounds_the_budget() -> None:
    with pytest.raises(ValidationError, match="every context section"):
        truncation(
            ContextTruncationReason.WITHIN_BUDGET,
            requested_budget=10,
            estimated_tokens=4,
            mandatory_tokens=4,
            optional_tokens=0,
            sections={"hard_constraints": {"selected": 1, "omitted": 0}},
        )
    with pytest.raises(ValidationError):
        truncation(requested_budget=0)
    with pytest.raises(ValidationError):
        truncation(requested_budget=1_000_001)


def test_context_domain_module_stays_framework_free() -> None:
    tree = ast.parse(DOMAIN_CONTEXT_SOURCE.read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.append(node.module)
    assert imported, "the domain module is expected to import something"
    assert set(imported) <= {
        "__future__",
        "collections.abc",
        "hashlib",
        "json",
        "math",
        "re",
        "enum",
        "typing",
        "uuid",
        "pydantic",
    }
