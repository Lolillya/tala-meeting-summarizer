"""The summary job (B14): the only place Claude is called, and only after the user's click.

Source of truth for the text sent to Claude: the meeting's segments in SQLite, rendered with
`transcription.format_transcript` (the same text as transcript.txt, without reading the file).

`summary.md` and the summary fields change only after the Claude call succeeded, so a failed
Regenerate keeps the old ones byte for byte. SDK errors are never logged with their cause or
traceback (the cause holds request headers with the API key); only code, message and details are
kept. The runner announces `meeting.updated` with the returned status; `on_summary_failed` only
writes SQLite.
"""

import datetime as dt
import logging
import shutil
from pathlib import Path

from tala import config, storage, summary, transcription
from tala.audio_files import is_disk_full
from tala.fsutil import write_text_atomic
from tala.jobs import SUMMARY_INTERRUPTED_MESSAGE, Job, JobContext, JobError, JobErrorInfo, Work
from tala.storage import MeetingStatus

log = logging.getLogger(__name__)

_MISSING = "Tala couldn't find this meeting."
_NO_TRANSCRIPT = "This meeting has no transcript to summarize."
_DISK_FULL = "This PC ran out of space while saving the summary. Free up space, then try again."
_LOCKED = "Another program has summary.md open, so Tala couldn't save it. Close it, then try again."
_SAVE_FAILED = "Tala couldn't save the summary. Your transcript is safe. Try again."


def _interrupted() -> JobError:
    return JobError("SUMMARY_INTERRUPTED", SUMMARY_INTERRUPTED_MESSAGE)


def _local_date(started_at: str) -> str:
    try:
        t = dt.datetime.fromisoformat(started_at.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return t.strftime("%Y-%m-%d %H:%M")


def make_summary_work(meeting_id: str, settings: config.Settings | None = None) -> Work:
    """Settings are read when the job is queued; pass `settings` to share the caller's copy."""
    settings = settings or config.load_settings()

    def work(ctx: JobContext) -> MeetingStatus:
        return _run(ctx, meeting_id, settings.claude_model, settings.your_name)

    return work


def _run(ctx: JobContext, meeting_id: str, model: str, your_name: str) -> MeetingStatus:
    meeting = storage.get_meeting(meeting_id)
    if meeting is None:
        raise JobError("INTERNAL_ERROR", _MISSING)
    segments = storage.get_segments(meeting_id)
    if not any(s.text.strip() for s in segments):
        raise JobError("INTERNAL_ERROR", _NO_TRANSCRIPT)
    text = transcription.format_transcript(segments)
    ctx.update(stage="writing_summary")
    if ctx.cancelled:
        raise _interrupted()
    date = _local_date(meeting.started_at)
    try:
        body = summary.generate_summary(
            text,
            your_name=your_name,
            model=model,
            title=meeting.title,
            date=date,
            attendees=meeting.attendees,
            notes=meeting.notes,
        )
    except summary.SummaryError as e:
        raise JobError(e.code, e.message, dict(e.details)) from None  # no cause: it holds headers
    # No cancel check here: the call is paid for, so a shutdown must not throw the result away.
    header = summary.summary_header(meeting.title, date, meeting.duration_s or 0, meeting.attendees)
    path = Path(meeting.folder_path) / "summary.md"
    try:
        old = path.read_bytes() if path.exists() else None
    except OSError:
        old = None
    try:
        write_text_atomic(path, header + "\n" + body)
    except OSError as e:
        if is_disk_full(e):
            try:
                free = shutil.disk_usage(path.parent).free
            except OSError:
                free = 0
            raise JobError("DISK_FULL", _DISK_FULL, {"free_bytes": free}) from None
        log.error("saving summary.md failed: %s", type(e).__name__)
        msg = _LOCKED if isinstance(e, PermissionError) else _SAVE_FAILED
        raise JobError("INTERNAL_ERROR", msg) from None
    try:
        storage.update_meeting(
            meeting_id,
            status="done",
            error=None,
            summary_markdown=body,
            summary_model=model,
            summary_written_at=storage.utc_now_iso(),
            actions_missing_owner_or_due=summary.count_actions_missing_owner_or_due(body),
        )
    except Exception:
        # Keep summary.md and SQLite in step: put the old file back before failing.
        try:
            if old is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(old)
        except OSError:
            log.error("restoring summary.md failed")
        raise
    return "done"


def on_summary_failed(job: Job, error: JobErrorInfo) -> None:
    """Status and reason only: any earlier summary fields stay as they were."""
    if job.meeting_id is None:
        return
    storage.update_meeting(
        job.meeting_id,
        status="summary_failed",
        error={
            "code": error.code,
            "message": error.message,
            "at": storage.utc_now_iso(),
            "details": error.details,
        },
    )
