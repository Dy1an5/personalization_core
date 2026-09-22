from uuid import UUID

from fastapi import APIRouter, Request

from personalization_core.domain.errors import JobNotFoundError

from ..dependencies import SubjectDependency, get_runtime
from ..errors import success_response

router = APIRouter(tags=["jobs"])


@router.get("/subjects/{subject_id}/jobs/{job_id}")
async def get_job(request: Request, subject: SubjectDependency, job_id: UUID):
    runtime = get_runtime(request)
    result = await runtime.engine.get_job(subject, job_id)
    if result is None:
        raise JobNotFoundError("job does not exist")
    return success_response(request, result)
