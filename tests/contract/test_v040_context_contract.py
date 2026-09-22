"""v0.4 Context 公共契约（Phase 1 逐步扩充）。

Step 1.1 覆盖 provenance、来源描述、构建元数据和截断元数据的序列化与导出契约。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest

import personalization_core.public as public
from personalization_core import domain
from personalization_core.domain.context import (
    ContextBuildMetadata,
    ContextBundle,
    ContextItemSource,
    ContextProvenance,
    ContextRequest,
    ContextSection,
    ContextSectionCounts,
    ContextSource,
    ContextSourceSummary,
    ContextTruncation,
    ContextTruncationReason,
)

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 19, tzinfo=UTC)
SUBJECT = {
    "tenant_id": "tenant",
    "namespace": "default",
    "subject_id": "user",
}

V03_BUNDLE_KEYS = frozenset(
    {
        "subject",
        "query_hash",
        "generated_at",
        "hard_constraints",
        "memories",
        "recent_interests",
        "long_term_interests",
        "conflicts",
        "evidence_ids",
        "estimated_tokens",
        "truncated",
        "algorithm_version",
        "full_text_index_version",
        "vector_index_version",
    }
)

V04_PHASE_1_NAMES = (
    "Candidate",
    "CandidateSet",
    "ContextAnalysisInput",
    "ContextBuildMetadata",
    "ContextConflict",
    "ContextConstraint",
    "ContextInputSummary",
    "ContextInterest",
    "ContextInterestHorizon",
    "ContextItemSource",
    "ContextPreference",
    "ContextProvenance",
    "ContextSection",
    "ContextSectionCounts",
    "ContextSourceSummary",
    "ContextTruncation",
    "ContextTruncationReason",
)


def provenance() -> ContextProvenance:
    return ContextProvenance.model_validate(
        {
            "source": ContextItemSource.EXPLICIT,
            "evidence_refs": [f"evidence:{UUID(int=1)}"],
            "valid_from": NOW,
            "valid_until": None,
            "algorithm_version": "profile-resolver-2.0",
            "producer_name": None,
            "producer_version": None,
            "pipeline_name": "explicit-memory",
            "pipeline_version": "1.0",
        }
    )


def build_metadata() -> ContextBuildMetadata:
    return ContextBuildMetadata.model_validate(
        {
            "context_algorithm_version": "context-resolver-2.0",
            "context_policy_version": "context-policy-2.0",
            "as_of": NOW,
            "generated_at": NOW,
            "request_digest": "b" * 64,
            "token_estimator_name": "utf8-char-approx",
            "token_estimator_version": "1.0",
            "full_text_index_version": "none",
            "vector_index_version": "none",
            "reranker_version": "none",
            "profile_id": UUID(int=700),
            "profile_version": 3,
            "source_watermark": NOW,
            "input_summary": {
                "memory_count": 1,
                "feature_state_count": 1,
                "preference_count": 1,
                "conflict_count": 0,
                "retrieval_candidate_count": 1,
            },
        }
    )


def test_step_12_item_json_shapes_are_frozen() -> None:
    from personalization_core.domain.context import (
        ContextConflict,
        ContextConstraint,
        ContextInterest,
        ContextPreference,
    )

    for model in (
        ContextPreference,
        ContextConstraint,
        ContextInterest,
        ContextConflict,
    ):
        assert model.__module__ == "personalization_core.domain.context"
        assert model.model_config.get("extra") == "forbid"
        assert model.model_config.get("frozen") is True
        assert "provenance" in model.model_fields


def test_step_11_json_shapes_are_frozen() -> None:
    assert set(provenance().model_dump(mode="json")) == {
        "source",
        "evidence_refs",
        "valid_from",
        "valid_until",
        "algorithm_version",
        "producer_name",
        "producer_version",
        "pipeline_name",
        "pipeline_version",
    }
    assert set(build_metadata().model_dump(mode="json")) == {
        "context_algorithm_version",
        "context_policy_version",
        "as_of",
        "generated_at",
        "request_digest",
        "token_estimator_name",
        "token_estimator_version",
        "full_text_index_version",
        "vector_index_version",
        "reranker_version",
        "profile_id",
        "profile_version",
        "source_watermark",
        "input_summary",
    }
    assert set(
        ContextSourceSummary(
            structured=1, full_text=1, vector=0, reranked=0
        ).model_dump(mode="json")
    ) == {"structured", "full_text", "vector", "reranked"}
    assert set(ContextSectionCounts(selected=1, omitted=0).model_dump(mode="json")) == {
        "selected",
        "omitted",
    }
    assert set(ContextTruncation.model_validate({}).model_dump(mode="json")) == {
        "requested_budget",
        "estimated_tokens",
        "mandatory_tokens",
        "optional_tokens",
        "truncated",
        "reason",
        "sections",
    }


def test_all_step_11_timestamps_use_rfc3339_utc() -> None:
    for payload in (
        provenance().model_dump(mode="json"),
        build_metadata().model_dump(mode="json"),
    ):
        for key, value in payload.items():
            if key in {"valid_from", "as_of", "generated_at", "source_watermark"}:
                assert value == "2026-09-19T00:00:00Z", key
            if key == "valid_until":
                assert value is None


def test_truncation_sections_are_keyed_by_the_frozen_section_enum() -> None:
    item = ContextTruncation.model_validate({})
    assert set(item.model_dump(mode="json")["sections"]) == {
        section.value for section in ContextSection
    }
    assert (
        ContextTruncation.model_validate(
            {"reason": ContextTruncationReason.NO_BUDGET_REQUESTED}
        )
        == item
    )
    assert ContextTruncation.model_validate_json(item.model_dump_json()) == item


def test_v04_types_round_trip_and_are_exported_from_the_package() -> None:
    for model in (
        provenance(),
        build_metadata(),
        ContextSourceSummary(structured=1, full_text=0, vector=0, reranked=0),
        ContextTruncation.model_validate({}),
    ):
        assert type(model).model_validate_json(model.model_dump_json()) == model

    for name in V04_PHASE_1_NAMES:
        assert name in domain.__all__
        assert name in public.PUBLIC_API_EXPORTS
        assert getattr(public, name) is getattr(domain, name)


def test_token_budget_port_is_injectable_and_versioned() -> None:
    from personalization_core.infrastructure.context import Utf8CharEstimator
    from personalization_core.ports import TokenBudgetEstimator

    default = Utf8CharEstimator()
    assert isinstance(default, TokenBudgetEstimator)
    assert (default.name, default.version) == ("utf8-char-approx", "1.0")
    for method in ("estimate_text", "estimate_context_item", "estimate_bundle"):
        assert callable(getattr(default, method))
    assert "TokenBudgetEstimator" not in public.PUBLIC_API_EXPORTS


def test_candidate_handoff_boundary_is_structured_and_closed() -> None:
    from personalization_core.domain.context import (
        Candidate,
        CandidateSet,
        ContextAnalysisInput,
    )

    handoff = ContextAnalysisInput.model_validate(
        {
            "bundle": {
                "subject": SUBJECT,
                "query_hash": "0" * 64,
                "generated_at": NOW,
            },
            "candidates": {
                "version": "set-1",
                "candidates": [
                    {
                        "id": "article-1",
                        "content": "body",
                        "metadata": {"rank": 1},
                        "score": None,
                        "source": "caller-index",
                        "source_version": "1",
                    }
                ],
            },
        }
    )
    payload = json.loads(handoff.model_dump_json())
    assert set(payload) == {"bundle", "candidates"}
    assert set(payload["candidates"]) == {"version", "candidates"}
    assert set(payload["candidates"]["candidates"][0]) == {
        "id",
        "content",
        "metadata",
        "score",
        "source",
        "source_version",
    }
    assert set(payload["bundle"]) >= V03_BUNDLE_KEYS
    assert ContextAnalysisInput.model_validate_json(
        handoff.model_dump_json()
    ) == ContextAnalysisInput.model_validate(handoff.model_dump())
    for model in (Candidate, CandidateSet, ContextAnalysisInput):
        assert model.model_config.get("extra") == "forbid"
        assert model.model_config.get("frozen") is True


def test_v03_request_and_bundle_keys_survive_the_step_13_extension() -> None:
    bundle = ContextBundle(
        subject=domain.SubjectRef.model_validate(SUBJECT),
        query_hash="0" * 64,
        generated_at=NOW,
    )
    assert set(bundle.model_dump(mode="json")) >= V03_BUNDLE_KEYS
    assert set(bundle.model_dump(mode="json")) - V03_BUNDLE_KEYS == {
        "structured_constraints",
        "explicit_preferences",
        "inferred_preferences",
        "structured_interests",
        "structured_conflicts",
        "metadata",
        "truncation",
        "source_summary",
    }
    request = ContextRequest.model_validate({"subject": SUBJECT})
    assert set(request.model_dump(mode="json")) == {
        "subject",
        "query",
        "use_case",
        "topic",
        "entity",
        "as_of",
        "token_budget",
        "recent_limit",
        "long_term_limit",
        "include_inferred",
        "policy_version",
    }
    assert request.policy_version == "context-policy-2.0"
    assert {source.value for source in ContextSource} == {
        "structured",
        "full_text",
        "vector",
        "reranked",
    }
    assert {source.value for source in ContextItemSource} == {
        "explicit",
        "inferred",
        "feature_state",
        "constraint",
    }
