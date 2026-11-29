"""Recording session (B11, contract section 4 "Recording" and section 5 events).

One `Recorder` per app (`app.state.recorder`). Flow:
  start: consent -> not already recording -> output folder and free space -> claim the devices and
         open both sources -> create folder, capture files and the meeting row -> start streams.
  stop:  202 at once (status `stopping`); a background thread closes the streams, drains the
         writer queues, closes both writers with the same `now`, converts each capture to a 16 kHz
         mono WAV, sets `transcribing` and queues a `transcribe` job. It never calls Claude.

Real-time rule: the PortAudio callback only does `queue.put((data, clock()))`. One writer thread
per track calls `writer.write(data, now=t)`, so disk I/O never blocks the audio thread and the
capture time keeps the silence padding right. A level loop (about 10 a second) publishes levels
and stops the recording if a writer reports a full disk or a write error.

B13 seam: the transcribe job comes from `Recorder.transcribe_work_factory(meeting_id)` and
`Recorder.transcribe_on_failed`, which default to the stubs in `tala.pipeline_transcribe` (B13
replaces them; `create_app` passes them in). After the failure hook the recorder announces
`meeting.updated` with the status the hook left in the database.
B18 shuts down through `tala.api.app.shutdown_all`.

Tests: `run_threads=False` makes stop run inline and leaves the writer queues for `drain()`;
`clock`, `disk_usage` are injectable. No sleeps anywhere.
"""

import logging
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from typing import Any, Literal, NamedTuple

from tala import config, devices, storage
from tala.audio_files import TrackWriter, is_disk_full
from tala.jobs import Job, JobErrorInfo, JobRunner, MeetingBusy, Work
from tala.pipeline_transcribe import (
    FILES,
    finish_captures,
    make_transcribe_work,
    on_transcribe_failed,
)

log = logging.getLogger(__name__)

MIN_FREE_BYTES = 2 * 1024**3  # contract: under 2 GB free refuses a start
MIC_SILENT_AFTER_S = 2.0  # "exact silence for the first 2 s"
MIC_SILENT_WARN_S = 2.5  # judge no earlier than this long after the start
LEVEL_INTERVAL_S = 0.1
Reason = Literal["user", "disk_full", "shutdown", "error"]
TrackName = Literal["me", "others"]
Publish = Callable[[str, dict[str, Any]], None]
TranscribeWorkFactory = Callable[[str], Work]
OnFailed = Callable[[Job, JobErrorInfo], None]
DiskUsage = Callable[[Path], Any]  # shutil.disk_usage: anything with `.free`

WARNINGS = {
    "NO_COMPUTER_AUDIO": "Tala couldn't hear your computer audio, so only your microphone is "
    "recorded. Others won't appear in the transcript.",
    "NO_MICROPHONE": "Tala couldn't find a microphone, so only your computer audio is recorded. "
    "Your own voice won't appear in the transcript.",
    "MIC_SILENT": "Your microphone isn't picking up any sound. Check that it isn't muted and that "
    "Windows lets Tala use it.",
}


