"""Scoped online-feedback query that aggregates feedback Events into counts (Step 4.4).

Reads the existing append-only ``feedback.recorded`` Events for one authenticated
subject within an occurrence-time window (end exclusive), validates the payload
schema version, and reduces to counts and rates. It never returns Event
``properties`` text, and it is scoped to a single ``SubjectRef`` so one tenant can
never read another's feedback. Unknown schema versions and corrupt Events are
counted explicitly rather than silently dropped, so the denominators stay honest.
"""

from __future__ import annotations

from datetime import datetime

from personalization_core.domain.errors import SubjectNotFoundError
from personalization_core.domain.events import Event
from personalization_core.domain.feedback import (
    FEEDBACK_EVENT_TYPE,
    FEEDBACK_SCHEMA_VERSION,
)
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.ports.clock import Clock
from personalization_core.ports.repositories import EventFilter, Page
from personalization_core.ports.unit_of_work import UnitOfWorkFactory

_VALID_KINDS = frozenset(
    {"shown", "accepted", "rejected", "skipped", "modified", "corrected"}
)


class OnlineFeedbackSummary:
    """Provenance-bounded online feedback aggregate for one subject + window."""

    def __init__(
        self,
        *,
        subject: SubjectRef,
        window_start: datetime,
        window_end: datetime,
        counts: dict[str, int],
        exposures: int,
        shown: int,
        schema_versions: set[str],
        ignored_unknown_schema: int,
        corrupt_events: int,
    ) -> None:
        self.subject = subject
        self.window_start = window_start
        self.window_end = window_end
        self.counts = counts
        self.exposures = exposures
        self.shown = shown
        self.schema_versions = sorted(schema_versions)
        self.ignored_unknown_schema = ignored_unknown_schema
        self.corrupt_events = corrupt_events

    def rate(self, kind: str) -> float | None:
        if self.shown <= 0:
            return None
        return self.counts.get(kind, 0) / self.shown

    @property
    def acceptance_rate(self) -> float | None:
        return self.rate("accepted")

    @property
    def rejection_rate(self) -> float | None:
        return self.rate("rejected")

    @property
    def skip_rate(self) -> float | None:
        return self.rate("skipped")

    @property
    def modify_rate(self) -> float | None:
        return self.rate("modified")

    @property
    def correct_rate(self) -> float | None:
        return self.rate("corrected")


class OnlineEvaluationService:
    def __init__(self, uow_factory: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._clock = clock

    async def feedback_summary(
        self,
        subject: SubjectRef,
        *,
        window_start: datetime,
        window_end: datetime,
    ) -> OnlineFeedbackSummary:
        if window_start.tzinfo is None or window_end.tzinfo is None:
            raise ValueError("feedback window datetimes must be timezone-aware")
        if window_end <= window_start:
            raise ValueError("window_end must be after window_start (end is exclusive)")

        counts = {kind: 0 for kind in _VALID_KINDS}
        schema_versions: set[str] = set()
        ignored_unknown = 0
        corrupt = 0
        exposure_ids: set[tuple[str, str]] = set()

        async with self._uow_factory() as uow:
            stored = await uow.subjects.get_by_ref(subject)
            if stored is None:
                raise SubjectNotFoundError("subject does not exist")
            offset = 0
            while True:
                page = list(
                    await uow.events.list(
                        subject,
                        EventFilter(
                            event_type=FEEDBACK_EVENT_TYPE,
                            occurred_from=window_start,
                            occurred_until=window_end,
                        ),
                        Page(limit=200, offset=offset),
                    )
                )
                if not page:
                    break
                for event in page:
                    # ``occurred_until`` is inclusive at the repository layer, so
                    # enforce the exclusive upper bound here.
                    if event.occurred_at >= window_end:
                        continue
                    schema_versions.add(event.schema_version)
                    kind = self._classify(event)
                    if kind == "__unknown_version__":
                        ignored_unknown += 1
                    elif kind == "__corrupt__":
                        corrupt += 1
                    else:
                        counts[kind] += 1
                        decision_id = event.properties.get("decision_id")
                        exposure_ids.add(
                            ("decision", decision_id)
                            if isinstance(decision_id, str) and decision_id
                            else ("event", str(event.id))
                        )
                if len(page) < 200:
                    break
                offset += len(page)

        # A shared decision_id identifies the same exposure across shown/decision
        # Events. Without it each fact remains a separate observable exposure.
        shown = len(exposure_ids)
        exposures = shown

        return OnlineFeedbackSummary(
            subject=subject,
            window_start=window_start,
            window_end=window_end,
            counts=counts,
            exposures=exposures,
            shown=shown,
            schema_versions=schema_versions,
            ignored_unknown_schema=ignored_unknown,
            corrupt_events=corrupt,
        )

    @staticmethod
    def _classify(event: Event) -> str:
        if event.schema_version != FEEDBACK_SCHEMA_VERSION:
            return "__unknown_version__"
        kind = event.properties.get("feedback_kind")
        if not isinstance(kind, str) or kind not in _VALID_KINDS:
            return "__corrupt__"
        return kind
