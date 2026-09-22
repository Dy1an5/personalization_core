"""Platform-neutral input conversion protocol.

The protocol is intentionally limited to pure conversion.  An adapter receives
an already selected subject scope and an untrusted JSON-like payload, then
returns the validated Core ingestion DTO.  It must not persist data, inspect
repositories, invoke providers, or derive features.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.identifiers import SubjectRef


@runtime_checkable
class GenericEventAdapter(Protocol):
    """Convert one external payload into a validated event ingestion input.

    ``name`` and ``version`` identify the conversion algorithm.  Implementations
    should raise :class:`InvalidArgumentError` for malformed input (or another
    structured domain input error) and must not perform persistence or inference.
    The adapter owns the ``source``, ``schema_version`` and
    ``idempotency_key`` values placed in its returned ``EventCreate``; Core only
    validates and stores those values.
    """

    name: str
    version: str

    def adapt(
        self,
        subject: SubjectRef,
        payload: Mapping[str, object],
    ) -> EventIngestionInput:
        """Return a validated DTO or raise a structured input error."""

        raise NotImplementedError
