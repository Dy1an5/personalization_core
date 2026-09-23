# v0.5 Feedback, Trace, Replay & Evaluation Contract

Status: implemented in v0.5.0 (Phases 1–5); still normative for the field contract.
Baseline of what exists today: `work_docs/plan/v0.5-baseline-audit.md`.
Usage guides for the shipped behaviour: `replay-and-observability-v0.5.md` (feedback +
trace + replay + low-confidence) and `evaluation-v0.5.md` (offline / provider / online).
This document turns the principles in `work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md` §2 and §6
into concrete Event fields, size limits and compatibility rules. When a later Step found this
contract impossible without a new table, migration or a public Event-schema change, it was
required to mark `[!]` and stop; no such deviation was needed — all of it shipped Event-only.

## 1. Invariants

1. Feedback and observability traces are **facts stored only as append-only Events**. No
   dedicated trace/feedback table, no new migration, no change to the existing `Event`/
   `EventCreate` public field set. All payload structure lives in `Event.properties` (a
   `JSONType` column) plus the first-class `Event.schema_version` and `Event.event_type`.
2. Scope is always `(tenant_id, namespace, subject_id)` and is **injected by the
   authenticated service layer**, never taken from a payload. A feedback/trace payload must
   not carry its own tenant/namespace/subject id.
3. Feedback and trace Events **never overwrite derived state** on write. A behavioural or
   aggregate signal (accept/reject/skip/shown) is not an explicit user statement and cannot
   override one; only an explicitly confirmed structured correction may, via Step 1.6.
4. **No bodies, ever.** No candidate text, no raw prompt, no raw provider response, no
   natural-language answer, and no evidence excerpt is stored in Event properties, in replay
   reports, in evaluation datasets/reports, or in audit metadata. Only ids, controlled
   enums, counts, and canonical digests are persisted.
5. Every derived result and every trace records the algorithm/pipeline/policy version and
   evidence references it was produced with, so a later replay can reconstruct or explain why
   it cannot.
6. Replay is **non-destructive by default**: dry-run must leave every persisted derived row
   byte-identical. Any commit-mode rebuild is an explicit opt-in and reuses the existing
   rebuild write semantics unchanged.
7. The three evaluation modes (offline replay, provider comparison, online feedback) are
   reported **separately** and never merged into one score; a single offline value is never
   presented as an online-effect proxy.
8. Low confidence produces **advisory, pure-data recommendations**; Core never calls a
   provider, never requests confirmation itself, and confidence never bypasses an evidence /
   scope / explicit-conflict gate.
9. v0.5.0 adds **no** runtime dependency, **no** database table and **no** migration.

## 2. Event type & schema-version identifiers

`event_type` and `schema_version` are non-empty strings with a hard **column limit of 100
characters each** (see baseline §1.4); the strings below are well inside it. `event_type` is
the routing/stream key; `schema_version` labels the payload shape inside `properties` and is
validated by the payload DTO (extra=forbid), not by `Event` itself.

| Purpose | `event_type` | `schema_version` | Payload model (Step) |
| --- | --- | --- | --- |
| User feedback fact | `feedback.recorded` | `feedback-1.0` | `FeedbackEventPayload` (1.1) |
| Context usage trace | `trace.context_usage` | `context-usage-trace-1.0` | `ContextUsageTrace` (1.3) |
| Provider execution trace | `trace.provider_execution` | `provider-execution-trace-1.0` | `ProviderExecutionTrace` (1.3) |

Rules:

- The payload model owns the whitelist: it is a strict Pydantic model with
  `extra="forbid"` whose `model_dump` becomes `Event.properties`. An unknown key in the
  payload is rejected at the DTO boundary before any Event is built.
- `schema_version` is **not** in `EventFilter` today, so payloads are read by fetching the
  matching `event_type` and validating each row's `schema_version` in the application layer.
- New `event_type` values require no registration: the pipeline stores any type and only
  derives Features when an extractor declares it. Feedback and trace types are
  intentionally **not** wired to any Feature extractor, so ingesting them does not by itself
  change Feature/Profile/Context.

## 3. Idempotency & correlation

