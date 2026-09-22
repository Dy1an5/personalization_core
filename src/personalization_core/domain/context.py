from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, cast
from uuid import UUID

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from .base import StrictFrozenDomainModel
from .enums import (
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    Polarity,
    ResolutionType,
)
from .features import FeatureState
from .identifiers import SubjectRef
from .memory import MemoryRecord
from .profile import EvidenceReference, PreferenceConflict
from .types import JsonValue, NonEmptyString, UtcDatetime

ContextScore = Annotated[float, Field(ge=-1.0, le=1.0, allow_inf_nan=False)]
ContextConfidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]


class ContextSource(StrEnum):
    STRUCTURED = "structured"
    FULL_TEXT = "full_text"
    VECTOR = "vector"
    RERANKED = "reranked"


class ContextItemSource(StrEnum):
    """Where a structured context item derives from inside Core."""

    EXPLICIT = "explicit"
    INFERRED = "inferred"
    FEATURE_STATE = "feature_state"
    CONSTRAINT = "constraint"


class ContextSection(StrEnum):
    """The seven ordered output sections of a v0.4 ContextBundle."""

    HARD_CONSTRAINTS = "hard_constraints"
    EXPLICIT_PREFERENCES = "explicit_preferences"
    INFERRED_PREFERENCES = "inferred_preferences"
    RECENT_INTERESTS = "recent_interests"
    LONG_TERM_INTERESTS = "long_term_interests"
    CONFLICTS = "conflicts"
    MEMORIES = "memories"


class ContextTruncationReason(StrEnum):
    NO_BUDGET_REQUESTED = "no_budget_requested"
    WITHIN_BUDGET = "within_budget"
    MANDATORY_ITEMS_EXCEED_BUDGET = "mandatory_items_exceed_budget"
    OPTIONAL_ITEMS_DROPPED = "optional_items_dropped"


CONTEXT_POLICY_VERSION = "context-policy-2.0"

ContextQuery = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=4_000),
]
ContextSelector = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
]


