from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from .base import StrictFrozenDomainModel
from .features import FeatureState
from .identifiers import SubjectRef
from .memory import MemoryRecord
from .profile import EvidenceReference, PreferenceConflict
from .types import NonEmptyString, UtcDatetime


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


ContextQuery = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=4_000),
]
ContextSelector = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
]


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
    sections: dict[ContextSection, ContextSectionCounts] = Field(
        default_factory=_all_section_counts
    )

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
        return self
