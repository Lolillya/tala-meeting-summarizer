"""Generate, Try again or Regenerate summary (contract section 4): POST /meetings/{id}/summary.
The only route that makes Claude run, and only because the user pressed the button."""

from fastapi import APIRouter, Request

from tala import config, storage
from tala.api.errors import ApiError, ErrorResponse, not_found
from tala.api.locks import meeting_lock
from tala.api.routes_transcribe import JobStarted
from tala.jobs import Job, JobContext, JobErrorInfo, MeetingBusy
from tala.pipeline_summary import make_summary_work, on_summary_failed
from tala.storage import MeetingStatus
from tala.summary import API_KEY_MISSING_MESSAGE

router = APIRouter()

# writing_summary is here for a stale row: the caller has already checked there is no active job.
_ALLOWED = ("transcript_ready", "summary_failed", "done", "writing_summary")
_LIVE = ("recording", "stopping", "transcribing")


def _busy() -> ApiError:
    return ApiError(
        "MEETING_BUSY",
        "Tala is still working on this meeting. Wait for it to finish, then try again.",
        409,
    )


@router.post(
    "/meetings/{meeting_id}/summary",
    status_code=202,
    responses={
        404: {"model": ErrorResponse, "description": "NOT_FOUND"},
        409: {
            "model": ErrorResponse,
            "description": "MEETING_BUSY, INVALID_STATE (details.status) or API_KEY_MISSING",
        },
    },
)
def write_summary(meeting_id: str, request: Request) -> JobStarted:
    with meeting_lock:  # a delete can't slip in between the checks and the submit
        return _start(meeting_id, request)


def _start(meeting_id: str, request: Request) -> JobStarted:
    meeting = storage.get_meeting(meeting_id)
    if meeting is None:
        raise not_found("that meeting")
    state = request.app.state
    live = state.recorder.current()
    if (live is not None and live.meeting_id == meeting_id) or state.jobs.active_job_for(
        meeting_id
    ):
        raise _busy()
    if meeting.status in _LIVE:
        raise _busy()
    segments = storage.get_segments(meeting_id)
    if meeting.status not in _ALLOWED or not any(s.text.strip() for s in segments):
        raise ApiError(
            "INVALID_STATE",
            "Tala can write a summary once the transcript is ready.",
            409,
            {"status": meeting.status},
        )
    if not config.api_key_set():
        raise ApiError("API_KEY_MISSING", API_KEY_MISSING_MESSAGE, 409)
    settings = config.load_settings()
    publish = state.hub.publish

    def on_failed(job: Job, error: JobErrorInfo) -> None:
        on_summary_failed(job, error)
        publish("meeting.updated", {"meeting_id": meeting_id, "status": "summary_failed"})

    inner = make_summary_work(meeting_id, settings)

    def work(ctx: JobContext) -> MeetingStatus | None:
        # Written here, not before submit(): a click that loses the race (MeetingBusy)
        # must leave the row and the event stream untouched.
        storage.update_meeting(meeting_id, status="writing_summary", error=None)
        publish("meeting.updated", {"meeting_id": meeting_id, "status": "writing_summary"})
        return inner(ctx)

    try:
        job = state.jobs.submit(
            "summary", work, meeting_id=meeting_id, on_failed=on_failed, unless_busy=True
        )
    except (MeetingBusy, RuntimeError):  # busy, or the runner is shut down
        raise _busy() from None
    return JobStarted(job_id=job.id)
