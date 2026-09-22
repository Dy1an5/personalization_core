"""v0.4 ContextBundle 顶层契约（Step 1.3）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextBuildMetadata,
    ContextBundle,
    ContextConflict,
    ContextConstraint,
    ContextInterest,
    ContextInterestHorizon,
    ContextItemSource,
    ContextPreference,
    ContextProvenance,
    ContextRequest,
    ContextSection,
    ContextSource,
    ContextTruncation,
    ContextTruncationReason,
    MemorySearchHit,
)
from personalization_core.domain.enums import (
    FeatureStateStatus,
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    Polarity,
    ResolutionType,
)
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import MemoryRecord, create_explicit_memory
from personalization_core.domain.profile import PreferenceConflict

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
SUBJECT = SubjectRef(
    tenant_id=TenantId("tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user"),
)
MEMORY_EVIDENCE = UUID(int=10)
BEHAVIOR_EVIDENCE = UUID(int=11)
FEATURE_KEY = '["topic","python","frequency","1.0","p","1"]'


def make_memory(
    number: int,
    *,
    kind: MemoryKind = MemoryKind.PREFERENCE,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
) -> MemoryRecord:
    return create_explicit_memory(
        subject=SUBJECT,
        key=f"memory.{number}",
        kind=kind,
        content="prefers Python",
        polarity=Polarity.POSITIVE,
        scope=scope,
        scope_value=scope_value,
        now=NOW,
        memory_id=UUID(int=number),
    )


def make_state(
    value_key: str = "python",
    *,
    long_term_score: float = 0.6,
    short_term_score: float = 0.4,
) -> FeatureState:
    return FeatureState(
        subject=SUBJECT,
        dimension="topic",
        value_key=value_key,
        long_term_score=long_term_score,
        short_term_score=short_term_score,
        confidence=0.5,
        confidence_factors=FeatureConfidence(
            source_reliability=1.0,
            behavior_strength=0.6,
            evidence_sufficiency=0.5,
            temporal_freshness=1.0,
            model_confidence=0.5,
            consistency=1.0,
            overall=0.5,
        ),
        status=FeatureStateStatus.ESTABLISHED,
        as_of=NOW,
        pipeline_name="p",
        pipeline_version="1",
        positive_evidence_count=1,
        negative_evidence_count=0,
        neutral_evidence_count=0,
        first_evidence_at=NOW - timedelta(days=1),
        last_evidence_at=NOW - timedelta(days=1),
        evidence_ids=[BEHAVIOR_EVIDENCE],
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=NOW,
    )


def make_raw_conflict(number: int, value_key: str = "python") -> PreferenceConflict:
    return PreferenceConflict(
        dimension="topic",
        value_key=value_key,
        memory_ids=[UUID(int=number)],
        feature_state_key=FEATURE_KEY,
        memory_polarity=Polarity.POSITIVE,
        behavior_polarity=Polarity.NEGATIVE,
        behavior_score=-0.6,
        reason="explicit_or_confirmed_memory_overrides_behavior",
        evidence_refs=[
            f"evidence:{MEMORY_EVIDENCE}",
            f"evidence:{BEHAVIOR_EVIDENCE}",
        ],
    )


def prov(source: ContextItemSource, refs: list[UUID]) -> ContextProvenance:
    return ContextProvenance.model_validate(
        {
            "source": source,
            "evidence_refs": [f"evidence:{ref}" for ref in refs],
            "valid_from": NOW,
            "valid_until": None,
            "algorithm_version": "profile-resolver-2.0",
            "producer_name": None,
            "producer_version": None,
            "pipeline_name": "explicit-memory",
            "pipeline_version": "1.0",
        }
    )


def constraint_item(number: int = 1) -> ContextConstraint:
    return ContextConstraint.model_validate(
        {
            "memory_id": UUID(int=number),
            "key": f"memory.{number}",
            "kind": MemoryKind.CONSTRAINT,
            "content": "Never reveal secrets.",
            "structured_value": None,
            "authority": MemoryAuthority.EXPLICIT,
            "scope": MemoryScope.GLOBAL,
            "scope_value": None,
            "polarity": Polarity.UNKNOWN,
            "score": 0.0,
            "confidence": 1.0,
            "provenance": prov(ContextItemSource.CONSTRAINT, [MEMORY_EVIDENCE]),
        }
    )


def preference_item(
    source: ContextItemSource = ContextItemSource.EXPLICIT,
    value_key: str = "python",
) -> ContextPreference:
    explicit = source is ContextItemSource.EXPLICIT
    return ContextPreference.model_validate(
        {
            "source": source,
            "dimension": "topic",
            "value_key": value_key,
            "polarity": Polarity.POSITIVE,
            "score": 1.0 if explicit else 0.4,
            "confidence": 1.0 if explicit else 0.5,
            "memory_ids": [UUID(int=2)] if explicit else [],
            "feature_state_key": None if explicit else FEATURE_KEY,
            "resolution": (
                ResolutionType.EXPLICIT_ONLY
                if explicit
                else ResolutionType.BEHAVIOR_ONLY
            ),
            "provenance": prov(
                source, [MEMORY_EVIDENCE] if explicit else [BEHAVIOR_EVIDENCE]
            ),
        }
    )


def interest_item(
    horizon: ContextInterestHorizon = ContextInterestHorizon.RECENT,
    value_key: str = "python",
    feature_state_key: str = FEATURE_KEY,
) -> ContextInterest:
    return ContextInterest.model_validate(
        {
            "horizon": horizon,
            "dimension": "topic",
            "value_key": value_key,
            "polarity": Polarity.NEGATIVE,
            "horizon_score": -0.6,
            "score": -0.3,
            "confidence": 0.5,
            "feature_state_key": feature_state_key,
            "aggregator_name": "frequency",
            "provenance": prov(ContextItemSource.FEATURE_STATE, [BEHAVIOR_EVIDENCE]),
        }
    )


def conflict_item(value_key: str = "python") -> ContextConflict:
    return ContextConflict.model_validate(
        {
            "dimension": "topic",
            "value_key": value_key,
            "memory_ids": [UUID(int=1)],
            "memory_polarity": Polarity.POSITIVE,
            "memory_confidence": 1.0,
            "memory_evidence_refs": [f"evidence:{MEMORY_EVIDENCE}"],
            "feature_state_key": FEATURE_KEY,
            "behavior_polarity": Polarity.NEGATIVE,
            "behavior_score": -0.6,
            "behavior_evidence_refs": [f"evidence:{BEHAVIOR_EVIDENCE}"],
            "reason": "explicit_or_confirmed_memory_overrides_behavior",
            "algorithm_version": "profile-resolver-2.0",
            "pipeline_name": "explicit-memory",
            "pipeline_version": "1.0",
            "provenance": prov(
                ContextItemSource.EXPLICIT, [MEMORY_EVIDENCE, BEHAVIOR_EVIDENCE]
            ),
        }
    )


def metadata() -> ContextBuildMetadata:
    return ContextBuildMetadata.model_validate(
        {
            "context_algorithm_version": "context-resolver-2.0",
            "context_policy_version": CONTEXT_POLICY_VERSION,
            "as_of": NOW,
            "generated_at": NOW,
            "request_digest": "c" * 64,
            "token_estimator_name": "utf8-char-approx",
            "token_estimator_version": "1.0",
            "profile_id": UUID(int=700),
            "profile_version": 3,
            "source_watermark": NOW,
            "input_summary": {
                "memory_count": 2,
                "feature_state_count": 1,
                "preference_count": 2,
                "conflict_count": 1,
                "retrieval_candidate_count": 2,
            },
        }
    )


def full_bundle(**overrides: object) -> ContextBundle:
    payload: dict[str, object] = {
        "subject": SUBJECT,
        "query_hash": "0" * 64,
        "generated_at": NOW,
        "hard_constraints": [make_memory(1, kind=MemoryKind.CONSTRAINT)],
        "memories": [
            MemorySearchHit(
                memory=make_memory(2),
                score=1.0,
                sources=[ContextSource.STRUCTURED],
                evidence_ids=[MEMORY_EVIDENCE],
            )
        ],
        "recent_interests": [make_state()],
        "long_term_interests": [make_state()],
        "conflicts": [make_raw_conflict(1)],
        "evidence_ids": [MEMORY_EVIDENCE, BEHAVIOR_EVIDENCE],
        "estimated_tokens": 40,
        "truncated": True,
        "algorithm_version": "context-resolver-2.0",
        "structured_constraints": [constraint_item(1)],
        "explicit_preferences": [preference_item()],
        "inferred_preferences": [preference_item(ContextItemSource.INFERRED, "rust")],
        "structured_interests": [
            interest_item(),
            interest_item(ContextInterestHorizon.LONG_TERM),
        ],
        "structured_conflicts": [conflict_item()],
        "metadata": metadata(),
        "truncation": ContextTruncation.model_validate(
            {
                "requested_budget": 8,
                "estimated_tokens": 40,
                "mandatory_tokens": 20,
                "optional_tokens": 20,
                "truncated": True,
                "reason": ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET,
                "sections": {
                    section.value: {"selected": 0, "omitted": 0}
                    for section in ContextSection
                }
                | {
                    "hard_constraints": {"selected": 1, "omitted": 0},
                    "explicit_preferences": {"selected": 1, "omitted": 0},
                    "inferred_preferences": {"selected": 1, "omitted": 1},
                    "recent_interests": {"selected": 1, "omitted": 0},
                    "long_term_interests": {"selected": 1, "omitted": 0},
                    "conflicts": {"selected": 1, "omitted": 0},
                    "memories": {"selected": 1, "omitted": 2},
                },
            }
        ),
        "source_summary": {
            "structured": 1,
            "full_text": 0,
            "vector": 0,
            "reranked": 0,
        },
    }
    return ContextBundle.model_validate({**payload, **overrides})


def test_v03_payload_still_validates_and_keeps_defaults() -> None:
    v03: dict[str, object] = {
        "subject": {
            "tenant_id": "tenant",
            "namespace": "default",
            "subject_id": "user",
        },
        "query_hash": "0" * 64,
        "generated_at": "2026-09-19T00:00:00Z",
        "hard_constraints": [],
        "memories": [],
        "recent_interests": [],
        "long_term_interests": [],
        "conflicts": [],
        "evidence_ids": [],
        "estimated_tokens": 0,
        "truncated": False,
        "algorithm_version": "context-resolver-1.0",
        "full_text_index_version": "simple-full-text-1",
        "vector_index_version": "none",
    }
    bundle = ContextBundle.model_validate_json(json.dumps(v03))
    assert bundle.algorithm_version == "context-resolver-1.0"
    assert bundle.metadata is None
    assert bundle.truncation is None
    assert bundle.source_summary is None
    assert bundle.explicit_preferences == []
    assert bundle.inferred_preferences == []


def test_full_v04_bundle_round_trips_and_keeps_both_views() -> None:
    bundle = full_bundle()
    assert ContextBundle.model_validate_json(bundle.model_dump_json()) == bundle
    payload = bundle.model_dump(mode="json")
    assert payload["truncation"]["reason"] == "mandatory_items_exceed_budget"
    assert payload["metadata"]["context_policy_version"] == CONTEXT_POLICY_VERSION
    assert payload["source_summary"] == {
        "structured": 1,
        "full_text": 0,
        "vector": 0,
        "reranked": 0,
    }
    assert [item["id"] for item in payload["hard_constraints"]] == [str(UUID(int=1))]
    assert [item["memory_id"] for item in payload["structured_constraints"]] == [
        str(UUID(int=1))
    ]


def test_bundle_rejects_duplicate_or_unattributable_entries() -> None:
    bundle = full_bundle()
    with pytest.raises(ValidationError, match="duplicate memories"):
        full_bundle(
            hard_constraints=[
                make_memory(1, kind=MemoryKind.CONSTRAINT),
                make_memory(1, kind=MemoryKind.CONSTRAINT),
            ]
        )
    with pytest.raises(
        ValidationError, match="structured_constraints must not duplicate"
    ):
        full_bundle(
            structured_constraints=[constraint_item(1), constraint_item(1)],
            hard_constraints=[
                make_memory(1, kind=MemoryKind.CONSTRAINT),
                make_memory(3, kind=MemoryKind.CONSTRAINT),
            ],
        )
    with pytest.raises(
        ValidationError, match="must also be emitted as a hard constraint"
    ):
        full_bundle(structured_constraints=[constraint_item(4)])
    with pytest.raises(ValidationError, match="repeat a preference coordinate"):
        full_bundle(explicit_preferences=[preference_item(), preference_item()])
    with pytest.raises(ValidationError, match="repeat a FeatureState"):
        full_bundle(
            structured_interests=[
                interest_item(),
                interest_item(),
            ]
        )
    with pytest.raises(ValidationError, match="match its horizon FeatureState"):
        full_bundle(
            structured_interests=[
                interest_item(
                    feature_state_key='["topic","python","other","1.0","p","1"]'
                )
            ]
        )
    with pytest.raises(ValidationError, match="repeat a coordinate"):
        full_bundle(structured_conflicts=[conflict_item(), conflict_item()])
    with pytest.raises(ValidationError, match="also be emitted as a raw conflict"):
        full_bundle(structured_conflicts=[conflict_item(value_key="absent")])
    assert bundle.truncated is True


def test_bundle_requires_evidence_closure_but_allows_extra_ids() -> None:
    bundle = full_bundle(
        evidence_ids=[MEMORY_EVIDENCE, BEHAVIOR_EVIDENCE, UUID(int=42)]
    )
    assert UUID(int=42) in bundle.evidence_ids
    with pytest.raises(ValidationError, match="must close every emitted item"):
        full_bundle(evidence_ids=[BEHAVIOR_EVIDENCE])
    with pytest.raises(ValidationError, match="must close every emitted item"):
        full_bundle(
            structured_constraints=[],
            evidence_ids=[BEHAVIOR_EVIDENCE],
        )


def test_bundle_truncation_must_agree_with_the_emitted_sections() -> None:
    bundle = full_bundle()
    assert bundle.truncation is not None
    assert bundle.truncation.sections[ContextSection.MEMORIES].selected == 1
    with pytest.raises(ValidationError, match="truncated must match"):
        full_bundle(truncated=False)
    with pytest.raises(ValidationError, match="estimated_tokens must match"):
        full_bundle(estimated_tokens=41)
    with pytest.raises(ValidationError, match="selected count is wrong"):
        full_bundle(memories=[])
    with pytest.raises(ValidationError, match="hard constraints may never be omitted"):
        truncated = bundle.truncation.model_dump()
        truncated["sections"]["hard_constraints"] = {"selected": 1, "omitted": 1}
        full_bundle(truncation=ContextTruncation.model_validate(truncated))
    with pytest.raises(ValidationError, match="conflicts may never be omitted"):
        truncated = bundle.truncation.model_dump()
        truncated["sections"]["conflicts"] = {"selected": 1, "omitted": 1}
        full_bundle(truncation=ContextTruncation.model_validate(truncated))


def test_within_budget_truncation_is_consistent_with_the_emitted_bundle() -> None:
    bundle = full_bundle(
        truncation=None,
        estimated_tokens=0,
        truncated=False,
        hard_constraints=[],
        structured_constraints=[],
        conflicts=[],
        structured_conflicts=[],
        memories=[],
        recent_interests=[],
        long_term_interests=[],
        explicit_preferences=[],
        inferred_preferences=[],
        structured_interests=[],
        evidence_ids=[],
    )
    assert bundle.truncation is None
    bounded = bundle.model_copy(
        update={
            "truncation": ContextTruncation.model_validate(
                {
                    "requested_budget": 8,
                    "estimated_tokens": 0,
                    "mandatory_tokens": 0,
                    "optional_tokens": 0,
                    "truncated": False,
                    "reason": ContextTruncationReason.WITHIN_BUDGET,
                }
            )
        }
    )
    assert bounded.truncation is not None
    assert bounded.truncation.sections[ContextSection.MEMORIES].selected == 0


def test_request_policy_version_defaults_and_bounds() -> None:
    assert ContextRequest(subject=SUBJECT).policy_version == CONTEXT_POLICY_VERSION
    assert (
        ContextRequest(
            subject=SUBJECT, policy_version="context-policy-2.1"
        ).policy_version
        == "context-policy-2.1"
    )
    for invalid in ("", "   "):
        with pytest.raises(ValidationError):
            ContextRequest(subject=SUBJECT, policy_version=invalid)
    for payload in (
        {"token_budget": 0},
        {"recent_limit": 0},
        {"long_term_limit": 201},
        {"as_of": "2026-09-19T00:00:00"},
    ):
        with pytest.raises(ValidationError):
            ContextRequest.model_validate({"subject": _subject_payload(), **payload})


def _subject_payload() -> dict[str, str]:
    return {
        "tenant_id": "tenant",
        "namespace": "default",
        "subject_id": "user",
    }
