# Plugin development

An independently distributed adapter must depend on `personalization_core.public`,
not `domain`, `application`, `infrastructure`, or SDK implementation modules.

## Generic event adapter

For integrations that need a small amount of code to normalize an external
payload, implement the optional `GenericEventAdapter` protocol and expose only
the generic `Mapping[str, object]` input boundary:

```python
from collections.abc import Mapping

from personalization_core.public import (
    EventIngestionInput,
    GenericEventAdapter,
    SubjectRef,
)


class ExampleAdapter:
    name = "example"
    version = "1"

    def adapt(
        self, subject: SubjectRef, payload: Mapping[str, object]
    ) -> EventIngestionInput: ...
```

The adapter is a pure conversion boundary: it validates and returns an
`EventIngestionInput`, or raises a structured input error such as
`InvalidArgumentError`. It does not persist, read repositories, call an LLM or
provider, produce features, or access another subject. The adapter owns the
`source`, `schema_version`, and `idempotency_key` values in its returned event;
Core does not invent those values. Simple callers may continue constructing
`EventIngestionInput` directly, without installing an adapter.

## Declarative mapping configuration

When an external JSON shape only needs field selection and basic conversion,
use `InputMappingConfig` from `personalization_core.application`. A config has
`name`, `version`, explicit `scope` bindings for all three SubjectRef fields,
and unique `fields` rules targeting only Event, Entity, or Evidence input
fields. Each rule chooses one bounded dotted `path` (maximum five segments) or
a `constant`, and can declare `required`, `default`, and `value_type`.

The schema does not execute mappings. It rejects duplicate/unknown targets,
unsafe paths and ambiguous source/default combinations before a future executor
handles a payload. `tenant_id` cannot be read from an untrusted payload;
configure it as caller-owned or fixed. Mapping configuration cannot express
scripts, function calls, network requests, Feature/Profile/Context output, or
any persistence operation.

`map_input(subject, payload, config)` is the pure executor. It returns a
validated `EventIngestionInput` and never opens a repository or writes an
Entity. Entity type/external-id mappings become the Event's scoped reference;
full Entity content must be upserted separately through the existing service.

## Feature extractor

Implement the frozen protocol:

```python
class FeatureExtractor(Protocol):
    name: str
    version: str
    supported_event_types: frozenset[str]

    async def extract(
        self, event: Event, entity: Entity | None
    ) -> Sequence[FeatureObservationDraft]: ...
```

An extractor reads only generic event/entity fields and returns validated drafts.
Scores and confidence are constrained to `[-1, 1]` and `[0, 1]`; the engine adds
event/evidence references and persists the extractor version.

## Aggregation and registration

Aggregators implement `aggregate(observations, now)` for one feature dimension.
Register extractors with `FeatureExtractorRegistry`; use
`FeatureExtractorRegistry.with_builtins()` when the standard recency/frequency
aggregators are desired. Names and versions must be stable, and changing their
meaning requires a new version plus a rebuild.

## v0.3 exact-version policy

The selected pipeline records exact `(name, version)` refs for every Extractor
and Aggregator. A worker rejects an unknown pipeline or a version mismatch;
never silently substitute the latest plugin. A semantic change requires a new
plugin version, deployment of that version, and a rebuild of the selected
pipeline. Old observations remain available for audit and separate comparison;
they are not mixed with the new version during aggregation.

Provider-backed extraction is optional. A Provider may implement an Extractor
or another port, but Core's deterministic Event→Observation path does not
require a network, LLM, embedding service, or vendor benchmark. Mark external
evaluation scenarios explicitly and keep provider payloads bounded and
privacy-reviewed.

Platform-specific values belong in adapter input models and generic JSON attributes,
never in Core columns. Empty or malformed adapter inputs should be rejected before
calling Core. Tests should verify DTO mapping, namespace isolation, idempotency, and
that imports do not reach Core internals.
