"""The transcription job (B13) and the capture-finishing helper.

`make_transcribe_work` and `on_transcribe_failed` are what `create_app` gives the `Recorder` and the
Try again route. `finish_captures(folder)` also serves B17 start-up recovery, for a meeting whose
`*.capture.wav` files were never converted.

`on_transcribe_failed` only writes the database; the caller announces `meeting.updated` after it.
Nothing here calls Claude.
"""

import logging
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from tala import config, models, storage, transcription
from tala.audio_files import convert_to_16k_mono, is_disk_full, repair_wav_header
from tala.fsutil import retry_on_permission_error
from tala.jobs import Job, JobContext, JobError, JobErrorInfo, TrackProgress, Work
from tala.storage import MeetingStatus

log = logging.getLogger(__name__)

# track -> (capture file, final file)
FILES: dict[str, tuple[str, str]] = {
    "me": ("mic.capture.wav", "mic.wav"),
    "others": ("computer.capture.wav", "computer.wav"),
}

_TRACK_NAME = {"me": "your microphone", "others": "your computer audio"}
_FAILED_MESSAGE = "Tala couldn't finish transcribing {name}. Your audio is safe. Try again."
_OOM_MESSAGE = (
    "Tala ran out of memory while transcribing {name} (it stopped at {percent}%). "
    "Your audio is safe. Try again{smaller}."
)
_SMALLER = ", or use the smaller base model"
_DISK_FULL_MESSAGE = "This PC ran out of space while saving {what}. Free up space, then try again."
_MISSING_MESSAGE = (
    "Tala couldn't find {file} in this meeting's folder. Put it back, then try again."
)
_WAV_LOCKED_MESSAGE = "Close the program playing {file}, then try again."
_TRANSCRIPT_LOCKED_MESSAGE = (
    "Another program has transcript.txt open, so Tala couldn't update it. Close it, then try again."
)
_SILENT_MESSAGE = (
    "Tala couldn't hear any sound in this recording. Your audio is saved. "
    "Check your microphone and computer audio next time."
)
_NO_SPEECH_MESSAGE = (
    "Tala didn't hear any speech in this recording. If the language is set wrong, "
    "change it in Settings, then try again."
)
_INTERRUPTED_MESSAGE = "Tala closed before the transcription finished. Your recordings are safe."


class _Cancelled(Exception):
    """Raised between segments when Tala is shutting down (becomes TRANSCRIPTION_INTERRUPTED)."""


class _CancellableModel:
    """Wraps a Whisper model so its lazy segment stream stops when the job is cancelled.
    (`transcribe_track` keeps the partial result and wraps whatever is raised.)"""

    def __init__(self, model: Any, ctx: JobContext) -> None:
        self._model, self._ctx = model, ctx

    def transcribe(self, path: str, **kw: Any) -> tuple[Iterator[Any], Any]:
        segments, info = self._model.transcribe(path, **kw)

        def stream() -> Iterator[Any]:
            for s in segments:
                if self._ctx.cancelled:
                    raise _Cancelled
                yield s

        return stream(), info


def _error(code: str, message: str, track: str, percent: int, **extra: Any) -> JobError:
    return JobError(code, message, {"track": track, "percent": percent, **extra})


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        retry_on_permission_error(lambda: os.replace(tmp, path))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _oom_message(name: str, percent: int, model: str) -> str:
    smaller = "" if model in ("base", "tiny") else _SMALLER
    return _OOM_MESSAGE.format(name=name, percent=percent, smaller=smaller)


def _header_ok(path: Path) -> bool:
    """True for a plain 44-byte-header WAV whose sizes match the file (nothing to repair)."""
    size = path.stat().st_size
    with open(path, "rb") as f:
        h = f.read(44)
    return (
        len(h) == 44
        and h[:4] == b"RIFF"
        and h[36:40] == b"data"
        and int.from_bytes(h[4:8], "little") == size - 8
        and int.from_bytes(h[40:44], "little") == size - 44
    )


def _disk_full(folder: Path, what: str = "the audio") -> JobError:
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        free = 0
    return JobError("DISK_FULL", _DISK_FULL_MESSAGE.format(what=what), {"free_bytes": free})


