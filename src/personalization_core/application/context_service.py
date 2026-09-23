from __future__ import annotations

import hashlib
import math
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import TypeAdapter

from personalization_core.domain.confidence_policy import (
    ConfidenceDisposition,
    ConfidencePolicy,
    ConfidenceSignals,
    recommend,
)
from personalization_core.domain.context import (
    CONTEXT_POLICY_VERSION,
    ContextBuildMetadata,
    ContextBundle,
    ContextInputSummary,
    ContextRequest,
    ContextSource,
    ContextSourceSummary,
    ContextTruncation,
    ContextTruncationReason,
    MemorySearchHit,
    context_request_digest,
)
from personalization_core.domain.enums import (
    MemoryAuthority,
    MemoryKind,
    MemoryScope,
    MemoryState,
)
from personalization_core.domain.errors import (
    InvalidArgumentError,
    ProviderInvalidResponseError,
    ProviderNetworkError,
    ProviderTimeoutError,
    SubjectDeletedError,
    SubjectNotFoundError,
)
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.domain.memory import MemoryRecord, is_memory_effective
from personalization_core.domain.types import UtcDatetime
from personalization_core.ports.audit_sink import AuditEvent, AuditSink
from personalization_core.ports.clock import Clock
from personalization_core.ports.embedder import Embedder
from personalization_core.ports.full_text_search import FullTextIndex, TextDocument
from personalization_core.ports.metrics import MetricsSink
from personalization_core.ports.repositories import (
    FeatureStateFilter,
    MemoryFilter,
    Page,
)
from personalization_core.ports.reranker import RerankCandidate, Reranker
from personalization_core.ports.token_budget import TokenBudgetEstimator
from personalization_core.ports.unit_of_work import UnitOfWork, UnitOfWorkFactory
from personalization_core.ports.vector_index import VectorDocument, VectorIndex

from .context_policy import (
    ContextPolicy,
    ContextPolicyInput,
    ContextSelection,
    RetrievalSignal,
)
from .dto import PreferenceExplanation
from .subject_service import SubjectService

CONTEXT_ALGORITHM_VERSION = "context-resolver-2.0"
_PAGE_SIZE = 200
_AUTHORITY_ORDER = {
    MemoryAuthority.INFERRED: 1,
    MemoryAuthority.CONFIRMED: 2,
    MemoryAuthority.EXPLICIT: 3,
}


@dataclass(frozen=True, slots=True)
class ContextConfidenceGuidance:
    """Advisory disposition for one behavioural Context item.

    Never removes an item: hard constraints, explicit preferences and conflicts stay
    in the bundle regardless of confidence. Confidence only annotates behavioural
    results, and only after the evidence/scope/conflict gates.
    """

    section: str
    coordinate: str
    disposition: ConfidenceDisposition


