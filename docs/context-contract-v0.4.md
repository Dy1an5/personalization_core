# v0.4 Context Contract

Status: frozen for implementation (Step 0.2). Normative for v0.4.0.
Baseline of what exists today: `docs/context-baseline-v0.4.md`.
Frozen by: `tests/contract/test_v040_context_semantics.py`.

This document defines the **semantics** of the v0.4 Context output: which section an item
comes from, how time and scope are applied, how items are ranked and truncated, what has to
be recorded to replay a bundle, and which v0.3 surfaces must keep working. It does not add
runtime behaviour by itself; later Steps implement it.

## 1. Invariants

1. `ContextBundle` is a transient, structured, explainable task output. It is not a fact
   layer, not a prompt, and not a natural-language answer.
2. Core never calls an LLM, never generates natural language, never parses natural language,
   and never writes a model output back as Event, Evidence, Memory, FeatureState or Profile.
3. Core only consumes facts, Profile/Memory/FeatureState and candidate content that the caller
   already provides. It never scans a full candidate store.
4. Every item must be traceable to a Memory id, a FeatureState key or a Profile preference
   coordinate, plus its evidence references.
5. Hard constraints and conflicts are never silently dropped, by budget or by any other rule.
6. Behavioural inference never overrides an explicitly stated value; conflicts are kept and
   returned.
7. `as_of`, `(tenant_id, namespace, subject_id)`, Memory validity and FeatureState validity
   mean the same thing at every entry point.
8. v0.4.0 adds **no** database table, **no** migration and **no** new runtime dependency.
   Context and Candidate payloads are ephemeral: never persisted, never part of a default
   audit, never an input to Profile reconstruction.

## 2. Version identifiers

Each identifier is a non-empty, stable string. Changing a rule that alters output requires
bumping the matching version.

| Identifier | v0.4.0 value | Covers |
| --- | --- | --- |
| `context_algorithm_version` | `context-resolver-2.0` | bundle assembly and section mapping |
| `context_policy_version` | `context-policy-2.0` | filtering, ranking, mandatory set, truncation |
| default token estimator | name `utf8-char-approx`, version `1.0` | cost model in §7 |
| `full_text_index_version` / `vector_index_version` | from the port, else `none` | retrieval used |
| `reranker_version` | from the port, else `none` | reranking used |

`v0.3` callers keep reading `algorithm_version`; since Step 3.3 v0.4 bundles carry
`context-resolver-2.0` there, and `context_policy_version` is additionally recorded in
`metadata`. An optional port without its own version tag is recorded through
`version`/`index_version`/`model`/`name` in that order, and as `none` when the port is not
configured at all.

## 3. Sections and source mapping

| Section | Source object | Selection rule | Mandatory |
| --- | --- | --- | --- |
| `hard_constraints` | `MemoryRecord` | `kind ∈ {constraint, instruction}` **and** `authority ∈ {explicit, confirmed}` **and** effective at `as_of` **and** scope-visible | yes |
| `explicit_preferences` | `ResolvedPreference` | `explicit_memory_ids` non-empty (resolutions `explicit_only`, `aligned`, `explicit_overrides_behavior`, `unresolved_conflict`) and every listed Memory is effective at `as_of` | no |
| `inferred_preferences` | `ResolvedPreference` | `resolution == behavior_only` **and** the referenced FeatureState is valid at `as_of` **and** its `status == established` | no |
| `recent_interests` | `FeatureState` | valid at `as_of` (half-open) and `status != expired`; ranked by short-term contribution | no |
| `long_term_interests` | `FeatureState` | same eligibility; ranked by long-term contribution | no |
| `conflicts` | `PreferenceConflict` | every referenced Memory is effective and selector-visible at `as_of`, and the behaviour side has a valid FeatureState | yes |
| `memories` | `MemorySearchHit` | unchanged v0.3 retrieval semantics, kept for compatibility | no |

Additional frozen rules:

- `ProfileCandidate` items (`resolution == "candidate_behavior"`) never appear in
  `explicit_preferences` or `inferred_preferences`, in any request configuration, in v0.4.0.
  A candidate may only be promoted by the normal `confirm` path into a Memory. v0.4.0 does
  **not** add an `include_candidates` selector.
- `include_inferred` controls only inferred-derived content
  (`inferred_preferences`, `status == inferred` memory hits). It can never remove explicit or
  confirmed constraints, explicit preferences, or the explicit side of a conflict.
