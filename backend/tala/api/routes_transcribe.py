"""Try again after a failed transcription (contract section 4): POST /meetings/{id}/transcribe."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, field_validator

from tala import config, models, storage
from tala.api.errors import ApiError, ErrorResponse, not_found
from tala.api.locks import meeting_lock
from tala.jobs import Job, JobErrorInfo, MeetingBusy
from tala.pipeline_transcribe import make_transcribe_work, on_transcribe_failed

router = APIRouter()

BUSY = ApiError(
    "MEETING_BUSY",
    "Tala is still working on this meeting. Wait for it to finish, then try again.",
    409,
)
# A row in one of these with nothing recording and no job running is a leftover of a crash.
_STALE_OK = ("stopping", "transcribing")
_LIVE = ("recording", "stopping", "transcribing", "writing_summary")


class TranscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    whisper_model: str | None = None  # one-off "Use base model"; Settings are not changed

    @field_validator("whisper_model")
    @classmethod
    def _known(cls, value: str | None) -> str | None:
        if value is not None and not models.known(value):
            raise ValueError("Choose one of the models Tala lists in Settings.")
        return value


class JobStarted(BaseModel):
    job_id: str


def _busy() -> ApiError:
    return ApiError(BUSY.code, BUSY.message, BUSY.status)


@router.post(
    "/meetings/{meeting_id}/transcribe",
    status_code=202,
    responses={
        404: {"model": ErrorResponse, "description": "NOT_FOUND"},
        409: {
            "model": ErrorResponse,
            "description": "MEETING_BUSY or INVALID_STATE (details.status)",
        },
    },
)
def transcribe_again(
    meeting_id: str, request: Request, body: TranscribeRequest | None = None
) -> JobStarted:
    """Allowed only in `transcription_failed` (or a stale `stopping`/`transcribing` row)."""
    with meeting_lock:  # a delete can't slip in between the checks and the submit
        return _start(meeting_id, request, body)


def _start(meeting_id: str, request: Request, body: TranscribeRequest | None) -> JobStarted:
    meeting = storage.get_meeting(meeting_id)
    if meeting is None:
        raise not_found("that meeting")
    state = request.app.state
    live = state.recorder.current()
    if (live is not None and live.meeting_id == meeting_id) or state.jobs.active_job_for(
        meeting_id
    ):
        raise _busy()
    stale = meeting.status in _STALE_OK
    if meeting.status != "transcription_failed" and not stale:
        if meeting.status in _LIVE:
            raise _busy()  # a stale recording or summary row isn't ours to restart
        raise ApiError(
            "INVALID_STATE",
            "Tala can only try again after a transcription that didn't finish.",
            409,
            {"status": meeting.status},
        )
    one_off = body.whisper_model if body else None
    settings = config.load_settings()  # once: the job and Job.whisper_model use the same copy
    publish = state.hub.publish

    def on_failed(job: Job, error: JobErrorInfo) -> None:
        on_transcribe_failed(job, error)
        publish("meeting.updated", {"meeting_id": meeting_id, "status": "transcription_failed"})

    work = make_transcribe_work(meeting_id, one_off, settings)
    # Set the status first: a job that fails at once must not be overwritten afterwards.
    storage.update_meeting(meeting_id, status="transcribing", error=None)
    publish("meeting.updated", {"meeting_id": meeting_id, "status": "transcribing"})
    try:
        job = state.jobs.submit(
            "transcribe",
            work,
            meeting_id=meeting_id,
            whisper_model=one_off or settings.whisper_model,
            on_failed=on_failed,
            unless_busy=True,
        )
    except MeetingBusy:
        raise _busy() from None  # the winner owns the status
    except RuntimeError:  # the runner is shut down: put the meeting back as it was
        storage.update_meeting(meeting_id, status=meeting.status, error=meeting.error)
        publish("meeting.updated", {"meeting_id": meeting_id, "status": meeting.status})
        raise _busy() from None
    return JobStarted(job_id=job.id)
