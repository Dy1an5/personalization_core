# Data model

All timestamps are timezone-aware UTC datetimes internally and RFC 3339 at the HTTP
boundary.

| Object | Purpose | Mutability |
| --- | --- | --- |
| `Subject` | tenant/namespace/user scope and metadata | soft-deletable |
| `Entity` | generic domain object identified by type and external ID | patchable |
| `Event` | immutable behavior fact with source and idempotency key | append-only |
| `Evidence` | source reference for a fact or inference | append-only |
| `MemoryRecord` | explicit or inferred preference, constraint, goal, fact, or instruction | revisioned |
| `FeatureObservation` | one extractor result tied to an event/evidence | append-only |
| `FeatureState` | long/short-term aggregate for dimension/value | rebuildable |
| `ProfileSnapshot` | immutable resolved preference view | versioned |
| `ContextBundle` | task-specific memory/profile retrieval result | ephemeral/audited |
| `DurableJob` | persisted derivation request and lease state | state machine |
| `MemoryAssertion` | replayable explicit Memory assertion and Evidence link | append-only |

The public scope is the value object `SubjectRef(tenant_id, namespace, subject_id)`;
the database adds an internal UUID subject primary key. Event idempotency is scoped
by `(subject, source, idempotency_key)`: identical content is a replay and changed
content is an `IDEMPOTENCY_CONFLICT`.

Explicit memories have higher authority than behavior inference. Conflicting values
are retained and surfaced as unresolved conflicts. Deleting a subject is a soft
delete; purge removes its relational and index data while retaining only a minimal
sanitized purge audit row.

## Field ownership

The ingestion model has three distinct ownership layers:

| Layer | Owned by | Stored in | Examples |
| --- | --- | --- | --- |
| Raw fact | caller/event source | immutable Event fields and Evidence references | action, occurrence time, source |
| Normalized input | caller or adapter | `Event.properties`, `Entity.attributes`, explicit `Evidence.metadata` | topic, content type, bounded source metadata |
| Derived result | Core or plugin | Feature Observation/State, Profile Snapshot, Context Bundle | scores, confidence, conflicts, algorithm versions |

`Event.properties` and `Entity.attributes` are caller-owned JSON extension points.
Core processing must not inject Feature scores, Profile decisions, Context output,
algorithm versions, or LLM inferences into them. Derived objects are separately
stored or returned and retain their evidence and version references.

Event input validation requires non-empty event identity fields, timezone-aware
`occurred_at` values normalized to UTC, finite numeric values, and recursively
finite JSON properties. Unknown input fields are rejected before persistence.

Core tables do not contain platform-specific columns. A complete external payload
is not an implicit Event or Entity field. If a caller has a valid retention and
privacy reason to preserve a bounded payload fragment, it must put that fragment
explicitly in `Evidence.metadata`; the normal JSON, request-size, privacy, and audit
rules still apply. Keeping the payload in the caller's own storage is preferred.

`Event` is field-frozen and append-only. Its nested JSON containers are currently
ordinary dictionaries, so callers must also treat returned `properties` as
read-only. Feature, Profile, and Context services never mutate those containers.

The v0.2.0 ingestion matrix treats the Event as the fact boundary across
Embedded, HTTP, Remote SDK, and declarative mapping. An accepted Event does not
implicitly create a Feature, Profile, or preference; those are separate,
versioned derived records.

## v0.3 inference semantics

v0.3 keeps the existing v0.2 fields and adds versioned semantics around them.
Observation `score` expresses signed behavior and `abs(score)` is behavior
strength. Source reliability, model confidence, evidence sufficiency, temporal
freshness, consistency, and the final overall confidence are separate factors;
the overall value is always tied to an algorithm/pipeline version. Observation
validity is evaluated at an explicit `as_of` time using the half-open interval
`[valid_from, valid_until)`.

Feature states are `candidate`, `established`, or `expired`. Candidate results
remain queryable and explainable but do not enter formal `ProfileSnapshot`
preferences. Explicit Memory is backed by a replayable assertion Evidence;
inferred Memory is backed by Feature/Evidence provenance and starts as a
candidate. When explicit/confirmed Memory disagrees with behavior, the explicit
value is effective and the conflict retains both sides and their evidence.

Incremental processing and full rebuild select the same exact pipeline and do not
mix plugin versions. Rebuild replaces only the selected pipeline's derived
projection; facts and historical observations remain. The detailed field,
provenance, rebuild, and v0.2 compatibility rules are in
[`inference-semantics.md`](inference-semantics.md).

## v0.3 durable derivation records

`DurableJob` is scoped by the internal Subject row and stores `kind`, canonical
payload digest, pipeline name/version, attempts, lease/fencing fields, retry
availability, terminal status and a sanitized error code. It is not a user
message queue and its payload must not contain Memory content or Evidence
excerpts. `MemoryAssertion` preserves the normalized assertion snapshot, actor,
reason, revision and bounded Evidence reference so explicit Memory projections
can be replayed. Both records are covered by export/purge scope rules.

The six migration steps and old-row defaults are documented in
[`migration-compatibility-0.3.0.md`](migration-compatibility-0.3.0.md).
