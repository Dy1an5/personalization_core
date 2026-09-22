# Architecture

Personalization Core is a domain-neutral library. An adapter translates a platform
object and behavior into Core's `EntityCreate`, `EventIngestionInput`, and optional
feature plugins. Core stores the raw event as the fact source, derives observations
and states, resolves a profile, and retrieves context for an application.

```text
adapter -> public DTOs -> Event/Memory stores -> Feature Engine
                                      |              |
                                      +-> Profile Resolver -> Context Resolver
```

The dependency direction is `domain <- ports <- infrastructure` and
`domain -> application -> api/sdk`. The domain imports only the standard library
and Pydantic. FastAPI is limited to `api`; SQLAlchemy and Alembic are limited to
`infrastructure`. External adapters must import `personalization_core.public` only.

The low-cost v0.2.0 path keeps conversion optional: direct public DTOs are the
minimum, `InputMappingConfig` is a safe declarative boundary, and
`GenericEventAdapter` is a pure reusable-code boundary. None is a persistence
or Feature prerequisite.

The embedded engine uses SQLite and async application services. The server factory
uses the same services with PostgreSQL. The remote SDK speaks the versioned `/v1`
HTTP API. Repositories and provider ports are asynchronous so the three forms share
the same business behavior.

Events and observations are append-only. Feature states and profiles are derived and
rebuildable. Memory updates create revisions. Profile snapshots are immutable and
versioned. Every derived result carries an algorithm or extractor version and source
evidence references.

The v0.3 durable derivation boundary is persisted in the same database. A Job
contains only a complete Subject scope, kind, canonical parameter summary and
exact pipeline name/version. Its lease, fencing token, attempts and retry state
make recovery explicit; handlers remain idempotent because delivery is
at-least-once. Embedded can drain one batch, while the Server factory can run a
polling worker against PostgreSQL.

## Input and derivation boundary

Ingestion only validates and persists caller facts:

```text
caller payload
  -> adapter/mapper (optional normalization)
  -> Event + Entity + Evidence (caller-owned facts)
  -> Feature Observation/State (plugin-derived)
  -> Profile Snapshot (resolver-derived)
  -> Context Bundle (task-derived output)
```

The arrows are one-way. Feature, Profile, and Context processing may reference an
Event or Evidence ID, but cannot write scores, confidence, summaries, algorithm
versions, or LLM output back to `Event.properties` or `Entity.attributes`. Event is
the rebuild source; derived records can be discarded and recalculated with a newer
plugin or algorithm version.

The optional mapper is also a pure normalization boundary. It may select and convert
caller fields into the public input contract, but it does not infer preferences or
produce Feature/Profile/Context data. External raw payload is not retained
implicitly; a caller may explicitly retain a bounded, privacy-reviewed fragment in
`Evidence.metadata`.

Every operation is scoped by `(tenant_id, namespace, subject_id)`. No repository
operation accepts a subject ID without the complete scope.

## v0.3 inference contract

The v0.3 pipeline makes the derived boundary explicit. `Event`, `Entity`, and
`Evidence` remain the source facts; `FeatureObservation` is an immutable,
versioned observation; `FeatureState`, inferred Memory, and `ProfileSnapshot` are
rebuildable projections. A projection may be replaced only within its selected
Subject and exact pipeline name/version. It must not mutate the source fact or
mix observations produced by different pipeline/plugin versions.

The same exact pipeline, governance policy, resolver version, and explicit
`as_of` timestamp are used by incremental processing and full rebuild. Incremental
processing changes only the input set and job kind. Candidate FeatureState and
candidate inferred Memory are explainable but are kept out of formal preferences;
explicit/confirmed Memory wins a conflict while the opposing behavior and both
evidence references remain visible. See
[`inference-semantics.md`](inference-semantics.md) for the normative terms and
v0.2 compatibility matrix.

The public operational walkthrough is in [`inference-guide.md`](inference-guide.md),
and queue recovery/metrics are in [`durable-jobs.md`](durable-jobs.md). The
offline v0.3 evaluation dataset is a deterministic baseline only; it is not a
claim of general algorithm superiority.
