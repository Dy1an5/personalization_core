# v0.5 Replay, Feedback & Observability

Status: implemented in v0.5.0 (Phases 1–5). This document describes **only behaviour that
already ships** and how to read it. The normative field contract (event types, payload
shapes, size limits, idempotency) is
[`feedback-contract-v0.5.md`](feedback-contract-v0.5.md); evaluation is covered by
[`evaluation-v0.5.md`](evaluation-v0.5.md).

Everything here reinforces two invariants: feedback and traces are **facts stored only as
append-only Events** (no new table or migration), and **no body is ever stored** — only ids,
controlled enums, counts and canonical digests.

## 1. The loop at a glance

```text
Event 事实 → Feature / Profile → ContextBundle → 调用方 Provider / 决策
   ↑                                                     │  (caller mints trace_id)
   │   explicit correction (confirmed change)            ↓
   └── Memory ← FeedbackProjection ← feedback / trace Events
                                                    ↓
                         deterministic replay + online / offline evaluation
```

Behavioural feedback (`shown`/`accepted`/`rejected`/`skipped`) is a **count, not a label**: it
never becomes an explicit Memory and never edits a Profile. Only an explicitly confirmed
structured `change` on `modified`/`corrected` can project into an explicit Memory, and that
projection runs through the public Embedded or HTTP/Remote feedback entry point. The Event and
Memory projection commit atomically (see §4).

## 2. Recording feedback

`FeedbackEventPayload` and `FeedbackChange` are exported from `personalization_core.domain`
(and the top-level `public` surface). The service always injects the authenticated
`(tenant_id, namespace, subject_id)`; the payload must not carry any of them.

### Embedded SDK

```python
from datetime import UTC, datetime
from personalization_core.domain.enums import FeedbackKind
from personalization_core.domain.feedback import FeedbackEventPayload

result = await engine.feedback.record_feedback(
    subject,
    FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key="fb-0001",
        occurred_at=datetime.now(UTC),
    ),
)
assert result.status.value in {"created", "replayed"}
```

`record_feedback` returns the same `EventIngestionResult` (`created` / `replayed`) as ordinary
event ingestion, because feedback is stored through the existing Event store.

### HTTP / Remote SDK

Auth is the only source of scope; the request body is wrapped and rejects unknown fields
(`extra="forbid"`), so a stray `prompt`/answer field is rejected with `400 INVALID_ARGUMENT`.

```http
POST /v1/subjects/user-1/feedback
Authorization: Bearer <token>
X-Namespace: demo
Idempotency-Key: fb-0001
Content-Type: application/json

{ "feedback": { "feedback_kind": "accepted", "source": "app-ui",
  "idempotency_key": "fb-0001", "occurred_at": "2026-09-23T10:15:00Z" } }
```

`201` on first write, `200` when the identical `(subject, source, Idempotency-Key)` replays.
The remote client mirrors this: `client.feedback.record_feedback("user-1", payload)`.

### Online feedback summary (aggregate only)

```python
summary = await engine.feedback.feedback_summary(
    subject, window_start=start, window_end=end
)
summary.counts["accepted"]  # int, per FeedbackKind
summary.acceptance_rate     # accepted / unique observed exposures, or None when zero
```

HTTP `GET /v1/subjects/{id}/feedback/summary?window_start=...&window_end=...` returns the same
aggregate as JSON (`counts`, `exposures`, `shown`, `schema_versions`,
`ignored_unknown_schema`, `corrupt_events`, `rates`) and **never** raw Event `properties`. The
window is half-open (`window_end` is exclusive), both bounds must be timezone-aware
(otherwise `400`), and it raises `404 SUBJECT_NOT_FOUND` for a subject with no data. Unknown
`schema_version` rows and undecodable rows are counted, not silently dropped.
Events sharing a `decision_id` represent one exposure; when no id is supplied, each feedback
event is counted as a separate observable exposure.

## 3. Recording Context / Provider traces

Traces are recorded **explicitly by the caller**. Context resolution never silently persists a
trace and never writes any text to logs. The caller owns `trace_id`: it generates a UUID when
it builds a Context and reuses that id on the `ContextUsageTrace`, any downstream
`ProviderExecutionTrace.context_trace_id`, and any `FeedbackEventPayload.trace_id`.

