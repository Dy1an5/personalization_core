from fastapi import APIRouter, Request

from ..dependencies import SubjectDependency, get_runtime
from ..errors import success_response
from ..models import ContextResolveRequest

router = APIRouter(tags=["context"])


@router.post("/subjects/{subject_id}/context:resolve")
async def resolve_context(
    request: Request, subject: SubjectDependency, body: ContextResolveRequest
):
    """Return the structured ContextBundle produced by ContextService."""

    runtime = get_runtime(request)
    result = await runtime.engine.context_service.resolve_context(
        body.to_domain(subject)
    )
    return success_response(request, result)


@router.get("/subjects/{subject_id}/preferences/{dimension}/{value_key}:explain")
async def explain_preference(
    request: Request, subject: SubjectDependency, dimension: str, value_key: str
):
    runtime = get_runtime(request)
    result = await runtime.engine.context_service.explain_preference(
        subject, dimension, value_key
    )
    return success_response(request, result)