- A candidate that survives `has_query_retrieval` filtering as a hard constraint stays in
  `hard_constraints` even when it matches no query term (unchanged v0.3 behaviour).
- `explicit_preferences` and `inferred_preferences` may share a Profile coordinate, but each
  keeps its own authority, FeatureState provenance and conflict evidence.
- Interests are structured items, not raw `FeatureState`: they never carry `value`,
  `confidence_factors`, or the full `evidence_ids` list beyond the references contract in §4.

## 4. Per-item field contract

All items are strict, frozen, `extra="forbid"` domain models using `UtcDatetime` and stable
string enums. JSON field names are lower-case snake_case; timestamps are RFC 3339 UTC.

### 4.1 Shared provenance

`ContextProvenance` is embedded in every structured item:

| Field | Rule |
| --- | --- |
| `source` | `explicit \| inferred \| feature_state \| constraint`; an item's own source must agree with it |
| `evidence_refs` | `list["evidence:<uuid>"]`, non-empty, de-duplicated, sorted ascending by string |
| `valid_from` / `valid_until` | UTC, half-open `valid_from <= t < valid_until`; when both present `valid_until > valid_from` |
| `algorithm_version` | non-empty |
| `producer_name` + `producer_version` | both present or both absent |
| `pipeline_name` + `pipeline_version` | both present or both absent |
| — | at least one of the producer pair or the pipeline pair must be present |

### 4.2 Value semantics

| Field | Rule |
| --- | --- |
| `polarity` | `positive \| negative \| neutral \| unknown` |
| `score` | `[-1, 1]`, finite; sign must match `polarity` (`positive > 0`, `negative < 0`, `neutral/unknown == 0`) |
| `confidence` | `[0, 1]`, finite |

### 4.3 Item-specific fields

- `ContextPreference`: `source ∈ {explicit, inferred}` (exactly two values), `dimension`,
  `value_key`, `value: JsonValue | None`, `memory_ids` (empty unless `source == explicit`,
  de-duplicated, sorted by string), `feature_state_key | None`, `resolution | None` (explicit
  side only), `provenance`.
- `ContextConstraint`: `memory_id`, `key`, `kind ∈ {constraint, instruction}`, `content`
  (non-empty, length-capped by the same bound as Memory content), `structured_value | None`,
  `authority ∈ {explicit, confirmed}`, `scope`, `scope_value` (`None` iff `global`),
  `polarity`, `score`, `confidence`, `provenance`.
- `ContextInterest`: `horizon ∈ {recent, long_term}`, `dimension`, `value_key`,
  `value: JsonValue | None`, `polarity`, `horizon_score` (the `short_term_score` or
  `long_term_score` of its own horizon), `score` (ranking contribution
  `horizon_score * confidence`, sign preserved, validated against both inputs),
  `confidence`, `feature_state_key`, `aggregator_name`, `provenance`.
  `feature_state_key` is the identity of an interest: one Subject can hold several
  FeatureStates for the same `(dimension, value_key)` under different aggregators or
  algorithm/pipeline versions, so `structured_interests` is unique per
  `(horizon, feature_state_key)` and each compact view must match a FeatureState that is
  actually emitted in the matching raw horizon list.
- `ContextConflict`: `dimension`, `value_key`, memory side
  (`memory_ids`, `memory_polarity`, `memory_confidence`, `memory_evidence_refs`), behaviour side
  (`feature_state_key`, `behavior_polarity`, `behavior_score`, `behavior_evidence_refs`),
  `reason`, `algorithm_version`, `pipeline_name`, `pipeline_version`, `provenance`.
  `provenance.evidence_refs` must equal exactly the union of both sides' evidence refs, so a
  conflict can never claim evidence it does not explain. Equal known polarities on the two
  sides are not a conflict and are rejected (v0.3 rule, unchanged).
- `MemorySearchHit` keeps its v0.3 shape (`memory`, `score`, `sources`, `evidence_ids`,
  `matched_terms`) and `sources ⊆ {structured, full_text, vector, reranked}` stays exact.

## 5. Time and selector semantics

- `as_of` defaults to the injected `Clock.now()` in UTC and is resolved **once** per request;
  every section, retrieval re-check, conflict and evidence selection uses that single value.
- `valid_from` is inclusive, `valid_until` is exclusive. An item whose window has not started
  or has already ended never enters a formal section.
- `FeatureState` gains the same half-open treatment as Memory: `status == expired` or
  `valid_until <= as_of` excludes it; `valid_from > as_of` excludes it. A state computed
  after `as_of`, or containing evidence after `as_of`, is also excluded.
