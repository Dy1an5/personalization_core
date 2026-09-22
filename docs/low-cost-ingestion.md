# Low-cost ingestion baseline

This document records the verified ingestion boundary at the start of v0.2.0.
It is an audit of existing behavior, not a claim that every v0.2.0 feature is
already implemented.

## Audit identity

- Audit date: 2026-09-22
- Development branch: `v0.2.0`
- Audited HEAD before this Step: `6528933a23422ba74a8f26fb2ff1aecee3e60353`
- Release baseline tag: `v0.1.1`
- Release baseline commit: `6a39e595227cd888abc7bb5c8f6d877b7b9c9106`
- Runtime-code delta from `v0.1.1` to the audited HEAD: none

The package metadata and `PUBLIC_API_VERSION` are still `0.1.0`. The release
baseline is nevertheless the `v0.1.1` Git tag, as defined by `AGENTS.md`. This
distinction is recorded here so later Steps do not confuse the release tag with
the public contract version.

## Existing input contract

## Choose the lowest-cost path

| Path | Use when | What you own | What Core owns |
| --- | --- | --- | --- |
| Direct generic Event | your application already has normalized facts | `SubjectRef`, Event/Evidence DTOs, stable source and idempotency key | validation, scope, replay/conflict, persistence and structured Context |
| Declarative mapping | payload keys need bounded selection and basic conversion | safe `InputMappingConfig` and explicit scope bindings | Domain validation and EventService semantics after `map_input` |
| GenericEventAdapter | conversion needs reusable Python logic | pure `adapt(subject, payload)` implementation and version | the same validated `EventIngestionInput` contract |
| Feature plugin | you need behavior observations after storage | extractor/aggregator versions and evidence references | rebuildable Feature/Profile/Context processing |

Adapters and mappers are optional conversion tools. They are not prerequisites
for the minimum Event path, and neither one calls an LLM or writes a repository.

### Subject scope

Every Application-layer operation receives a complete `SubjectRef` containing:

| Field | Required | Current validation |
| --- | --- | --- |
| `tenant_id` | yes | trimmed, case-preserving, 1-100 characters |
| `namespace` | yes | trimmed, case-preserving, 1-100 characters |
| `subject_id` | yes | trimmed, case-preserving, 1-200 characters |

The complete `(tenant_id, namespace, subject_id)` tuple is the logical isolation
boundary. Repositories resolve that tuple to an internal subject primary key;
event identity and entity identity are then scoped by that primary key.

### Minimum event

`EventIngestionInput` requires an `event` and accepts optional `evidence`.
The existing `EventCreate` contract is:

| Field | Required | Default/current meaning |
| --- | --- | --- |
| `event_type` | yes | non-empty, trimmed string |
| `source` | yes | non-empty, trimmed string; part of idempotency scope |
| `idempotency_key` | yes | non-empty, trimmed string; part of idempotency scope |
| `occurred_at` | yes | timezone-aware datetime, normalized to UTC |
| `schema_version` | yes | non-empty, trimmed string |
| `entity` | no | `None`; optional scoped `EntityRef` |
| `value` | no | `None` |
| `polarity` | no | `unknown` |
| `properties` | no | empty JSON object |

The minimum Python input is therefore:

```python
EventIngestionInput(
    event=EventCreate(
        event_type="content.viewed",
        source="my-app",
        idempotency_key="view-20260922-001",
        occurred_at=occurred_at,
        schema_version="1",
    )
)
```

`SubjectRef` remains an explicit service argument and is not nested in the
event. This prevents an event value from silently moving itself to another
scope.

### Optional Entity

An Entity is upserted before an Event references it. The current
`EntityCreate` requires `entity_type`, `external_id`, and `schema_version`, and
accepts optional `attributes` and `content_text`. An Event may only reference an
existing, non-deleted Entity whose `EntityRef.subject` exactly matches the
Event's service-level `SubjectRef`.

The three required string fields use the shared non-empty, trimmed string contract.
Empty or whitespace-only entity identities are rejected before persistence.

### Optional Evidence

When the caller omits Evidence, `EventService` creates Event evidence with an
`event:<event-id>` source reference. When the caller supplies
`EvidenceCreate`, the service preserves its source type, source reference,
excerpt, metadata, and occurrence time, but always binds the persisted
`event_id` and `subject` to the Event being created. A caller-provided
`EvidenceCreate.event_id` cannot redirect the Evidence to another Event.