```python
from uuid import uuid4
from personalization_core.domain.enums import TraceStatus
from personalization_core.domain.traces import (
    ContextUsageTrace,
    ProviderExecutionTrace,
)

trace_id = str(uuid4())
await engine.traces.record_context_trace(
    subject,
    ContextUsageTrace(
        trace_id=trace_id,
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=now,
        memory_ids=[str(memory_id)],
        section_counts={"recent_interests": 5},
        bundle_digest="0" * 64,  # 64 lowercase hex
        occurred_at=now,
    ),
)
await engine.traces.record_provider_trace(
    subject,
    ProviderExecutionTrace(
        trace_id=str(uuid4()),
        context_trace_id=trace_id,
        provider_name="reranker-a",
        provider_version="1.0",
        input_contract_version="context-usage-trace-1.0",
        status=TraceStatus.ERROR,
        error_code="provider_unavailable",  # allowed only when status == error
        occurred_at=now,
    ),
)
```

- `status` is `ok | error | skipped`; `error_code` is present **iff** `status == error`. This is
  what makes a provider failure or a deliberate skip individually explainable without any body.
- Idempotency: the service keys a trace by `<event_type>:<trace_id>`, so re-recording the same
  trace replays instead of duplicating.
- Reads are provided on the embedded SDK (`list_context_traces`, `list_provider_traces`,
  `get_trace`) and are **scoped to one subject**. The HTTP layer intentionally exposes **no**
  unauthenticated trace-read endpoint; a feedback that references a `trace_id` outside its own
  subject is rejected exactly like a missing one (no existence leak).

## 4. Explicit correction → governed Memory (Step 1.6)

`FeedbackProjectionService` is the only path that turns a correction into a Memory, and it
reuses the ordinary governance services so no rule is bypassed: the correction is appended as
an immutable feedback Event first, then `MemoryService` creates/supersedes the target slot with
explicit authority, bound to an `EvidenceCreate(EVENT, source_ref="event:<id>")`.

```python
from personalization_core.application.feedback_projection_service import (
    FeedbackProjectionService,
)
from personalization_core.domain.enums import FeedbackAssertion, FeedbackKind
from personalization_core.domain.feedback import FeedbackChange, FeedbackEventPayload

projection = FeedbackProjectionService(engine.feedback_service, engine.memory_service)
outcome = await projection.record(
    subject,
    FeedbackEventPayload(
        feedback_kind=FeedbackKind.CORRECTED,
        source="app-ui",
        idempotency_key="correct-1",
        change=FeedbackChange(
            slot_dimension="topic",
            slot_value_key="horror",
            assertion=FeedbackAssertion.AFFIRM,
            value=True,
            polarity=Polarity.POSITIVE,
        ),
        occurred_at=now,
    ),
)
assert outcome.projected and outcome.memory is not None
# The Memory key is derived from the slot coordinate:
assert outcome.memory.key == "explicit:topic:horror"
```

Re-projecting the identical correction is content-idempotent (no duplicate Memory revision).
A plain `record_feedback` of a `corrected` payload stores the fact only; the Memory appears
only through this projection call. After it, a later `profiles.refresh` + `context.resolve`
surfaces `horror` among `explicit_preferences`.

## 5. Deterministic replay

`ReplayService` (an application service; in v0.5.0 it is **not** wired into the SDK or a public
HTTP route — it is used directly and by evaluation) rebuilds Feature / Profile / Context for one
subject from raw Events at pinned versions, in an **isolated** unit of work.

```python
from personalization_core.application.replay_service import ReplayService
from personalization_core.domain.replay import ReplayRequest

# `replay_store_factory` is a zero-arg callable producing an isolated UnitOfWorkFactory
# (e.g. a fresh in-memory or temp-SQLite factory); it is where the copy is written, never
# the live store. `registry` is the FeatureExtractorRegistry the pipeline was built with.
replay = ReplayService(
    engine.uow_factory,
    engine.clock,
    registry,
    replay_store_factory=fresh_store_factory,
    pipeline=PIPELINE,
)
report = await replay.replay(
    subject,
    ReplayRequest(
        pipeline_name="domain-pipeline",
        pipeline_version="1.0",
        context_policy_version="context-policy-2.0",
        as_of=now,
    ),
)
assert report.replayable
# Two replays of the same window at the same versions are digest-identical:
assert report.input_digest == (await replay.replay(subject, request)).input_digest
```

