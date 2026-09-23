# Local Web UI

Core includes a small, localhost-oriented browser UI for manually entering
generic Events and inspecting the derived data for one subject. It uses the same
Application Services as the API and stores data in SQLite; it does not write
database tables directly.

Start it with the default local database:

```bash
uv run personalization-core-web
```

Open <http://127.0.0.1:8000/>. To use another SQLite file or port:

```bash
PERSONALIZATION_DB=/tmp/demo.sqlite LOCAL_WEB_PORT=8010 \
  uv run personalization-core-web
```

The page writes `Event` facts with a tenant, namespace, subject, event type,
source, idempotency key, timestamp, polarity, value, schema version and JSON
properties. The timestamp and idempotency key are generated and displayed in
the form automatically. A separate Memory form accepts a key, kind, content,
polarity, scope and confidence. The page then shows Events, Memories, Feature
States and the latest Profile for the same subject scope. The local worker is
enabled so feature jobs created by ingestion can be processed automatically.

This factory is intended for local development. It binds to `127.0.0.1` by
default and should not be exposed publicly without adding an authentication
layer.