`EvidenceCreate.source_ref` uses the shared non-empty, trimmed string contract and
`occurred_at` is timezone-aware and normalized to UTC. Excerpt length remains
bounded at 2,000 characters.

## Existing ingestion behavior

All three user-facing entry types converge on `EventService.ingest_event`:

```text
Embedded PersonalizationEngine.events
HTTP POST /v1/subjects/{subject_id}/events
Remote SDK client.events
                    |
                    v
          EventService.ingest_event
                    |
                    v
       Subject + Event + Evidence stores
```

The verified behavior is:

1. A missing Subject is created inside the Event transaction.
2. An optional Entity reference is checked for exact Subject scope and
   existence.
3. Idempotency is scoped by `(SubjectRef, source, idempotency_key)`.
4. The Event content digest covers `event_type`, `entity`, `value`, `polarity`,
   `properties`, `occurred_at`, and `schema_version`.
5. The same scope and same content returns `replayed` with the existing Event;
   it does not create a second Event or Evidence.
6. The same scope and different content raises `IdempotencyConflictError`.
7. The Event and its Evidence are written in the same Unit of Work.

The database reinforces these rules with unique constraints on the complete
Subject tuple and on `(subject_pk, source, idempotency_key)`.

## Existing entry points

| Entry type | Existing location | Scope representation | Existing verification |
| --- | --- | --- | --- |
| Embedded async | `PersonalizationEngine.events.ingest_event(subject, input)` | complete `SubjectRef` argument | `tests/e2e/test_embedded_sdk.py` |
| Embedded sync | `PersonalizationClient(engine).events.ingest_event(subject, input)` | complete `SubjectRef` argument | `tests/e2e/test_embedded_sdk.py` |
| HTTP | `POST /v1/subjects/{subject_id}/events` | bearer tenant + `X-Namespace` + path subject; `X-Tenant-Id` cannot override bearer tenant | `tests/contract/api/test_api.py` |
| Remote async | `AsyncPersonalizationClient.events.ingest_event(subject_id, input)` | tenant and namespace configured on client, subject in method argument | `tests/contract/sdk/test_remote_sdk.py` |
| Remote sync | remote-mode `PersonalizationClient.events.ingest_event(subject_id, input)` | same wire contract as remote async | `tests/contract/sdk/test_remote_sdk.py` |

The HTTP endpoint also requires an `Idempotency-Key` header equal to
`event.idempotency_key`. It returns HTTP 201 for `created` and HTTP 200 for
`replayed`. The Remote SDK derives that header from the Event input and allows
safe retry of the single-event POST.

## Verified baseline and v0.2.0 work remaining

| Capability | Baseline status | Planned follow-up |
| --- | --- | --- |
| Complete SubjectRef scope | existing and verified | freeze validation in Step 1.1 |
| Minimum generic Event | existing and verified | freeze strict public contract in Step 1.1 |
| Optional Entity reference | existing and verified | unify cross-entry errors in Step 1.3 |
| Default and explicit Evidence | existing and verified | unify cross-entry errors in Step 1.3 |
| Replay/conflict behavior | existing and verified | unify cross-entry response/error semantics in Step 1.3 |
| Embedded, HTTP, Remote SDK entry locations | existing and verified | add cross-entry acceptance matrix in Phase 3/4 |
| Raw/normalized/derived field ownership | frozen and verified | enforce across later mapper and entry-point Steps |
| `GenericEventAdapter` | implemented and public | Step 2.1 |
| Declarative mapping schema and executor | implemented and security-tested | Steps 2.2 and 2.3 |
| Low-cost ingestion tutorial and migration guidance | not complete | Step 4.2 |

## Declarative mapping schema (Step 2.2)

`InputMappingConfig` is a validated, serializable description of a bounded
payload conversion. It has a non-empty `name` and `version`, explicit
`SubjectRef` scope bindings, and unique field rules for the whitelisted
`Event`, `Entity`, and `Evidence` input fields. A rule selects either a safe
dotted JSON path (at most five segments) or a constant, and may declare a
required flag, default, and one of the supported type conversions.

