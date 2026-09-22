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