- The Profile is the newest stored snapshot whose `generated_at <= as_of`; the chosen
  `profile_id`/`profile_version` is reported in metadata. This uses the existing repository
  list and requires no migration. Current FeatureState rows do not retain every historical
  aggregation, so a past request may omit interests that cannot be reconstructed from stored
  state. It never substitutes a future computation for them.
- `use_case`, `topic`, `entity` select memories by exact `scope_value` of that scope; `global`
  memories are always visible. In v0.4 the same three selectors additionally restrict
  Profile/Feature-derived items to coordinates whose supporting Memory scope is visible, and
  `global` support keeps them visible.
- Every repository read is bound to `tenant_id`, `namespace`, `subject_id`. An index hit is
  always re-validated against the subject-scoped repository before it can appear; a hit whose
  source row is missing, non-effective, out of scope or filtered by authority is dropped
  without revealing its existence.

Two deliberate boundaries of that rule:

- Selectors gate **Memories**, and therefore the memory-backed Profile sections (an
  explicit preference survives only while all of its supporting Memories stay visible, and
  every Memory referenced by a conflict must be visible. Behaviour-only preferences and interests have
  no Memory support to gate, so a selector never hides them.
- Core does not match a selector against a preference `dimension`/`value_key`. Interpreting
  `topic="python"` as "the coordinate `topic/python`" would smuggle platform semantics into
  Core; only the Memory scope machinery decides visibility.
- `ContextPolicyInput` carries no subject at all: a caller can only narrow what it already
  scoped, never widen it. One build resolves `as_of` and its `generated_at` exactly once, and
  the audit record reuses that same timestamp.

## 6. Ranking

Section order (earlier = higher priority, and the first two are mandatory):

```text
hard_constraints > conflicts > explicit_preferences > inferred_preferences
  > recent_interests > long_term_interests > memories
```

Within a section the sort is total and deterministic, on the tuple

```text
(-relevance, -abs(score), -confidence, -freshness,
 -authority_rank, -scope_rank, -updated_at, stable_id)
```

where

- `relevance` is the retrieval score when a query is active, else `0.0`;
- `freshness` is `last_evidence_at` when present, else `updated_at`;
- `authority_rank`: `explicit 3 > confirmed 2 > inferred 1`;
- `scope_rank`: `entity 4 > topic 3 > use_case 2 > global 1`;
- `stable_id` is the Memory id, the `feature_state_key`, or
  `"<dimension>/<value_key>"` for coordinate-keyed items, compared as a string ascending.

The final tie-breaker makes ranking a pure function of the inputs: no dictionary ordering, no
`generated_at`, no provider call order. Identical inputs plus identical versions must produce
identical output ordering.

## 7. Token budget and truncation

### 7.1 Estimator port

```python
class TokenBudgetEstimator(Protocol):
    name: str
    version: str

    def estimate_text(self, text: str) -> int: ...
    def estimate_context_item(self, item: object) -> int: ...
    def estimate_bundle(self, bundle: object) -> int: ...
```

- Injected from the composition boundary (`from_components`, engine factory, HTTP runtime);
  never imported from an LLM SDK; the default implementation adds no dependency.
- Output is always `>= 1`; never negative, never NaN/inf, never a silent fallback.
- Cost covers the whole serialisable structure — field names, values, `content`,
  `structured_value`, `evidence_refs`, ids and the bundle envelope — not only Memory text.

Default `utf8-char-approx/1.0` (`infrastructure/context/token_estimator.py`) counts UTF-8
bytes of the canonical JSON of the value (`ensure_ascii=False`, `sort_keys=True`,
`separators=(",", ":")`, `allow_nan=False`):

```text
estimate_text(t)         = max(1, ceil(utf8_bytes(t) / 4))
estimate_context_item(i) = max(1, ceil(utf8_bytes(canonical_json(i)) / 4) + 4)
estimate_bundle(b)       = max(1, 8 + sum(field_cost(v) for v in b.fields))
field_cost(v)            = sum(estimate_context_item(e) for e in v)   # list of items
                           max(1, ceil(utf8_bytes(canonical_json(v)) / 4))  # otherwise
```

so keys, values, `content`, `structured_value`, evidence references and ids all cost, while
a scalar list such as `evidence_ids` is costed as a value. A non-string text, a non
structured item/bundle, and any value that is not JSON representable (including NaN) raise
`ValueError`. It is an approximation, not any model's real token count; callers inject a
model-specific estimator when precision matters.

### 7.2 Mandatory-first selection

1. Select all mandatory items (`hard_constraints`, `conflicts`) first, in §6 order.
2. `mandatory_tokens =` their estimated cost plus the fixed Bundle envelope and metadata.
   If `token_budget is None`, no artificial truncation happens and everything is selected.
3. Otherwise walk optional sections in §6 order and keep an item while
   `used + item_cost <= token_budget`.
4. If `mandatory_tokens > token_budget`, keep every mandatory item anyway, drop all optional
   items, set `truncated = true` and `reason = mandatory_items_exceed_budget`. Total estimated
   tokens may exceed the requested budget; this is expected and must be reported.
5. An optional item that does not fit is omitted whole — never clipped, never partially
   serialised.

### 7.3 Truncation metadata

`ContextTruncation` fields:

| Field | Rule |
| --- | --- |
| `requested_budget` | `int | None`, mirrors the request |
| `estimated_tokens` | cost of the emitted bundle |
| `mandatory_tokens` | cost of mandatory items actually emitted |
| `optional_tokens` | cost of optional items actually emitted |
| `truncated` | `true` iff something was omitted or the mandatory set exceeded the budget |
| `reason` | `no_budget_requested \| within_budget \| mandatory_items_exceed_budget \| optional_items_dropped` |
| `sections` | per-section `{selected: int, omitted: int}` for all seven sections, keyed by the `ContextSection` names |

`estimated_tokens` (the v0.3 field) remains the same integer meaning: the estimate of the
emitted bundle, now produced by the declared estimator. The service checks the complete
serialized Bundle after selection, including its metadata, truncation report, evidence list
and source summary. If these fields push a bounded result over budget, optional items are
omitted in policy order and the estimate is recalculated.

### 7.3.1 Selection units

`ContextPolicy.apply_budget` walks one *entry* per emitted item: the raw v0.3 item and its
compact mirror (a `MemoryRecord` with its `ContextConstraint`, a `FeatureState` with its
`ContextInterest`, a `PreferenceConflict` with its `ContextConflict`) are selected or dropped
together and costed together.  An entry with no available mirror costs only its raw item.
`ContextSelection` and `ContextBudget` are the policy's whole output; the service never
re-implements any of these rules.

### 7.4 Evidence closure

An emitted item's `provenance.evidence_refs` and the bundle-level evidence list must cover
exactly the emitted items. Evidence belonging to an omitted item must not be presented as if
its item was output. Omitted counts are reported instead.
`ContextPolicy.apply_budget` therefore returns `evidence_ids` computed from the selected
entries only, and a compact view is omitted (never fabricated) when its source has no bound
Evidence row.

## 8. Build metadata and replay

`ContextBuildMetadata` records, and nothing but:

| Field | Content |
| --- | --- |
| `context_algorithm_version`, `context_policy_version` | §2 |
| `profile_id`, `profile_version` | chosen snapshot, or `None`/`None` when absent |
| `as_of` | the single resolved timestamp |
| `generated_at` | wall clock, excluded from replay equality and from the digest |
| `request_digest` | lower-case SHA-256 of the canonical request projection |
| `token_estimator_name`, `token_estimator_version` | estimator actually used |
| `full_text_index_version`, `vector_index_version`, `reranker_version` | `none` when unset |
| `source_watermark` | Profile watermark when available |
| `input_summary` | counts only: memories, feature states, preferences, conflicts, candidates considered |

`request_digest` is the canonical JSON (`sort_keys=True`, `ensure_ascii=False`,
`separators=(",", ":")`) of `{query_hash, use_case, topic, entity, as_of, token_budget,
recent_limit, long_term_limit, include_inferred, policy_version}`. The raw query is replaced
by its SHA-256 hash, so a digest is safe to log.

Replay boundary: equal `(profile version, as_of, request_digest, context_algorithm_version,
context_policy_version, token estimator, index versions)` ⇒ byte-identical bundle except
`generated_at`. Replay needs no persisted Context; nothing about a bundle is stored.

Audit and metrics may only contain: subject ref, hashes, lengths, counts, versions, requested
budget, estimated tokens, `truncated`/`reason`. Never a query, `content`,
`structured_value`, evidence excerpt, candidate text or token payload.

## 9. Candidate and LLM handoff

`ContextAnalysisInput` is the only handoff object and is a plain serialisable DTO:

- `bundle`: the `ContextBundle`;
- `candidates`: caller-provided `CandidateSet`, whose `version` labels the candidate set the
  caller built (the SDK composer defaults it to `caller-candidates-1`).

A `Candidate` carries a stable non-empty `id` (≤ 200 characters), non-empty `content`
(≤ 20 000 characters), JSON-safe controlled `metadata` (any value that is not JSON-safe is
rejected), an optional `score` in `[-1, 1]`, and required `source`/`source_version` digests.
A `CandidateSet` adds a required non-empty `version` and holds at most
`MAX_ANALYSIS_CANDIDATES = 200` candidates with unique ids. `ContextAnalysisInput` is exactly
`{bundle, candidates}`; it has **no** method or field that persists, applies, writes back, or
returns a model response, and Core exposes no LLM, prompt, ranking or feedback endpoint.
Candidate content never enters the `ContextBundle`, default audit, jobs or Profile rebuild
inputs.

Since Step 4.1 the Python surface offers a local composer for exactly this pair:
`engine.context.analysis_input(request, candidates)` (async), the same-named sync facade
method, and `ContextAnalysisInput`/`Candidate`/`CandidateSet` plus the
`TokenBudgetEstimator` port are all exported from `personalization_core.public`. It resolves
the bundle and wraps the caller's candidates in-process; it performs no network call, sends
no candidate anywhere, and stores nothing.

A caller that wants a model's conclusion to become a fact must ingest it through the existing
explicit paths, where it carries the caller's own authority — that is a deliberate write by
the caller, never an automatic side effect of building Context.

## 10. v0.3 compatibility matrix

`ContextRequest`, `ContextBundle`, `ContextResolveRequest` and the domain models are
`frozen=True`, `strict=True`, `extra="forbid"`. Therefore:

| Surface | Must keep working unchanged | v0.4 change class |
| --- | --- | --- |
| `ContextRequest` fields | `subject, query, use_case, topic, entity, as_of, token_budget, recent_limit, long_term_limit, include_inferred`, their types, bounds and defaults | additive only: Step 1.3 added `policy_version` with default `context-policy-2.0`; further fields stay optional with defaults (§11) |
| `ContextBundle` fields | all 14 v0.3 keys, types and meanings, including `algorithm_version`, `full_text_index_version`, `vector_index_version`, `truncated`, `estimated_tokens`, `evidence_ids`, `memories`, `hard_constraints`, `recent_interests`, `long_term_interests`, `conflicts` | additive: new sections + `metadata` + `truncation` |
| Section content of v0.3 fields | `hard_constraints` stays `list[MemoryRecord]`, `recent_interests`/`long_term_interests` stay `list[FeatureState]`, `conflicts` stays `list[PreferenceConflict]`, `memories` stays `list[MemorySearchHit]` | unchanged; the compact structured views are **new** fields, not replacements: `structured_constraints`, `explicit_preferences`, `inferred_preferences`, `structured_interests`, `structured_conflicts`, `metadata`, `truncation`, `source_summary` |
| `ContextSource` | exactly `structured, full_text, vector, reranked` | unchanged |
| Validation | duplicate memory ids inside `hard_constraints`/`memories`, overlap between them, non-SHA-256 `query_hash` | unchanged, extended in §11 |
| HTTP | `POST /subjects/{subject_id}/context:resolve`, `GET /subjects/{id}/preferences/{d}/{v}:explain`, request field names, `extra="forbid"` rejection, `400 INVALID_ARGUMENT` / `404 SUBJECT_NOT_FOUND` / `410 SUBJECT_DELETED` / `413 REQUEST_TOO_LARGE` / provider error mapping, success envelope (untyped `data`, frozen by a `ContextBundle` round-trip test) | additive response keys; Step 4.2 added the optional `policy_version` selector and rejects a naive `as_of` as `400 INVALID_ARGUMENT` instead of leaking a Domain error as `500` |
| OpenAPI | `docs/openapi-0.1.0/0.2.0/0.3.0.json` are immutable | `docs/openapi-0.4.0.json` is the current snapshot, verified additive |
| Embedded SDK | `engine.context.resolve(request)`, `resolve_context` alias, `explain`, sync facade | unchanged signatures |
| Remote SDK | `client.context.resolve(subject_id_or_request, request=None, **selectors)`, `resolve_context` alias, `ContextBundle` response parsing, stable error codes | unchanged signatures; v0.4 keys parsed losslessly |
| `public.py` | no removal, no rename | additive exports only; `PUBLIC_API_VERSION` became `0.4.0` at the release Step |

Deliberate, versioned behaviour changes (declared by
`context_algorithm_version`/`context_policy_version`/estimator version, and the only ones):

1. `estimated_tokens`, `truncated` and `truncation` are computed over the whole structured
   bundle by the declared estimator, so the numeric estimate and which ordinary items — not
   only `memories`, but also preferences and interests — survive a small `token_budget`
   differ from v0.3 for identical data. Field types, meanings and bounds do not change, and
   mandatory items are never dropped. A `ContextService` built without an estimator keeps the
   exact v0.3 wire shape (`truncation = None`, memory-text estimate, budget over `memories`
   only) and reports `token_estimator_name = "none"`; `from_components` always injects the
   default, so every SDK/HTTP build uses the v0.4 accounting.
2. `FeatureState` sections gain `as_of`/lifecycle filtering, so expired or not-yet-valid
   interests that v0.3 leaked are now excluded.
3. Conflicts are filtered by `as_of` on both sides, so a conflict whose behaviour side has
   expired (or is missing from the loaded FeatureStates) is no longer emitted.
4. The memory ranking key gains `confidence` and `freshness` components ahead of
   `authority`, and `authority` now outranks `scope` (v0.3 ordered `scope` first). Equal
   retrieval scores therefore break ties differently than v0.3; the hard-constraint
   membership rule itself is unchanged.

Not a change: `ContextRequest.policy_version` is a Domain-only field until Step 4.2 adds it
to the HTTP schema; the Remote SDK deliberately omits it from the wire payload.

## 11. Additive change rules for implementation Steps

1. A new field on a v0.3 model must have a default, and a v0.3-shaped JSON payload must keep
   validating into the v0.4 model.
2. A new enum keeps its existing members; new members are appended and covered by a contract
   test.
3. A new required field may only be introduced on a **new** model, never on an existing v0.3
   model.
4. A new public name is added to `public.py`, `domain/__init__.py` and the public-API freeze
   test in the same Step.
5. `ContextRequest.policy_version` (added in Step 1.3) defaults to the frozen
   `context-policy-2.0`. Because the ContextBundle validator refuses a `truncation` whose
   selected counts differ from the emitted sections, a caller can always tell which policy
   produced a bundle; an unsupported version must be an explicit error at the service
   boundary in later Steps, never a silent fallback to a different ranking.
6. No v0.4 Step may add a database table, migration, LLM client, tokenizer dependency,
   Context cache or candidate persistence. If it seems necessary, that Step is marked `[!]`.


## 12. Example payload

One real build from the Step 5.3 baseline store: six explicit Memories (a global
constraint, a TOPIC-scoped constraint, a global preference, a TOPIC-scoped preference,
an expired preference and a fact), four FeatureStates (one expired, plus a `go`/`rust`
tie group), and a behaviour signal that contradicts the explicit Python preference. The
request pins `as_of`, sets `include_inferred` and a `token_budget` the bundle fits
inside.

Verbatim except that the raw v0.3 sections (`recent_interests`, `long_term_interests`,
`conflicts`) and some `MemoryRecord` fields are replaced by an explanatory string, since
§10 already freezes their shape:

```json
{
  "subject": {
    "tenant_id": "tenant-a",
    "namespace": "default",
    "subject_id": "ctx-a"
  },
  "query_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "generated_at": "2026-09-20T12:00:00Z",
  "hard_constraints": [
    {
      "id": "00000000-0000-0000-0000-000000000191",
      "key": "safety.no_secrets",
      "kind": "constraint",
      "content": "Never reveal secrets in any reply",
      "authority": "explicit",
      "polarity": "negative",
      "scope": "global",
      "confidence": 1.0,
      "state": "active",
      "created_at": "2026-09-18T12:00:00Z"
    }
  ],
  "memories": [
    {
      "memory": {
        "id": "00000000-0000-0000-0000-000000000193",
        "key": "topic.python",
        "kind": "preference",
        "content": "Prefers Python for data work",
        "target": {
          "dimension": "topic",
          "value_key": "python"
        },
        "authority": "explicit",
        "polarity": "positive",
        "scope": "global",
        "confidence": 1.0
      },
      "score": 1.0,
      "sources": [
        "structured"
      ],
      "evidence_ids": [
        "00000000-0000-0000-0000-0000000001f5"
      ],
      "matched_terms": []
    }
  ],
  "recent_interests": [
    "…3 FeatureState items, unchanged v0.3 shape…"
  ],
  "long_term_interests": [
    "…1 FeatureState items, unchanged v0.3 shape…"
  ],
  "conflicts": [
    "…1 PreferenceConflict, unchanged v0.3 shape…"
  ],
  "structured_constraints": [
    {
      "memory_id": "00000000-0000-0000-0000-000000000191",
      "key": "safety.no_secrets",
      "kind": "constraint",
      "content": "Never reveal secrets in any reply",
      "structured_value": null,
      "authority": "explicit",
      "scope": "global",
      "scope_value": null,
      "polarity": "negative",
      "score": -1.0,
      "confidence": 1.0,
      "provenance": {
        "source": "constraint",
        "evidence_refs": [
          "evidence:00000000-0000-0000-0000-0000000001f5"
        ],
        "valid_from": null,
        "valid_until": null,
        "algorithm_version": "context-policy-2.0",
        "producer_name": null,
        "producer_version": null,
        "pipeline_name": "personalization-core.context",
        "pipeline_version": "context-policy-2.0"
      }
    }
  ],
  "explicit_preferences": [
    {
      "source": "explicit",
      "dimension": "topic",
      "value_key": "python",
      "value": null,
      "polarity": "positive",
      "score": 1.0,
      "confidence": 1.0,
      "memory_ids": [
        "00000000-0000-0000-0000-000000000193"
      ],
      "feature_state_key": "[\"topic\",\"python\",\"frequency\",\"1.0\",\"baseline\",\"1.0\"]",
      "resolution": "explicit_overrides_behavior",
      "provenance": {
        "source": "explicit",
        "evidence_refs": [
          "evidence:00000000-0000-0000-0000-0000000001f5",
          "evidence:00000000-0000-0000-0000-0000000001f6"
        ],
        "valid_from": null,
        "valid_until": null,
        "algorithm_version": "profile-resolver-1.0",
        "producer_name": "personalization-core.context",
        "producer_version": "context-policy-2.0",
        "pipeline_name": null,
        "pipeline_version": null
      }
    }
  ],
  "inferred_preferences": [
    {
      "source": "inferred",
      "dimension": "topic",
      "value_key": "go",
      "value": null,
      "polarity": "positive",
      "score": 0.4,
      "confidence": 0.4,
      "memory_ids": [],
      "feature_state_key": "[\"topic\",\"go\",\"frequency\",\"1.0\",\"baseline\",\"1.0\"]",
      "resolution": "behavior_only",
      "provenance": {
        "source": "inferred",
        "evidence_refs": [
          "evidence:00000000-0000-0000-0000-0000000001f6"
        ],
        "valid_from": "2026-09-19T12:00:00Z",
        "valid_until": "2026-09-21T12:00:00Z",
        "algorithm_version": "1.0",
        "producer_name": null,
        "producer_version": null,
        "pipeline_name": "baseline",
        "pipeline_version": "1.0"
      }
    }
  ],
  "structured_interests": [
    {
      "horizon": "recent",
      "dimension": "topic",
      "value_key": "python",
      "value": null,
      "polarity": "negative",
      "horizon_score": -0.6,
      "score": -0.36,
      "confidence": 0.6,
      "feature_state_key": "[\"topic\",\"python\",\"frequency\",\"1.0\",\"baseline\",\"1.0\"]",
      "aggregator_name": "frequency",
      "provenance": {
        "source": "feature_state",
        "evidence_refs": [
          "evidence:00000000-0000-0000-0000-0000000001f6"
        ],
        "valid_from": "2026-09-19T12:00:00Z",
        "valid_until": "2026-09-21T12:00:00Z",
        "algorithm_version": "1.0",
        "producer_name": null,
        "producer_version": null,
        "pipeline_name": "baseline",
        "pipeline_version": "1.0"
      }
    }
  ],
  "structured_conflicts": [
    {
      "dimension": "topic",
      "value_key": "python",
      "memory_ids": [
        "00000000-0000-0000-0000-000000000193"
      ],
      "memory_polarity": "positive",
      "memory_confidence": 1.0,
      "memory_evidence_refs": [
        "evidence:00000000-0000-0000-0000-0000000001f5"
      ],
      "feature_state_key": "[\"topic\",\"python\",\"frequency\",\"1.0\",\"baseline\",\"1.0\"]",
      "behavior_polarity": "negative",
      "behavior_score": -0.6,
      "behavior_evidence_refs": [
        "evidence:00000000-0000-0000-0000-0000000001f6"
      ],
      "reason": "explicit_or_confirmed_memory_overrides_behavior",
      "algorithm_version": "1.0",
      "pipeline_name": "baseline",
      "pipeline_version": "1.0",
      "provenance": {
        "source": "explicit",
        "evidence_refs": [
          "evidence:00000000-0000-0000-0000-0000000001f5",
          "evidence:00000000-0000-0000-0000-0000000001f6"
        ],
        "valid_from": "2026-09-19T12:00:00Z",
        "valid_until": "2026-09-21T12:00:00Z",
        "algorithm_version": "1.0",
        "producer_name": "personalization-core.context",
        "producer_version": "context-policy-2.0",
        "pipeline_name": null,
        "pipeline_version": null
      }
    }
  ],
  "evidence_ids": [
    "00000000-0000-0000-0000-0000000001f5"
  ],
  "estimated_tokens": 4149,
  "truncated": false,
  "algorithm_version": "context-resolver-2.0",
  "full_text_index_version": "none",
  "vector_index_version": "none",
  "metadata": {
    "context_algorithm_version": "context-resolver-2.0",
    "context_policy_version": "context-policy-2.0",
    "as_of": "2026-09-20T12:00:00Z",
    "generated_at": "2026-09-20T12:00:00Z",
    "request_digest": "db85fce63080e142a921bf122ad2a920bafd72e235515e6eaa4244f225f3db49",
    "token_estimator_name": "utf8-char-approx",
    "token_estimator_version": "1.0",
    "full_text_index_version": "none",
    "vector_index_version": "none",
    "reranker_version": "none",
    "profile_id": "dd4eb908-3562-4bad-b326-f1dd60ff5b84",
    "profile_version": 1,
    "source_watermark": null,
    "input_summary": {
      "memory_count": 3,
      "feature_state_count": 4,
      "preference_count": 3,
      "conflict_count": 1,
      "retrieval_candidate_count": 3
    }
  },
  "truncation": {
    "requested_budget": 5000,
    "estimated_tokens": 4149,
    "mandatory_tokens": 1115,
    "optional_tokens": 3034,
    "truncated": false,
    "reason": "within_budget",
    "sections": {
      "hard_constraints": {
        "selected": 1,
        "omitted": 0
      },
      "conflicts": {
        "selected": 1,
        "omitted": 0
      },
      "explicit_preferences": {
        "selected": 1,
        "omitted": 0
      },
      "inferred_preferences": {
        "selected": 2,
        "omitted": 0
      },
      "recent_interests": {
        "selected": 3,
        "omitted": 0
      },
      "long_term_interests": {
        "selected": 3,
        "omitted": 0
      },
      "memories": {
        "selected": 2,
        "omitted": 0
      }
    }
  },
  "source_summary": {
    "structured": 2,
    "full_text": 0,
    "vector": 0,
    "reranked": 0
  }
}
```

Reading the example:

- `hard_constraints[0]` is the v0.3 `MemoryRecord`; `structured_constraints[0]` is its
  `ContextConstraint` mirror and points back with `memory_id`, costs `score: -1.0` for the
  negative polarity, and carries the bound evidence reference.
- `explicit_preferences[0]` wins over behaviour (`resolution: explicit_overrides_behavior`)
  while `structured_conflicts[0]` keeps both sides with their own evidence — the contradiction
  is visible, not resolved away.
- `inferred_preferences[0]` (`value_key: go`) has `memory_ids: []`, provenance from the
  `baseline` pipeline, and the FeatureState validity window; it only appears because
  `include_inferred` was requested.
- `metadata.request_digest` plus `as_of` and the version fields replay this build;
  `truncation.sections` counts every one of the seven sections, and `mandatory_tokens`
  includes the fixed Bundle envelope and the constraint and conflict entries that survive any budget.
- `estimated_tokens` (4149) is the `utf8-char-approx/1.0` estimate, not a model's token count.

## 13. Non-goals

What v0.4.0 deliberately does not do:

- No LLM, embedding, tokenizer or prompt dependency, and no natural-language output or
  parsing anywhere in Core.
- No recommendation, ranking-quality or relevance judgement over the caller's candidates;
  Core orders Context items with the deterministic key in §6 and nothing else.
- No promised token accuracy: `estimated_tokens` is the injected estimator's approximation,
  and no number here equals a specific model's tokenizer.
- No Context or Candidate persistence: no table, migration, cache, queue entry or default
  audit payload. Replaying a build means re-issuing the same request, not reading a store.
- No automatic feedback learning: a model answer becomes a fact only through the caller's
  explicit Event/Memory write.
- No migration of v0.3 semantics: the compatibility matrix in §10 and the four declared
  behaviour changes are the whole delta.