Idempotency identity stays `subject + source + idempotency_key`, backed by the existing DB
`UniqueConstraint`, with outcomes `CREATED / REPLAYED / CONFLICT` (`classify_idempotency`
digests the normalized content, which includes `properties`).

- **Caller supplies `idempotency_key`** (≤200 chars). Recommended value is the caller's own
  stable feedback/decision id.
- If the caller has none, `FeedbackService` derives a canonical key from
  `sha256(feedback_kind | trace_id?/decision_id? | target_type:target_id? | occurred_at)` —
  deliberately **excluding** free-form `metadata` and mutable counters, so a cosmetic retry
  dedupes but a genuinely different statement does not.
- Same key + byte-identical canonical payload → `REPLAYED` (existing event returned, no
  write). Same key + different content → `CONFLICT` (`IdempotencyConflictError`). Different
  scope with same key → `DIFFERENT_SCOPE` → rejected as `InvalidArgumentError`.
- `source` (≤100) names the ingesting channel, e.g. `app-ui`, `api`, `sdk`; it is scope
  metadata, not feedback content.
- **`trace_id`**: a UUIDv4 string (≤36) **owned by the caller** — it generates one when it
  builds a Context and threads it through the `ContextUsageTrace`, the downstream
  `ProviderExecutionTrace.context_trace_id`, and any `FeedbackEventPayload.trace_id`. In
  v0.5.0 Core does **not** mint or return a `trace_id` on `ContextBuildMetadata`; it stays a
  caller correlation id so no state write is needed to make a build traceable. A
  `ContextUsageTrace` carries the `trace_id` it describes; a `ProviderExecutionTrace` carries its
  own `trace_id` plus `context_trace_id`; `FeedbackEventPayload` may carry `trace_id` and/or
  `decision_id`. Any `trace_id`/`decision_id` a feedback references MUST resolve to an Event
  within the **same** subject scope, else the reference is rejected without revealing whether the
  target exists elsewhere (Step 1.2).

## 4. Feedback payload (`feedback-1.0`)

`FeedbackKind` (enum, exhaustive): `shown | accepted | rejected | skipped | modified |
corrected`.

Fields on `FeedbackEventPayload` (all in `Event.properties` unless noted):

| Field | Type / bound | Notes |
| --- | --- | --- |
| `schema_version` | `feedback-1.0` | mirrored into `Event.schema_version` |
| `feedback_kind` | one of the six enum values | required |
| `trace_id` | uuid string ≤36 or null | must be same-subject if present |
| `decision_id` | ≤100 or null | caller's decision/candidate id |
| `target_type` | ≤100 or null | e.g. `item`, `memory_slot` |
| `target_id` | ≤200 or null | stable id; `target_type`+`target_id` co-occur |
| `occurred_at` | tz-aware UTC (→ `Event.occurred_at`) | when the feedback happened |
| `change` | object or null | only for `modified`/`corrected`; see below |
| `metadata` | allowlisted map, see §6 | optional controlled signals |

`change` (present only for `modified`/`corrected`, absent otherwise) is a **structured,
user-confirmed** edit and never free text:

| Field | Bound | Meaning |
| --- | --- | --- |
| `slot_dimension` | ≤100 | FeatureState/Memory dimension coordinate |
| `slot_value_key` | ≤200 | coordinate key within the dimension |
| `assertion` | one of `set \| clear \| affirm \| negate` | what the user confirmed |
| `value` | primitive (str ≤512 / int / float / bool / null) | structured value, not prose |
| `polarity` | `positive \| negative \| unknown` | preference direction |

Rules on feedback semantics:

- `shown` is a display fact; an anonymous aggregate exposure may count toward online
  statistics but **never** becomes a preference signal on its own.
- `accepted`/`rejected`/`skipped` are aggregate behavioural signals only. They do **not**
  create explicit Memory, do not change a Profile, and are never a `negative label` by
  themselves — "no feedback" stays distinct from "rejected".
- `modified`/`corrected` are the only kinds that may project into an explicit Memory, and
  only when Step 1.6 confirms a structured `change`. Free text is never parsed into a fact.
- The payload model rejects unknown fields, unknown `schema_version`, non-finite numbers,
  empty required strings, and any `change` on a kind that must not carry it.

## 5. Trace payloads

