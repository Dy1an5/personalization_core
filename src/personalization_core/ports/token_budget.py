"""Token budget estimation port.

Core never depends on a model vendor's tokenizer.  Any estimator satisfying this
protocol may be injected; its ``name``/``version`` are recorded in the build metadata so
an estimate can always be explained and replayed.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class TokenBudgetEstimator(Protocol):
    name: str
    version: str

    def estimate_text(self, text: str) -> int:
        """Cost of one free-text value. Always at least one token."""
        raise NotImplementedError

    def estimate_context_item(self, item: object) -> int:
        """Cost of one structured item, including its field names and evidence."""
        raise NotImplementedError

    def estimate_bundle(self, bundle: object) -> int:
        """Cost of a complete serialisable ContextBundle, envelope included."""
        raise NotImplementedError