class ContextService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        clock: Clock,
        subject_service: SubjectService,
        full_text_index: FullTextIndex | None = None,
        vector_index: VectorIndex | None = None,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        audit_sink: AuditSink | None = None,
        metrics: MetricsSink | None = None,
        token_estimator: TokenBudgetEstimator | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._clock = clock
        self._subject_service = subject_service
        self._full_text_index = full_text_index
        self._vector_index = vector_index
        self._embedder = embedder
        self._reranker = reranker
        self._audit_sink = audit_sink
        self._metrics = metrics
        self._token_estimator = token_estimator
        self._policy = ContextPolicy()

    async def resolve_with_confidence_guidance(
        self,
        request: ContextRequest,
        policy: ConfidencePolicy,
        *,
        calibrated: bool = False,
    ) -> tuple[ContextBundle, list[ContextConfidenceGuidance]]:
        """Resolve a bundle (unchanged v0.4 output) plus advisory confidence guidance.

        ``resolve_context`` is called as-is, so the bundle is byte-identical to v0.4;
        guidance is computed separately and never removes mandatory constraints,
        explicit preferences or conflicts.
        """

        bundle = await self.resolve_context(request)
        return bundle, self._confidence_guidance(bundle, policy, calibrated)

    def _confidence_guidance(
        self,
        bundle: ContextBundle,
        policy: ConfidencePolicy,
        calibrated: bool,
    ) -> list[ContextConfidenceGuidance]:
        guidance: list[ContextConfidenceGuidance] = []
        for preference in bundle.inferred_preferences:
            signals = ConfidenceSignals(
                has_evidence=bool(preference.provenance.evidence_refs),
                in_scope=True,
                has_explicit_conflict=False,
                confidence=float(preference.confidence),
                calibrated=calibrated,
            )
            guidance.append(
                ContextConfidenceGuidance(
                    section="inferred_preferences",
                    coordinate=f"{preference.dimension}:{preference.value_key}",
                    disposition=recommend(signals, policy),
                )
            )
        for interest in bundle.structured_interests:
            signals = ConfidenceSignals(
                has_evidence=True,
                in_scope=True,
                has_explicit_conflict=False,
                confidence=float(interest.confidence),
                calibrated=calibrated,
            )
            guidance.append(
                ContextConfidenceGuidance(
                    section="structured_interests",
                    coordinate=f"{interest.dimension}:{interest.value_key}",
                    disposition=recommend(signals, policy),
                )
            )
        for conflict in bundle.structured_conflicts:
            signals = ConfidenceSignals(
                has_evidence=True,
                in_scope=True,
                has_explicit_conflict=True,
                confidence=None,
                calibrated=calibrated,
            )
            guidance.append(
                ContextConfidenceGuidance(
                    section="structured_conflicts",
                    coordinate=f"{conflict.dimension}:{conflict.value_key}",
                    disposition=recommend(signals, policy),
                )
            )
        return guidance

    async def explain_preference(
        self, subject: SubjectRef, dimension: str, value_key: str
    ) -> PreferenceExplanation:
        """Return the latest resolved preference and its persisted sources."""

        async with self._uow_factory() as uow:
            await self._require_subject(uow, subject)
            memories = [
                memory
                for memory in await self._list_memories(uow, subject)
                if is_memory_effective(memory, at=self._clock.now())
                and memory.target is not None
                and memory.target.dimension == dimension
                and memory.target.value_key == value_key
            ]
            states = [
                state
                for state in await uow.features.list_states(
                    subject, FeatureStateFilter(dimension=dimension)
                )
                if state.value_key == value_key
            ]
            latest = await uow.profiles.get_latest(subject)
            preference = next(
                (
                    item
                    for item in (latest.preferences if latest is not None else [])
                    if item.dimension == dimension and item.value_key == value_key
                ),
                None,
            )
            evidence_ids: set[UUID] = set()
            for memory in memories:
                evidence_ids.update(
                    await uow.memories.list_evidence_ids(subject, memory.id)
                )
            for state in states:
                evidence_ids.update(state.evidence_ids)
            result = PreferenceExplanation(
                subject=subject,
                dimension=dimension,
                value_key=value_key,
                preference=preference,
                memories=memories,
                feature_states=states,
                evidence_ids=sorted(evidence_ids, key=str),
                generated_at=self._clock.now(),
            )
            await uow.commit()

        if self._audit_sink is not None:
            await self._audit_sink.emit(
                AuditEvent(
                    subject=subject,
                    action="preference.explain",
                    occurred_at=self._clock.now(),
                    metadata={
                        "dimension": dimension,
                        "value_key": value_key,
                        "memory_count": len(result.memories),
                        "feature_state_count": len(result.feature_states),
                        "evidence_count": len(result.evidence_ids),
                        "algorithm_version": result.algorithm_version,
                    },
                )
            )
        return result

    async def resolve_context(self, request: ContextRequest) -> ContextBundle:
        if request.policy_version != CONTEXT_POLICY_VERSION:
            raise InvalidArgumentError("unsupported context policy version")
        as_of: UtcDatetime = TypeAdapter[datetime](UtcDatetime).validate_python(
            request.as_of if request.as_of is not None else self._clock.now()
        )
        query = request.query or ""
        query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()
        # as_of and the build timestamp are each resolved exactly once so that every
        # section, the Bundle and the audit record agree on one point in time.
        built_at = self._clock.now()

        async with self._uow_factory() as uow:
            await self._require_subject(uow, request.subject)
            memories = [
                memory
                for memory in await self._list_memories(uow, request.subject)
                if is_memory_effective(memory, at=as_of)
                and self._matches_scope(memory, request)
                and (
                    request.include_inferred
                    or memory.authority != MemoryAuthority.INFERRED
                )
            ]
            memory_by_id = {memory.id: memory for memory in memories}

            documents = [
                TextDocument(
                    id=memory.id,
                    subject=memory.subject,
                    text=memory.content,
                    metadata={
                        "updated_at": memory.updated_at.isoformat(),
                        "scope": memory.scope.value,
                    },
                )
                for memory in memories
            ]
            if self._full_text_index is not None:
                await self._full_text_index.upsert(documents)

            if self._embedder is not None and self._vector_index is not None and query:
                await self._index_vectors(memories)

            candidates: dict[UUID, _Candidate] = {
                memory.id: _Candidate(
                    score=self._structured_score(memory),
                    sources={ContextSource.STRUCTURED},
                )
                for memory in memories
            }

            if self._full_text_index is not None and query:
                text_hits = await self._full_text_index.search(
                    request.subject,
                    query,
                    max(request.recent_limit, request.long_term_limit, 200),
                )
                for hit in text_hits:
                    candidate = candidates.get(hit.id)
                    if candidate is None:
                        continue
                    candidate.score = max(candidate.score, hit.score)
                    candidate.sources.add(ContextSource.FULL_TEXT)
                    candidate.matched_terms.update(hit.matched_terms)

            if self._embedder is not None and self._vector_index is not None and query:
                query_vector = await self._embed_query(query)
                try:
                    vector_hits = await self._vector_index.search(
                        request.subject,
                        query_vector,
                        max(request.recent_limit, request.long_term_limit, 200),
                    )
                except (ProviderTimeoutError, ProviderNetworkError):
                    raise
                except Exception as exc:
                    raise ProviderInvalidResponseError(
                        "VectorIndex returned an invalid response"
                    ) from exc
                for hit in vector_hits:
                    if hit.score <= 0.0:
                        continue
                    candidate = candidates.get(hit.id)
                    if candidate is None:
                        continue
                    candidate.score = max(candidate.score, (hit.score + 1.0) / 2.0)
                    candidate.sources.add(ContextSource.VECTOR)

            # With an active text/vector retrieval path, an ordinary structured
            # candidate must also be relevant to the query.  Hard constraints
            # remain eligible regardless of query terms and are selected first.
            has_query_retrieval = bool(
                query
                and (
                    self._full_text_index is not None
                    or (self._embedder is not None and self._vector_index is not None)
                )
            )
            if has_query_retrieval:
                candidates = {
                    memory_id: candidate
                    for memory_id, candidate in candidates.items()
                    if self._is_hard_constraint(memory_by_id[memory_id])
                    or bool(
                        candidate.sources
                        & {ContextSource.FULL_TEXT, ContextSource.VECTOR}
                    )
                }

            # Re-load every indexed hit through the authoritative, subject-scoped
            # repository.  This also protects against stale index entries.
            for memory_id in list(candidates):
                current = await uow.memories.get(request.subject, memory_id)
                if (
                    current is None
                    or not is_memory_effective(current, at=as_of)
                    or not self._matches_scope(current, request)
                    or (
                        not request.include_inferred
                        and current.authority == MemoryAuthority.INFERRED
                    )
                ):
                    del candidates[memory_id]
                else:
                    memory_by_id[memory_id] = current

            if self._reranker is not None and query and candidates:
                await self._apply_reranker(query, candidates, memory_by_id)

            states = list(
                await uow.features.list_states(request.subject, FeatureStateFilter())
            )
            profile = await uow.profiles.get_latest(request.subject)
            if profile is not None and profile.generated_at > as_of:
                profile = None
                offset = 0
                while True:
                    page = await uow.profiles.list(
                        request.subject, Page(limit=_PAGE_SIZE, offset=offset)
                    )
                    profile = next(
                        (item for item in page if item.generated_at <= as_of), None
                    )
                    if profile is not None or len(page) < _PAGE_SIZE:
                        break
                    offset += len(page)
            evidence_by_memory: dict[UUID, list[UUID]] = {}
            for memory_id in memory_by_id:
                evidence_by_memory[memory_id] = sorted(
                    set(
                        await uow.memories.list_evidence_ids(request.subject, memory_id)
                    ),
                    key=str,
                )

            selection = self._policy.select(
                ContextPolicyInput(
                    as_of=as_of,
                    include_inferred=request.include_inferred,
                    recent_limit=request.recent_limit,
                    long_term_limit=request.long_term_limit,
                    memories=tuple(memory_by_id.values()),
                    feature_states=tuple(states),
                    memory_evidence=evidence_by_memory,
                    profile=profile,
                    use_case=request.use_case,
                    topic=request.topic,
                    entity=request.entity,
                    retrieval={
                        memory_id: RetrievalSignal(
                            score=max(0.0, min(1.0, candidate.score)),
                            sources=frozenset(candidate.sources),
                            matched_terms=frozenset(candidate.matched_terms),
                        )
                        for memory_id, candidate in candidates.items()
                    },
                    retrieval_matched=frozenset(candidates),
                )
            )
            metadata = ContextBuildMetadata(
                context_algorithm_version=CONTEXT_ALGORITHM_VERSION,
                context_policy_version=CONTEXT_POLICY_VERSION,
                as_of=as_of,
                generated_at=built_at,
                request_digest=context_request_digest(request, as_of),
                token_estimator_name=(
                    self._token_estimator.name
                    if self._token_estimator is not None
                    else "none"
                ),
                token_estimator_version=(
                    self._token_estimator.version
                    if self._token_estimator is not None
                    else "none"
                ),
                full_text_index_version=(
                    self._full_text_index.index_version
                    if self._full_text_index is not None
                    else "none"
                ),
                vector_index_version=(
                    self._vector_index.index_version
                    if self._vector_index is not None
                    else "none"
                ),
                reranker_version=_version_of(self._reranker),
                profile_id=profile.id if profile is not None else None,
                profile_version=profile.version if profile is not None else None,
                source_watermark=profile.source_watermark
                if profile is not None
                else None,
                input_summary=ContextInputSummary(
                    memory_count=len(memories),
                    feature_state_count=len(states),
                    preference_count=len(profile.preferences) if profile else 0,
                    conflict_count=len(selection.conflicts),
                    retrieval_candidate_count=len(candidates),
                ),
            )
            bundle = self._assemble_bundle(
                selection=selection,
                request=request,
                metadata=metadata,
                query_hash=query_hash,
                built_at=built_at,
            )
            await uow.commit()

        if self._audit_sink is not None:
            await self._audit_sink.emit(
                AuditEvent(
                    subject=request.subject,
                    action="context.resolve",
                    occurred_at=built_at,
                    metadata={
                        "query_hash": query_hash,
                        "query_length": len(query),
                        "use_case": request.use_case,
                        "candidate_count": len(candidates),
                        "memory_count": len(bundle.memories),
                        "hard_constraint_count": len(bundle.hard_constraints),
                        "truncated": bundle.truncated,
                        "token_budget": request.token_budget,
                        "estimated_tokens": bundle.estimated_tokens,
                        "algorithm_version": bundle.algorithm_version,
                        "policy_version": CONTEXT_POLICY_VERSION,
                        "token_estimator": metadata.token_estimator_name,
                        "token_estimator_version": metadata.token_estimator_version,
                        "profile_version": metadata.profile_version,
                        "request_digest": metadata.request_digest,
                        "explicit_preference_count": len(bundle.explicit_preferences),
                        "inferred_preference_count": len(bundle.inferred_preferences),
                        "interest_count": len(bundle.structured_interests),
                        "conflict_count": len(bundle.conflicts),
                        "evidence_count": len(bundle.evidence_ids),
                        "full_text_index_version": bundle.full_text_index_version,
                        "vector_index_version": bundle.vector_index_version,
                        "reranker_version": metadata.reranker_version,
                    },
                )
            )
        if self._metrics is not None:
            self._metrics.context_build("success", bundle.truncated)
        return bundle

    async def _require_subject(self, uow: UnitOfWork, subject: SubjectRef) -> None:
        existing = await uow.subjects.get_by_ref(subject)
        if existing is None:
            raise SubjectNotFoundError("subject does not exist")
        if existing.deleted_at is not None:
            raise SubjectDeletedError("subject is deleted")

    async def _list_memories(
        self, uow: UnitOfWork, subject: SubjectRef
    ) -> list[MemoryRecord]:
        return await self._list_paged(
            lambda page: uow.memories.list(
                subject,
                MemoryFilter(states=frozenset({MemoryState.ACTIVE})),
                page,
            )
        )

    @staticmethod
    async def _list_paged(
        fetch: Callable[[Page], Awaitable[Sequence[MemoryRecord]]],
    ) -> list[MemoryRecord]:
        # The concrete repository implementations return a Sequence, while this
        # loop keeps the application independent of their pagination strategy.
        result: list[MemoryRecord] = []
        offset = 0
        while True:
            page = await fetch(Page(limit=_PAGE_SIZE, offset=offset))
            result.extend(page)
            if len(page) < _PAGE_SIZE:
                return result
            offset += len(page)

    @staticmethod
    def _matches_scope(memory: MemoryRecord, request: ContextRequest) -> bool:
        if memory.scope == MemoryScope.GLOBAL:
            return True
        requested = {
            MemoryScope.USE_CASE: request.use_case,
            MemoryScope.TOPIC: request.topic,
            MemoryScope.ENTITY: request.entity,
        }[memory.scope]
        return requested is not None and memory.scope_value == requested

    @staticmethod
    def _structured_score(memory: MemoryRecord) -> float:
        return _AUTHORITY_ORDER[memory.authority] / max(_AUTHORITY_ORDER.values())

    @staticmethod
    def _is_hard_constraint(memory: MemoryRecord) -> bool:
        return memory.kind in {MemoryKind.CONSTRAINT, MemoryKind.INSTRUCTION} and (
            memory.authority in {MemoryAuthority.EXPLICIT, MemoryAuthority.CONFIRMED}
        )

    async def _embed_query(self, query: str) -> list[float]:
        assert self._embedder is not None
        status = "error"
        try:
            try:
                vector = await self._embedder.embed_query(query)
            except TimeoutError as exc:
                raise ProviderTimeoutError("Embedder timed out") from exc
            except OSError as exc:
                raise ProviderNetworkError("Embedder network failure") from exc
            except (ProviderTimeoutError, ProviderNetworkError):
                raise
            except Exception as exc:
                raise ProviderInvalidResponseError(
                    "Embedder returned an invalid response"
                ) from exc
            try:
                values = list(vector)
                if not values:
                    raise ValueError("empty vector")
                result = [float(value) for value in values]
                if not all(math.isfinite(value) for value in result):
                    raise ValueError("non-finite vector")
            except (TypeError, ValueError, OverflowError) as exc:
                raise ProviderInvalidResponseError(
                    "Embedder returned an invalid vector"
                ) from exc
            status = "success"
            return result
        finally:
            self._record_provider_call(self._embedder, "embed_query", status)

    async def _index_vectors(self, memories: Sequence[MemoryRecord]) -> None:
        """Embed the current scoped memories before vector retrieval.

        Vector indexes are intentionally external ports, so Core cannot assume
        that they have already been populated.  Synchronizing the current
        effective Memory set here keeps retrieval self-contained while the
        repository remains the source of truth for scope and lifecycle checks.
        """

        assert self._embedder is not None
        assert self._vector_index is not None
        status = "error"
        try:
            try:
                raw_vectors = await self._embedder.embed_documents(
                    [memory.content for memory in memories]
                )
                vectors = list(raw_vectors)
            except TimeoutError as exc:
                raise ProviderTimeoutError("Embedder timed out") from exc
            except OSError as exc:
                raise ProviderNetworkError("Embedder network failure") from exc
            except (ProviderTimeoutError, ProviderNetworkError):
                raise
            except Exception as exc:
                raise ProviderInvalidResponseError(
                    "Embedder returned an invalid document response"
                ) from exc

            if len(vectors) != len(memories):
                raise ProviderInvalidResponseError(
                    "Embedder returned a vector count different from the documents"
                )

            vector_documents: list[VectorDocument] = []
            for memory, vector in zip(memories, vectors, strict=True):
                try:
                    values = [float(value) for value in vector]
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ProviderInvalidResponseError(
                        "Embedder returned an invalid document vector"
                    ) from exc
                if not values or not all(math.isfinite(value) for value in values):
                    raise ProviderInvalidResponseError(
                        "Embedder returned an invalid document vector"
                    )
                vector_documents.append(
                    VectorDocument(
                        id=memory.id,
                        subject=memory.subject,
                        text=memory.content,
                        vector=values,
                        metadata={
                            "updated_at": memory.updated_at.isoformat(),
                            "scope": memory.scope.value,
                        },
                    )
                )

            try:
                await self._vector_index.upsert(vector_documents)
            except TimeoutError as exc:
                raise ProviderTimeoutError("VectorIndex timed out") from exc
            except OSError as exc:
                raise ProviderNetworkError("VectorIndex network failure") from exc
            except (ProviderTimeoutError, ProviderNetworkError):
                raise
            except Exception as exc:
                raise ProviderInvalidResponseError(
                    "VectorIndex rejected document vectors"
                ) from exc
            status = "success"
        finally:
            self._record_provider_call(self._embedder, "embed_documents", status)

    async def _apply_reranker(
        self,
        query: str,
        candidates: dict[UUID, _Candidate],
        memories: dict[UUID, MemoryRecord],
    ) -> None:
        assert self._reranker is not None
        status = "error"
        try:
            try:
                results = await self._reranker.rerank(
                    query,
                    [
                        RerankCandidate(id=memory_id, text=memories[memory_id].content)
                        for memory_id in candidates
                    ],
                    len(candidates),
                )
                seen: set[UUID] = set()
                for result in results:
                    if result.id in seen or result.id not in candidates:
                        continue
                    seen.add(result.id)
                    candidates[result.id].score = result.score
                    candidates[result.id].sources.add(ContextSource.RERANKED)
                status = "success"
            except Exception:
                # A failed optional reranker must not remove already scope-checked
                # candidates or turn a useful structured/full-text result into an error.
                return
        finally:
            self._record_provider_call(self._reranker, "rerank", status)

    def _record_provider_call(
        self, provider: object, operation: str, status: str
    ) -> None:
        if self._metrics is not None:
            self._metrics.provider_call(
                getattr(provider, "name", type(provider).__name__), operation, status
            )

    def _bundle_from_selection(
        self,
        selection: ContextSelection,
        request: ContextRequest,
        metadata: ContextBuildMetadata,
        query_hash: str,
        built_at: UtcDatetime,
        truncation: ContextTruncation | None,
        estimated_tokens: int,
        truncated: bool,
    ) -> ContextBundle:
        emitted_hits = selection.memories
        return ContextBundle(
            subject=request.subject,
            query_hash=query_hash,
            generated_at=built_at,
            hard_constraints=list(selection.hard_constraints),
            memories=list(emitted_hits),
            recent_interests=list(selection.recent_interests),
            long_term_interests=list(selection.long_term_interests),
            conflicts=list(selection.conflicts),
            structured_constraints=list(selection.structured_constraints),
            explicit_preferences=list(selection.explicit_preferences),
            inferred_preferences=list(selection.inferred_preferences),
            structured_interests=list(selection.structured_interests),
            structured_conflicts=list(selection.structured_conflicts),
            metadata=metadata,
            truncation=truncation,
            source_summary=ContextSourceSummary(
                structured=sum(
                    ContextSource.STRUCTURED in hit.sources for hit in emitted_hits
                ),
                full_text=sum(
                    ContextSource.FULL_TEXT in hit.sources for hit in emitted_hits
                ),
                vector=sum(ContextSource.VECTOR in hit.sources for hit in emitted_hits),
                reranked=sum(
                    ContextSource.RERANKED in hit.sources for hit in emitted_hits
                ),
            ),
            evidence_ids=list(self._policy.evidence_ids(selection)),
            estimated_tokens=estimated_tokens,
            truncated=truncated,
            algorithm_version=CONTEXT_ALGORITHM_VERSION,
            full_text_index_version=metadata.full_text_index_version,
            vector_index_version=metadata.vector_index_version,
        )

    def _assemble_bundle(
        self,
        *,
        selection: ContextSelection,
        request: ContextRequest,
        metadata: ContextBuildMetadata,
        query_hash: str,
        built_at: UtcDatetime,
    ) -> ContextBundle:
        estimator = self._token_estimator
        if estimator is None:
            chosen, truncation, truncated = self._apply_budget(
                selection, request.token_budget
            )
            return self._bundle_from_selection(
                chosen,
                request,
                metadata,
                query_hash,
                built_at,
                truncation,
                self._estimate_bundle_tokens(chosen.hard_constraints, chosen.memories),
                truncated,
            )

        def priced(
            chosen: ContextSelection,
            rough: ContextTruncation,
            mandatory_cost: int,
            *,
            mandatory_only: bool = False,
        ) -> ContextBundle:
            estimate = max(rough.estimated_tokens, mandatory_cost)
            for _ in range(12):
                provisional = ContextTruncation.model_construct(
                    requested_budget=rough.requested_budget,
                    estimated_tokens=estimate,
                    mandatory_tokens=estimate if mandatory_only else mandatory_cost,
                    optional_tokens=0 if mandatory_only else estimate - mandatory_cost,
                    truncated=rough.truncated,
                    reason=rough.reason,
                    sections=rough.sections,
                )
                candidate = self._bundle_from_selection(
                    chosen,
                    request,
                    metadata,
                    query_hash,
                    built_at,
                    provisional,
                    estimate,
                    rough.truncated,
                )
                actual = estimator.estimate_bundle(candidate)
                if actual == estimate:
                    return candidate
                estimate = actual
            raise ValueError("context bundle token estimate did not converge")

        empty = ContextSelection()
        empty_budget = self._policy.apply_budget(
            empty, estimator=estimator, token_budget=None
        )
        base_tokens = estimator.estimate_bundle(
            self._bundle_from_selection(
                empty,
                request,
                metadata,
                query_hash,
                built_at,
                empty_budget.truncation,
                0,
                False,
            )
        )
        mandatory_result = self._policy.apply_budget(
            selection, estimator=estimator, token_budget=1, base_tokens=base_tokens
        )
        mandatory_cost = priced(
            mandatory_result.selection,
            mandatory_result.truncation,
            0,
            mandatory_only=True,
        ).estimated_tokens
        base_tokens += max(
            0, mandatory_cost - mandatory_result.truncation.mandatory_tokens
        )

        while True:
            result = self._policy.apply_budget(
                selection,
                estimator=estimator,
                token_budget=request.token_budget,
                base_tokens=base_tokens,
            )
            candidate = priced(result.selection, result.truncation, mandatory_cost)
            if (
                request.token_budget is None
                or candidate.estimated_tokens <= request.token_budget
                or not any(
                    (
                        result.selection.explicit_preferences,
                        result.selection.inferred_preferences,
                        result.selection.recent_interests,
                        result.selection.long_term_interests,
                        result.selection.memories,
                    )
                )
            ):
                break
            base_tokens += max(1, candidate.estimated_tokens - request.token_budget)

        omitted = any(count.omitted for count in result.truncation.sections.values())
        if request.token_budget is None:
            reason = ContextTruncationReason.NO_BUDGET_REQUESTED
        elif mandatory_cost > request.token_budget:
            reason = ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET
        elif omitted:
            reason = ContextTruncationReason.OPTIONAL_ITEMS_DROPPED
        else:
            reason = ContextTruncationReason.WITHIN_BUDGET
        rough = result.truncation.model_copy(
            update={
                "reason": reason,
                "truncated": reason
                in {
                    ContextTruncationReason.MANDATORY_ITEMS_EXCEED_BUDGET,
                    ContextTruncationReason.OPTIONAL_ITEMS_DROPPED,
                },
            }
        )
        if not any(
            (
                result.selection.explicit_preferences,
                result.selection.inferred_preferences,
                result.selection.recent_interests,
                result.selection.long_term_interests,
                result.selection.memories,
            )
        ):
            candidate = priced(
                result.selection, rough, mandatory_cost, mandatory_only=True
            )
            mandatory_cost = candidate.estimated_tokens
        else:
            candidate = priced(result.selection, rough, mandatory_cost)
        final_truncation = ContextTruncation(
            requested_budget=request.token_budget,
            estimated_tokens=candidate.estimated_tokens,
            mandatory_tokens=mandatory_cost,
            optional_tokens=candidate.estimated_tokens - mandatory_cost,
            truncated=rough.truncated,
            reason=reason,
            sections=rough.sections,
        )
        return self._bundle_from_selection(
            result.selection,
            request,
            metadata,
            query_hash,
            built_at,
            final_truncation,
            candidate.estimated_tokens,
            rough.truncated,
        )

    def _apply_budget(
        self,
        selection: ContextSelection,
        token_budget: int | None,
    ) -> tuple[ContextSelection, ContextTruncation | None, bool]:
        """One assembly path: v0.4 accounting when an estimator is configured."""

        estimator = self._token_estimator
        if estimator is not None:
            budget = self._policy.apply_budget(
                selection, estimator=estimator, token_budget=token_budget
            )
            return budget.selection, budget.truncation, budget.truncation.truncated
        selected_hits, legacy_truncated = ContextService._select_with_budget(
            selection.memories, selection.hard_constraints, token_budget
        )
        return (
            ContextSelection(
                hard_constraints=selection.hard_constraints,
                structured_constraints=selection.structured_constraints,
                explicit_preferences=selection.explicit_preferences,
                inferred_preferences=selection.inferred_preferences,
                recent_interests=selection.recent_interests,
                long_term_interests=selection.long_term_interests,
                structured_interests=selection.structured_interests,
                conflicts=selection.conflicts,
                structured_conflicts=selection.structured_conflicts,
                memories=tuple(selected_hits),
            ),
            None,
            legacy_truncated,
        )

    @staticmethod
    def _select_with_budget(
        ranked: Sequence[MemorySearchHit],
        hard: Sequence[MemoryRecord],
        budget: int | None,
    ) -> tuple[list[MemorySearchHit], bool]:
        used = sum(ContextService._estimate_memory_tokens(memory) for memory in hard)
        selected: list[MemorySearchHit] = []
        truncated = False
        for hit in ranked:
            cost = ContextService._estimate_memory_tokens(hit.memory)
            if budget is not None and used + cost > budget:
                truncated = True
                continue
            selected.append(hit)
            used += cost
        return selected, truncated

    @staticmethod
    def _estimate_memory_tokens(memory: MemoryRecord) -> int:
        return max(1, math.ceil(len(memory.content) / 4) + 4)

    @staticmethod
    def _estimate_bundle_tokens(
        hard: Sequence[MemoryRecord], memories: Sequence[MemorySearchHit]
    ) -> int:
        return sum(
            ContextService._estimate_memory_tokens(memory) for memory in hard
        ) + sum(ContextService._estimate_memory_tokens(hit.memory) for hit in memories)


def _version_of(provider: object | None) -> str:
    """An optional port's version tag: version, index version, name, else ``none``."""

    if provider is None:
        return "none"
    for attribute in ("version", "index_version", "model", "name"):
        value = getattr(provider, attribute, None)
        if isinstance(value, str) and value:
            return value
    return type(provider).__name__


class _Candidate:
    def __init__(self, *, score: float, sources: set[ContextSource]) -> None:
        self.score = score
        self.sources = set(sources)
        self.matched_terms: set[str] = set()