Both trace payloads share the same privacy shape: ids, controlled enums, counts, timestamps,
and canonical digests — never bodies.

### 5.1 `ContextUsageTrace` (`context-usage-trace-1.0`)

| Field | Bound | Meaning |
| --- | --- | --- |
| `trace_id` | uuid ≤36 | required |
| `context_algorithm_version` | ≤100 | e.g. `context-resolver-2.0` |
| `context_policy_version` | ≤100 | e.g. `context-policy-2.0` |
| `as_of` | tz-aware UTC | time point the bundle was resolved at |
| `memory_ids` | list, ≤100 items, each ≤36 | selected Memory ids |
| `feature_state_keys` | list, ≤100 items, each ≤200 | selected FeatureState keys |
| `evidence_ids` | list, ≤100 items, each ≤36 | referenced Evidence ids |
| `section_counts` | map<enum, int≥0> ≤10 keys | per-section counts, no items |
| `bundle_digest` | 64 hex | canonical content digest of the structure |
| `occurred_at` | tz-aware UTC (→ Event) | when the bundle was built |

### 5.2 `ProviderExecutionTrace` (`provider-execution-trace-1.0`)

| Field | Bound | Meaning |
| --- | --- | --- |
| `trace_id` | uuid ≤36 | required |
| `context_trace_id` | uuid ≤36 or null | the Context this decision consumed |
| `provider_name` | ≤100 | descriptor only; binds no SDK/class |
| `provider_version` | ≤100 | provider's own version tag |
| `input_contract_version` | ≤100 | which frozen input shape was used |
| `decision_id` | ≤100 or null | caller decision id |
| `status` | `ok \| error \| skipped` | outcome enum |
| `error_code` | ≤100 or null | only when `status == error` |
| `result_digest` | 64 hex or null | canonical digest of the structured result |
| `result_summary` | allowlisted map ≤16 keys (§6) | whitelisted scalar fields only |
| `occurred_at` | tz-aware UTC (→ Event) | when the call completed |

- `result_digest` is computed over a **canonical JSON** encoding (`sort_keys=True`,
  `separators=(",", ":")`, `ensure_ascii=False`, `allow_nan=False`) of the structured result,
  so it is stable across processes. The raw provider response is never stored.
- `result_summary` may only contain allowlisted scalar fields (counts, a bounded enum label,
  a numeric score). It must not contain a candidate body, prompt, answer, or URL to one.
- A `ContextUsageTrace`/`ProviderExecutionTrace` may be recorded **only explicitly by the
  caller** through the application service (Step 1.4); Context resolution never silently
  persists a trace, and never writes properties text to logs.

## 6. Shared size limits (frozen)

Concrete ceilings that keep Event properties, export payloads and reports bounded (all
comfortably inside the 256 KiB HTTP body cap; embedded path must enforce the same by DTO):

| Limit | Value |
| --- | --- |
| Serialized `Event.properties` per Event | ≤ 8192 bytes (UTF-8 canonical JSON) |
| Each id list (`memory_ids`, `evidence_ids`, `feature_state_keys`) | ≤ 100 items |
| Each id / key string | ≤ 200 chars (uuid ≤36) |
| Each digest | exactly 64 lowercase hex |
| `change.value` string form | ≤ 512 chars |
| `metadata` / `result_summary` map | ≤ 16 keys; key ≤40 chars; value is str ≤120 / int / float / bool / null (no nested objects, no lists) |
| `section_counts` map | ≤ 10 keys, values int ≥ 0 |
| Free-text / prose / prompt / answer / excerpt fields | none permitted (count 0) |

`metadata` keys must come from a documented allowlist per event type; unknown metadata keys
are rejected by the payload model. The audit-log sanitizer only strips by known key name, so
feedback/trace bodies must **never** be placed in audit metadata at all (Step 1.5 keeps audit
metadata to counts and digests).

## 7. Time semantics

- `occurred_at` = when the user action / provider decision / context build happened;
  caller-supplied, timezone-aware UTC, stored on `Event.occurred_at`.
- `observed_at` = ingestion time, set by the server clock; not caller-controlled.
- Trace/feedback **read windows filter on `occurred_at`** (the only time field indexed and
  filterable today). `observed_at` remains informational unless a later Step adds an
  `EventFilter` field (a port/service addition, never a migration).
