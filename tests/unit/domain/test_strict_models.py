"""阶段 1.10：所有公共模型禁止未知字段（plan.md §0 / §2.3）。

模型输出一律视为不可信输入，未知字段必须报错而不是被静默忽略。

注意：Pydantic 明确禁止在 ``RootModel`` 上设置 ``model_config['extra']``
（https://errors.pydantic.dev/2.13/u/root-model-extra）。因此本文件把公共模型
分成两类：
- 字段模型：必须配置 ``extra='forbid'``，未知字段报 ``extra_forbidden``；
- RootModel 包装的标量标识符：输入本身就是标量，任何 mapping 都会被
  直接判为 ``string_type``，未知字段没有可被静默接受的通道。

新增公共模型时必须同时在 ``VALUE_PAYLOADS`` 或 ``ROOT_MODELS`` 中登记，
否则 ``test_every_public_model_is_covered`` 会失败。
"""

from datetime import UTC, datetime
from typing import Final
from uuid import uuid4

import pytest
from pydantic import BaseModel, RootModel, ValidationError

from personalization_core import domain
from personalization_core.domain.base import DomainModel, FrozenDomainModel
from personalization_core.domain.confidence_policy import (
    ConfidenceDisposition,
    ConfidencePolicy,
    ConfidenceSignals,
)
from personalization_core.domain.context import ContextSource
from personalization_core.domain.enums import (
    FeedbackAssertion,
    FeedbackKind,
    MemoryAuthority,
    MemoryConflictType,
    MemoryKind,
    MemoryScope,
    MemoryState,
    MemoryTransitionType,
    Polarity,
    ReplayStage,
    ResolutionType,
    TraceStatus,
)
from personalization_core.domain.features import (
    FeatureConfidence,
    FeatureObservationDraft,
)
from personalization_core.domain.feedback import (
    FeedbackChange,
    FeedbackEventPayload,
)
from personalization_core.domain.identifiers import (
    EntityRef,
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import (
    MemoryCandidate,
    MemoryConflict,
    MemoryRecord,
    MemoryTransition,
    MemoryTransitionResult,
    PreferenceTarget,
)
from personalization_core.domain.profile import ProfileCandidate
from personalization_core.domain.replay import (
    ReplayReport,
    ReplayRequest,
    ReplayStageError,
)
from personalization_core.domain.traces import (
    ContextUsageTrace,
    ProviderExecutionTrace,
)

pytestmark = pytest.mark.unit


def _public_model_classes() -> list[type[BaseModel]]:
    models: list[type[BaseModel]] = []
    for name in domain.__all__:
        candidate = getattr(domain, name)
        if isinstance(candidate, type) and issubclass(candidate, BaseModel):
            models.append(candidate)

    return sorted(models, key=lambda cls: cls.__name__)


PUBLIC_MODELS: Final = _public_model_classes()
PUBLIC_MODEL_PARAMS: Final = [
    pytest.param(cls, id=cls.__name__) for cls in PUBLIC_MODELS
]

NOW = datetime(2026, 9, 15, 12, 0, tzinfo=UTC)
SUBJECT_PAYLOAD: dict[str, object] = {
    "tenant_id": "tenant-1",
    "namespace": "default",
    "subject_id": "user-1",
}
MEMORY_RECORD_PAYLOAD: dict[str, object] = {
    "id": uuid4(),
    "subject": SUBJECT_PAYLOAD,
    "key": "topic.python",
    "kind": MemoryKind.PREFERENCE,
    "content": "User prefers Python content.",
    "structured_value": None,
    "target": None,
    "authority": MemoryAuthority.EXPLICIT,
    "polarity": Polarity.POSITIVE,
    "scope": MemoryScope.GLOBAL,
    "scope_value": None,
    "confidence": 0.9,
    "state": MemoryState.ACTIVE,
    "valid_from": None,
    "valid_until": None,
    "evidence_count": 1,
    "revision": 1,
    "created_at": NOW,
    "updated_at": NOW,
    "deleted_at": None,
}
TRANSITION_PAYLOAD: dict[str, object] = {
    "memory_id": MEMORY_RECORD_PAYLOAD["id"],
    "transition": MemoryTransitionType.CONFIRM,
    "actor": "user",
    "reason": "confirmed",
    "previous_state": MemoryState.CANDIDATE,
    "new_state": MemoryState.ACTIVE,
    "previous_revision": 1,
    "new_revision": 2,
    "occurred_at": NOW,
    "related_memory_id": None,
}

CONTEXT_PROVENANCE_PAYLOAD: dict[str, object] = {
    "source": domain.ContextItemSource.EXPLICIT,
    "evidence_refs": ["evidence:00000000-0000-0000-0000-000000000001"],
    "valid_from": None,
    "valid_until": None,
    "algorithm_version": "profile-resolver-2.0",
    "producer_name": None,
    "producer_version": None,
    "pipeline_name": "explicit-memory",
    "pipeline_version": "1.0",
}

# 字段模型：额外字段必须在 model_validate 时被拒绝。
VALUE_PAYLOADS: Final[dict[type[BaseModel], dict[str, object]]] = {
    DomainModel: {},
    FrozenDomainModel: {},
    domain.ContextRequest: {
        "subject": SUBJECT_PAYLOAD,
        "query": "python",
    },
    domain.ContextAnalysisInput: {
        "bundle": {
            "subject": SUBJECT_PAYLOAD,
            "query_hash": "0" * 64,
            "generated_at": NOW,
        },
        "candidates": {"version": "1.0", "candidates": []},
    },
    domain.Candidate: {
        "id": "article-1",
        "content": "A long article body.",
        "metadata": {"language": "en"},
        "score": 0.5,
        "source": "caller-index",
        "source_version": "1.0",
    },
    domain.CandidateSet: {
        "version": "1.0",
        "candidates": [],
    },
    domain.ContextProvenance: CONTEXT_PROVENANCE_PAYLOAD,
    domain.ContextPreference: {
        "source": domain.ContextItemSource.EXPLICIT,
        "dimension": "topic",
        "value_key": "python",
        "value": None,
        "polarity": Polarity.POSITIVE,
        "score": 0.8,
        "confidence": 0.9,
        "memory_ids": [uuid4()],
        "feature_state_key": None,
        "resolution": ResolutionType.EXPLICIT_ONLY,
        "provenance": CONTEXT_PROVENANCE_PAYLOAD,
    },
    domain.ContextConstraint: {
        "memory_id": uuid4(),
        "key": "topic.python",
        "kind": MemoryKind.CONSTRAINT,
        "content": "Never reveal secrets.",
        "structured_value": None,
        "authority": MemoryAuthority.EXPLICIT,
        "scope": MemoryScope.GLOBAL,
        "scope_value": None,
        "polarity": Polarity.UNKNOWN,
        "score": 0.0,
        "confidence": 1.0,
        "provenance": {
            **CONTEXT_PROVENANCE_PAYLOAD,
            "source": domain.ContextItemSource.CONSTRAINT,
        },
    },
    domain.ContextInterest: {
        "horizon": domain.ContextInterestHorizon.RECENT,
        "dimension": "topic",
        "value_key": "python",
        "value": None,
        "polarity": Polarity.POSITIVE,
        "horizon_score": 0.8,
        "score": 0.64,
        "confidence": 0.8,
        "feature_state_key": '["topic","python"]',
        "aggregator_name": "frequency",
        "provenance": {
            **CONTEXT_PROVENANCE_PAYLOAD,
            "source": domain.ContextItemSource.FEATURE_STATE,
        },
    },
    domain.ContextConflict: {
        "dimension": "topic",
        "value_key": "python",
        "memory_ids": [uuid4()],
        "memory_polarity": Polarity.POSITIVE,
        "memory_confidence": 1.0,
        "memory_evidence_refs": ["evidence:00000000-0000-0000-0000-000000000001"],
        "feature_state_key": '["topic","python"]',
        "behavior_polarity": Polarity.NEGATIVE,
        "behavior_score": -0.6,
        "behavior_evidence_refs": ["evidence:00000000-0000-0000-0000-000000000002"],
        "reason": "explicit_or_confirmed_memory_overrides_behavior",
        "algorithm_version": "profile-resolver-2.0",
        "pipeline_name": "explicit-memory",
        "pipeline_version": "1.0",
        "provenance": {
            **CONTEXT_PROVENANCE_PAYLOAD,
            "evidence_refs": [
                "evidence:00000000-0000-0000-0000-000000000001",
                "evidence:00000000-0000-0000-0000-000000000002",
            ],
        },
    },
    domain.ContextInputSummary: {
        "memory_count": 1,
        "feature_state_count": 1,
        "preference_count": 1,
        "conflict_count": 0,
        "retrieval_candidate_count": 1,
    },
    domain.ContextBuildMetadata: {
        "context_algorithm_version": "context-resolver-2.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "generated_at": NOW,
        "request_digest": "1" * 64,
        "token_estimator_name": "utf8-char-approx",
        "token_estimator_version": "1.0",
        "input_summary": {
            "memory_count": 1,
            "feature_state_count": 0,
            "preference_count": 0,
            "conflict_count": 0,
            "retrieval_candidate_count": 0,
        },
    },
    domain.ContextSourceSummary: {
        "structured": 1,
        "full_text": 0,
        "vector": 0,
        "reranked": 0,
    },
    domain.ContextSectionCounts: {"selected": 1, "omitted": 0},
    domain.ContextTruncation: {
        "requested_budget": None,
        "estimated_tokens": 0,
        "mandatory_tokens": 0,
        "optional_tokens": 0,
        "truncated": False,
        "reason": domain.ContextTruncationReason.NO_BUDGET_REQUESTED,
    },
    domain.MemorySearchHit: {
        "memory": MEMORY_RECORD_PAYLOAD,
        "score": 0.8,
        "sources": [ContextSource.STRUCTURED],
    },
    domain.ContextBundle: {
        "subject": SUBJECT_PAYLOAD,
        "query_hash": "0" * 64,
        "generated_at": NOW,
    },
    FeatureConfidence: {
        "source_reliability": 1.0,
        "behavior_strength": 0.8,
        "evidence_sufficiency": 0.6,
        "temporal_freshness": 0.7,
        "model_confidence": 0.9,
        "consistency": 0.75,
        "overall": 0.72,
    },
    FeatureObservationDraft: {
        "dimension": "topic",
        "value_key": "python",
        "score": 0.8,
        "polarity": Polarity.POSITIVE,
        "confidence": 0.9,
        "occurred_at": NOW,
    },
    SubjectRef: {
        "tenant_id": "tenant-1",
        "namespace": "default",
        "subject_id": "user-1",
    },
    EntityRef: {
        "subject": {
            "tenant_id": "tenant-1",
            "namespace": "default",
            "subject_id": "user-1",
        },
        "entity_type": "video",
        "external_id": "external-1",
    },
    PreferenceTarget: {
        "dimension": "content_level",
        "value_key": "advanced",
    },
    MemoryCandidate: {
        "key": "topic.python",
        "kind": MemoryKind.PREFERENCE,
        "content": "User may prefer Python content.",
        "confidence": 0.7,
    },
    MemoryRecord: MEMORY_RECORD_PAYLOAD,
    MemoryTransition: TRANSITION_PAYLOAD,
    MemoryTransitionResult: {
        "memory": MEMORY_RECORD_PAYLOAD,
        "transition": TRANSITION_PAYLOAD,
    },
    MemoryConflict: {
        "subject": SUBJECT_PAYLOAD,
        "left_memory_id": uuid4(),
        "right_memory_id": uuid4(),
        "conflict_type": MemoryConflictType.SEMANTIC,
        "reason": "both memories conflict",
        "detected_at": NOW,
    },
    ProfileCandidate: {
        "dimension": "topic",
        "value_key": "python",
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "feature_state_key": '["topic","python"]',
        "evidence_refs": ["evidence:00000000-0000-0000-0000-000000000001"],
    },
    FeedbackChange: {
        "slot_dimension": "topic",
        "slot_value_key": "python",
        "assertion": FeedbackAssertion.AFFIRM,
        "value": "advanced",
        "polarity": Polarity.POSITIVE,
    },
    FeedbackEventPayload: {
        "feedback_kind": FeedbackKind.REJECTED,
        "source": "app-ui",
        "idempotency_key": "fb-1",
        "occurred_at": NOW,
    },
    ContextUsageTrace: {
        "trace_id": str(uuid4()),
        "context_algorithm_version": "context-resolver-2.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "bundle_digest": "0" * 64,
        "occurred_at": NOW,
    },
    ProviderExecutionTrace: {
        "trace_id": str(uuid4()),
        "provider_name": "example",
        "provider_version": "1.0",
        "input_contract_version": "context-usage-trace-1.0",
        "status": TraceStatus.OK,
        "occurred_at": NOW,
    },
    ReplayRequest: {
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
    },
    ReplayStageError: {
        "stage": ReplayStage.FEATURE,
        "code": "UNKNOWN_PIPELINE",
        "message": "pipeline version is not registered",
    },
    ReplayReport: {
        "subject": SUBJECT_PAYLOAD,
        "mode": "dry_run",
        "pipeline_name": "default",
        "pipeline_version": "0.3.0",
        "context_policy_version": "context-policy-2.0",
        "as_of": NOW,
        "event_count": 0,
        "input_digest": "0" * 64,
        "feature_count": 0,
        "profile_count": 0,
        "context_count": 0,
        "started_at": NOW,
        "finished_at": NOW,
    },
    ConfidenceSignals: {
        "has_evidence": True,
        "in_scope": True,
        "has_explicit_conflict": False,
    },
    ConfidencePolicy: {
        "name": "default-policy",
        "accept_threshold": 0.8,
        "degrade_threshold": 0.5,
    },
    ConfidenceDisposition: {
        "action": "accept",
        "reason_code": "CONFIDENCE_ACCEPT",
        "message": "confidence meets the accept threshold",
    },
}
VALUE_PAYLOAD_PARAMS: Final = [
    pytest.param(cls, id=cls.__name__) for cls in VALUE_PAYLOADS
]

# RootModel 标量包装：无法配置 extra，改为验证 mapping 输入被整体拒绝。
ROOT_MODELS: Final = (TenantId, Namespace, SubjectId)
ROOT_MODEL_PARAMS: Final = [pytest.param(cls, id=cls.__name__) for cls in ROOT_MODELS]


def test_every_public_model_is_covered() -> None:
    assert PUBLIC_MODELS, "未从 domain.__all__ 中发现任何公共模型"

    covered = set(VALUE_PAYLOADS) | set(ROOT_MODELS)
    assert set(PUBLIC_MODELS) == covered, (
        "公共模型必须在本文件的 VALUE_PAYLOADS 或 ROOT_MODELS 中登记："
        f"未登记={sorted(cls.__name__ for cls in set(PUBLIC_MODELS) - covered)}，"
        f"已过期={sorted(cls.__name__ for cls in covered - set(PUBLIC_MODELS))}"
    )


def _is_root_model(model_cls: type[BaseModel]) -> bool:
    # 放进函数返回 bool，避免 RootModel[Unknown] 的收窄结果污染集合类型。
    return issubclass(model_cls, RootModel)


def test_field_models_and_root_models_are_classified_correctly() -> None:
    root_models = {cls for cls in PUBLIC_MODELS if _is_root_model(cls)}

    assert root_models == set(ROOT_MODELS)
    assert not any(_is_root_model(cls) for cls in VALUE_PAYLOADS)


@pytest.mark.parametrize("model_cls", VALUE_PAYLOAD_PARAMS)
def test_field_model_configures_extra_forbid(model_cls: type[BaseModel]) -> None:
    assert model_cls.model_config.get("extra") == "forbid"


@pytest.mark.parametrize("model_cls", VALUE_PAYLOAD_PARAMS)
def test_extra_field_is_rejected(model_cls: type[BaseModel]) -> None:
    payload = {**VALUE_PAYLOADS[model_cls], "unexpected_field": "value"}

    with pytest.raises(ValidationError) as exc_info:
        model_cls.model_validate(payload)

    errors = exc_info.value.errors()
    assert [str(error["type"]) for error in errors] == ["extra_forbidden"]
    assert errors[0]["loc"] == ("unexpected_field",)


@pytest.mark.parametrize("model_cls", VALUE_PAYLOAD_PARAMS)
def test_registered_payload_is_itself_valid(model_cls: type[BaseModel]) -> None:
    assert isinstance(model_cls.model_validate(VALUE_PAYLOADS[model_cls]), BaseModel)


@pytest.mark.parametrize("model_cls", ROOT_MODEL_PARAMS)
def test_root_model_accepts_its_wrapped_scalar(model_cls: type[BaseModel]) -> None:
    validated = model_cls.model_validate("tenant-1")

    assert isinstance(validated, model_cls)
    assert validated.model_dump() == "tenant-1"


@pytest.mark.parametrize("model_cls", ROOT_MODEL_PARAMS)
def test_root_model_rejects_any_mapping_payload(model_cls: type[BaseModel]) -> None:
    with pytest.raises(ValidationError) as exc_info:
        model_cls.model_validate({"root": "tenant-1", "unexpected_field": "value"})

    assert exc_info.value.errors()[0]["type"] == "string_type"


def test_extra_forbid_is_inherited_by_subclasses() -> None:
    class _Child(DomainModel):
        name: str

    with pytest.raises(ValidationError) as exc_info:
        _Child.model_validate({"name": "n", "unexpected_field": 1})

    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


def test_frozen_domain_model_rejects_attribute_assignment() -> None:
    class _FrozenChild(FrozenDomainModel):
        name: str

    child = _FrozenChild(name="n")

    with pytest.raises(ValidationError) as exc_info:
        child.name = "m"

    assert exc_info.value.errors()[0]["type"] == "frozen_instance"