def context_request_digest(request: ContextRequest, as_of: UtcDatetime) -> str:
    """Canonical, content-free projection of one request (contract §8).

    The raw query is replaced by its hash, so a digest is safe to log and replay.
    """

    projection = {
        "query_hash": hashlib.sha256((request.query or "").encode("utf-8")).hexdigest(),
        "use_case": request.use_case,
        "topic": request.topic,
        "entity": request.entity,
        "as_of": as_of.isoformat(),
        "token_budget": request.token_budget,
        "recent_limit": request.recent_limit,
        "long_term_limit": request.long_term_limit,
        "include_inferred": request.include_inferred,
        "policy_version": request.policy_version,
    }
    canonical = json.dumps(
        projection,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ContextRequest(StrictFrozenDomainModel):
    subject: SubjectRef
    query: ContextQuery | None = None
    use_case: ContextSelector | None = None
    topic: ContextSelector | None = None
    entity: ContextSelector | None = None
    as_of: UtcDatetime | None = None
    token_budget: int | None = Field(default=None, ge=1, le=1_000_000)
    recent_limit: int = Field(default=5, ge=1, le=200)
    long_term_limit: int = Field(default=10, ge=1, le=200)
    include_inferred: bool = False
    policy_version: NonEmptyString = CONTEXT_POLICY_VERSION


class MemorySearchHit(StrictFrozenDomainModel):
    memory: MemoryRecord
    score: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    sources: list[ContextSource] = Field(min_length=1)
    evidence_ids: list[UUID] = Field(default_factory=list[UUID])
    matched_terms: list[NonEmptyString] = Field(default_factory=list[NonEmptyString])

    @model_validator(mode="after")
    def normalize_references(self) -> MemorySearchHit:
        object.__setattr__(self, "sources", list(dict.fromkeys(self.sources)))
        object.__setattr__(self, "evidence_ids", list(dict.fromkeys(self.evidence_ids)))
        object.__setattr__(
            self, "matched_terms", list(dict.fromkeys(self.matched_terms))
        )
        return self


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ContextProvenance(StrictFrozenDomainModel):
    """Shared origin contract for every structured context item."""

    source: ContextItemSource
    evidence_refs: list[EvidenceReference] = Field(min_length=1)
    valid_from: UtcDatetime | None = None
    valid_until: UtcDatetime | None = None
    algorithm_version: NonEmptyString
    producer_name: NonEmptyString | None = None
    producer_version: NonEmptyString | None = None
    pipeline_name: NonEmptyString | None = None
    pipeline_version: NonEmptyString | None = None

    @model_validator(mode="after")
    def validate_provenance(self) -> ContextProvenance:
        object.__setattr__(
            self, "evidence_refs", sorted(set(self.evidence_refs), key=str)
        )
        if (
            self.valid_from is not None
            and self.valid_until is not None
            and self.valid_until <= self.valid_from
        ):
            raise ValueError("valid_until must be later than valid_from")
        pairs = (
            (self.producer_name, self.producer_version),
            (self.pipeline_name, self.pipeline_version),
        )
        for name, version in pairs:
            if (name is None) != (version is None):
                raise ValueError(
                    "producer and pipeline versions must be given in pairs"
                )
        if all(name is None for name, _ in pairs):
            raise ValueError(
                "provenance requires a producer or a pipeline identification"
            )
        return self

    def is_valid_at(self, at: UtcDatetime) -> bool:
        """Half-open validity: ``valid_from`` inclusive, ``valid_until`` exclusive."""

        if self.valid_from is not None and at < self.valid_from:
            return False
        return self.valid_until is None or at < self.valid_until


class ContextInputSummary(StrictFrozenDomainModel):
    """Counters only; never carries query, content or evidence payloads."""

    memory_count: int = Field(ge=0, strict=True)
    feature_state_count: int = Field(ge=0, strict=True)
    preference_count: int = Field(ge=0, strict=True)
    conflict_count: int = Field(ge=0, strict=True)
    retrieval_candidate_count: int = Field(ge=0, strict=True)


class ContextBuildMetadata(StrictFrozenDomainModel):
    """Everything needed to replay or explain one ContextBundle build."""

    context_algorithm_version: NonEmptyString
    context_policy_version: NonEmptyString
    as_of: UtcDatetime
    generated_at: UtcDatetime
    request_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    token_estimator_name: NonEmptyString
    token_estimator_version: NonEmptyString
    full_text_index_version: NonEmptyString = "none"
    vector_index_version: NonEmptyString = "none"
    reranker_version: NonEmptyString = "none"
    profile_id: UUID | None = None
    profile_version: int | None = Field(default=None, ge=1, strict=True)
    source_watermark: UtcDatetime | None = None
    input_summary: ContextInputSummary

    @model_validator(mode="after")
    def validate_metadata(self) -> ContextBuildMetadata:
        if not _SHA256_RE.fullmatch(self.request_digest):
            raise ValueError("request_digest must be a lowercase SHA-256 digest")
        if (self.profile_id is None) != (self.profile_version is None):
            raise ValueError("profile_id and profile_version must be given in pairs")
        return self


class ContextSourceSummary(StrictFrozenDomainModel):
    """How many emitted memory hits each retrieval channel contributed."""

    structured: int = Field(ge=0, strict=True)
    full_text: int = Field(ge=0, strict=True)
    vector: int = Field(ge=0, strict=True)
    reranked: int = Field(ge=0, strict=True)


class ContextSectionCounts(StrictFrozenDomainModel):
    selected: int = Field(ge=0, strict=True)
    omitted: int = Field(ge=0, strict=True)


def _coerce_section_keys(value: object) -> object:
    if not isinstance(value, dict):
        return value
    mapping = cast("dict[object, object]", value)
    return {ContextSection(key): counts for key, counts in mapping.items()}


SectionCountsMap = Annotated[
    dict[ContextSection, ContextSectionCounts],
    BeforeValidator(_coerce_section_keys),
]


def _all_section_counts() -> dict[ContextSection, ContextSectionCounts]:
    return {
        section: ContextSectionCounts(selected=0, omitted=0)
        for section in ContextSection
    }


class ContextTruncation(StrictFrozenDomainModel):
    """Mandatory-first budget accounting for one emitted ContextBundle."""

    requested_budget: int | None = Field(default=None, ge=1, le=1_000_000)
    estimated_tokens: int = Field(default=0, ge=0, strict=True)
    mandatory_tokens: int = Field(default=0, ge=0, strict=True)
    optional_tokens: int = Field(default=0, ge=0, strict=True)
    truncated: bool = False
    reason: ContextTruncationReason = ContextTruncationReason.NO_BUDGET_REQUESTED
    sections: SectionCountsMap = Field(default_factory=_all_section_counts)

    @model_validator(mode="after")
    def validate_truncation(self) -> ContextTruncation:
        if set(self.sections) != set(ContextSection):
            raise ValueError("truncation must report every context section")
        if self.mandatory_tokens + self.optional_tokens != self.estimated_tokens:
            raise ValueError(
                "estimated_tokens must equal mandatory plus optional tokens"
            )
        omitted = sum(count.omitted for count in self.sections.values())
        budget = self.requested_budget
        if self.reason is ContextTruncationReason.NO_BUDGET_REQUESTED:
            if budget is not None or self.truncated or omitted:
                raise ValueError("no_budget_requested requires an absent budget")
            return self
        if budget is None:
            raise ValueError("a bounded truncation reason requires a budget")
        if self.reason is ContextTruncationReason.WITHIN_BUDGET:
            if self.truncated or omitted:
                raise ValueError("within_budget cannot truncate or omit items")
            if self.estimated_tokens > budget:
                raise ValueError("within_budget cannot exceed the requested budget")
            return self
        if not self.truncated:
            raise ValueError("a dropping reason requires truncated=true")
        if self.reason is ContextTruncationReason.OPTIONAL_ITEMS_DROPPED:
            if not omitted:
                raise ValueError("optional_items_dropped requires an omitted item")
            if self.mandatory_tokens > budget:
                raise ValueError("mandatory over budget must use its own reason")
            return self
        if self.mandatory_tokens <= budget:
            raise ValueError(
                "mandatory_items_exceed_budget requires an over-budget mandatory total"
            )
        return self


class ContextInterestHorizon(StrEnum):
    RECENT = "recent"
    LONG_TERM = "long_term"


def _check_score_polarity(polarity: Polarity, score: float, *, label: str) -> None:
    if polarity is Polarity.POSITIVE and score <= 0:
        raise ValueError(f"{label} requires a positive score")
    if polarity is Polarity.NEGATIVE and score >= 0:
        raise ValueError(f"{label} requires a negative score")
    if polarity in {Polarity.NEUTRAL, Polarity.UNKNOWN} and score != 0:
        raise ValueError(f"{label} requires a zero score")


def _sorted_unique_ids(ids: list[UUID]) -> list[UUID]:
    return sorted(set(ids), key=str)


class ContextPreference(StrictFrozenDomainModel):
    """One explicit or behaviour-inferred preference coordinate."""

    source: ContextItemSource
    dimension: NonEmptyString
    value_key: NonEmptyString
    value: JsonValue | None = None
    polarity: Polarity
    score: ContextScore
    confidence: ContextConfidence
    memory_ids: list[UUID] = Field(default_factory=list[UUID])
    feature_state_key: NonEmptyString | None = None
    resolution: ResolutionType | None = None
    provenance: ContextProvenance

    @model_validator(mode="after")
    def validate_preference(self) -> ContextPreference:
        if self.source not in {ContextItemSource.EXPLICIT, ContextItemSource.INFERRED}:
            raise ValueError(
                "a preference source must be explicit or inferred, "
                f"got {self.source.value}"
            )
        if self.source is not self.provenance.source:
            raise ValueError("preference source must match its provenance source")
        object.__setattr__(self, "memory_ids", _sorted_unique_ids(self.memory_ids))
        _check_score_polarity(self.polarity, self.score, label="preference polarity")
        if self.source is ContextItemSource.EXPLICIT:
            if not self.memory_ids:
                raise ValueError("an explicit preference requires a backing Memory")
            if self.resolution not in {
                ResolutionType.EXPLICIT_ONLY,
                ResolutionType.ALIGNED,
                ResolutionType.EXPLICIT_OVERRIDES_BEHAVIOR,
                ResolutionType.UNRESOLVED_CONFLICT,
            }:
                raise ValueError("explicit preferences need a memory-backed resolution")
        elif self.memory_ids or self.resolution is not ResolutionType.BEHAVIOR_ONLY:
            raise ValueError(
                "an inferred preference must be behaviour-only and carry no Memory"
            )
        if (
            self.resolution is ResolutionType.BEHAVIOR_ONLY
            and self.feature_state_key is None
        ):
            raise ValueError("a behaviour-only preference requires a FeatureState")
        return self


class ContextConstraint(StrictFrozenDomainModel):
    """One mandatory explicit or confirmed constraint/instruction."""

    memory_id: UUID
    key: NonEmptyString
    kind: MemoryKind
    content: NonEmptyString
    structured_value: dict[str, JsonValue] | None = None
    authority: MemoryAuthority
    scope: MemoryScope
    scope_value: NonEmptyString | None = None
    polarity: Polarity
    score: ContextScore
    confidence: ContextConfidence
    provenance: ContextProvenance

    @model_validator(mode="after")
    def validate_constraint(self) -> ContextConstraint:
        if self.kind not in {MemoryKind.CONSTRAINT, MemoryKind.INSTRUCTION}:
            raise ValueError("a constraint must be a constraint or an instruction")
        if self.authority not in {
            MemoryAuthority.EXPLICIT,
            MemoryAuthority.CONFIRMED,
        }:
            raise ValueError("a constraint must be explicit or confirmed")
        if self.provenance.source is not ContextItemSource.CONSTRAINT:
            raise ValueError("a constraint must be sourced as a constraint")
        if self.scope == MemoryScope.GLOBAL:
            if self.scope_value is not None:
                raise ValueError("global scope requires scope_value=None")
        elif self.scope_value is None:
            raise ValueError(f"{self.scope.value} scope requires scope_value")
        _check_score_polarity(self.polarity, self.score, label="constraint polarity")
        return self


class ContextInterest(StrictFrozenDomainModel):
    """One short-term or long-term interest derived from a FeatureState."""

    horizon: ContextInterestHorizon
    dimension: NonEmptyString
    value_key: NonEmptyString
    value: JsonValue | None = None
    polarity: Polarity
    horizon_score: ContextScore
    score: ContextScore
    confidence: ContextConfidence
    feature_state_key: NonEmptyString
    aggregator_name: NonEmptyString
    provenance: ContextProvenance

    @model_validator(mode="after")
    def validate_interest(self) -> ContextInterest:
        _check_score_polarity(self.polarity, self.score, label="interest polarity")
        if not math.isclose(
            self.score,
            self.horizon_score * self.confidence,
            rel_tol=1e-9,
            abs_tol=1e-12,
        ):
            raise ValueError("score must be the horizon score scaled by confidence")
        if self.provenance.source is not ContextItemSource.FEATURE_STATE:
            raise ValueError("an interest must be sourced from a FeatureState")
        return self


class ContextConflict(StrictFrozenDomainModel):
    """An unreconciled explicit/behaviour coordinate; never silently dropped."""

    dimension: NonEmptyString
    value_key: NonEmptyString
    memory_ids: list[UUID] = Field(min_length=1)
    memory_polarity: Polarity
    memory_confidence: ContextConfidence
    memory_evidence_refs: list[EvidenceReference] = Field(min_length=1)
    feature_state_key: NonEmptyString
    behavior_polarity: Polarity
    behavior_score: ContextScore
    behavior_evidence_refs: list[EvidenceReference] = Field(min_length=1)
    reason: NonEmptyString
    algorithm_version: NonEmptyString
    pipeline_name: NonEmptyString | None = None
    pipeline_version: NonEmptyString | None = None
    provenance: ContextProvenance

    @model_validator(mode="after")
    def validate_conflict(self) -> ContextConflict:
        object.__setattr__(self, "memory_ids", _sorted_unique_ids(self.memory_ids))
        object.__setattr__(
            self,
            "memory_evidence_refs",
            sorted(set(self.memory_evidence_refs), key=str),
        )
        object.__setattr__(
            self,
            "behavior_evidence_refs",
            sorted(set(self.behavior_evidence_refs), key=str),
        )
        if (
            self.memory_polarity == self.behavior_polarity
            and self.memory_polarity is not Polarity.UNKNOWN
        ):
            raise ValueError("equal known polarities are not a conflict")
        _check_score_polarity(
            self.behavior_polarity, self.behavior_score, label="behaviour polarity"
        )
        expected = sorted(
            set(self.memory_evidence_refs) | set(self.behavior_evidence_refs), key=str
        )
        if self.provenance.evidence_refs != expected:
            raise ValueError(
                "conflict provenance must carry exactly both sides' evidence refs"
            )
        return self


CandidateId = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
]
CandidateContent = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000),
]