`ReplayRequest` has **no `subject` field** — the service injects the authorized `SubjectRef`, so
a caller cannot forge a cross-subject replay. Optional `event_from`/`event_to` bound the input
window; `mode` defaults to `dry_run`.

### Reading `ReplayReport`

The report carries only `event_count` + `input_digest`, per-stage counts and **canonical content
digests** (`feature_digest`, `profile_digest`, `context_digest`), timing, `replayable`,
`replayability` and a per-stage `errors[]`. It never contains a body.

Guarantees and limits:

- **`dry_run` (default) is non-destructive**: it never calls `replace_states`, never `commit()`s,
  and suppresses the processing-run pre-commit, so every persisted derived row is byte-identical
  before and after. `commit_projection` is an explicit opt-in that reuses the existing rebuild
  write semantics unchanged.
- **Determinism caveat**: `FeatureState` stores only the latest aggregate, so an old `as_of` is
  exact only while the underlying observations still exist; history already overwritten is
  reported as **not exactly replayable**, not fabricated.
- **Version limits**: only `context-policy-2.0` can execute today, so Context replay at any
  other policy version returns a structured "unreplayable" reason; an unknown pipeline name or
  version yields a `ReplayStage.FEATURE` `UNKNOWN_PIPELINE` error rather than a wrong result.
- Requested feature dimensions are replayed individually. Memories created after `as_of` are
  excluded; if a Memory's current revision was updated after `as_of`, the report marks replay
  unreplayable because its prior value cannot be recovered from current state alone.
- Wall-clock fields and external index/provider versions are excluded from the compared
  digests; comparison is on canonical content only.

## 6. Low-confidence disposition

`recommend(signals, policy)` is a **pure function** (`personalization_core.domain`) returning a
`ConfidenceDisposition`: an advisory `ConfidenceAction`
(`accept | skip | degrade | request_confirmation | retry_stronger_provider`), a reason code, and
`requires_caller_action`. Core performs **no** side effect — it never calls a provider, never
prompts for confirmation itself, and `accept` always sets `requires_caller_action=False`.

Fixed gate order (a confidence value can never bypass them): evidence sufficiency → scope
visibility → explicit-precedence / conflict. A low score can **down-rank or annotate**, but can
never drop a mandatory item, an evidence reference, or an exposed conflict. Thresholds come from
an explicit caller policy (or a supplied calibration); there is **no** universal default.

`ContextService.resolve_with_confidence_guidance(request, policy, calibrated=False)` runs the
unchanged v0.4 `resolve_context` and then attaches a `ContextConfidenceGuidance` over the
inferred preferences, structured interests and conflicts. The returned `ContextBundle` itself is
byte-identical to v0.4 — guidance is additive metadata, never a mutation of resolution.

## 7. Export and purge

Because feedback and trace Events live entirely in `Event.properties` inside the existing
`events` table:

- **export** includes them verbatim with their `schema_version` and properties, and pulls the
  correction's Event-backed Evidence — no new export field.
- **purge** deletes them by `(tenant_id, namespace, subject_id)` regardless of `event_type`; the
  retained purge audit stays counts/digest only (no bodies).

[privacy.md](privacy.md) covers the broader lifecycle; both new Event types inherit it
automatically.

## 8. Related documents

- [`feedback-contract-v0.5.md`](feedback-contract-v0.5.md) — frozen field/limit contract.
- [`evaluation-v0.5.md`](evaluation-v0.5.md) — offline / provider / online evaluation.
- [`context-contract-v0.4.md`](context-contract-v0.4.md) — the ContextBundle this loop rebuilds.
- [`privacy.md`](privacy.md) — export / soft-delete / purge / audit.
