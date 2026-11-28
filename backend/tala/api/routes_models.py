from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from tala import models, transcription
from tala.api.errors import not_found
from tala.jobs import JobContext, JobRunner

router = APIRouter()


class DownloadStarted(BaseModel):
    job_id: str | None


@router.post(
    "/models/whisper/{name}/download", status_code=202, responses={200: {"model": DownloadStarted}}
)
def download_whisper_model(name: str, request: Request, response: Response) -> DownloadStarted:
    """202 with the job; the same job while one is queued or running; 200 with null if ready."""
    if not models.known(name):
        raise not_found("that model")
    runner: JobRunner = request.app.state.jobs
    with models.submit_lock:
        for job in runner.list_active():
            if job.kind == "model_download" and job.whisper_model == name:
                return DownloadStarted(job_id=job.id)
        if transcription.model_ready(name):
            response.status_code = 200
            return DownloadStarted(job_id=None)

        def work(ctx: JobContext) -> None:
            models.ensure_model(name, ctx)

        return DownloadStarted(job_id=runner.submit("model_download", work, whisper_model=name).id)
