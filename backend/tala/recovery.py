"""Crash recovery at start-up (B17).

`recover()` runs once from the app lifespan, before any route serves and before a job can be
queued. It finds meetings a crash or a quick shutdown left half-way and makes them honest:

- `recording` / `stopping`: repair and convert the capture files (`finish_captures`), then
  `transcription_failed` with RECORDING_INTERRUPTED (DISK_FULL if the disk filled converting).
- `transcribing`: `transcription_failed` with TRANSCRIPTION_INTERRUPTED; unfinished track rows are
  reset so Try again redoes them.
- `writing_summary`: `summary_failed` with SUMMARY_INTERRUPTED; the old summary fields stay.

It also deletes stale `*.tmp` files of Tala's own, and finishes half-done deletes. Nothing restarts
on its own: no job is queued, nothing is sent to Claude, and no event is published (nobody is
listening yet). One bad meeting is logged (type and id only) and never stops the others.
"""

import datetime as dt
import logging
import os
import shutil
import wave
from dataclasses import dataclass, field
from pathlib import Path

from tala import config, storage
from tala.api.routes_meetings import OURS, _plain_file, is_tala_folder, sweep_staging
from tala.audio_files import is_disk_full
from tala.jobs import SUMMARY_INTERRUPTED_MESSAGE
from tala.pipeline_transcribe import _INTERRUPTED_MESSAGE as TRANSCRIPTION_INTERRUPTED_MESSAGE
from tala.pipeline_transcribe import FILES, finish_captures

log = logging.getLogger(__name__)

RECORDING_INTERRUPTED_MESSAGE = (
    "Tala or Windows closed during this recording. The audio up to that point is saved. "
    "You can transcribe it now."
)
DISK_FULL_MESSAGE = (
    "This PC ran out of space while saving the audio. Free up space, then transcribe it. "
    "The recording is kept in the meeting folder."
)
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
                p.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("couldn't remove a stale temp file: %s", type(e).__name__)


def _recorded_s(folder: Path) -> int:
    """Whole seconds of the longest converted track (0 when there is none)."""
    best = 0.0
    for _, final in FILES.values():
        try:
            with wave.open(str(folder / final), "rb") as w:
                best = max(best, w.getnframes() / (w.getframerate() or 1))
        except (OSError, EOFError, wave.Error):
            continue
    return int(best)


def _free_bytes(folder: Path) -> int:
    try:
        return int(shutil.disk_usage(folder).free)
    except OSError:
        return 0


def _interrupted_recording(m: storage.Meeting, folder: Path | None, at: str) -> dict[str, object]:
    """Convert the captures, then return the update that marks the recording as interrupted."""
    error = None
    if folder is not None:
        try:
            finish_captures(folder)
        except OSError as e:
            if is_disk_full(e):
                error = _error(
                    at, "DISK_FULL", DISK_FULL_MESSAGE, {"free_bytes": _free_bytes(folder)}
                )
        except Exception as e:  # noqa: BLE001  (captures stay; Transcribe now tries again)
            log.error("converting a left-over recording failed (%s): %s", m.id, type(e).__name__)
    recorded = m.duration_s if m.duration_s is not None else (_recorded_s(folder) if folder else 0)
    error = error or _error(
        at, "RECORDING_INTERRUPTED", RECORDING_INTERRUPTED_MESSAGE, {"recorded_s": recorded}
    )
    return {
        "status": "transcription_failed",
        "error": error,
        "ended_at": m.ended_at or at,
        "duration_s": recorded,
    }


def _interrupted_transcription(m: storage.Meeting, at: str) -> dict[str, object]:
    track, percent = "me", 0
    unfinished = [t for t in storage.get_tracks(m.id) if t.state not in ("done", "silent")]
    if unfinished:
        track, percent = unfinished[0].track, unfinished[0].percent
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
        changes = _interrupted_recording(m, folder if verified else None, at)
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
