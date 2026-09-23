# Privacy, deletion, and audit

Personalization Core isolates all data by the complete scope
`(tenant_id, namespace, subject_id)`. Application services validate that scope
before every read and write; repositories never use a subject identifier on its
own as a lookup key.

## Threat model

The privacy boundary covers five practical failure modes:

- **Log leakage:** Memory content, context queries, evidence excerpts,
  credentials, authorization headers, and tokens are recursively removed from
  audit metadata. Subject scopes in infrastructure logs are represented by a
  stable digest.
- **Cross-tenant access:** the authenticated tenant and namespace form the
  request scope, and all repository operations carry the full `SubjectRef`.
- **Index residue:** purge removes the scope from the relational database,
  full-text index, and vector index. Index implementations must preserve the
  same three-component scope key.
- **Token replay:** the API and Engine issue short-lived random purge tokens.
  Only a token digest is retained, and a successful consume atomically removes
  the token. A token for another scope, an expired token, or a replay is
  rejected.
- **Provider data egress:** provider adapters must send only the minimum
  normalized request fields needed for the operation.

## Deletion semantics

`DELETE /subjects/{subject_id}` is a soft delete. It is idempotent and blocks
normal export, search, and context resolution while retaining the data for the
configured retention process.

Purge is a separate irreversible operation. A caller first requests
`POST /subjects/{subject_id}:purge-token`, then submits the returned token to
`POST /subjects/{subject_id}:purge`. The database purge is one transaction;
after commit, external indexes are deleted and the retention hook is notified.
The result reports each cleanup status. Direct `SubjectService` instances
created without a token store retain the phase 13 subject-id confirmation
fallback for compatibility; Engine and API construction always inject a strict
token store.

## Audit and exemption boundary

Ordinary audit rows reference a live Subject and are deleted with that Subject.
After purge, one minimal `purge_audit_log` row may remain. It contains only a
row id, scope digest, action, timestamp, and sanitized metadata; it has no
Subject foreign key and must never contain user text or credentials. This is an
accountability record, not a retrievable user-data record.

## Prohibited log fields

The recursive sanitizer removes keys matching (case-insensitively and after
normalizing `-` and `_`): `content`, `query`, `excerpt`, `evidence_quote`,
`authorization`, `api_key`, `password`, `secret`, `credential`, and `token`.
Context audit records retain only `query_hash` and `query_length` for the query.

## Retention and provider egress

Subject export is an explicit, scope-checked operation and returns the normalized
subject, entities, events, evidence, memories, revisions, feature observations,
feature states, and profile snapshots needed to rebuild derived data. It is not an
authorization bypass: callers still authenticate as the owning tenant. Export and
purge operations are audited with sanitized metadata, while user text remains out
of ordinary logs.

`RetentionHook` is notified after successful Memory/Event commits and after a
successful subject purge. The hook receives only the scope and timestamp, so an
external adapter can schedule TTL or archival without Core introducing a queue
or a platform-specific deletion policy.

Third-party providers may receive only the minimum normalized payload: provider
operation name/version, required structured fields, bounded evidence references,
and hashed or length-only diagnostics. Raw Memory content, context query text,
credentials, bearer tokens, and complete conversation history are not sent by
Core's audit path. Provider adapters remain responsible for their own retention
and deletion agreements.

## v0.3 Jobs and inference provenance

Durable Job payloads are limited to stable IDs, Job kind, pipeline name/version,
and bounded time/range parameters. They must not contain Event properties,
Memory content, context queries, Evidence excerpts, bearer tokens, or provider
credentials. Job logs and metrics should use scope digests, kind, status,
attempt count, latency, and sanitized error codes.

Inference provenance stores plugin/algorithm versions and Evidence IDs rather
than copying source text. Explicit Memory assertions retain only the normalized
assertion snapshot and the bounded Evidence reference needed for replay. Export
includes these records only after the normal full-scope authorization; purge
deletes Subject-owned Jobs, assertions, observations, states, memories,
profiles, and index entries in the same privacy boundary, leaving only the
minimal purge audit row.

## v0.4 Context and Candidate handoff

Building Context writes nothing. It performs scoped reads, then emits one
`context.resolve` audit row whose metadata is a fixed whitelist of versions,
counters, flags, `query_hash`, `query_length`, and `request_digest`; the query
text itself is never stored or logged. The only Context metric is
`context_builds_total{status,truncated}`, so no label can carry user text.
`ContextAnalysisInput`, `Candidate`, and `CandidateSet` are frozen, data-only
values: they have no `apply`, `record`, `persist`, or `write_back` method, no
table, and no route. Candidates stay on the caller's side and never enter a
`context:resolve` request, a Job payload, or an export.

Subject export therefore contains the Subject's own Events, Evidence, Memories,
observations, states, and snapshots — including their body text, which is the
point of portability — but no Context build, query, or candidate artifact. A
model answer changes Core only when the caller explicitly ingests it as a new
Event or Memory with its own provenance. See
[`context-llm-boundary.md`](context-llm-boundary.md) for the full boundary and
the tests that pin it.

## v0.5 feedback, trace and evaluation events

`feedback.recorded`, `trace.context_usage` and `trace.provider_execution` are ordinary
append-only Events in the same `events` table, so they inherit every guarantee above with no new
table, field or migration:

- **No body by construction.** The payload models are `extra="forbid"` and bounded to ids,
  controlled enums, counts and canonical 64-hex digests. There is no field that can carry a
  candidate text, prompt, raw provider response, or natural-language answer, and an unknown key
  is rejected before any Event is built.
- **Export** includes these Events with their `schema_version` and properties (which hold no
  body), and pulls the Event-backed Evidence that an explicit correction created.
- **Purge** deletes them by `(tenant_id, namespace, subject_id)` regardless of `event_type`;
  the retained `purge_audit_log` row stays counts/digest only.
- **Reads are scope-bounded.** The online feedback summary and the SDK trace reads see exactly
  one authenticated subject's window and return aggregates, never raw properties; a feedback
  that references a `trace_id` outside its own subject is rejected identically to a missing one,
  so cross-scope existence is never disclosed. Metrics/report bodies are absent by the same
  whitelist. See [`replay-and-observability-v0.5.md`](replay-and-observability-v0.5.md) and
  [`feedback-contract-v0.5.md`](feedback-contract-v0.5.md) §4–§8 for the normative fields.
