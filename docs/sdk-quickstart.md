# Remote SDK quickstart

The async SDK is intended for applications that already have an event loop:

```python
import asyncio
from datetime import UTC, datetime
from personalization_core.sdk import AsyncPersonalizationClient
from personalization_core.public import EventCreate, EventIngestionInput, Polarity

async with AsyncPersonalizationClient(
    base_url="http://localhost:8080",
    api_key="local-development-key",
    tenant_id="demo-tenant",
    namespace="demo",
) as client:
    event = EventIngestionInput(
        event=EventCreate(
            event_type="article.viewed",
            source="demo",
            idempotency_key="view-1",
            occurred_at=datetime.now(UTC),
            schema_version="1",
            polarity=Polarity.POSITIVE,
        )
    )
    created = await client.events.ingest_event("user-1", event)
    replayed = await client.events.ingest_event("user-1", event)
    assert created.status.value == "created"
    assert replayed.status.value == "replayed"
    bundle = await client.context.resolve(
        "user-1", query="python", use_case="recommendation"
    )
    print(bundle.algorithm_version, bundle.estimated_tokens)

    accepted = await client.profiles.rebuild("user-1")
    while True:
        status = await client.jobs.get("user-1", accepted.id)
        if status is not None and status.status.value in {"succeeded", "dead_letter"}:
            break
        await asyncio.sleep(0.5)
    assert status is not None and status.status.value == "succeeded"
    profile = await client.profiles.get_latest("user-1")
```

`PersonalizationClient` exposes the same operation names for synchronous programs;
call `close()` in a `finally` block. Do not use it while an event loop is running.
The client sends bearer, tenant, namespace, request ID, and event idempotency
headers. It retries safe requests and idempotent single-event writes only. Server
errors are raised as SDK exceptions and preserve the latest request ID. Event
payloads remain generic `EventCreate`/`EvidenceCreate` data; the SDK does not
run adapters or duplicate Core mapping, idempotency, or scope logic.

## v0.4 Context and the candidate handoff

`resolve` returns the full structured bundle, so the v0.4 views are readable directly:

```python
bundle = await client.context.resolve(
    "user-1", query="python", use_case="recommendation", include_inferred=True
)
for constraint in bundle.structured_constraints:
    print(constraint.key, constraint.authority, constraint.provenance.evidence_refs)
print(bundle.metadata.context_policy_version, bundle.truncation.reason.value)
```

`analysis_input` resolves over HTTP and then wraps the caller's own candidates
in-process. Only the Context request crosses the wire; candidates, the model prompt
and the model answer never reach Core:

```python
from personalization_core.public import Candidate, ContextRequest

analysis = await client.context.analysis_input(
    ContextRequest(subject=client.subject_ref("user-1"), query="python"),
    [
        Candidate(
            id="item-9",
            content="retrieved document body held by the caller",
            source="caller-retriever",
            source_version="3",
            score=0.82,
        )
    ],
)
assert analysis.bundle.query_hash == bundle.query_hash
assert analysis.candidates.candidates[0].id == "item-9"
```

Core never calls a model and never writes a model answer back. To record a conclusion,
ingest it yourself — `client.events.ingest_event(...)` for observed behaviour or
`client.memories.add(...)` for something the user stated — so it carries your authority
and provenance. See [`context-llm-boundary.md`](context-llm-boundary.md).

## v0.5 feedback, traces and online summary

The remote client exposes the same `feedback` / `traces` groups and the exact same
strict domain DTOs as the embedded engine; serialization is equivalent, and scope still
comes only from the token + `X-Namespace` + path `subject_id`, never the body.

```python
from uuid import uuid4
from datetime import UTC, datetime
from personalization_core.public import (
    ContextUsageTrace,
    FeedbackEventPayload,
    FeedbackKind,
)

now = datetime.now(UTC)

# A feedback fact (behavioural, not a label). Idempotency-Key may also be set as a header.
await client.feedback.record_feedback(
    "user-1",
    FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key="fb-0001",
        occurred_at=now,
    ),
)

# A caller-minted context trace, correlated to the same trace_id a later feedback uses.
await client.traces.record_context_trace(
    "user-1",
    ContextUsageTrace(
        trace_id=str(uuid4()),
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=now,
        bundle_digest="0" * 64,
        occurred_at=now,
    ),
)

# Aggregate read only — returns counts/rates for the window, never raw properties.
summary = await client.feedback.feedback_summary(
    "user-1", window_start=now, window_end=now  # window_end is exclusive
)
```

Like the embedded path, there is no unauthenticated trace-read route: a `feedback` whose
`trace_id` falls outside the caller's subject is rejected the same way as a missing one.
Field limits and the replay/evaluation boundaries live in
[`feedback-contract-v0.5.md`](feedback-contract-v0.5.md),
[`replay-and-observability-v0.5.md`](replay-and-observability-v0.5.md) and
[`evaluation-v0.5.md`](evaluation-v0.5.md).