class RecordingError(Exception):
    """A refusal with a plain message. The route turns it into the contract error shape."""

    def __init__(
        self, code: str, message: str, status: int, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(code)
        self.code, self.message, self.status = code, message, status
        self.details = details or {}


class Started(NamedTuple):
    meeting_id: str
    started_at: str
    consent_confirmed_at: str
    tracks: list[TrackName]
    warnings: list[dict[str, str]]


class Current(NamedTuple):
    meeting_id: str
    state: Literal["recording", "stopping"]
    started_at: str
    elapsed_s: int
    tracks: list[TrackName]
    warnings: list[dict[str, str]]


class Stopped(NamedTuple):
    meeting_id: str
    duration_s: int


@dataclass
class _Track:
    name: TrackName
    writer: TrackWriter
    stream: Any
    device_name: str | None
    queue: "Queue[tuple[bytes, float] | None]"
    thread: threading.Thread | None = None
    heard: bool = False  # mic only: non-zero sound within the first 2 s
    last_at: float | None = None  # `at` of the last chunk the writer thread processed
    broken: bool = False  # the writer thread hit an unexpected error: chunks are dropped


@dataclass
class _Session:
    meeting_id: str
    started_at: str
    folder: Path
    t0: float
    pa: Any
    tracks: dict[TrackName, _Track]
    warnings: list[dict[str, str]]
    state: Literal["recording", "stopping"] = "recording"
    duration_s: int = 0
    ended_at: str = ""
    stop_at: float | None = None  # clock time of the stop: later chunks are dropped
    mic_warned: bool = False
    stop_evt: threading.Event = field(default_factory=threading.Event)
    level_thread: threading.Thread | None = None


def _warning(code: str) -> dict[str, str]:
    return {"code": code, "message": WARNINGS[code]}


class Recorder:
    def __init__(
        self,
        publish: Publish,
        runner: JobRunner,
        *,
        transcribe_work_factory: TranscribeWorkFactory = make_transcribe_work,
        transcribe_on_failed: OnFailed = on_transcribe_failed,
        clock: Callable[[], float] = time.monotonic,
        disk_usage: DiskUsage = shutil.disk_usage,
        level_interval_s: float = LEVEL_INTERVAL_S,
        run_threads: bool = True,
    ) -> None:
        self._publish, self._runner, self._clock = publish, runner, clock
        self._disk_usage, self._interval, self._run_threads = (
            disk_usage,
            level_interval_s,
            run_threads,
        )
        self.transcribe_work_factory = transcribe_work_factory
        self.transcribe_on_failed = transcribe_on_failed
        self._lock = threading.RLock()
        self._session: _Session | None = None
        self._stop_thread: threading.Thread | None = None

    # -- public API ------------------------------------------------------------------------

    def start(
        self, *, title: str, attendees: str, notes: str, consent_confirmed: object
    ) -> Started:
        """Raises RecordingError: CONSENT_REQUIRED (nothing opened or created), ALREADY_RECORDING,
        OUTPUT_FOLDER_UNAVAILABLE, DISK_FULL, MICROPHONE_BLOCKED, NO_AUDIO_DEVICE.
        A refusal leaves no folder, row or open stream behind."""
        arrived = storage.utc_now_iso()  # consent_confirmed_at: when the request arrived
        if consent_confirmed is not True:
            raise RecordingError(
                "CONSENT_REQUIRED",
                "Please confirm that everyone in the meeting knows it's being recorded, "
                "then try again.",
                400,
            )
        with self._lock:
            if self._session is not None:
                raise _already()
            root = self._check_output_folder()
            # Folder and row first, so no SQLite or folder work runs under the audio lock.
            folder, meeting_id, started_at = self._create_meeting(
                root, title, attendees, notes, arrived
            )
            try:
                with devices.claim_for_recording():
                    session = self._open_and_begin(root, folder, meeting_id, started_at)
            except BaseException as e:
                _undo(
                    partial(storage.delete_meeting, meeting_id),
                    partial(shutil.rmtree, folder, ignore_errors=True),
                )
                if isinstance(e, devices.RecordingActive):
                    raise _already() from None
                raise
            self._session = session
            self._start_threads(session)
            self._publish(
                "meeting.updated", {"meeting_id": session.meeting_id, "status": "recording"}
            )
            self._publish(
                "recording.started",
                {
                    "meeting_id": session.meeting_id,
                    "started_at": session.started_at,
                    "tracks": list(session.tracks),
                    "warnings": list(session.warnings),
                },
            )
        return Started(
            session.meeting_id,
            session.started_at,
            arrived,
            list(session.tracks),
            list(session.warnings),
        )

    def current(self) -> Current | None:
        s = self._session
        if s is None:
            return None
        elapsed = s.duration_s if s.state == "stopping" else int(self._clock() - s.t0)
        return Current(
            s.meeting_id, s.state, s.started_at, max(0, elapsed), list(s.tracks), list(s.warnings)
        )

    def stop(self, reason: Reason = "user") -> Stopped:
        """Returns at once, with no database work; the saving runs on a background thread.
        Calling it again while the recording is stopping returns the same answer. Raises
        RecordingError NOT_RECORDING."""
        with self._lock:
            s = self._session
            if s is None:
                raise RecordingError("NOT_RECORDING", "Tala isn't recording right now.", 409)
            if s.state == "stopping":
                return Stopped(s.meeting_id, s.duration_s)
            now = self._clock()
            s.state = "stopping"
            s.stop_at = now
            s.duration_s = max(0, int(now - s.t0))
            s.ended_at = storage.utc_now_iso()
            self._publish("recording.stopping", {"meeting_id": s.meeting_id, "reason": reason})
            if self._run_threads:
                self._stop_thread = threading.Thread(
                    target=self._finish, args=(s, reason, now), name="tala-stop", daemon=True
                )
                self._stop_thread.start()
            else:
                self._finish(s, reason, now)
            return Stopped(s.meeting_id, s.duration_s)

    def shutdown(self, timeout: float = 30.0) -> None:
        """Stop any recording cleanly (files closed and converted, transcribe job queued) and wait
        for it. Safe to call with nothing recording. If the runner is already shut down the
        meeting is left for start-up recovery."""
        try:
            self.stop("shutdown")
        except RecordingError:
            pass
        t = self._stop_thread
        if t is not None:
            t.join(timeout)

    def drain(self) -> None:
        """Process every queued chunk now (tests with run_threads=False)."""
        s = self._session
        if s is not None:
            for t in s.tracks.values():
                self._drain(s, t)

    def tick(self) -> None:
        """One level event plus the safety checks. The level thread calls it ~10 times a second."""
        s = self._session
        if s is None or s.state != "recording":
            return
        self._publish(
            "audio.levels",
            {
                "source": "recording",
                "me": s.tracks["me"].writer.read_level() if "me" in s.tracks else None,
                "others": s.tracks["others"].writer.read_level() if "others" in s.tracks else None,
            },
        )
        reason = self._writer_problem(s)
        if reason:
            log.warning("recording stops early (%s)", reason)
            try:
                self.stop(reason)
            except RecordingError:
                pass
            return
        mic = s.tracks.get("me")
        if (
            mic is not None
            and not s.mic_warned
            and not mic.heard
            and self._clock() - s.t0 >= MIC_SILENT_WARN_S
            # Judge only once the writer has seen the first 2 s: it is caught up (queue empty,
            # which also covers a mic that never calls back) or already past that point.
            and (
                mic.queue.empty()
                or (mic.last_at is not None and mic.last_at > s.t0 + MIC_SILENT_AFTER_S)
            )
        ):
            s.mic_warned = True
            warning = _warning("MIC_SILENT")
            s.warnings.append(warning)
            self._publish("recording.warning", {"meeting_id": s.meeting_id, "warning": warning})

    # -- start ----------------------------------------------------------------------------

    def _check_output_folder(self) -> Path:
        try:
            root = config.output_root(config.load_settings())
        except config.OutputFolderError as e:
            raise RecordingError(
                "OUTPUT_FOLDER_UNAVAILABLE", e.message, 409, {"path": str(e.path)}
            ) from None
        try:
            free = int(self._disk_usage(root).free)
        except OSError:
            raise RecordingError(
                "OUTPUT_FOLDER_UNAVAILABLE",
                "Tala can't reach this folder. Pick another one.",
                409,
                {"path": str(root)},
            ) from None
        if free < MIN_FREE_BYTES:
            raise _disk_full(free)
        return root

    def _create_meeting(
        self, root: Path, title: str, attendees: str, notes: str, consent_at: str
    ) -> tuple[Path, str, str]:
        try:
            folder = storage.new_meeting_folder(root, title)
        except OSError as e:
            raise _folder_error(root, e) from None
        started_at = storage.utc_now_iso()
        try:
            meeting = storage.create_meeting(
                title=title,
                folder=folder,
                started_at=started_at,
                consent_confirmed_at=consent_at,
                attendees=attendees,
                notes=notes,
            )
        except BaseException:
            _undo(partial(shutil.rmtree, folder, ignore_errors=True))
            raise
        return folder, meeting.id, started_at

    def _open_and_begin(
        self, root: Path, folder: Path, meeting_id: str, started_at: str
    ) -> _Session:
        """Caller holds the devices claim. Closes everything it opened if it raises; the caller
        removes the folder and the row."""
        queues: dict[TrackName, Queue[tuple[bytes, float] | None]] = {
            "me": Queue(),
            "others": Queue(),
        }

        def feeder(name: TrackName) -> Callable[[bytes], None]:
            q = queues[name]
            return lambda data: q.put((data, self._clock()))  # all the callback does

        try:
            pa = devices.new_pyaudio()
        except Exception:
            log.warning("PyAudio could not start", exc_info=True)
            raise RecordingError("NO_AUDIO_DEVICE", _NO_DEVICE, 409) from None
        opened: devices.Opened | None = None
        tracks: dict[TrackName, _Track] = {}
        t0 = self._clock()
        try:
            with devices._audio_lock:
                opened = devices.open_sources(pa, feeder("me"), feeder("others"))
                d = opened.devices
                if d.microphone.state == "blocked":
                    raise RecordingError(
                        "MICROPHONE_BLOCKED", _BLOCKED, 409, {"devices": _devices(d)}
                    )
                if opened.mic is None and opened.computer is None:
                    raise RecordingError(
                        "NO_AUDIO_DEVICE", _NO_DEVICE, 409, {"devices": _devices(d)}
                    )
                warnings = []
                if opened.computer is None:
                    warnings.append(_warning("NO_COMPUTER_AUDIO"))
                if opened.mic is None:
                    warnings.append(_warning("NO_MICROPHONE"))
                sources: list[tuple[TrackName, devices.OpenedInput | None, str | None]] = [
                    ("me", opened.mic, d.microphone.name),
                    ("others", opened.computer, d.computer_audio.name),
                ]
                try:
                    for name, o, device_name in sources:
                        if o is not None:
                            writer = TrackWriter(folder / FILES[name][0], o.channels, o.rate)
                            tracks[name] = _Track(name, writer, o.stream, device_name, queues[name])
                            storage.upsert_track(
                                meeting_id, name, file=FILES[name][1], device_name=device_name
                            )
                except OSError as e:
                    raise _folder_error(root, e) from None
                devices.set_recording_devices(d)
                t0 = self._clock()
                try:
                    for t in tracks.values():
                        t.writer.start(t0)
                        t.stream.start_stream()
                except OSError as e:  # a device that vanished or refused to start
                    log.warning("starting an audio stream failed: %s", type(e).__name__)
                    raise RecordingError(
                        "NO_AUDIO_DEVICE", _NO_DEVICE, 409, {"devices": _devices(d)}
                    ) from None
                return _Session(meeting_id, started_at, folder, t0, pa, tracks, warnings)
        except BaseException:
            streams = [o.stream for o in (opened.mic, opened.computer) if o] if opened else []
            _undo(
                partial(devices.close_streams, *streams),
                *(partial(t.writer.close, t0) for t in tracks.values()),
                partial(_terminate, pa),
            )
            raise

    def _start_threads(self, s: _Session) -> None:
        if not self._run_threads:
            return
        for t in s.tracks.values():
            t.thread = threading.Thread(
                target=self._writer_loop, args=(s, t), name=f"tala-writer-{t.name}", daemon=True
            )
            t.thread.start()
        s.level_thread = threading.Thread(
            target=self._level_loop, args=(s,), name="tala-levels", daemon=True
        )
        s.level_thread.start()

    # -- running --------------------------------------------------------------------------

    def _level_loop(self, s: _Session) -> None:
        while not s.stop_evt.wait(self._interval):
            try:
                self.tick()
            except Exception:
                log.exception("Level loop failed")

    def _writer_loop(self, s: _Session, t: _Track) -> None:
        while (item := t.queue.get()) is not None:
            self._process(s, t, item)

    def _drain(self, s: _Session, t: _Track) -> None:
        while True:
            try:
                item = t.queue.get_nowait()
            except Empty:
                return
            if item is not None:
                self._process(s, t, item)

    @staticmethod
    def _process(s: _Session, t: _Track, item: tuple[bytes, float]) -> None:
        data, at = item
        if t.broken or (s.stop_at is not None and at > s.stop_at):
            return  # keep draining, write nothing (late chunks would lengthen one track)
        try:
            if t.name == "me" and not t.heard and at - s.t0 <= MIC_SILENT_AFTER_S:
                t.heard = bool(data.strip(b"\x00"))
            t.writer.write(data, now=at)  # disk problems are flagged on the writer
        except Exception as e:  # noqa: BLE001  the writer thread must survive anything
            log.error("writing the %s track failed: %s", t.name, type(e).__name__)
            t.broken = True
        t.last_at = at

    @staticmethod
    def _writer_problem(s: _Session) -> Reason | None:
        found: set[Reason] = set()
        for t in s.tracks.values():
            w = t.writer
            if w.disk_full or (w.error is not None and is_disk_full(w.error)):
                found.add("disk_full")
            elif w.error is not None or w.size_limit or t.broken:
                found.add("error")  # also the 4 GiB WAV limit
        return "disk_full" if "disk_full" in found else "error" if found else None

    # -- stopping -------------------------------------------------------------------------

    def _finish(self, s: _Session, reason: Reason, now: float) -> None:
        job_id: str | None = None
        self._set_status(s.meeting_id, "stopping", ended_at=s.ended_at, duration_s=s.duration_s)
        try:
            self._close_audio(s, now)
            failure = self._convert(s)
            if failure is None:
                job_id = self._queue_transcription(s)
            else:
                self._fail_saving(s, failure)
        except Exception as e:  # noqa: BLE001  the recording must always end cleanly
            log.error("stopping recording %s failed: %s", s.meeting_id, type(e).__name__)
            self._fail_saving(s, JobErrorInfo(code="INTERNAL_ERROR", message=_INTERNAL))
        finally:
            with self._lock:
                self._session = None
            devices.release_recording()
        self._publish(
            "recording.stopped",
            {
                "meeting_id": s.meeting_id,
                "duration_s": s.duration_s,
                "reason": reason,
                "job_id": job_id,
            },
        )

    def _close_audio(self, s: _Session, now: float) -> None:
        with devices._audio_lock:
            devices.close_streams(*(t.stream for t in s.tracks.values()))
            _terminate(s.pa)
        s.stop_evt.set()
        lt = s.level_thread
        if lt is not None and lt is not threading.current_thread():
            lt.join()
        for t in s.tracks.values():
            t.queue.put(None)
        for t in s.tracks.values():
            if t.thread is not None:
                t.thread.join()
            else:
                self._drain(s, t)
        for t in s.tracks.values():  # the same `now` keeps both tracks the same length
            t.writer.close(now)

    @staticmethod
    def _convert(s: _Session) -> JobErrorInfo | None:
        """Repair and convert each capture (a failure on one track doesn't stop the other).
        A capture that failed to convert is kept."""
        try:
            finish_captures(s.folder)
        except Exception as e:  # noqa: BLE001
            if isinstance(e, OSError) and is_disk_full(e):
                return JobErrorInfo(
                    code="DISK_FULL",
                    message=_SAVE_DISK_FULL,
                    details={"free_bytes": _free_bytes(s.folder)},
                )
            return JobErrorInfo(code="INTERNAL_ERROR", message=_INTERNAL)
        return None

    def _queue_transcription(self, s: _Session) -> str | None:
        # The first "stopping" write may have failed, so send the times again.
        self._set_status(s.meeting_id, "transcribing", ended_at=s.ended_at, duration_s=s.duration_s)
        try:
            job = self._runner.submit(
                "transcribe",
                self.transcribe_work_factory(s.meeting_id),
                meeting_id=s.meeting_id,
                whisper_model=config.load_settings().whisper_model,
                on_failed=self._on_transcribe_failed,
                unless_busy=True,
            )
        except (RuntimeError, MeetingBusy):
            # The runner is shut down (Tala is quitting). Both WAVs are saved, so the meeting
            # stays "transcribing" with no job: start-up recovery (B17) reports it honestly.
            log.warning("transcribe job not queued for %s", s.meeting_id)
            return None
        return job.id

    def _fail_saving(self, s: _Session, error: JobErrorInfo) -> None:
        self._set_status(
            s.meeting_id,
            "transcription_failed",
            ended_at=s.ended_at,
            duration_s=s.duration_s,
            error={
                "code": error.code,
                "message": error.message,
                "at": storage.utc_now_iso(),
                "details": error.details,
            },
        )

    def _on_transcribe_failed(self, job: Job, error: JobErrorInfo) -> None:
        self.transcribe_on_failed(job, error)
        m = storage.get_meeting(job.meeting_id) if job.meeting_id else None
        if m is not None:
            self._publish("meeting.updated", {"meeting_id": m.id, "status": m.status})

    def _set_status(self, meeting_id: str, status: str, **changes: Any) -> None:
        """Write the status and announce it. A database error is logged, never raised: the
        recording and its files matter more than the row."""
        try:
            storage.update_meeting(meeting_id, status=status, **changes)
        except Exception as e:  # noqa: BLE001
            log.error("saving status %s for %s failed: %s", status, meeting_id, type(e).__name__)
            return
        self._publish("meeting.updated", {"meeting_id": meeting_id, "status": status})


_BLOCKED = (
    "Windows is blocking your microphone. Turn on microphone access for desktop apps in Windows "
    "settings, then try again."
)
_NO_DEVICE = "Tala couldn't find a microphone or computer audio. Check your sound settings."
_INTERNAL = (
    "Something went wrong while saving the audio. Your recording is kept in the meeting folder."
)
_SAVE_DISK_FULL = (
    "Your disk is full, so Tala couldn't finish saving the audio. "
    "The recording is kept in the meeting folder."
)


def _already() -> RecordingError:
    return RecordingError(
        "ALREADY_RECORDING", "Tala is already recording. Stop that recording first.", 409
    )


def _disk_full(free: int) -> RecordingError:
    return RecordingError(
        "DISK_FULL",
        "Your disk is almost full (under 2 GB free). Free up some space, then start again.",
        507,
        {"free_bytes": free, "required_bytes": MIN_FREE_BYTES},
    )


def _free_bytes(path: Path) -> int:
    try:
        return int(shutil.disk_usage(path).free)
    except OSError:
        return 0


def _folder_error(root: Path, e: OSError) -> RecordingError:
    if is_disk_full(e):
        return _disk_full(_free_bytes(root))
    log.warning("can't create the meeting folder in %s: %s", root.name, type(e).__name__)
    return RecordingError(
        "OUTPUT_FOLDER_UNAVAILABLE",
        "Tala can't save to this folder. Pick another one.",
        409,
        {"path": str(root)},
    )


def _devices(d: devices.Devices) -> dict[str, Any]:
    return {
        "microphone": {"state": d.microphone.state, "name": d.microphone.name},
        "computer_audio": {"state": d.computer_audio.state, "name": d.computer_audio.name},
    }


def _terminate(pa: Any) -> None:
    try:
        pa.terminate()
    except Exception:
        log.warning("Terminating PortAudio failed", exc_info=True)


def _undo(*steps: Callable[[], object]) -> None:
    """Rollback: every step runs even if an earlier one fails; the original error is kept."""
    for step in steps:
        try:
            step()
        except Exception as e:  # noqa: BLE001
            log.warning("rollback step failed: %s", type(e).__name__)
