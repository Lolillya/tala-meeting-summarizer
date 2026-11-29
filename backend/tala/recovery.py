"""Crash recovery at start-up (B17).

`recover()` runs once from the app lifespan, before any route serves and before a job can be
queued. It finds meetings a crash or a quick shutdown left half-way and makes them honest:

- `recording` / `stopping`: repair each capture's WAV header (no conversion: that is left to
  Transcribe now, so start-up stays fast), read how long was saved, then `transcription_failed`
  with RECORDING_INTERRUPTED. When no audio at all was saved, `details.recorded_s` is 0 and the
  message says there is nothing to transcribe.
- `transcribing`: `transcription_failed` with TRANSCRIPTION_INTERRUPTED; unfinished track rows are
  reset so Try again redoes them.
- `writing_summary`: `summary_failed` with SUMMARY_INTERRUPTED; the old summary fields stay.

It also deletes stale `*.tmp` files of Tala's own, and finishes half-done deletes. Nothing restarts
on its own: no job is queued, nothing is sent to Claude, and no event is published (nobody is
listening yet). One bad meeting is logged (type and id only) and never stops the others. If the
database is locked or a recording is live, it does nothing and the next start retries.
"""

import datetime as dt
import logging
import os
import wave
from dataclasses import dataclass, field
from pathlib import Path

from tala import config, devices, storage
from tala.audio_files import repair_wav_header
from tala.jobs import SUMMARY_INTERRUPTED_MESSAGE
from tala.meeting_files import OURS, _plain_file, _unlink, is_tala_folder, sweep_staging
from tala.pipeline_transcribe import FILES, TRANSCRIPTION_INTERRUPTED_MESSAGE

log = logging.getLogger(__name__)

RECORDING_INTERRUPTED_MESSAGE = (
    "Tala or Windows closed during this recording. The audio up to that point is saved. "
    "You can transcribe it now."
)
NOTHING_SAVED_MESSAGE = (
    "Tala or Windows closed before any audio was saved, so there's nothing to transcribe. "
    "You can delete this meeting."
)
STARTUP_LOCK_TIMEOUT_S = 2.0
_WAV_HEADER_BYTES = 44
_ASSUMED_BYTES_PER_S = 192_000
_TMP_NAMES = tuple(n for n in OURS if n.endswith(".tmp"))


@dataclass
class Report:
    recovered: list[str] = field(default_factory=list)  # meeting ids whose status changed
    failed: list[str] = field(default_factory=list)  # meeting ids that raised


def _iso(now: dt.datetime | None) -> str:
    if now is None:
        return storage.utc_now_iso()
    return now.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _error(at: str, code: str, message: str, details: dict[str, object]) -> storage.MeetingError:
    return {"code": code, "message": message, "at": at, "details": details}


def _remove_tmp(folder: Path) -> None:
    for name in _TMP_NAMES:
        p = folder / name
        try:
            if _plain_file(os.lstat(p)):
                _unlink(p)
        except OSError:
            pass


def _seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / (w.getframerate() or 1)
    except (OSError, EOFError, wave.Error):
        return 0.0


