# v0.3 Context Baseline and v0.4 Gap List

Audited: 2026-09-22, at commit `58bf683` (v0.3.0 release gate complete).
Frozen by: `tests/contract/test_v040_context_baseline.py`.

This document records what the Context path does **today**. It is deliberately
descriptive: nothing here is a v0.4 promise. v0.4 semantics are frozen separately
in `docs/context-contract-v0.4.md`.

## 1. Actual call chain

```text
Embedded  PersonalizationEngine.context.resolve(request)      sdk/async_client.py:387
Sync      Client.context.resolve(request)                     sdk/client.py:276
Remote    RemoteClient.context.resolve(subject_id | request)  sdk/remote_client.py:585
             -> POST /subjects/{id}/context:resolve
HTTP      api/routers/context.py:10 resolve_context
             -> ContextResolveRequest.to_domain(subject)      api/models.py:171
             -> ContextService.resolve_context(request)       application/context_service.py:158
```

All three entry points reach the same `ContextService.resolve_context`, which is the
only assembly path. `ContextBundle` is returned unchanged through HTTP (`FastAPI`
serialises the Pydantic model inside the success envelope), the Remote SDK parses it
back into `ContextBundle`, and the Embedded SDK returns the object directly.

Inside `resolve_context` the ordered steps are:

1. `as_of = request.as_of or clock.now()`, normalised through `TypeAdapter(UtcDatetime)`.
2. `query_hash = sha256((request.query or "").encode())`. The query itself is never stored.
3. `_require_subject` — `SubjectNotFoundError` / `SubjectDeletedError`.
4. Load **all** `ACTIVE` memories of the subject (`MemoryFilter(states={ACTIVE})`, page size 200),
   then keep those where `is_memory_effective(memory, at=as_of)`, `_matches_scope`, and
   (`include_inferred` or `authority != INFERRED`).
5. Upsert every surviving memory into the `FullTextIndex` (if configured).
6. If an `Embedder` **and** a `VectorIndex` are configured and the query is non-empty,
   embed and upsert all surviving memories, then search.
7. Seed one candidate per memory with `score = _structured_score` = authority rank / 3
   (explicit 1.0, confirmed 0.667, inferred 0.333) and `sources = {structured}`.
8. Full-text hits raise `score = max(score, hit.score)` and add `full_text` plus `matched_terms`.
9. Vector hits raise `score = max(score, (cosine + 1) / 2)` and add `vector`; hits with
   `score <= 0` are ignored.
10. When any retrieval path is active, candidates that are neither a hard constraint nor
    matched by `full_text`/`vector` are **dropped** — a structured-only memory cannot
    survive a query on its own.
11. Every remaining candidate is re-loaded through `uow.memories.get` and re-checked for
    effectiveness, scope and inferred visibility (stale-index protection).
12. Optional `Reranker`; a failure is swallowed and leaves earlier scores/sources intact,
    success overwrites `score` and adds `reranked`.
13. `uow.features.list_states(subject, FeatureStateFilter())` — no dimension, no validity,
    no lifecycle filter — then two independent sorts truncated to `recent_limit` /
    `long_term_limit`.
14. `uow.profiles.get_latest(subject)`; conflicts come from the **latest** snapshot, filtered
    by `set(conflict.memory_ids) & set(candidate memory ids)`.
15. `list_evidence_ids` per candidate memory.
16. Hard constraints are ordered out of the candidate set first, the rest are sorted, and
    `_select_with_budget` greedily appends ordinary hits while `used + cost <= budget`.
17. `ContextBundle` is constructed, committed, audited, and returned.

## 2. Current field inventory

`ContextRequest` (`domain/context.py:35`, strict, frozen, `extra="forbid"`):

| Field | Type | Default |
| --- | --- | --- |
| `subject` | `SubjectRef` | required |
| `query` | `str`, stripped, ≤ 4000 | `None` |
| `use_case` / `topic` / `entity` | `str`, stripped, 1–200 | `None` |
| `as_of` | `UtcDatetime` | `None` |
| `token_budget` | `int`, 1…1 000 000 | `None` |
| `recent_limit` | `int`, 1…200 | `5` |
| `long_term_limit` | `int`, 1…200 | `10` |
| `include_inferred` | `bool` | `False` |

`ContextBundle` (`domain/context.py:68`): `subject`, `query_hash` (lower-case SHA-256),
`generated_at`, `hard_constraints: list[MemoryRecord]`, `memories: list[MemorySearchHit]`,
`recent_interests: list[FeatureState]`, `long_term_interests: list[FeatureState]`,
`conflicts: list[PreferenceConflict]`, `evidence_ids: list[UUID]` (deduplicated in place),
`estimated_tokens`, `truncated`, `algorithm_version` (`"context-resolver-1.0"`),
`full_text_index_version`, `vector_index_version` (both `"none"` when unset).
Validators only reject duplicate memory ids inside `hard_constraints`, duplicate memory ids
inside `memories`, and overlap between the two lists.

