# HTTP API

The FastAPI application is mounted under `/v1`. Requests authenticate with
`Authorization: Bearer <token>`. The authenticated tenant is used as the trusted
tenant; `X-Tenant-Id` may repeat it and `X-Namespace` selects the namespace (default
`default`). A request ID is accepted in `X-Request-Id` or generated and returned in
the response header.

The released operation snapshots are immutable: `openapi-0.1.0.json`,
`openapi-0.2.0.json` and `openapi-0.3.0.json`. The current snapshot is
`openapi-0.4.0.json`, which is verified additive over v0.3.0 — the same operation paths,
plus the structured Context response fields and the optional `policy_version` request
field. The v0.2 snapshot preserves the published operation paths from
`openapi-0.1.0.json` while documenting the minimum generic ingestion semantics below. It
covers health, entity/event ingestion and listing, memory CRUD/search/extraction/
transitions, profile refresh/read/compare, context resolution, export, soft delete, and
purge.

## Minimum Event input

The application and all SDK entry points share the same validated input models:

```python
EventIngestionInput(
    event=EventCreate(
        event_type="content.viewed",
        source="my-app",
        idempotency_key="view-20260922-001",
        occurred_at="2026-09-22T10:00:00Z",
        schema_version="1",
        # entity, value, polarity, and properties are optional
    )
)
```

`SubjectRef(tenant_id, namespace, subject_id)` is passed separately to the
Application Service or Embedded facade. The required Event fields are
`event_type`, `source`, `idempotency_key`, `occurred_at`, and `schema_version`.
Optional fields are `entity`, `value`, `polarity`, and `properties`; omitted values
retain their defaults (`None`, `None`, `unknown`, and `{}`).

`occurred_at` must be timezone-aware and is normalized to UTC. JSON properties are
strictly validated and reject non-finite numbers such as NaN and Infinity. Unknown
fields are rejected by the public Pydantic models before Application Service logic
runs. The same validated `EventIngestionInput` is used by Embedded, HTTP, and
Remote SDK entry points.

When supplied, `evidence` is validated as the same `EvidenceCreate` model in the
HTTP request and Embedded path; it is not an HTTP-only payload shape. Entity
references are likewise validated as scoped `EntityRef` values inside
`EventCreate`.

Single event writes use the event's `idempotency_key`; a replay returns the original
event and changed content returns `IDEMPOTENCY_CONFLICT`. Batch writes support atomic
and best-effort modes. All subject paths enforce the full tenant/namespace/subject
scope.

Errors have the shape:

```json
{"error": {"code": "INVALID_ARGUMENT", "message": "...", "details": {}}, "request_id": "..."}
```

Event ingestion uses the following stable error mapping in all entry points:

| Condition | Domain/Application | HTTP | Remote SDK |
| --- | --- | --- | --- |
| malformed input or header | `INVALID_ARGUMENT` | 400 | `SDKInvalidArgumentError` |
| missing/deleted Entity | `ENTITY_NOT_FOUND` | 404 | `SDKNotFoundError` (`code` preserved) |
| cross-tenant/namespace/subject reference | `TENANT_SCOPE_VIOLATION` | 403 | `SDKTenantScopeViolationError` |
| reused key with changed Event content | `IDEMPOTENCY_CONFLICT` | 409 | `SDKIdempotencyConflictError` |
| deleted Subject | `SUBJECT_DELETED` | 410 | `SDKSubjectDeletedError` |

An idempotent replay is successful: it returns `status="replayed"` with HTTP 200;
a newly persisted Event returns `status="created"` with HTTP 201. Error messages
contain only the requested operation and stable code, not another tenant's data or
the complete submitted payload.

For HTTP callers, `Idempotency-Key` is required on a single-event POST and must
exactly equal `event.idempotency_key`; the body value remains the source of the
idempotency scope. `Authorization` supplies the trusted tenant, `X-Namespace`
selects the namespace, and the subject path supplies `subject_id`. Payload fields
cannot override that scope. `POST /subjects/{subject_id}/context:resolve` returns
the same structured `ContextBundle` shape as Embedded Context operations.

`DELETE /subjects/{subject_id}` is a soft delete. Purge requires a short-lived token
from `POST /subjects/{subject_id}:purge-token` and is irreversible. The complete
privacy contract is documented in `privacy.md`.

The v0.2.0 cross-entry matrix is maintained in
`tests/e2e/test_v020_ingestion_matrix.py`; it verifies that Embedded, HTTP,
Remote SDK and optional mapping preserve the same created/replayed/conflict,
scope, Evidence and structured Context semantics.

## v0.4 Context resolution

`POST /v1/subjects/{subject_id}/context:resolve` keeps every v0.3 request field and
adds one optional `policy_version` (default `context-policy-2.0`). Unknown fields
are rejected, `as_of` must be timezone-aware, and a naive timestamp is a
`400 INVALID_ARGUMENT` rather than a server error:

```json
{
  "query": "what should the reply recommend",
  "topic": "news",
  "as_of": "2026-09-20T12:00:00Z",
  "token_budget": 1200,
  "recent_limit": 5,
  "long_term_limit": 10,
  "include_inferred": true
}
```

The `data` envelope is the structured `ContextBundle`: the v0.3 sections
(`hard_constraints`, `memories`, `recent_interests`, `long_term_interests`,
`conflicts`, `evidence_ids`, `estimated_tokens`, `truncated`) plus the additive v0.4
views `structured_constraints`, `explicit_preferences`, `inferred_preferences`,
`structured_interests`, `structured_conflicts`, `metadata`, `truncation` and
`source_summary`. A complete payload, generated from the shipped evaluation baseline,
is in [`context-contract-v0.4.md`](context-contract-v0.4.md) §12; the section-to-source
rules, ranking key, budget semantics and replay fields are normative there.

Candidate content is never part of this endpoint. Callers build
`ContextAnalysisInput` locally through the SDK composer; the request body above has no
candidates field, and an unknown field is a `400`. Error responses report `loc`, `type`
and `message` only, never the submitted value, and an unknown subject and a
foreign-scope subject both answer `404 SUBJECT_NOT_FOUND` so existence is not disclosed.

`MetricsRegistry` (reachable from the Engine as `engine.metrics` and injectable per
service) records `context_builds_total{status,truncated}`; labels pass through
`safe_metric_label`, so no subject, query or body text can appear in a metric name.
Exposing that registry over HTTP is a deployment concern and is not a Core route.

## v0.5 feedback, trace and online-summary endpoints

Three append-only fact types and one aggregate read join the same `/v1` surface. The
authenticated Bearer tenant plus `X-Namespace` and the path `subject_id` are the **only**
source of scope; the wrapped payload never carries a tenant/namespace/subject id. Bodies are
strictly wrapped (`{"feedback": …}` / `{"trace": …}`) and reject unknown fields with
`400 INVALID_ARGUMENT`, exactly like the v0.4 context request.

| Route | Purpose | Status |
| --- | --- | --- |
| `POST /v1/subjects/{id}/feedback` | record a `feedback.recorded` fact | `201` created / `200` replayed |
| `POST /v1/subjects/{id}/traces/context` | record a `trace.context_usage` summary | `201` / `200` |
| `POST /v1/subjects/{id}/traces/provider` | record a `trace.provider_execution` summary | `201` / `200` |
| `GET /v1/subjects/{id}/feedback/summary` | windowed aggregate counts/rates | `200` |

```http
POST /v1/subjects/user-1/feedback
Authorization: Bearer <token>
Idempotency-Key: fb-0001

{ "feedback": { "feedback_kind": "accepted", "source": "app-ui",
  "idempotency_key": "fb-0001", "occurred_at": "2026-09-23T10:15:00Z" } }
```

`Idempotency-Key` is honoured exactly like event ingestion (a feedback's own derived key applies
when the header is absent). The summary `GET` requires timezone-aware `window_start` and
`window_end` (a naive bound or `window_end <= window_start` is `400`; the end is exclusive), and
returns **aggregates only** — `counts`, `shown`, `exposures`, `schema_versions`,
`ignored_unknown_schema`, `corrupt_events` and `rates` — never raw `Event.properties`.

There is intentionally **no unauthenticated trace-read route**: a trace can only be read back
through the embedded/remote SDK scoped to the caller's own subject, and a feedback whose
`trace_id` falls outside that subject is rejected the same way as a missing one (`400`), so the
API never confirms whether a trace exists in another scope. Replay is not an HTTP route in
v0.5.0; see [`replay-and-observability-v0.5.md`](replay-and-observability-v0.5.md). The frozen
field/limit contract is [`feedback-contract-v0.5.md`](feedback-contract-v0.5.md).

## v0.3 inference and Job endpoints

`POST /v1/subjects/{subject_id}/profiles:rebuild` accepts the optional profile
`as_of`, `horizon`, `use_case`, and `topic` fields and returns HTTP 202 with a
`JobAccepted` envelope. It does not return a Profile synchronously. Poll
`GET /v1/subjects/{subject_id}/jobs/{job_id}` with the same authenticated
tenant and namespace. The status DTO exposes kind, status, attempts, retry
availability, timestamps and a stable terminal error code; it does not expose
payload, lease owner/token or internal exception text.

The terminal statuses are `succeeded` and `dead_letter`; intermediate states
are `pending`, `running`, and `retry_scheduled`. A missing Job or a Job in
another scope maps to `JOB_NOT_FOUND`. Existing `profiles:refresh` and profile
read/compare endpoints remain synchronous and compatible. Embedded/Remote SDK
names and a complete polling example are in [`inference-guide.md`](inference-guide.md).
