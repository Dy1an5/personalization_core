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

The page writes `Event` facts and `Memory` records in two side-by-side columns;
fields within each form are arranged vertically. Tenant, namespace and subject
are entered independently for each form. Source, schema version, idempotency
key, timestamp, actor and reason are displayed as grey, non-editable fields
because the page supplies them automatically.

The data area below the forms shows Events, Memories, Feature States and the
latest Profile for the selected subject. Record tables include every returned
field, including fields whose value is `null`, so the local SQLite data can be
inspected without hiding columns.

The local worker is enabled so feature jobs created by ingestion can be
processed automatically.

This factory is intended for local development. It binds to `127.0.0.1` by
default and should not be exposed publicly without adding an authentication
layer.
