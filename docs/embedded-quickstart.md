# Embedded SDK Quickstart

The embedded SDK runs the existing application services directly in Python; it
does not start an HTTP server. SQLite can be temporary or persistent. The
factory is synchronous, while initialization and all operations are
asynchronous.

The minimum path does not require an Adapter: construct `SubjectRef` and
`EventIngestionInput` directly, then inspect `EventIngestionResult.status` for
`created` or `replayed`. Use `GenericEventAdapter` or `map_input` only when an
external payload still needs conversion.

## Complete asynchronous flow

```python
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from personalization_core.public import (
    ContextRequest,
    EventCreate,
    EventIngestionInput,
    MemoryCreateInput,
    MemoryKind,
    Namespace,
    PersonalizationEngine,
    Polarity,
    PreferenceTarget,
    SubjectId,
    SubjectRef,
    TenantId,
)


async def run(path: str | Path) -> None:
    subject = SubjectRef(
        tenant_id=TenantId("demo-tenant"),
        namespace=Namespace("demo"),
        subject_id=SubjectId("user-1"),
    )
    occurred_at = datetime.now(UTC)

    # The async context creates the schema on first entry and disposes the
    # engine on exit. Repeating initialize() is also safe when explicit setup
    # is preferred.
    async with PersonalizationEngine.from_sqlite(path) as engine:
        await engine.initialize()

        batch = await engine.events.ingest_batch(
            subject,
            [
                EventIngestionInput(
                    event=EventCreate(
                        event_type="article.viewed",
                        source="demo",
                        idempotency_key="view-1",
                        occurred_at=occurred_at,
                        schema_version="1",
                        polarity=Polarity.POSITIVE,
                        properties={"topic": "python"},
                    )
                )
            ],
        )
        assert batch.created_count == 1

        replay = await engine.events.ingest_event(
            subject,
            EventIngestionInput(
                event=EventCreate(
                    event_type="article.viewed",
                    source="demo",
                    idempotency_key="view-1",
                    occurred_at=occurred_at,
                    schema_version="1",
                    polarity=Polarity.POSITIVE,
                    properties={"topic": "python"},
                )
            ),
        )
        assert replay.status.value == "replayed"

        memory = await engine.memories.add(
            subject,
            MemoryCreateInput(
                key="preference.language",
                kind=MemoryKind.PREFERENCE,
                content="The user prefers Python.",
                target=PreferenceTarget(dimension="language", value_key="python"),
                polarity=Polarity.POSITIVE,
            ),
        )

        profile = await engine.profiles.refresh(subject)
        context = await engine.context.resolve(
            ContextRequest(subject=subject, query="python")
        )
        assert memory.id in {hit.memory.id for hit in context.memories}
        assert profile.subject == subject


async def temporary_database() -> None:
    with TemporaryDirectory() as directory:
        await run(Path(directory) / "personalization.sqlite")


asyncio.run(temporary_database())
```

For a persistent database, pass a stable path instead of a temporary
directory. Parent directories are created automatically (except for
`:memory:`). Closing and reopening the same path preserves subjects, events,
memories, and profile snapshots:

```python
async def persistent_database(path: Path) -> None:
    async with PersonalizationEngine.from_sqlite(path) as engine:
        await engine.initialize()
        # Perform writes here.

    async with PersonalizationEngine.from_sqlite(path) as engine:
        subject = SubjectRef(
            tenant_id=TenantId("demo-tenant"),
            namespace=Namespace("demo"),
            subject_id=SubjectId("user-1"),
        )
        events = await engine.events.list_events(subject)
        assert events.items
```

`from_components(...)` is available when the application owns the schema and
infrastructure. It reuses the supplied `UnitOfWorkFactory` and optional
`Clock`, extractor, indexes, providers, and audit sink; it does not call
`create_all` and does not close an injected SQLAlchemy engine.

## Synchronous wrapper boundary

Code that does not already run an event loop can use the synchronous wrapper:

```python
from personalization_core.sdk import PersonalizationClient

client = PersonalizationClient.from_sqlite("./data/personalization.sqlite")
try:
    events = client.events.list_events(subject)
finally:
    client.close()
```

`PersonalizationClient` uses `asyncio.run` for each operation. It must not be
used from an async function, notebook cell, ASGI handler, or any other thread
with a running event loop; it raises
`SyncClientInAsyncContextError` before creating a coroutine. Use
`PersonalizationEngine` and `await` its operations in those contexts.

## v0.3 rebuild Job

For a durable derived rebuild, enqueue it and drain the embedded worker explicitly:

```python
accepted = await engine.enqueue_profile_rebuild(subject)
while True:
    result = await engine.run_pending_jobs(limit=20, worker_id="quickstart")
    if result.claimed == 0:
        break
status = await engine.get_job(subject, accepted.id)
profile = await engine.profiles.get_latest(subject)
```

The queue is at-least-once and handlers are idempotent. For a long-running local
service use `start_job_worker()`/`stop_job_worker()`; do not treat a Job accepted
response as a completed Profile.

## v0.4 structured Context and the analysis handoff

`resolve` returns one `ContextBundle` that carries both the v0.3 raw sections and the
v0.4 structured views, each item traceable to a Memory id or FeatureState key plus its
evidence references:

```python
bundle = await engine.context.resolve(
    ContextRequest(
        subject=subject,
        query="python",
        include_inferred=True,
        token_budget=1200,
        as_of=as_of,
    )
)
assert bundle.structured_constraints[0].provenance.evidence_refs
assert bundle.explicit_preferences or bundle.inferred_preferences
assert bundle.metadata is not None and bundle.truncation is not None
assert bundle.metadata.token_estimator_name == "utf8-char-approx"
```

`estimated_tokens` is an approximation from the injected
[`TokenBudgetEstimator`](context-contract-v0.4.md) implementation, never a model's real
token count. Pass your own estimator to `from_sqlite(...)`/`from_components(...)` to
align the budget with the tokenizer you actually use.

Pair the bundle with candidates you retrieved yourself, locally:

```python
from personalization_core.public import Candidate

analysis = await engine.context.analysis_input(
    ContextRequest(subject=subject, query="python", as_of=as_of),
    [
        Candidate(
            id="doc-7",
            content="document text owned by the caller",
            source="caller-retriever",
            source_version="1",
        )
    ],
)
```

No model call happens anywhere in Core, nothing is written, and the candidates never
leave the process. If a model's conclusion should become a fact, ingest it explicitly
(`engine.events.ingest_event(...)` or `engine.memories.add_memory(...)`) and then
refresh the Profile; see
[`context-llm-boundary.md`](context-llm-boundary.md) for that boundary.