def make_transcribe_work(
    meeting_id: str, whisper_model: str | None = None, settings: config.Settings | None = None
) -> Work:
    """The transcribe job. Settings are read now (when the job is queued), not when it runs;
    pass `settings` to share the copy the caller already read.

    `whisper_model` is the one-off "Use base model": every track is transcribed again with it.
    Without it, a track already done with the same model and language is skipped (unless it
    ended with 0 words). The runner announces `meeting.updated` when the job returns its status."""
    settings = settings or config.load_settings()
    model_name = whisper_model or settings.whisper_model
    language = settings.language
    one_off = whisper_model is not None

    def work(ctx: JobContext) -> MeetingStatus:
        return _run(ctx, meeting_id, model_name, language, one_off)

    return work


def _run(  # noqa: C901, PLR0912, PLR0915 - one linear pipeline; splitting it hides the order
    ctx: JobContext,
    meeting_id: str,
    model_name: str,
    language: str | None,
    one_off: bool,
) -> MeetingStatus:
    meeting = storage.get_meeting(meeting_id)
    if meeting is None:
        raise JobError("TRANSCRIPTION_ERROR", "Tala couldn't find this meeting.")
    folder = Path(meeting.folder_path)
    try:
        finish_captures(folder)  # also converts files left by a failed save
    except Exception as e:  # noqa: BLE001
        if isinstance(e, OSError) and is_disk_full(e):
            raise _disk_full(folder) from None
        log.error("preparing the audio failed: %s", type(e).__name__)
        msg = _FAILED_MESSAGE.format(name="this recording")
        # the track whose capture file is still there is the one that failed to convert
        bad = next((t for t, (cap, _f) in FILES.items() if (folder / cap).exists()), "me")
        raise _error("TRANSCRIPTION_ERROR", msg, bad, 0) from None

    rows = {r.track: r for r in storage.get_tracks(meeting_id)}
    order: list[transcription.Track] = [t for t in ("me", "others") if t in rows]
    if not order:
        msg = _FAILED_MESSAGE.format(name="this recording")
        raise _error("TRANSCRIPTION_ERROR", msg, "me", 0)
    progress: dict[transcription.Track, TrackProgress] = {}
    todo: list[transcription.Track] = []
    for t in order:
        row, path = rows[t], folder / rows[t].file
        if (
            not one_off
            and row.state == "done"
            and row.words
            and row.whisper_model == model_name
            and row.language == language
        ):
            progress[t] = TrackProgress(track=t, state="done", percent=100, words=row.words)
            continue
        try:
            if not path.is_file():
                raise FileNotFoundError(path.name)
            if not _header_ok(path):
                repair_wav_header(path)  # a crash can leave stale sizes that hide the sound
            silent = not transcription.wav_has_sound(path)
        except Exception as e:  # noqa: BLE001
            log.error("reading the %s track failed: %s", t, type(e).__name__)
            storage.upsert_track(meeting_id, t, state="failed", percent=0, words=None, talk_s=None)
            if isinstance(e, FileNotFoundError):
                msg = _MISSING_MESSAGE.format(file=path.name)
            elif isinstance(e, PermissionError):
                msg = _WAV_LOCKED_MESSAGE.format(file=path.name)
            else:
                msg = _FAILED_MESSAGE.format(name=_TRACK_NAME[t])
            raise _error("TRANSCRIPTION_ERROR", msg, t, 0) from None
        state = "silent" if silent else "pending"
        progress[t] = TrackProgress(track=t, state=state, percent=0)
        storage.upsert_track(meeting_id, t, state=state, percent=0, words=None, talk_s=None)
        if not silent:
            todo.append(t)
    if all(p.state == "silent" for p in progress.values()):
        raise JobError("SILENT_RECORDING", _SILENT_MESSAGE)

    def overall() -> int:
        live = [p.percent for p in progress.values() if p.state != "silent"]
        return sum(live) // len(live) if live else 0

    def push() -> None:
        ctx.update(tracks=[progress[t].model_copy() for t in order], percent=overall())

    def fail(t: transcription.Track, percent: int, error: JobError) -> JobError:
        progress[t] = TrackProgress(track=t, state="failed", percent=percent)
        storage.upsert_track(meeting_id, t, state="failed", percent=percent)
        return error

    def interrupted(t: transcription.Track, percent: int) -> JobError:
        err = _error("TRANSCRIPTION_INTERRUPTED", _INTERRUPTED_MESSAGE, t, percent)
        return fail(t, percent, err)

    def on_progress(track: transcription.Track, percent: int, _words: int) -> None:
        # Memory and events only (no SQLite write per segment); publish when the percent moves.
        if percent != progress[track].percent:
            progress[track] = progress[track].model_copy(update={"percent": percent})
            push()

    push()
    if todo:
        try:
            models.ensure_model(model_name, ctx, cancel_code="TRANSCRIPTION_INTERRUPTED")
        except JobError as e:
            if e.code == "TRANSCRIPTION_INTERRUPTED":  # give it the {track, percent} details
                raise interrupted(todo[0], 0) from None
            raise
        ctx.update(stage="loading_model", message="Loading the model")
        try:
            whisper = transcription.load_whisper(model_name, local_files_only=True)
        except Exception as e:  # noqa: BLE001
            log.error("loading Whisper %s failed: %s", model_name, type(e).__name__)
            first = todo[0]
            if transcription.is_out_of_memory(e):
                err = _error(
                    transcription.WHISPER_OUT_OF_MEMORY,
                    _oom_message(_TRACK_NAME[first], 0, model_name),
                    first,
                    0,
                    whisper_model=model_name,
                )
            else:
                err = _error(
                    transcription.TRANSCRIPTION_ERROR,
                    _FAILED_MESSAGE.format(name=_TRACK_NAME[first]),
                    first,
                    0,
                )
            raise fail(first, 0, err) from None
        ctx.update(stage="transcribing", message=None)
        model = _CancellableModel(whisper, ctx)
        for t in todo:
            if ctx.cancelled:
                raise interrupted(t, 0)
            progress[t] = TrackProgress(track=t, state="running", percent=0)
            storage.upsert_track(meeting_id, t, state="running", percent=0)
            push()
            try:
                raw = transcription.transcribe_track(
                    model,
                    folder / rows[t].file,
                    t,
                    language,
                    on_progress,
                )
            except transcription.TranscriptionFailed as e:
                if isinstance(e.__cause__, _Cancelled):
                    raise interrupted(t, e.percent) from None
                if e.code == transcription.WHISPER_OUT_OF_MEMORY:
                    err = _error(
                        e.code,
                        _oom_message(_TRACK_NAME[t], e.percent, model_name),
                        t,
                        e.percent,
                        whisper_model=model_name,
                    )
                else:
                    msg = _FAILED_MESSAGE.format(name=_TRACK_NAME[t])
                    err = _error(e.code, msg, t, e.percent)
                raise fail(t, e.percent, err) from None
            words = sum(transcription.count_words(s.text) for s in raw)  # raw: before echo removal
            storage.save_track_segments(meeting_id, t, raw, model_name, language)
            storage.upsert_track(meeting_id, t, state="done", percent=100, words=words)
            progress[t] = TrackProgress(track=t, state="done", percent=100, words=words)
            push()

    ctx.update(stage="merging", message=None)
    if ctx.cancelled:  # the last point to stop: after this the writes finish and the job is done
        # every track is saved, so none is marked failed and a retry only merges
        raise _error("TRANSCRIPTION_INTERRUPTED", _INTERRUPTED_MESSAGE, order[-1], 100)
    raw_by_track: dict[transcription.Track, list[storage.RawSegment]] = {}
    for t in order:
        if progress[t].state == "done":
            raw_by_track[t] = storage.get_track_segments(meeting_id, t)
    result = transcription.build_transcript(raw_by_track)
    if not result.segments:
        raise JobError("NO_SPEECH", _NO_SPEECH_MESSAGE)
    # transcript.txt first: a locked file must not leave search hits on a failed meeting
    try:
        _write_text_atomic(
            folder / "transcript.txt", transcription.format_transcript(result.segments)
        )
    except OSError as e:
        if is_disk_full(e):
            raise _disk_full(folder, "the transcript") from None
        if isinstance(e, PermissionError):
            raise _error(
                "TRANSCRIPTION_ERROR", _TRANSCRIPT_LOCKED_MESSAGE, order[-1], 100
            ) from None
        raise
    for t in raw_by_track:
        storage.upsert_track(meeting_id, t, talk_s=result.talk_s[t])
    storage.replace_segments(meeting_id, result.segments)
    storage.update_meeting(
        meeting_id, status="transcript_ready", error=None, transcript_whisper_model=model_name
    )
    return "transcript_ready"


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