- A replay `as_of` is a **separate** fixed time point distinct from trace `occurred_at`; it
  bounds derived-state reconstruction, not ingestion.

## 8. Replay contract (dry-run input/output & no-overwrite guarantee)

### 8.1 `ReplayRequest` (domain/application DTO, Step 2.1)

| Field | Bound | Meaning |
| --- | --- | --- |
| `subject` | `SubjectRef` (service-injected) | single subject; no cross-subject |
| `pipeline_name` / `pipeline_version` | ≤100 each | required, must resolve to registered plugins or be reported unreplayable |
| `context_policy_version` | ≤100 | required when Context is in scope |
| `as_of` | tz-aware UTC | fixed reconstruction point |
| `event_from` / `event_to` (or `watermark`) | tz-aware, half-open | input Event window |
| `mode` | `dry_run \| commit_projection` | default `dry_run` |
| `dimensions` | optional list ≤50 | restrict Feature dimensions |

No arbitrary dynamic imports; no open-ended scope; every version field is required and
trusted only because the caller is authorized inside that subject scope.

### 8.2 `ReplayReport`

Fields: input `event_count` + `input_digest`; resolved pipeline/policy versions and `as_of`;
per-stage `Feature` / `Profile` / `Context` output counts and canonical content digests
(projection digest / `profile_content_digest` / Context structural digest); start/finish time;
a per-stage `errors[]` with an error class and message that never name another subject; and an
explicit `replayability` note.

### 8.3 Non-destructive guarantee

- `dry_run` opens an **isolated** unit of work (separate `uow_factory`, e.g. an in-memory or
  temp engine) **and** never invokes `replace_states`, never calls `commit()`, and suppresses
  `ProcessingRun` pre-commit. Result: every persisted FeatureState / ProfileSnapshot /
  Memory / Context row is byte-identical before and after.
- `commit_projection` is an explicit opt-in and MUST reuse the existing rebuild write
  semantics unchanged (FeatureState in-place replace within the pipeline slot; Profile
  append-only revision). It is never the default.
- Determinism caveat that the report must state: `FeatureState` stores only the latest
  aggregate, so an old `as_of` is exact only while the underlying observations still exist;
  historical interests already overwritten by a newer rebuild are reported as **not exactly
  replayable**, not fabricated.
- Single-policy caveat: only `context-policy-2.0` can currently execute, so Context replay at
  any other policy version returns a structured "unreplayable: policy version" reason rather
  than a wrong result.
- Wall-clock fields (`generated_at`, `built_at`) and external index/provider versions are
  excluded from compared digests; comparison is on canonical content digests only.

## 9. Three evaluation data sources (frozen boundaries)

| Mode | Data source | External provider? | Must report |
| --- | --- | --- | --- |
| Offline replay | fixed versioned dataset and/or replay digests, deterministic inputs | never implied | dataset name/version/hash, algorithm/policy/estimator versions, sample_count, metric |
| Provider comparison | caller-supplied structured outputs over the **same** cases and labels | run only if the caller ran one | per-provider name/version, identical case set, failure/skip, cost unit if any |
| Online feedback | aggregated real `feedback.recorded` / trace Events in one subject window | no | window, event counts, per-kind rates, selection/exposure-bias caveat |

Rules: metric definitions fix their own numerator/denominator, empty-sample behaviour
(explicit `unavailable`/error, never a fake 0 or fake pass), and direction (higher/lower is
better). No single universal cross-domain threshold is defined here; targets are supplied by
the caller/domain dataset. The three modes are separate report sections.

## 10. Low-confidence disposition (semantics only, no thresholds)

Advisory enum: `accept | skip | degrade | request_confirmation | retry_stronger_provider`.

- Output is pure data: a recommendation, a reason code, the metrics/inputs it depends on, and
  the action the caller would take. Core performs **no** side effect (no provider call, no
  confirmation prompt, no mutation of inference results).
- **Gate order is fixed**: evidence sufficiency, scope visibility, and explicit-precedence /
  conflict rules are evaluated first; a confidence value can never override any of them or
  remove a mandatory constraint, evidence reference, or exposed conflict.
