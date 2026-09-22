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
