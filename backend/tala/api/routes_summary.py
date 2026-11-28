"""Generate, Try again or Regenerate summary (contract section 4): POST /meetings/{id}/summary.
The only route that makes Claude run, and only because the user pressed the button."""

from fastapi import APIRouter, Request

from tala import config, storage
from tala.api.errors import ApiError, not_found
from tala.api.routes_transcribe import JobStarted
from tala.jobs import Job, JobErrorInfo, MeetingBusy
from tala.pipeline_summary import make_summary_work, on_summary_failed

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
        404: {"description": "NOT_FOUND"},
        409: {"description": "MEETING_BUSY, INVALID_STATE (details.status) or API_KEY_MISSING"},
    },
)
def write_summary(meeting_id: str, request: Request) -> JobStarted:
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
    if meeting.status not in _ALLOWED or not storage.get_segments(meeting_id):
        raise ApiError(
            "INVALID_STATE",
            "Tala can write a summary once the transcript is ready.",
            409,
            {"status": meeting.status},
        )
    if not config.api_key_set():
        raise ApiError(
            "API_KEY_MISSING",
            "Add your Claude API key in Settings to write a summary. Your transcript is saved.",
            409,
        )
    settings = config.load_settings()
    publish = state.hub.publish

    def on_failed(job: Job, error: JobErrorInfo) -> None:
        on_summary_failed(job, error)
        publish("meeting.updated", {"meeting_id": meeting_id, "status": "summary_failed"})

    work = make_summary_work(meeting_id, settings)
    # Set the status first: a job that fails at once must not be overwritten afterwards.
    storage.update_meeting(meeting_id, status="writing_summary", error=None)
    publish("meeting.updated", {"meeting_id": meeting_id, "status": "writing_summary"})
    try:
        job = state.jobs.submit(
            "summary", work, meeting_id=meeting_id, on_failed=on_failed, unless_busy=True
        )
    except MeetingBusy:
        raise _busy() from None  # the winner owns the status
    except RuntimeError:  # the runner is shut down: put the meeting back as it was
        storage.update_meeting(meeting_id, status=meeting.status, error=meeting.error)
        publish("meeting.updated", {"meeting_id": meeting_id, "status": meeting.status})
        raise _busy() from None
    return JobStarted(job_id=job.id)