- Thresholds come from an explicit caller policy or a supplied calibration profile; with no
  calibration data the policy uses a caller-configured conservative fallback. No universal
  default threshold is frozen here.

## 11. Export / purge coverage

Because feedback and trace Events carry their payload entirely in `Event.properties` and stay
in the existing `events` table:

- Subject export (empty `EventFilter`, raw `Event` list) includes them verbatim with their
  `schema_version` and properties, and pulls any Event-backed Evidence — automatically, no
  new export field.
- Subject purge deletes them by `(tenant_id, namespace, subject_id)` regardless of
  `event_type`, in the existing dependency order. The retained minimal purge audit stays
  counts/digest only — no feedback/trace bodies.
- This requires only regression tests proving the above (Step 1.5), not code or schema
  changes.

## 12. Example payloads (informative, parseable)

`feedback.recorded` Event (feedback for a rejected recommendation, no change):

```json
{
  "event_type": "feedback.recorded",
  "schema_version": "feedback-1.0",
  "source": "app-ui",
  "idempotency_key": "fb-7f3a9c",
  "occurred_at": "2026-09-23T10:15:00Z",
  "polarity": "unknown",
  "value": null,
  "properties": {
    "schema_version": "feedback-1.0",
    "feedback_kind": "rejected",
    "trace_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "decision_id": "d-0042",
    "target_type": "item",
    "target_id": "item-9987",
    "change": null,
    "metadata": {"surface": "home-feed"}
  }
}
```

`feedback.recorded` Event carrying an explicit correction (`change` set):

```json
{
  "event_type": "feedback.recorded",
  "schema_version": "feedback-1.0",
  "source": "app-ui",
  "idempotency_key": "fb-c1",
  "occurred_at": "2026-09-23T10:20:00Z",
  "polarity": "positive",
  "value": null,
  "properties": {
    "schema_version": "feedback-1.0",
    "feedback_kind": "corrected",
    "trace_id": null,
    "decision_id": null,
    "target_type": "memory_slot",
    "target_id": "topic:horror",
    "change": {
      "slot_dimension": "topic",
      "slot_value_key": "horror",
      "assertion": "affirm",
      "value": true,
      "polarity": "positive"
    },
    "metadata": {}
  }
}
```

`trace.provider_execution` Event (structured summary + digest, never a body):

```json
{
  "event_type": "trace.provider_execution",
  "schema_version": "provider-execution-trace-1.0",
  "source": "sdk",
  "idempotency_key": "pt-1",
  "occurred_at": "2026-09-23T10:16:00Z",
  "polarity": "unknown",
  "value": null,
  "properties": {
    "trace_id": "9b2f4c1e-1111-4a5b-8c7d-0e1f2a3b4c5d",
    "context_trace_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    "provider_name": "example-ranker",
    "provider_version": "1.4.0",
    "input_contract_version": "context-usage-trace-1.0",
    "decision_id": "d-0042",
    "status": "ok",
    "error_code": null,
    "result_digest": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "result_summary": {"kept": 8, "dropped": 2, "top_score": 0.62},
    "occurred_at": "2026-09-23T10:16:00Z"
  }
}
```

## 13. Compatibility

- Fully additive over v0.4: no existing `Event` public field, `EventFilter`, export field, or
  derived-state write path changes to accommodate feedback/trace. `schema_version` and
  `event_type` already exist.
- New public entry points shipped in Step 5.3/5.4 (`personalization_core.public` exports for
  `FeedbackEventPayload`/`FeedbackChange`/`FeedbackKind`/`ContextUsageTrace`/
  `ProviderExecutionTrace`/`TraceStatus` + the embedded/remote `feedback`/`traces` operation
  groups, and the HTTP `feedback` router). `PUBLIC_API_VERSION` stays `0.4.0` — the version
  bump is a release decision (Step 6.2), not an implicit consequence of adding entry points.
- HTTP surface: `POST /v1/subjects/{id}/feedback`, `/traces/context`, `/traces/provider` and
  `GET /v1/subjects/{id}/feedback/summary`. There is deliberately **no** unauthenticated
  trace-read route and **no** replay HTTP route (replay is an application service in v0.5.0).
- Migration head stays at `0006`; feedback/trace/online-reads are port/service additions, not
  migrations.