def _measure(folder: Path, repair: bool) -> tuple[int, bool]:
    """Return (whole seconds of the longest track, whether any file holds more than a bare
    header). With repair, each capture's header is fixed first; without it the folder is only
    read. A length that can't be read is estimated from the size (16-bit, 48 kHz, stereo)."""
    best, has_audio = 0.0, False
    for capture, final in FILES.values():
        for name in (capture, final):
            p = folder / name
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not _plain_file(st) or st.st_size <= _WAV_HEADER_BYTES:
                continue
            has_audio = True
            if repair and name == capture:
                try:
                    repair_wav_header(p)
                except (OSError, ValueError) as e:  # a read-only or damaged capture is kept as is
                    log.warning("couldn't repair a capture header: %s", type(e).__name__)
            # shortcut: assumes CD-like 192000 B/s; only used when the header says 0 s
            best = max(best, _seconds(p) or float(st.st_size // _ASSUMED_BYTES_PER_S))
    return max(int(best), 1 if has_audio else 0), has_audio


def _interrupted_recording(
    m: storage.Meeting, folder: Path, repair: bool, at: str
) -> dict[str, object]:
    """Return the update that marks the recording as interrupted. recorded_s is 0 only when no
    audio exists, because the UI then offers Delete instead of Transcribe now."""
    recorded, has_audio = _measure(folder, repair)
    if has_audio and m.duration_s:
        recorded = m.duration_s  # the recorder already knew (stopping)
    message = RECORDING_INTERRUPTED_MESSAGE if has_audio else NOTHING_SAVED_MESSAGE
    changes: dict[str, object] = {
        "status": "transcription_failed",
        "error": _error(at, "RECORDING_INTERRUPTED", message, {"recorded_s": recorded}),
        "duration_s": recorded,
    }
    if m.ended_at is None and recorded > 0:
        started = dt.datetime.fromisoformat(m.started_at)
        changes["ended_at"] = _iso(started + dt.timedelta(seconds=recorded))
    return changes


def _interrupted_transcription(m: storage.Meeting, at: str) -> dict[str, object]:
    track, percent = "me", 0
    tracks = storage.get_tracks(m.id)
    unfinished = [t for t in tracks if t.state not in ("done", "silent")]
    if unfinished:
        track, percent = unfinished[0].track, unfinished[0].percent
    elif tracks:  # all saved: only the merge was left (mirrors the transcribe job)
        track, percent = tracks[-1].track, 100
    for t in unfinished:
        if t.state in ("running", "pending"):  # Try again redoes it
            storage.upsert_track(m.id, t.track, state="pending", percent=0)
    return {
        "status": "transcription_failed",
        "error": _error(
            at,
            "TRANSCRIPTION_INTERRUPTED",
            TRANSCRIPTION_INTERRUPTED_MESSAGE,
            {"track": track, "percent": percent},
        ),
    }


def _recover_one(m: storage.Meeting, at: str) -> bool:
    """Returns True when the meeting's status changed."""
    folder = Path(m.folder_path)
    verified = is_tala_folder(folder)  # the path comes from the database: never trust it
    if verified:
        _remove_tmp(folder)
    changes: dict[str, object]
    if m.status in ("recording", "stopping"):
        changes = _interrupted_recording(m, folder, verified, at)
    elif m.status == "transcribing":
        changes = _interrupted_transcription(m, at)
    elif m.status == "writing_summary":  # the old summary fields stay as they were
        changes = {
            "status": "summary_failed",
            "error": _error(at, "SUMMARY_INTERRUPTED", SUMMARY_INTERRUPTED_MESSAGE, {}),
        }
    else:
        return False
    storage.update_meeting(m.id, **changes)
    return True


def recover(now: dt.datetime | None = None) -> Report:
    """Run every recovery step once. Safe to run twice: the second run changes nothing."""
    report = Report()
    if devices.recording_claimed():
        log.warning("start-up recovery skipped: a recording is running")
        return report
    if not storage.can_write(STARTUP_LOCK_TIMEOUT_S):
        log.warning("start-up recovery skipped: database busy")
        return report
    at = _iso(now)
    try:
        for root in config.allowed_roots(config.load_settings()):
            sweep_staging(root)
    except Exception as e:  # noqa: BLE001
        log.error("sweeping leftover deletes failed: %s", type(e).__name__)
    try:
        ids = [r.id for r in storage.list_meetings()]
    except Exception as e:  # noqa: BLE001
        log.error("listing meetings for recovery failed: %s", type(e).__name__)
        return report
    for meeting_id in ids:
        try:
            m = storage.get_meeting(meeting_id)
            if m is not None and _recover_one(m, at):
                report.recovered.append(meeting_id)
        except Exception as e:  # noqa: BLE001  (one bad meeting never stops the rest)
            log.error("recovery failed for %s: %s", meeting_id, type(e).__name__)
            report.failed.append(meeting_id)
    return report
