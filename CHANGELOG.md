# Changelog

## [0.3.0] - 2026-09-22

### Added

- Versioned Event-to-Preference inference with separate confidence factors,
  candidate/established/expired FeatureState governance, and short/long-term
  temporal aggregation.
- Replayable Memory assertions, inferred provenance, explicit-preference conflict
  retention, separate Profile candidates, and deterministic Feature/Profile rebuilds.
- SQLite/PostgreSQL-compatible Durable Jobs with dedupe, leases, retries,
  dead-letter handling, Embedded drain, Server worker lifecycle, and scoped Job APIs.
- Offline, deterministic v0.3 inference evaluation baseline and operational/migration
  documentation.

### Changed

- Package metadata, Public API version, and runtime OpenAPI version are now `0.3.0`.
- Existing v0.2 input and synchronous refresh paths remain available; asynchronous
  rebuild is additive and returns a scoped JobAccepted response.

### Compatibility

- Migrations `0003_inference_provenance` through `0006_profile_candidates` append
  provenance, Durable Jobs, Memory assertions, and Profile candidate storage.
- Existing Event/Entity/Evidence facts remain the rebuild source; historical migrations
  `0001_initial.py` and `0002_privacy_audit.py` are unchanged.

## [0.2.0] - 2026-09-22

### Added

- Generic Event/Evidence ingestion contract shared by Embedded, HTTP, and Remote SDK entry points.
- Optional `GenericEventAdapter` protocol and safe declarative input mapping with structured errors.
- Cross-entry ingestion matrix, low-cost integration guide, and v0.2.0 OpenAPI snapshot.

### Changed

- Public package metadata, API version, and runtime OpenAPI version are now `0.2.0`.
- Event ingestion remains fact-only; mapping does not persist data or produce derived preferences.

### Compatibility

- Existing v0.1.x operation paths and published migrations remain unchanged.
- Python `>=3.11`; SQLite remains the embedded default and PostgreSQL the server database option.

## [0.1.0] - 2026-09-19

### Added

- Domain-neutral event, memory, feature, profile, context, privacy and audit core.
- Embedded SQLite engine, FastAPI server, and synchronous/asynchronous remote SDKs.
- Stable `personalization_core.public` adapter contract and feature plugin protocol.
- SQLite and PostgreSQL-compatible Alembic migrations, contract tests, and release smoke test.

### Changed

- First public release; public DTO exports and plugin method signatures are frozen for 0.1.x.
- OpenAPI operation baseline is recorded in `docs/openapi-0.1.0.json`.

### Privacy

- Data is isolated by `(tenant_id, namespace, subject_id)`.
- Soft delete, purge tokens, sanitized audit records, and index cleanup are included.

### Compatibility

- Python `>=3.11`; SQLite is the embedded default and PostgreSQL is the server database option.
- Historical migrations remain unchanged; the release head is `0002_privacy_audit`.

### Not included

- Platform adapters, collaborative filtering, graph storage, distributed job queues, and provider-specific APIs.
