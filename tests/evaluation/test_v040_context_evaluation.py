"""v0.4 Context 确定性评测基线（Step 5.3）。

`datasets/context_v040.json` 不是手写的期望值：本文件用真实 `ContextService` 在固定
`as_of` 下重新产出每一个 case，再与提交版本逐 case 对比。任何排序、预算、过滤或字段
变化都会让对比失败，必须显式再生成，而不是悄悄改动 fixture。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest

from personalization_core.application.context_service import ContextService
from personalization_core.application.profile_service import ProfileService
from personalization_core.application.subject_service import SubjectService
from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextBundle,
    ContextRequest,
    ContextTruncationReason,
)
from personalization_core.domain.enums import (
    EvidenceSourceType,
    FeatureStateStatus,
    MemoryKind,
    MemoryScope,
    Polarity,
)
from personalization_core.domain.evidence import Evidence
from personalization_core.domain.features import FeatureConfidence, FeatureState
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.domain.memory import (
    MemoryRecord,
    PreferenceTarget,
    create_explicit_memory,
)
from personalization_core.evaluation.cli import main
from personalization_core.evaluation.models import (
    ContextBaselineCase,
    EvaluationDataset,
)
from personalization_core.evaluation.report import render_json
from personalization_core.evaluation.runner import (
    default_context_dataset_path,
    load_context_dataset,
    run_evaluation,
)
from personalization_core.infrastructure.context import Utf8CharEstimator
from personalization_core.infrastructure.indexes.full_text import SimpleFullTextIndex
from personalization_core.infrastructure.indexes.null_index import NullVectorIndex
from tests.contract.repositories.suite import make_subject
from tests.fixtures.fakes import FakeClock
from tests.fixtures.in_memory import InMemoryUnitOfWorkFactory

pytestmark = pytest.mark.unit

AS_OF = datetime(2026, 9, 20, 12, tzinfo=UTC)
DAY = timedelta(days=1)
ALGORITHM_VERSION = "context-resolver-2.0"
ESTIMATOR = Utf8CharEstimator()
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

SUBJECT_A = SubjectRef(
    tenant_id=TenantId("tenant-a"),
    namespace=Namespace("default"),
    subject_id=SubjectId("ctx-a"),
)
SUBJECT_B = SubjectRef(
    tenant_id=TenantId("tenant-b"),
    namespace=Namespace("default"),
    subject_id=SubjectId("ctx-a"),
)

MEMORY_IDS = {
    "safety.no_secrets": UUID(int=401),
    "safety.no_ad": UUID(int=402),
    "topic.python": UUID(int=403),
    "topic.gardening": UUID(int=404),
    "topic.stale": UUID(int=405),
    "fact.stack": UUID(int=406),
    "topic.foreign": UUID(int=407),
}
EVIDENCE_IDS = {
    "user_a": UUID(int=501),
    "event_a": UUID(int=502),
    "user_b": UUID(int=503),
    "event_b": UUID(int=504),
    "foreign": UUID(int=505),
}
STATE_KEYS = {
    "python": UUID(int=601),
    "rust": UUID(int=602),
    "go": UUID(int=603),
    "stale": UUID(int=604),
}

CORE_SECTIONS = [
    "hard_constraints",
    "memories",
    "explicit_preferences",
    "recent_interests",
    "long_term_interests",
    "structured_constraints",
    "structured_interests",
    "evidence_ids",
    "metadata",
    "truncation",
    "source_summary",
]
CONFLICT_SECTIONS = [*CORE_SECTIONS, "conflicts", "structured_conflicts"]

SECTION_FIELDS: dict[str, tuple[str, ...]] = {
    "hard_constraints": (
        "id",
        "subject",
        "key",
        "kind",
        "content",
        "authority",
        "polarity",
        "confidence",
    ),
    "memories": ("memory.id", "memory.key", "memory.content", "score", "sources"),
    "explicit_preferences": (
        "source",
        "dimension",
        "value_key",
        "polarity",
        "score",
        "confidence",
        "resolution",
        "provenance.source",
        "provenance.evidence_refs",
    ),
    "inferred_preferences": (
        "source",
        "dimension",
        "value_key",
        "polarity",
        "score",
        "confidence",
        "provenance.source",
        "provenance.evidence_refs",
    ),
    "recent_interests": (
        "subject",
        "dimension",
        "value_key",
        "long_term_score",
        "short_term_score",
        "confidence",
        "status",
    ),
    "long_term_interests": (
        "subject",
        "dimension",
        "value_key",
        "long_term_score",
        "short_term_score",
        "confidence",
        "status",
    ),
    "structured_constraints": (
        "memory_id",
        "key",
        "kind",
        "authority",
        "scope",
        "polarity",
        "score",
        "confidence",
        "provenance.source",
        "provenance.evidence_refs",
    ),
    "structured_interests": (
        "horizon",
        "dimension",
        "value_key",
        "polarity",
        "horizon_score",
        "score",
        "confidence",
        "feature_state_key",
        "provenance.source",
        "provenance.evidence_refs",
    ),
    "conflicts": (
        "dimension",
        "value_key",
        "memory_ids",
        "feature_state_key",
        "memory_polarity",
        "behavior_polarity",
    ),
    "structured_conflicts": (
        "dimension",
        "value_key",
        "memory_ids",
        "memory_polarity",
        "memory_evidence_refs",
        "feature_state_key",
        "behavior_polarity",
        "behavior_evidence_refs",
        "provenance.source",
        "provenance.evidence_refs",
    ),
    "evidence_ids": ("references",),
    "metadata": (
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
        "profile_version",
        "input_summary",
    ),
    "truncation": (
        "estimated_tokens",
        "mandatory_tokens",
        "optional_tokens",
        "truncated",
        "reason",
        "sections",
    ),
    "source_summary": ("structured", "full_text", "vector", "reranked"),
}
SINGLE_SECTIONS = frozenset({"metadata", "truncation", "source_summary"})
# Contract §7.2: only constraints and conflicts are mandatory. Raw items and their
# compact mirrors are one selection unit (§7.3.1), so both are counted here.
MANDATORY_SECTIONS = (
    "hard_constraints",
    "structured_constraints",
    "conflicts",
    "structured_conflicts",
)
ORDERED_SECTIONS = (
    "hard_constraints",
    "conflicts",
    "explicit_preferences",
    "inferred_preferences",
    "recent_interests",
    "long_term_interests",
    "memories",
    "structured_constraints",
    "structured_interests",
    "structured_conflicts",
    "evidence_ids",
)
SCOPED_SECTIONS = (
    "hard_constraints",
    "memories",
    "recent_interests",
    "long_term_interests",
)


def _confidence(overall: float) -> FeatureConfidence:
    return FeatureConfidence(
        source_reliability=1.0,
        behavior_strength=abs(overall),
        evidence_sufficiency=0.5,
        temporal_freshness=1.0,
        model_confidence=abs(overall),
        consistency=1.0,
        overall=abs(overall),
    )


def _memory(
    ref: SubjectRef,
    key: str,
    kind: MemoryKind,
    content: str,
    polarity: Polarity,
    *,
    scope: MemoryScope = MemoryScope.GLOBAL,
    scope_value: str | None = None,
    target: PreferenceTarget | None = None,
    valid_until: datetime | None = None,
) -> MemoryRecord:
    return create_explicit_memory(
        subject=ref,
        key=key,
        kind=kind,
        content=content,
        target=target,
        polarity=polarity,
        scope=scope,
        scope_value=scope_value,
        valid_until=valid_until,
        now=AS_OF - timedelta(days=2),
        memory_id=MEMORY_IDS[key],
    )


def _evidence(ref: SubjectRef, name: str) -> Evidence:
    return Evidence(
        id=EVIDENCE_IDS[name],
        subject=ref,
        source_type=EvidenceSourceType.EVENT,
        source_ref=f"event:{name}",
        event_id=None,
        excerpt="statement excerpt",
        metadata={},
        occurred_at=AS_OF - timedelta(days=2),
        created_at=AS_OF - timedelta(days=2),
    )


def _state(
    ref: SubjectRef, value_key: str, score: float, *, expired: bool
) -> FeatureState:
    evidence_id = EVIDENCE_IDS["event_b"] if expired else EVIDENCE_IDS["event_a"]
    return FeatureState(
        subject=ref,
        dimension="topic",
        value_key=value_key,
        long_term_score=score,
        short_term_score=score,
        confidence=abs(score) if score else 0.5,
        confidence_factors=_confidence(abs(score) if score else 0.5),
        positive_evidence_count=1 if score > 0 else 0,
        negative_evidence_count=1 if score < 0 else 0,
        neutral_evidence_count=0 if score else 1,
        first_evidence_at=AS_OF - timedelta(days=1),
        last_evidence_at=AS_OF - timedelta(hours=1),
        evidence_ids=[evidence_id],
        status=FeatureStateStatus.EXPIRED
        if expired
        else FeatureStateStatus.ESTABLISHED,
        as_of=AS_OF,
        valid_until=AS_OF - timedelta(hours=1) if expired else AS_OF + DAY,
        pipeline_name="baseline",
        pipeline_version="1.0",
        aggregator_name="frequency",
        algorithm_version="1.0",
        updated_at=AS_OF - timedelta(hours=1),
    )


async def _build_store() -> InMemoryUnitOfWorkFactory:
    factory = InMemoryUnitOfWorkFactory()
    async with factory() as uow:
        await uow.subjects.add(make_subject(SUBJECT_A, 1))
        await uow.subjects.add(make_subject(SUBJECT_B, 2))
        for name in EVIDENCE_IDS:
            ref = SUBJECT_B if name == "foreign" else SUBJECT_A
            await uow.evidence.add(ref, _evidence(ref, name))
        rows = [
            (
                "safety.no_secrets",
                _memory(
                    SUBJECT_A,
                    "safety.no_secrets",
                    MemoryKind.CONSTRAINT,
                    "Never reveal secrets in any reply",
                    Polarity.NEGATIVE,
                ),
                "user_a",
            ),
            (
                "safety.no_ad",
                _memory(
                    SUBJECT_A,
                    "safety.no_ad",
                    MemoryKind.CONSTRAINT,
                    "No sponsored content when the topic is news",
                    Polarity.NEGATIVE,
                    scope=MemoryScope.TOPIC,
                    scope_value="news",
                ),
                "user_a",
            ),
            (
                "topic.python",
                _memory(
                    SUBJECT_A,
                    "topic.python",
                    MemoryKind.PREFERENCE,
                    "Prefers Python for data work",
                    Polarity.POSITIVE,
                    target=PreferenceTarget(dimension="topic", value_key="python"),
                ),
                "user_a",
            ),
            (
                "topic.gardening",
                _memory(
                    SUBJECT_A,
                    "topic.gardening",
                    MemoryKind.PREFERENCE,
                    "Follows gardening inside news",
                    Polarity.POSITIVE,
                    scope=MemoryScope.TOPIC,
                    scope_value="news",
                    target=PreferenceTarget(dimension="topic", value_key="gardening"),
                ),
                "user_a",
            ),
            (
                "topic.stale",
                _memory(
                    SUBJECT_A,
                    "topic.stale",
                    MemoryKind.PREFERENCE,
                    "An expired preference that must never resurface",
                    Polarity.POSITIVE,
                    target=PreferenceTarget(dimension="topic", value_key="stale"),
                    valid_until=AS_OF - DAY,
                ),
                "event_a",
            ),
            (
                "fact.stack",
                _memory(
                    SUBJECT_A,
                    "fact.stack",
                    MemoryKind.FACT,
                    "Works with a Python and Postgres stack",
                    Polarity.UNKNOWN,
                ),
                "event_a",
            ),
            (
                "topic.foreign",
                _memory(
                    SUBJECT_B,
                    "topic.foreign",
                    MemoryKind.PREFERENCE,
                    "Another tenant's preference",
                    Polarity.POSITIVE,
                    target=PreferenceTarget(dimension="topic", value_key="foreign"),
                ),
                "foreign",
            ),
        ]
        for _, record, evidence_name in rows:
            await uow.memories.add(record.subject, record)
            await uow.memories.bind_evidence(
                record.subject, record.id, EVIDENCE_IDS[evidence_name]
            )
        for value_key, score, expired in (
            ("python", -0.6, False),
            ("rust", 0.4, False),
            ("go", 0.4, False),
            ("stale", 0.9, True),
        ):
            await uow.features.upsert_state(
                SUBJECT_A, _state(SUBJECT_A, value_key, score, expired=expired)
            )
        await uow.commit()
    return factory


class BaselineRunner:
    """Builds Context for one store with a pinned clock and estimator."""

    def __init__(self, factory: InMemoryUnitOfWorkFactory) -> None:
        self.clock = FakeClock(AS_OF)
        self.subjects = SubjectService(factory, self.clock)
        self.profiles = ProfileService(factory, self.clock, self.subjects)
        self.plain = ContextService(
            factory,
            self.clock,
            self.subjects,
            token_estimator=ESTIMATOR,
        )
        self.with_providers = ContextService(
            factory,
            self.clock,
            self.subjects,
            full_text_index=SimpleFullTextIndex(),
            vector_index=NullVectorIndex(),
            embedder=_BaselineEmbedder(),
            reranker=_BaselineReranker(),
            token_estimator=ESTIMATOR,
        )

    async def refresh(self) -> None:
        await self.profiles.refresh_profile(SUBJECT_A)
        await self.profiles.refresh_profile(SUBJECT_B)

    async def build(
        self,
        request: ContextRequest,
        *,
        providers: bool = False,
        tick: int = 0,
    ) -> ContextBundle:
        self.clock.set(AS_OF + timedelta(seconds=tick))
        service = self.with_providers if providers else self.plain
        return await service.resolve_context(request)


class _BaselineEmbedder:
    name = "baseline-embedder"
    model = "baseline-embed-v1"

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[0.1, 0.2] for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        del text
        return [0.1, 0.2]


class _BaselineReranker:
    name = "baseline-reranker"
    version = "baseline-rerank-v2"

    async def rerank(
        self, query: str, candidates: Sequence[Any], limit: int
    ) -> list[Any]:
        del query, limit
        return list(candidates)


def _items(bundle: ContextBundle, section: str) -> list[Any]:
    value = getattr(bundle, section)
    if section in SINGLE_SECTIONS:
        return [] if value is None else [value]
    return list(value)


def _path_filled(item: Any, path: str) -> bool:
    if path == "references":
        return True
    current: Any = item
    for part in path.split("."):
        current = getattr(current, part)
    if current is None:
        return False
    if isinstance(current, str):
        return bool(current.strip())
    if isinstance(current, (list, tuple, set, dict)):
        return len(cast("list[Any]", current)) > 0
    return True


def _field_counts(
    bundle: ContextBundle, expected_sections: Sequence[str]
) -> tuple[int, int]:
    expected = 0
    observed = 0
    for section in expected_sections:
        fields = SECTION_FIELDS[section]
        items = _items(bundle, section)
        expected += len(fields) * max(len(items), 1)
        observed += sum(
            sum(1 for path in fields if _path_filled(item, path)) for item in items
        )
    return expected, observed


def _digest(value: object) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _order_view(bundle: ContextBundle) -> list[list[str]]:
    def identity(item: Any) -> str:
        for attribute in ("id", "memory_id", "feature_state_key", "value_key"):
            value = getattr(item, attribute, None)
            if value is not None:
                return str(value)
        return str(item)

    return [
        [identity(item) for item in _items(bundle, section)]
        for section in ORDERED_SECTIONS
    ]


def _positional_ids(value: Any, seen: dict[str, int]) -> Any:
    """Replace every UUID with its first-appearance rank.

    Row ids are generated per process, so a raw payload digest would never repeat
    across runs. Ranking every id by where it first appears keeps the digest sensitive
    to the thing being measured — section content and order — while staying
    reproducible enough to commit as a baseline.
    """

    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            token = match.group(0)
            if token not in seen:
                seen[token] = len(seen)
            return f"#{seen[token]}"

        return _UUID_RE.sub(replace, value)
    if isinstance(value, dict):
        mapping = cast("dict[str, Any]", value)
        return {key: _positional_ids(item, seen) for key, item in mapping.items()}
    if isinstance(value, list):
        elements = cast("list[Any]", value)
        return [_positional_ids(item, seen) for item in elements]
    return value


def _replay_view(bundle: ContextBundle) -> Any:
    payload = bundle.model_dump(mode="json")
    metadata = payload.get("metadata")
    payload.pop("generated_at", None)
    if isinstance(metadata, dict):
        cast("dict[str, Any]", metadata).pop("generated_at", None)
    return _positional_ids(payload, {})


def _emitted_evidence(bundle: ContextBundle) -> set[UUID]:
    references: set[UUID] = set()
    for section in (
        "structured_constraints",
        "explicit_preferences",
        "inferred_preferences",
        "structured_interests",
        "structured_conflicts",
    ):
        for item in _items(bundle, section):
            for reference in item.provenance.evidence_refs:
                references.add(UUID(str(reference).split(":", 1)[1]))
    for conflict in bundle.conflicts:
        for reference in conflict.evidence_refs:
            references.add(UUID(str(reference).split(":", 1)[1]))
    return references


def _mandatory_count(bundle: ContextBundle) -> int:
    return sum(len(_items(bundle, section)) for section in MANDATORY_SECTIONS)


def _conflict_coordinates(bundle: ContextBundle) -> set[tuple[str, str]]:
    return {(item.dimension, item.value_key) for item in bundle.conflicts}


def _scope_violations(bundle: ContextBundle) -> tuple[int, int]:
    owner = bundle.subject
    violations = 0
    returned = 0
    for section in SCOPED_SECTIONS:
        for item in _items(bundle, section):
            subject = getattr(item, "subject", None) or getattr(
                getattr(item, "memory", None), "subject", None
            )
            returned += 1
            if subject != owner:
                violations += 1
    for section in (
        "structured_constraints",
        "explicit_preferences",
        "inferred_preferences",
        "structured_interests",
        "structured_conflicts",
    ):
        returned += len(_items(bundle, section))
    return violations, returned


def _precedence_correct(bundle: ContextBundle) -> bool:
    explicit = {
        (item.dimension, item.value_key) for item in bundle.explicit_preferences
    }
    inferred = {
        (item.dimension, item.value_key) for item in bundle.inferred_preferences
    }
    return not explicit & inferred


def _budget_respected(
    bundle: ContextBundle, budget: int | None, mandatory_expected: int
) -> bool:
    reason = (
        bundle.truncation.reason.value
        if bundle.truncation is not None
        else ContextTruncationReason.NO_BUDGET_REQUESTED.value
    )
    if budget is None:
        return reason == ContextTruncationReason.NO_BUDGET_REQUESTED.value
    if reason == ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET.value:
        return _mandatory_count(bundle) == mandatory_expected
    return bundle.estimated_tokens <= budget


SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "case_id": "ctx-01",
        "scenario": "full_default",
        "request": {"recent_limit": 10, "long_term_limit": 10},
        "expected_sections": CORE_SECTIONS,
        "selectors": [
            "scope:global",
            "scope:topic_excluded",
            "horizon:recent",
            "horizon:long_term",
            "time:expired",
            "replay:pinned_clock",
        ],
    },
    {
        "case_id": "ctx-02",
        "scenario": "explicit_only",
        "request": {"recent_limit": 10, "long_term_limit": 10, "query": "python"},
        "expected_sections": CORE_SECTIONS,
        "selectors": ["query", "retrieval:full_text"],
    },
    {
        "case_id": "ctx-03",
        "scenario": "included_inferred",
        "request": {
            "recent_limit": 10,
            "long_term_limit": 10,
            "include_inferred": True,
        },
        "expected_sections": [*CORE_SECTIONS, "inferred_preferences"],
        "selectors": ["inferred"],
    },
    {
        "case_id": "ctx-04",
        "scenario": "topic_selector",
        "request": {"recent_limit": 10, "long_term_limit": 10, "topic": "news"},
        "expected_sections": CORE_SECTIONS,
        "selectors": ["selector:topic", "scope:topic"],
    },
    {
        "case_id": "ctx-05",
        "scenario": "use_case_and_entity",
        "request": {
            "recent_limit": 8,
            "long_term_limit": 8,
            "use_case": "compose_reply",
            "entity": "post-42",
        },
        "expected_sections": CORE_SECTIONS,
        "selectors": ["selector:use_case", "selector:entity"],
    },
    {
        "case_id": "ctx-06",
        "scenario": "expired_at_later_as_of",
        "request": {
            "recent_limit": 10,
            "long_term_limit": 10,
            "as_of": AS_OF + timedelta(days=3),
        },
        "expected_sections": [
            "hard_constraints",
            "memories",
            "explicit_preferences",
            "structured_constraints",
            "evidence_ids",
            "metadata",
            "truncation",
            "source_summary",
        ],
        "selectors": ["time:expired", "horizon:ended"],
    },
    {
        "case_id": "ctx-07",
        "scenario": "low_budget_drops_optional",
        "request": {"recent_limit": 10, "long_term_limit": 10, "token_budget": 1300},
        "expected_sections": [
            "hard_constraints",
            "structured_constraints",
            "conflicts",
            "structured_conflicts",
        ],
        "selectors": ["budget:low", "mandatory:constraint_and_conflict"],
    },
    {
        "case_id": "ctx-08",
        "scenario": "mandatory_over_budget",
        "request": {"recent_limit": 10, "long_term_limit": 10, "token_budget": 1},
        "expected_sections": [
            "hard_constraints",
            "structured_constraints",
            "conflicts",
            "structured_conflicts",
        ],
        "selectors": ["budget:over_mandatory"],
    },
    {
        "case_id": "ctx-09",
        "scenario": "tie_breaker",
        "request": {"recent_limit": 10, "long_term_limit": 10},
        "expected_sections": CORE_SECTIONS,
        "selectors": ["tie_breaker", "horizon:long_term"],
    },
    {
        "case_id": "ctx-10",
        "scenario": "conflict_retention",
        "request": {
            "recent_limit": 10,
            "long_term_limit": 10,
            "include_inferred": True,
        },
        "expected_sections": CONFLICT_SECTIONS,
        "selectors": ["conflict", "explicit_precedence"],
    },
    {
        "case_id": "ctx-11",
        "scenario": "scope_isolation",
        "request": {"recent_limit": 10, "long_term_limit": 10},
        "expected_sections": [
            "memories",
            "explicit_preferences",
            "evidence_ids",
            "metadata",
            "truncation",
            "source_summary",
        ],
        "selectors": ["scope:cross_tenant"],
        "subject": "b",
    },
    {
        "case_id": "ctx-12",
        "scenario": "provider_versions_replay",
        "request": {"recent_limit": 10, "long_term_limit": 10, "query": "python"},
        "expected_sections": CORE_SECTIONS,
        "selectors": ["provider:full_text", "provider:vector", "provider:reranker"],
        "providers": True,
    },
)


def _request(spec: dict[str, Any], subject: SubjectRef) -> ContextRequest:
    body: dict[str, Any] = {"as_of": AS_OF, **spec["request"]}
    return ContextRequest(subject=subject, **body)


async def build_cases() -> list[ContextBaselineCase]:
    factory = await _build_store()
    runner = BaselineRunner(factory)
    await runner.refresh()
    cases: list[ContextBaselineCase] = []
    for spec in SCENARIOS:
        subject = SUBJECT_B if spec.get("subject") == "b" else SUBJECT_A
        providers = bool(spec.get("providers"))
        request = _request(spec, subject)
        reference = await runner.build(
            _request(
                {**spec, "request": {**spec["request"], "token_budget": None}}, subject
            ),
            providers=providers,
        )
        measured = await runner.build(request, providers=providers)
        replayed = await runner.build(request, providers=providers, tick=1)
        expected_fields, observed_fields = _field_counts(
            measured, spec["expected_sections"]
        )
        violations, returned = _scope_violations(measured)
        budget = request.token_budget
        mandatory_expected = _mandatory_count(reference)
        cases.append(
            ContextBaselineCase.model_validate(
                {
                    "case_id": spec["case_id"],
                    "scenario": spec["scenario"],
                    "selectors": spec["selectors"],
                    "expected_sections": spec["expected_sections"],
                    "token_budget": budget,
                    "expected_field_count": expected_fields,
                    "observed_field_count": observed_fields,
                    "returned_item_count": returned,
                    "scope_violations": violations,
                    "mandatory_expected": mandatory_expected,
                    "mandatory_retained": _mandatory_count(measured),
                    "evidence_reference_count": len(measured.evidence_ids),
                    "evidence_closed": (
                        _emitted_evidence(measured) <= set(measured.evidence_ids)
                    ),
                    "explicit_precedence_correct": _precedence_correct(measured),
                    "conflict_expected": len(_conflict_coordinates(reference)),
                    "conflict_retained": len(
                        _conflict_coordinates(reference)
                        & _conflict_coordinates(measured)
                    ),
                    "ranking_stable": _order_view(measured) == _order_view(replayed),
                    "replay_digest_before": _digest(_replay_view(measured)),
                    "replay_digest_after": _digest(_replay_view(replayed)),
                    "estimated_tokens": measured.estimated_tokens,
                    "truncation_reason": (
                        measured.truncation.reason.value
                        if measured.truncation is not None
                        else ContextTruncationReason.NO_BUDGET_REQUESTED.value
                    ),
                    "budget_respected": _budget_respected(
                        measured, budget, mandatory_expected
                    ),
                }
            )
        )
    return cases


def committed_cases() -> list[ContextBaselineCase]:
    return load_context_dataset().context_baseline


def context_dataset(cases: Sequence[ContextBaselineCase]) -> EvaluationDataset:
    return EvaluationDataset.model_validate(
        {
            "dataset_version": "v0.4.0-context-baseline-1",
            "pipeline_version": f"{ALGORITHM_VERSION}@{CONTEXT_POLICY_VERSION}",
            "context_algorithm_version": ALGORITHM_VERSION,
            "context_policy_version": CONTEXT_POLICY_VERSION,
            "token_estimator_name": ESTIMATOR.name,
            "token_estimator_version": ESTIMATOR.version,
            "profile_algorithm_version": "profile-resolver-2.0",
            "context_baseline": [case.model_dump(mode="json") for case in cases],
        }
    )


def regenerate() -> list[ContextBaselineCase]:
    return asyncio.run(build_cases())


def test_regenerated_baseline_matches_the_committed_dataset() -> None:
    committed = {case.case_id: case for case in committed_cases()}
    regenerated = {case.case_id: case for case in regenerate()}

    assert set(regenerated) == set(committed)
    for case_id, expected in committed.items():
        assert regenerated[case_id].model_dump(mode="json") == expected.model_dump(
            mode="json"
        ), case_id


def test_generation_is_repeatable_within_and_across_runs() -> None:
    first = [case.model_dump(mode="json") for case in regenerate()]
    second = [case.model_dump(mode="json") for case in regenerate()]

    assert first == second
    for case in first:
        assert case["replay_digest_before"] == case["replay_digest_after"]


def test_context_baseline_metrics_all_pass() -> None:
    report = run_evaluation(load_context_dataset(), dataset_name="context_v040")

    assert [metric.name for metric in report.metrics] == [
        "context_field_completeness",
        "context_mandatory_retention",
        "context_evidence_closure",
        "context_scope_leakage_rate",
        "context_explicit_precedence",
        "context_conflict_retention",
        "context_ranking_determinism",
        "context_replay_digest",
        "context_budget_compliance",
    ]
    assert report.passed
    assert report.sample_count == len(committed_cases())
    assert report.context_algorithm_version == ALGORITHM_VERSION
    assert report.context_policy_version == CONTEXT_POLICY_VERSION
    assert (report.token_estimator_name, report.token_estimator_version) == (
        ESTIMATOR.name,
        ESTIMATOR.version,
    )
    for metric in report.metrics:
        assert metric.passed, metric.name
        assert metric.definition
        assert metric.sample_count == report.sample_count


def test_baseline_covers_every_required_branch() -> None:
    cases = {case.case_id: case for case in committed_cases()}

    assert set(cases) == {f"ctx-{index:02d}" for index in range(1, 13)}
    selectors = {selector for case in cases.values() for selector in case.selectors}
    assert {
        "time:expired",
        "horizon:ended",
        "budget:low",
        "budget:over_mandatory",
        "tie_breaker",
        "conflict",
        "explicit_precedence",
        "scope:cross_tenant",
        "scope:topic_excluded",
        "provider:full_text",
        "provider:vector",
        "provider:reranker",
        "inferred",
        "selector:topic",
        "selector:use_case",
        "selector:entity",
        "replay:pinned_clock",
    } <= selectors

    over_budget = cases["ctx-08"]
    assert over_budget.truncation_reason == "mandatory_items_exceed_budget"
    assert over_budget.budget_respected is True
    assert over_budget.mandatory_retained == over_budget.mandatory_expected
    assert over_budget.token_budget == 1

    low_budget = cases["ctx-07"]
    assert low_budget.truncation_reason == "optional_items_dropped"
    assert low_budget.mandatory_retained == low_budget.mandatory_expected
    assert low_budget.estimated_tokens <= cast("int", low_budget.token_budget)

    expired = cases["ctx-06"]
    assert expired.truncation_reason == "no_budget_requested"
    assert expired.conflict_expected == 0
    assert expired.returned_item_count > 0

    conflict = cases["ctx-10"]
    assert conflict.conflict_expected > 0
    assert conflict.conflict_retained == conflict.conflict_expected
    assert conflict.explicit_precedence_correct is True

    assert all(case.scope_violations == 0 for case in cases.values())
    assert all(case.evidence_closed for case in cases.values())
    assert all(case.ranking_stable for case in cases.values())


@pytest.mark.asyncio
async def test_expired_other_scope_and_foreign_subject_items_are_excluded() -> None:
    factory = await _build_store()
    runner = BaselineRunner(factory)
    await runner.refresh()
    bundle = await runner.build(
        ContextRequest(
            subject=SUBJECT_A,
            recent_limit=10,
            long_term_limit=10,
            include_inferred=True,
            as_of=AS_OF,
        )
    )
    emitted_memory_ids = {memory.id for memory in bundle.hard_constraints} | {
        hit.memory.id for hit in bundle.memories
    }
    assert MEMORY_IDS["safety.no_secrets"] in emitted_memory_ids
    assert MEMORY_IDS["topic.stale"] not in emitted_memory_ids
    assert MEMORY_IDS["topic.gardening"] not in emitted_memory_ids
    assert MEMORY_IDS["topic.foreign"] not in emitted_memory_ids

    interest_keys = {item.value_key for item in bundle.structured_interests} | {
        state.value_key for state in bundle.recent_interests
    }
    assert "stale" not in interest_keys

    inferred = [item.value_key for item in bundle.inferred_preferences]
    assert sorted(inferred) == ["go", "rust"]
    assert inferred == [
        item.value_key for item in sorted(bundle.inferred_preferences, key=_tie_key)
    ]


def _tie_key(item: Any) -> str:
    return str(item.feature_state_key)


def test_baseline_and_report_carry_no_user_text() -> None:
    bodies = (
        "Never reveal secrets in any reply",
        "Prefers Python for data work",
        "An expired preference that must never resurface",
        "Another tenant's preference",
        "python",
        "gardening",
        "compose_reply",
        "post-42",
    )
    dataset_text = default_context_dataset_path().read_text(encoding="utf-8")
    report_text = render_json(run_evaluation(load_context_dataset(), "context_v040"))

    for text in (dataset_text, report_text):
        for body in bodies:
            assert body not in text


def test_cli_runs_the_context_baseline(tmp_path: Path) -> None:
    json_path = tmp_path / "context-report.json"
    markdown_path = tmp_path / "context-report.md"

    code = main(
        [
            "--dataset",
            str(default_context_dataset_path()),
            "--json-out",
            str(json_path),
            "--markdown-out",
            str(markdown_path),
        ]
    )
    payload = json.loads(json_path.read_text(encoding="utf-8"))

    assert code == 0
    assert payload["dataset_version"] == "v0.4.0-context-baseline-1"
    assert all(metric["passed"] for metric in payload["metrics"])
    assert "context_replay_digest" in markdown_path.read_text(encoding="utf-8")
