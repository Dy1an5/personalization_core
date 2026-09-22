"""Default deterministic token budget estimator (``utf8-char-approx/1.0``)."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import cast

from pydantic import BaseModel

CHARS_PER_TOKEN = 4
ITEM_ENVELOPE_OVERHEAD = 4
BUNDLE_ENVELOPE_OVERHEAD = 8


def _plain(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value


def _canonical(value: object) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("value is not JSON representable") from exc


def _weight(value: object) -> int:
    return math.ceil(len(_canonical(value).encode("utf-8")) / CHARS_PER_TOKEN)


class Utf8CharEstimator:
    """Costs the whole serialisable structure, not only Memory text.

    Field names, values, content, structured values, evidence references and the
    per-item and per-bundle envelopes all take part, so the estimate is monotonic in
    what a caller actually receives.  It is an approximation and is never presented as
    a model's real token count.
    """

    name = "utf8-char-approx"
    version = "1.0"

    def estimate_text(self, text: str) -> int:
        if not isinstance(text, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValueError("estimate_text requires a string")
        return max(1, math.ceil(len(text.encode("utf-8")) / CHARS_PER_TOKEN))

    def estimate_context_item(self, item: object) -> int:
        if not isinstance(item, BaseModel | Mapping):
            raise ValueError("estimate_context_item requires a structured item")
        return max(1, _weight(_plain(cast("object", item))) + ITEM_ENVELOPE_OVERHEAD)

    def estimate_bundle(self, bundle: object) -> int:
        payload = _plain(bundle)
        if not isinstance(payload, Mapping):
            raise ValueError("estimate_bundle requires a context bundle")
        fields = cast("Mapping[str, object]", payload)
        total = BUNDLE_ENVELOPE_OVERHEAD
        for value in fields.values():
            total += self._field_cost(value)
        return max(1, total)

    def _field_cost(self, value: object) -> int:
        if isinstance(value, list):
            elements = cast("list[object]", value)
            if elements and all(
                isinstance(element, BaseModel | Mapping) for element in elements
            ):
                return sum(self.estimate_context_item(element) for element in elements)
        return max(1, _weight(cast("object", value)))
