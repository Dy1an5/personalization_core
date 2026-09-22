from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class FakeHttpCall:
    """Recorded method/path/headers used by cross-entry acceptance tests."""

    method: str
    path: str
    headers: dict[str, str]


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.set(current)

    def now(self) -> datetime:
        return self._current

    def set(self, current: datetime) -> None:
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("FakeClock requires a timezone-aware datetime")
        self._current = current
