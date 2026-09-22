# Server quickstart

Install the server extras and configure a database and deterministic development
token:

```bash
uv sync --extra postgres
export DATABASE_URL='postgresql+asyncpg://user:password@localhost:5432/personalization'
export API_KEY='local-development-key'
export API_TENANT_ID='demo-tenant'
export RUN_JOB_WORKER=1
export JOB_WORKER_BATCH_SIZE=20
export JOB_WORKER_POLL_INTERVAL=1.0
uv run uvicorn 'personalization_core.api.server:create_server_app' --factory --port 8080
```

The server runs Alembic migrations separately; apply them with
`uv run alembic upgrade head`. A minimal health and event request is:

```bash
curl http://localhost:8080/v1/health/live
curl -X POST http://localhost:8080/v1/subjects/user-1/events \
  -H 'Authorization: Bearer local-development-key' \
  -H 'X-Namespace: demo' -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: view-1' \
  -d '{"event":{"event_type":"article.viewed","source":"demo","idempotency_key":"view-1","occurred_at":"2026-09-19T00:00:00Z","schema_version":"1","polarity":"positive","properties":{"topic":"python"}}}'
```

The response envelope contains `data.status="created"` and HTTP 201. Repeating
the same request with the same header is safe and returns HTTP 200 with
`data.status="replayed"`. A changed body with the same key returns a structured
`IDEMPOTENCY_CONFLICT` error. Context is requested with the same trusted scope:

```bash
curl -X POST http://localhost:8080/v1/subjects/user-1/context:resolve \
  -H 'Authorization: Bearer local-development-key' \
  -H 'X-Namespace: demo' -H 'Content-Type: application/json' \
  -d '{"query":"python"}'
```

For local development the embedded SQLite quickstart is simpler. Production
deployments should provide a real authenticator and rotate tokens outside Core.

`RUN_JOB_WORKER=1` starts the lifecycle worker. Without it, the API still
accepts rebuild Jobs, but a separately managed worker or another process must
drain the shared PostgreSQL queue. A rebuild is submitted and polled as follows:

```bash
curl -X POST http://localhost:8080/v1/subjects/user-1/profiles:rebuild \
  -H 'Authorization: Bearer local-development-key' -H 'X-Namespace: demo' \
  -H 'Content-Type: application/json' -d '{"horizon":"long_term"}'

curl http://localhost:8080/v1/subjects/user-1/jobs/JOB_UUID \
  -H 'Authorization: Bearer local-development-key' -H 'X-Namespace: demo'
```

The Job status is scoped by tenant, namespace, and subject; `dead_letter` requires
operator handling and is not a successful profile result.
