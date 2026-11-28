from fastapi import APIRouter, Request
from pydantic import BaseModel

from tala.api.errors import not_found
from tala.jobs import Job, JobRunner

router = APIRouter()


class JobList(BaseModel):
    items: list[Job]


def _runner(request: Request) -> JobRunner:
    runner: JobRunner = request.app.state.jobs
    return runner


@router.get("/jobs")
def list_jobs(request: Request) -> JobList:
    return JobList(items=_runner(request).list_active())


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> Job:
    job = _runner(request).get(job_id)
    if job is None:
        raise not_found("that job")
    return job
