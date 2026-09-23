from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request

from personalization_core.application.online_evaluation_service import (
    OnlineFeedbackSummary,
)
from personalization_core.domain.errors import InvalidArgumentError

from ..dependencies import SubjectDependency, get_runtime
from ..errors import success_response
from ..models import (
    ContextTraceRequest,
    FeedbackRequest,
    ProviderTraceRequest,
)

router = APIRouter(tags=["feedback"])


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidArgumentError(f"{name} must be timezone-aware")
    return value.astimezone(UTC)


@router.post("/subjects/{subject_id}/feedback", status_code=201)
async def record_feedback(
    request: Request, subject: SubjectDependency, body: FeedbackRequest
):
    runtime = get_runtime(request)
    result = await runtime.engine.feedback.record_feedback(subject, body.to_domain())
    return success_response(
        request, result, 201 if result.status.value == "created" else 200
    )


@router.post("/subjects/{subject_id}/traces/context", status_code=201)
async def record_context_trace(
    request: Request, subject: SubjectDependency, body: ContextTraceRequest
):
    runtime = get_runtime(request)
    result = await runtime.engine.traces.record_context_trace(subject, body.to_domain())
    return success_response(
        request, result, 201 if result.status.value == "created" else 200
    )


@router.post("/subjects/{subject_id}/traces/provider", status_code=201)
async def record_provider_trace(
    request: Request, subject: SubjectDependency, body: ProviderTraceRequest
):
    runtime = get_runtime(request)
    result = await runtime.engine.traces.record_provider_trace(
        subject, body.to_domain()
    )
    return success_response(
        request, result, 201 if result.status.value == "created" else 200
    )


@router.get("/subjects/{subject_id}/feedback/summary")
async def feedback_summary(
    request: Request,
    subject: SubjectDependency,
    window_start: Annotated[datetime, Query(...)],
    window_end: Annotated[datetime, Query(...)],
):
    start = _aware(window_start, "window_start")
    end = _aware(window_end, "window_end")
    if end <= start:
        raise InvalidArgumentError("window_end must be after window_start (exclusive)")
    runtime = get_runtime(request)
    result = await runtime.engine.feedback.feedback_summary(
        subject, window_start=start, window_end=end
    )
    return success_response(request, _summary_payload(result))


def _summary_payload(result: OnlineFeedbackSummary) -> dict[str, object]:
    return {
        "subject": result.subject.model_dump(mode="json"),
        "window_start": result.window_start.isoformat(),
        "window_end": result.window_end.isoformat(),
        "counts": result.counts,
        "exposures": result.exposures,
        "shown": result.shown,
        "schema_versions": result.schema_versions,
        "ignored_unknown_schema": result.ignored_unknown_schema,
        "corrupt_events": result.corrupt_events,
        "rates": {
            "acceptance": result.acceptance_rate,
            "rejection": result.rejection_rate,
            "skip": result.skip_rate,
            "modify": result.modify_rate,
            "correct": result.correct_rate,
        },
    }
