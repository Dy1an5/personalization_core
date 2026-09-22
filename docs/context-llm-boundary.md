# Context and LLM handoff boundary (v0.4)

This document freezes who does what around `ContextBundle`. Context is the last
thing Core produces and the first thing the caller's analysis system consumes. The
line between them is a hard boundary, not a convention.

## Core never talks to a model

Core contains no LLM client, no embedding call inside the Context path, no prompt
template, no natural-language generation, and no automatic feedback learning. It
emits structured values only, and it never parses natural language. Adding a model
call to `ContextService`, `ContextPolicy`, the token estimator, or any port they use
is a contract break, not a feature.

The deterministic parts of a build are fully replayable without a model:

| Concern | Owner | Version field |
| --- | --- | --- |
| Filtering, section mapping, ranking | Core `ContextPolicy` | `context_policy_version` |
| Bundle assembly, budget accounting | Core `ContextService` | `algorithm_version` (`context-resolver-2.0`) |
| Token accounting | injected estimator | `token_estimator_name` / `token_estimator_version` |
| Relevance, ranking of candidates, prompt, model choice | caller | caller-owned |

`ContextBuildMetadata` records the Core-side versions plus `as_of`,
`request_digest`, `profile_id`/`profile_version`, index/reranker versions and the
counters in `input_summary`, so a caller can reproduce or explain a build. The
digest is a canonical projection of the request shape and query hash only: it never
carries the query text, subject identity, or body content.

## What crosses the line

`ContextAnalysisInput` is the handoff object. It has exactly two fields, `bundle`
and `candidates`, and no methods. `Candidate` and `CandidateSet` are caller-owned
values: `id`, `content` (bounded), `metadata`, `score`, `source`, `source_version`,
and a set `version`. All three types are frozen, `extra="forbid"` domain models.

The handoff is ephemeral:

- Core does not store, cache, index, queue, or echo candidates. There is no Context
  or Candidate table, and `context:resolve` never receives them.
- The SDK helper `context.analysis_input(request, candidates)` resolves Context and
  pairs it with candidates locally. Over HTTP/Remote, only the Context request goes
  on the wire.
- Nothing in Core accepts a `ContextAnalysisInput` as input, and no application
  service signature mentions `Candidate` at all.

## Nothing writes back implicitly

A model answer — natural language or structured — changes nothing in Core. The only
state-changing entrances are the ones the caller invokes deliberately:

| Entrance | Effect |
| --- | --- |
| `events.ingest` / `ingest_batch` | new normalized behavior fact; feeds the Feature/Profile pipeline |
| `memories.add` / revision / assertion | explicit user-stated fact with `actor` and `reason` |
| `profiles.refresh` | rebuilds the derived Profile snapshot |
| purge / delete | privacy removal |

A caller that wants a model result recorded must submit it as its own input and take
responsibility for it, typically as an Event whose `source` names the analysis system
and whose `properties` carry the decision, or as an explicit Memory when the user
confirmed it. That write then follows the normal rules: it is a new fact with its own
provenance, it can conflict with earlier data, and it never silently overwrites an
explicit user statement. `ContextAnalysisInput` deliberately offers no
`apply`, `record`, `persist`, or `write_back` method to hide that decision.

## Leakage rules at the boundary

Body text never leaves the request/response pair:

- **Audit** — a Context build emits one `context.resolve` row whose metadata is a
  fixed whitelist of versions, counts, flags, `query_hash`, `query_length` and
  `request_digest`. The recursive sanitizer additionally drops any `content`,
  `query`, `excerpt`, `evidence_quote`, `token`, `secret`, `credential`,
  `authorization`, `api_key` or `password` key, at every nesting level.
- **Metrics** — `context_builds_total{status,truncated}` only. Every label passes
  `safe_metric_label` (character filter plus 80-char cap), and subject ids are
  collapsed to `{subject_id}` in HTTP path labels.
- **Errors** — HTTP validation failures report `loc`, `type` and `message`; they do
  not echo the submitted value, and unknown or foreign-scope subjects collapse to one
  `404 SUBJECT_NOT_FOUND` shape so existence is not disclosed.
- **Jobs** — durable Job payloads stay ID/enum-only, and no Job kind exists for
  Context or analysis.
- **Export** — subject export returns the caller's own Events, Evidence, Memories,
  observations, states and snapshots. It contains no Context build, no candidate, and
  no query text, because none of those are persisted.

Export is still the data-portability surface: it legitimately contains Memory
content and evidence rows for that subject, behind authentication and the full scope.

## Caller responsibilities

Callers own everything downstream: prompt construction, model selection, retention of
the prompt and answer, and any PII the answer itself introduces. Because Context is
replayable from `as_of` plus the stored facts, a caller that keeps no copy of the
bundle can rebuild it, but it cannot rebuild its own candidates or model output —
Core never had them.

## Where this is enforced

- `tests/contract/test_v040_context_privacy.py` — audit whitelist, sanitizer
  behaviour, metrics label vocabulary, handoff type surface, service signature scan,
  export/job freedom from Context artifacts, and HTTP error bodies.
- `tests/e2e/test_v040_no_writeback.py` — a real SQLite engine, a fake analysis system
  that produces both natural-language and structured output, row counts and profile
  version unchanged, a raw scan of every persisted table for the query/candidate/
  answer markers, and the explicit write-back path as the only way facts move.
- `tests/e2e/test_v040_context_handoff.py` and
  `tests/contract/sdk/test_v040_context_sdk.py` — candidates never leave the client.
