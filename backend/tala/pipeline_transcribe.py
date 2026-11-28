"""The transcription seam (B11 stub, B13 replaces it) and the capture-finishing helper.

B13 replaces `make_transcribe_work` and `on_transcribe_failed` (`create_app` passes them to the
`Recorder`). B13 "Try again" and B17 start-up recovery call `finish_captures(folder)` for a
meeting whose `*.capture.wav` files were never converted.

`on_transcribe_failed` only writes the database; the recorder announces `meeting.updated` after it.
"""

import logging
from pathlib import Path

from tala import storage
from tala.audio_files import convert_to_16k_mono, repair_wav_header
from tala.jobs import Job, JobContext, JobError, JobErrorInfo, Work

log = logging.getLogger(__name__)

# track -> (capture file, final file)
FILES: dict[str, tuple[str, str]] = {
    "me": ("mic.capture.wav", "mic.wav"),
    "others": ("computer.capture.wav", "computer.wav"),
}


def make_transcribe_work(meeting_id: str) -> Work:
    """Stub: until B13, a stopped recording ends `transcription_failed` honestly."""

    def work(ctx: JobContext) -> None:
        raise JobError("TRANSCRIPTION_ERROR", "Transcription isn't available yet.")

    return work


def on_transcribe_failed(job: Job, error: JobErrorInfo) -> None:
    if job.meeting_id is None:
        return
    storage.update_meeting(
        job.meeting_id,
        status="transcription_failed",
        error={
            "code": error.code,
            "message": error.message,
            "at": storage.utc_now_iso(),
            "details": error.details,
        },
    )


def finish_captures(folder: Path) -> list[Path]:
    """For each `X.capture.wav` in `folder`: repair its header, then convert it to the final
    16 kHz mono WAV (which deletes the capture). Returns the final files.

    A failing track doesn't stop the other one: every capture is tried, then the first error is
    raised (an OSError for a full disk, so callers can tell). A capture that failed is kept."""
    done: list[Path] = []
    first: Exception | None = None
    for capture, final in FILES.values():
        src = folder / capture
        if not src.exists():
            continue
        try:
            repair_wav_header(src)
            convert_to_16k_mono(src, folder / final)
            done.append(folder / final)
        except Exception as e:  # noqa: BLE001
            log.error("converting %s failed: %s", capture, type(e).__name__)
            first = first or e
    if first is not None:
        raise first
    return done