MAX_ANALYSIS_CANDIDATES = 200


class Candidate(StrictFrozenDomainModel):
    """One caller-owned item; Core never recalls, stores or interprets it."""

    id: CandidateId
    content: CandidateContent
    metadata: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    score: ContextScore | None = None
    source: NonEmptyString
    source_version: NonEmptyString


class CandidateSet(StrictFrozenDomainModel):
    """A versioned batch of caller-owned candidates."""

    version: NonEmptyString
    candidates: list[Candidate] = Field(
        default_factory=list[Candidate], max_length=MAX_ANALYSIS_CANDIDATES
    )

    @model_validator(mode="after")
    def validate_candidates(self) -> CandidateSet:
        ids = [candidate.id for candidate in self.candidates]
        if len(set(ids)) != len(ids):
            raise ValueError("candidate ids must be unique")
        return self


class ContextAnalysisInput(StrictFrozenDomainModel):
    """The handoff boundary: a ContextBundle plus the caller's own candidates.

    It carries no model response and exposes no persistence or write-back path; a caller
    that wants a conclusion to become a fact must ingest it through the explicit APIs.
    """

    bundle: ContextBundle
    candidates: CandidateSet


class ContextBundle(StrictFrozenDomainModel):
    subject: SubjectRef
    query_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    generated_at: UtcDatetime
    hard_constraints: list[MemoryRecord] = Field(default_factory=list[MemoryRecord])
    memories: list[MemorySearchHit] = Field(default_factory=list[MemorySearchHit])
    recent_interests: list[FeatureState] = Field(default_factory=list[FeatureState])
    long_term_interests: list[FeatureState] = Field(default_factory=list[FeatureState])
    conflicts: list[PreferenceConflict] = Field(
        default_factory=list[PreferenceConflict]
    )
    evidence_ids: list[UUID] = Field(default_factory=list[UUID])
    estimated_tokens: int = Field(default=0, ge=0)
    truncated: bool = False
    algorithm_version: NonEmptyString = "context-resolver-1.0"
    full_text_index_version: NonEmptyString = "none"
    vector_index_version: NonEmptyString = "none"
    structured_constraints: list[ContextConstraint] = Field(
        default_factory=list[ContextConstraint]
    )
    explicit_preferences: list[ContextPreference] = Field(
        default_factory=list[ContextPreference]
    )
    inferred_preferences: list[ContextPreference] = Field(
        default_factory=list[ContextPreference]
    )
    structured_interests: list[ContextInterest] = Field(
        default_factory=list[ContextInterest]
    )
    structured_conflicts: list[ContextConflict] = Field(
        default_factory=list[ContextConflict]
    )
    metadata: ContextBuildMetadata | None = None
    truncation: ContextTruncation | None = None
    source_summary: ContextSourceSummary | None = None

    @model_validator(mode="after")
    def validate_bundle(self) -> ContextBundle:
        if not _SHA256_RE.fullmatch(self.query_hash):
            raise ValueError("query_hash must be a lowercase SHA-256 digest")
        hard_ids = [memory.id for memory in self.hard_constraints]
        memory_ids = [hit.memory.id for hit in self.memories]
        if len(set(hard_ids)) != len(hard_ids):
            raise ValueError("hard_constraints must not contain duplicate memories")
        if len(set(memory_ids)) != len(memory_ids):
            raise ValueError("memories must not contain duplicate records")
        if set(hard_ids) & set(memory_ids):
            raise ValueError("hard_constraints and memories must not overlap")
        object.__setattr__(self, "evidence_ids", list(dict.fromkeys(self.evidence_ids)))
        self._validate_structured_views(set(hard_ids))
        self._validate_evidence_closure()
        self._validate_truncation()
        return self

    def _validate_structured_views(self, hard_ids: set[UUID]) -> None:
        constraint_ids = [item.memory_id for item in self.structured_constraints]
        if len(set(constraint_ids)) != len(constraint_ids):
            raise ValueError("structured_constraints must not duplicate a memory")
        if not set(constraint_ids) <= hard_ids:
            raise ValueError(
                "every structured constraint must also be emitted as a hard constraint"
            )
        for field in ("explicit_preferences", "inferred_preferences"):
            coordinates = [
                (item.dimension, item.value_key) for item in getattr(self, field)
            ]
            if len(set(coordinates)) != len(coordinates):
                raise ValueError(f"{field} must not repeat a preference coordinate")
        interest_keys = [
            (item.horizon, item.dimension, item.value_key)
            for item in self.structured_interests
        ]
        if len(set(interest_keys)) != len(interest_keys):
            raise ValueError("structured_interests must not repeat a horizon key")
        raw_interest_coordinates = {
            ContextInterestHorizon.RECENT: _coordinates(self.recent_interests),
            ContextInterestHorizon.LONG_TERM: _coordinates(self.long_term_interests),
        }
        for horizon, dimension, value_key in interest_keys:
            if (dimension, value_key) not in raw_interest_coordinates[horizon]:
                raise ValueError(
                    "every structured interest must match its horizon FeatureState"
                )
        conflict_keys = [
            (item.dimension, item.value_key) for item in self.structured_conflicts
        ]
        if len(set(conflict_keys)) != len(conflict_keys):
            raise ValueError("structured_conflicts must not repeat a coordinate")
        raw_conflict_keys = {
            (conflict.dimension, conflict.value_key) for conflict in self.conflicts
        }
        if not set(conflict_keys) <= raw_conflict_keys:
            raise ValueError(
                "every structured conflict must also be emitted as a raw conflict"
            )

    def _validate_evidence_closure(self) -> None:
        declared = set(self.evidence_ids)
        required: set[UUID] = set()
        for hit in self.memories:
            required.update(hit.evidence_ids)
        for state in [*self.recent_interests, *self.long_term_interests]:
            required.update(state.evidence_ids)
        for conflict in self.conflicts:
            required.update(_evidence_uuid(ref) for ref in conflict.evidence_refs)
        for item in [
            *self.structured_constraints,
            *self.explicit_preferences,
            *self.inferred_preferences,
            *self.structured_interests,
            *self.structured_conflicts,
        ]:
            required.update(
                _evidence_uuid(ref) for ref in item.provenance.evidence_refs
            )
        missing = required - declared
        if missing:
            raise ValueError(
                "evidence_ids must close every emitted item: missing "
                f"{len(missing)} reference(s)"
            )

    def _validate_truncation(self) -> None:
        truncation = self.truncation
        if truncation is None:
            return
        if truncation.truncated != self.truncated:
            raise ValueError("truncated must match truncation.truncated")
        if truncation.estimated_tokens != self.estimated_tokens:
            raise ValueError("estimated_tokens must match truncation.estimated_tokens")
        emitted = {
            ContextSection.HARD_CONSTRAINTS: len(self.hard_constraints),
            ContextSection.EXPLICIT_PREFERENCES: len(self.explicit_preferences),
            ContextSection.INFERRED_PREFERENCES: len(self.inferred_preferences),
            ContextSection.RECENT_INTERESTS: len(self.recent_interests),
            ContextSection.LONG_TERM_INTERESTS: len(self.long_term_interests),
            ContextSection.CONFLICTS: len(self.conflicts),
            ContextSection.MEMORIES: len(self.memories),
        }
        for section, count in emitted.items():
            if truncation.sections[section].selected != count:
                raise ValueError(f"{section.value} selected count is wrong")
        if truncation.reason is ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET:
            if truncation.sections[ContextSection.HARD_CONSTRAINTS].omitted:
                raise ValueError("hard constraints may never be omitted")
            if truncation.sections[ContextSection.CONFLICTS].omitted:
                raise ValueError("conflicts may never be omitted")


def _coordinates(states: Sequence[FeatureState]) -> set[tuple[str, str]]:
    return {(state.dimension, state.value_key) for state in states}


def _evidence_uuid(reference: str) -> UUID:
    return UUID(str(reference).split(":", 1)[1])
