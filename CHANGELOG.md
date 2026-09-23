# Changelog

## [0.4.0] - 2026-09-23

### Added

- Structured `ContextBundle` output contract: `ContextConstraint`,
  `ContextPreference` (explicit and inferred views), `ContextInterest`, and
  `ContextConflict`, each carrying score, confidence, provenance, and evidence
  references instead of requiring callers to re-read source text.
- `ContextBuildMetadata` with the Context algorithm/policy versions, the resolved
  `as_of`, a content-free `request_digest`, estimator and index versions, Profile
  id/version, source watermark and input counters, so a build can be replayed and
  explained; `ContextTruncation` reports requested/estimated/mandatory/optional tokens,
  the truncation reason, and selected/omitted counts per section.
- Injectable deterministic `TokenBudgetEstimator` port with the default
  `utf8-char-approx/1.0` implementation, mandatory-first budget accounting for
  constraints and conflicts, deterministic eight-field section ordering, and evidence
  closure enforced by the bundle validator.
- Candidate handoff boundary: `Candidate`, `CandidateSet`, and `ContextAnalysisInput`
  as frozen data-only values, plus `analysis_input` on the Embedded, synchronous, and
  Remote SDK entry points that composes them with a resolved bundle locally.
- `ContextRequest.policy_version` on the Domain, HTTP request schema, and Remote SDK
  wire payload; HTTP and Embedded/Remote entries now share identical scoped `as_of`,
  selector, scope-isolation, budget, and truncation behaviour.
- Offline deterministic v0.4 Context evaluation baseline: 12 generated cases and nine
  metrics over field completeness, ranking/truncation determinism, mandatory retention,
  evidence closure, scope isolation, explicit precedence, conflict retention, replay
  digest, and budget compliance, reporting only ids, counts, and digests.
- `docs/context-contract-v0.4.md` (normative contract plus a real payload example and
  non-goals) and `docs/context-llm-boundary.md` (Core/caller responsibility boundary).

### Changed

- Package metadata, Public API version, and runtime OpenAPI version are now `0.4.0`.
- The four declared behaviour changes of `docs/context-contract-v0.4.md` §10 now apply:
  `estimated_tokens`/`truncated` are computed over the whole structured bundle by the
  declared estimator (a `ContextService` without one keeps the exact v0.3 wire shape and
  reports `token_estimator_name = "none"`), `FeatureState` sections and conflicts gain
  `as_of`/lifecycle filtering so expired or not-yet-valid entries no longer leak, and the
  memory ranking key gains `confidence`/`freshness` ahead of `authority`.
- An HTTP `context:resolve` request with a naive `as_of` timestamp now answers
  `400 INVALID_ARGUMENT` instead of surfacing a Domain error as `500`.

### Compatibility

- Purely additive on the wire and in Python: every v0.3 request field and
  `ContextBundle` field keeps its name and meaning, and v0.3-shaped JSON still
  validates into the v0.4 models. `docs/openapi-0.4.0.json` is verified additive over the
  immutable `openapi-0.3.0.json` snapshot.
- No migration and no new runtime dependency: the Alembic head remains
  `0006_profile_candidates`, and no Context or Candidate table exists. Context and
  Candidate payloads are never persisted, never part of default audit, and never inputs
  to Profile reconstruction.
- Core still calls no LLM, generates and parses no natural language, and writes no model
  output back; a caller records a conclusion through the existing explicit Event/Memory
  entry points.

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