`MemorySearchHit`: `memory` (the whole `MemoryRecord`), `score` in `[0, 1]`,
`sources` (deduplicated, not sorted by the model — the service sorts by enum value),
`evidence_ids`, `matched_terms`.

So today `hard_constraints` carry a full `MemoryRecord` (including `content`), interests
carry a full `FeatureState` (including `value` and every `evidence_id`), and there is no
per-item score/confidence/validity/version beyond whatever those source objects already hold.

## 3. Frozen behavioural notes

- Global memories are always visible; `use_case`/`topic`/`entity` only gate memories of that
  exact scope.
- Ordering key is `(-score, -scope_rank, -authority_rank, -updated_at, str(id))`, so a
  narrower scope ranks **ahead** of a global memory at equal score.
- `token_budget` is applied to ordinary memory hits only. Hard constraints are pre-charged
  into `used` but can never be dropped, so `estimated_tokens` may legitimately exceed the
  budget with no distinguishing reason field.
- `_estimate_memory_tokens = max(1, ceil(len(content) / 4) + 4)` over memory content.
  Interests, conflicts, evidence ids, ids, versions and the JSON envelope cost nothing.
- `truncated=True` only means "an ordinary hit did not fit"; there is no per-section count.
- Budget truncation happens **after** conflict selection, so a memory omitted from
  `memories` still contributes its `PreferenceConflict`, and `evidence_ids` still contains
  that memory's evidence.
- `as_of` filters memories but not `FeatureState` (no `as_of`/status filter at all) and not
  the Profile (always `get_latest`).
- Profile `candidates` are never read by Context; only `preferences[].conflicts` is.
- Explicit and confirmed memories are indistinguishable in the output apart from
  `memory.authority`; there is no explicit/inferred preference split at all.
- Audit metadata for `context.resolve` carries `query_hash`, `query_length`, `use_case`,
  counts, `truncated`, `token_budget`, `estimated_tokens` and the three version strings;
  no query text, memory content or evidence excerpt.
- `preference.explain` audits dimension, value key and counts only.

## 4. v0.4 gap list

### 4.1 Section split

| v0.4 section | v0.3 status |
| --- | --- |
| `hard_constraints` | exists as raw `MemoryRecord`; needs `ContextConstraint` with polarity/score/confidence/validity/provenance |
| `explicit_preferences` | **absent** — explicit/confirmed preferences are mixed into `memories` |
| `inferred_preferences` | **absent** — `include_inferred` only widens `memories`; established behaviour-only `ResolvedPreference`s are never mapped |
| `recent_interests` / `long_term_interests` | exist as raw `FeatureState`; no horizon score contract, no as_of/validity filter |
| `conflicts` | exists as raw `PreferenceConflict`; selected from the pre-truncation candidate set and never time-checked |
| `memories` | exists; must remain compatible while no longer being the only preference carrier |
| Profile `candidates` | never surfaced; must stay out of `inferred_preferences` |

### 4.2 Per-item contract

No shared provenance object exists. Missing today: `evidence_refs` per item (evidence is only
a flat bundle-level list), per-item `valid_from`/`valid_until`, per-item
`algorithm_version`/`producer`/`pipeline` versions, per-item `source` tag
(`explicit | inferred | feature_state | constraint`), and a `resolution` marker.

### 4.3 Budget, ranking and truncation

- Estimator is a private static method inside `ContextService`, has no `name`/`version`, is
  not injectable, and covers memory content only.
- No mandatory-first accounting metadata: `mandatory_items_exceed_budget` cannot be expressed.
- No per-section selected/omitted counts, no truncation reason.
- Ranking is hard-coded in `ContextService`; there is no versioned, independently testable policy.

### 4.4 Build metadata and replay

`ContextBundle` records `algorithm_version`, `full_text_index_version`,
`vector_index_version` and `query_hash`, but not: profile id/version, resolved `as_of`,
request digest (selectors, limits, budget, flags), estimator name/version, reranker version,
source watermark or a policy version. Replaying a bundle against a specific Profile version is
therefore impossible today; `generated_at` is the only time stamp and it is wall-clock.

### 4.5 Candidate handoff

There is no `ContextAnalysisInput` or `CandidateSet`. Callers must invent their own DTO, and
no public boundary states that Core never calls an LLM and never writes model output back.

### 4.6 Public surface

`public.py` exports only `ContextBundle`, `ContextRequest`, `ContextOperations`
(and `MemorySearchHit`/`ContextSource` via `domain/__init__.py`). Every new v0.4 type has to
be added additively; `tests/contract/test_public_api_freeze.py` and
`docs/openapi-0.3.0.json` are the compatibility gates.

## 5. Verification

```bash
uv run pytest tests/contract/test_v040_context_baseline.py \
  tests/unit/domain/test_context.py \
  tests/unit/application/test_context_service.py -q
```

18 baseline tests plus the existing v0.3 unit tests pass; the audit sink is asserted to carry
neither query text nor memory content.
