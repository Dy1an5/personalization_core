# HTTP API

The FastAPI application is mounted under `/v1`. Requests authenticate with
`Authorization: Bearer <token>`. The authenticated tenant is used as the trusted
tenant; `X-Tenant-Id` may repeat it and `X-Namespace` selects the namespace (default
`default`). A request ID is accepted in `X-Request-Id` or generated and returned in
the response header.

The historical v0.2.0 operation snapshot is in `openapi-0.2.0.json`; the
current additive v0.3.0 snapshot is in `openapi-0.3.0.json`. The v0.2 snapshot
preserves the published operation paths from `openapi-0.1.0.json` while documenting the
minimum generic ingestion semantics below. It covers health,
entity/event ingestion and listing, memory CRUD/search/extraction/transitions,
profile refresh/read/compare, context resolution, export, soft delete, and purge.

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