Subject scope must be explicit: each of `tenant_id`, `namespace`, and
`subject_id` is sourced from the caller, a fixed value, or a bounded payload
path. `tenant_id` cannot be sourced from an untrusted payload; this prevents a
configuration from silently moving data across tenants. Subject fields are not
ordinary rules and cannot be duplicated in the event/entity/evidence field
list. The schema accepts no expressions, function calls, scripts, network
requests, or derived Feature/Profile/Context fields. Step 2.3 will execute this
configuration without changing these boundaries.

The Step 2.3 executor reads only mappings and returns `EventIngestionInput`. An
Entity mapping can produce the scoped `EventCreate.entity` reference when its
`entity_type` and `external_id` are supplied; Entity attributes/content/schema
remain a separate `upsert_entity` operation because the existing ingestion DTO
does not perform Entity persistence. The mapper reports that boundary as a
structured error instead of writing data itself.

This Step does not change runtime code, database models, migrations, Feature
processing, Profile resolution, or Context algorithms.

## Migrating from the v0.1.0 adapter path

Existing `adapters/article` and `adapters/bilibili` examples remain valid and
do not need to be removed. Keep a custom adapter when it contains platform API
pagination, authentication, privacy filtering, complex entity identity, or
domain-specific Feature extraction. For a simple already-normalized payload:

1. Keep the complete `(tenant_id, namespace, subject_id)` outside the payload.
2. Replace the adapter's Event construction with the direct
   `EventIngestionInput` contract, or describe safe field selection with
   `InputMappingConfig` and call `map_input`.
3. Preserve the adapter-owned `source`, `schema_version`, and
   `idempotency_key`; do not generate a new key on retry.
4. Send the normalized result through Embedded, HTTP, or Remote SDK. Do not
   write a second persistence path in the adapter.
5. If the old adapter produced inferred preferences, split that work into an
   explicit FeatureExtractor/Memory workflow. Event acceptance alone is not a
   preference inference result.

The HTTP and SDK paths preserve the same error codes, replay behavior and
Evidence boundary. Review `docs/privacy.md` before retaining raw payload
fragments in Evidence metadata.

## v0.2.0 acceptance matrix (Step 4.1)

The reusable matrix exercises the same generic scenarios across entry points:

| Scenario | Embedded | HTTP | Remote SDK | Mapper |
| --- | --- | --- | --- | --- |
| minimum Event + Evidence | created | 201 created | async/sync DTO | normalized output |
| replay and conflict | replayed / conflict | 200 / 409 | status and error preserved | same idempotency key |
| Entity reference and scope | scoped `EntityRef` | route/auth scope | tenant + namespace headers | scope binding checked |
| batch and ContextBundle | batch + structured context | batch + context route | batch + context DTO | mapper output enters EventService |

An Event being stored only proves that a caller fact was accepted. It does not
run a FeatureExtractor or create a long-term preference. Feature extraction is
an explicit downstream operation, and any Feature/Profile/Context result remains
rebuildable derived data with its own evidence and algorithm version.

## Field ownership boundary

The low-cost path does not weaken data provenance:

- `Event` fields and the occurrence time are caller facts and remain append-only.
- `Event.properties` and `Entity.attributes` contain caller-supplied or
  adapter-normalized JSON. Core does not place derived values in them.
- `Evidence.metadata` may contain an explicitly supplied, bounded source fragment
  when the caller has reviewed its privacy and retention requirements.
- Feature Observations/States, Profile Snapshots, and Context Bundles are Core-derived
  data. They carry evidence and version references and can be rebuilt without
  changing the source Event.

An Adapter or declarative mapper converts input shape only. It must not add inferred
preferences, LLM summaries, Feature scores, Profile decisions, or Context output to
the ingestion facts.

## Reproducible verification

Step 0.1 adds `tests/contract/test_v020_input_baseline.py`, covering:

- actual required fields and defaults;
- minimum Event ingestion and default Evidence;
- optional Entity and caller Evidence;
- replay and conflict;
- tenant, namespace, and subject isolation;
- rejection of a cross-scope Entity reference.

The required verification commands are:

```bash
uv run pytest tests/contract/test_v020_input_baseline.py -q
uv run pytest tests/unit/application/test_event_service.py tests/integration/sqlite/test_phase7_event_service.py -q
```

Related existing contract coverage remains in:

- `tests/contract/test_phase18_public_and_schema.py`
- `tests/contract/test_public_api_freeze.py`
- `tests/contract/api/test_api.py`
- `tests/contract/sdk/test_remote_sdk.py`
- `tests/e2e/test_embedded_sdk.py`
