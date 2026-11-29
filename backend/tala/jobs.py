"""In-memory background jobs: one worker thread per kind, so a summary never waits behind a long
transcription, and two jobs of the same kind run one after the other.

The meeting status in SQLite is the lasting record; nothing here is saved. Finished jobs stay in
memory until the backend restarts (contract section 4).

Hooks for B11-B14:
- `submit(kind, work, ...)`. `work(ctx)` runs on the worker thread. It does its own SQLite
  writes, calls `ctx.update(...)` for progress, and returns the meeting's new status (sent in
  `job.done`; None for `model_download`). A queued job has `stage` and `tracks` null; the stage
  becomes the kind's first one when the job starts running.
- To fail on purpose raise `JobError(code, message, details)`: the message is shown to the user
  as-is. Any other exception ends the job as INTERNAL_ERROR with a fixed plain message; only the
  exception TYPE is logged (SDK exceptions can carry the API key in their headers). Whatever
  `work` raises (even SystemExit), the job ends failed and the worker keeps serving.
- `on_failed(job, error)` runs on the worker thread before `job.failed` is published, so the
  meeting row can be updated first. A raising hook is logged by type and ignored.
- `ctx.cancelled` turns true on shutdown; long jobs should check it between steps.
  CANCELLATION RULE: when `ctx.cancelled` is true, `work` must stop and raise
  `JobError("TRANSCRIPTION_INTERRUPTED" | "SUMMARY_INTERRUPTED", plain message)` so `on_failed`
  can write the failed status. Returning None after a cancel is a bug: the runner then ends
  the job as failed with that kind's *_INTERRUPTED code (MODEL_DOWNLOAD_FAILED for a download)
  and runs `on_failed` anyway. Returning a status means the work finished its writes, so the
  job is done.
- When a done job has a meeting and returned a status, the runner publishes
  `meeting.updated {meeting_id, status}` (after the job is marked done, before `job.done`).
- `submit(..., meeting_id=..., unless_busy=True)` raises `MeetingBusy` (the API maps it to
  MEETING_BUSY) when that meeting already has a queued or running job. The check and the
  queueing happen under one lock, so two racing submits give exactly one job.
"""

import copy
import datetime as dt
import logging
import queue
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from tala.events import EventHub
from tala.storage import MeetingStatus

log = logging.getLogger(__name__)

JobKind = Literal["transcribe", "summary", "model_download"]
JobState = Literal["queued", "running", "done", "failed"]
Stage = Literal["downloading_model", "loading_model", "transcribing", "merging", "writing_summary"]
KINDS: tuple[JobKind, ...] = ("transcribe", "summary", "model_download")

_FIRST_STAGE: dict[str, Stage] = {
    "transcribe": "loading_model",
    "summary": "writing_summary",
    "model_download": "downloading_model",
}
_UPDATABLE = frozenset({"stage", "percent", "tracks", "message"})
INTERNAL_MESSAGE = (
    "Something went wrong inside Tala. Your recordings and notes are safe. Try again."
)
ABANDONED_MESSAGE = "Tala closed before this could finish. Your recordings and notes are safe."
SUMMARY_INTERRUPTED_MESSAGE = (
    "Tala closed before the summary was finished. Your transcript is safe. Try again."
)
_INTERRUPTED: dict[str, tuple[str, str]] = {
    "transcribe": (
        "TRANSCRIPTION_INTERRUPTED",
        "Tala closed before the transcription finished. Your recordings are safe.",
    ),
    "summary": (
        "SUMMARY_INTERRUPTED",
        SUMMARY_INTERRUPTED_MESSAGE,
    ),
    "model_download": (
        "MODEL_DOWNLOAD_FAILED",
        "Tala closed before the download finished. Try again.",
    ),
}


class TrackProgress(BaseModel):
    track: Literal["me", "others"]
    state: Literal["pending", "running", "done", "failed", "silent"]
    percent: int = Field(ge=0, le=100)
    words: int | None = None


class JobErrorInfo(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = {}


class Job(BaseModel):
    """The contract's `Job` object."""

    id: str
    kind: JobKind
    meeting_id: str | None
    state: JobState
    stage: Stage | None  # null while queued
    percent: int | None = Field(ge=0, le=100)
    tracks: list[TrackProgress] | None
    whisper_model: str | None
    message: str | None
    error: JobErrorInfo | None
    created_at: str
    started_at: str | None
    finished_at: str | None


class MeetingBusy(Exception):
    """The meeting already has a queued or running job."""


class JobError(Exception):
    """Raise from a job for a failure the user should read about. `message` is shown as-is."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.details = details or {}


Work = Callable[["JobContext"], MeetingStatus | None]
OnFailed = Callable[[Job, JobErrorInfo], None]


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class JobContext:
    def __init__(self, runner: "JobRunner", job_id: str) -> None:
        self._runner = runner
        self.job_id = job_id

    @property
    def cancelled(self) -> bool:
        """True once Tala is shutting down. Obey the cancellation rule in the module docstring:
        stop and raise the kind's *_INTERRUPTED JobError; never return normally."""
        return self._runner.stopping

    def update(self, **changes: Any) -> None:
        """Set stage, percent, tracks and/or message, and publish `job.progress` if anything
        changed. Percent (job and tracks) must be 0-100, else ValueError. Calls after the job
        ended are ignored. Throttling by percent is the caller's job (it knows its own steps)."""
        self._runner.update(self.job_id, changes)


class JobRunner:
    def __init__(self, hub: EventHub, clock: Callable[[], str] = _utc_now) -> None:
        self._hub = hub
        self._clock = clock
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._items: dict[str, tuple[Work, OnFailed | None]] = {}
        self._queues: dict[str, queue.Queue[str | None]] = {k: queue.Queue() for k in KINDS}
        self._threads: dict[str, threading.Thread] = {}
        self._stopping = False

    @property
    def stopping(self) -> bool:
        return self._stopping

    def submit(
        self,
        kind: JobKind,
        work: Work,
        *,
        meeting_id: str | None = None,
        whisper_model: str | None = None,
        on_failed: OnFailed | None = None,
        unless_busy: bool = False,
    ) -> Job:
        """Queue a job and return its snapshot (state `queued`). Publishes `job.progress`.
        Raises ValueError for an unknown kind, RuntimeError after shutdown and, with
        `unless_busy`, MeetingBusy if `meeting_id` already has a queued or running job."""
        if kind not in KINDS:
            raise ValueError(f"unknown job kind {kind!r}; expected one of {KINDS}")
        if unless_busy and meeting_id is None:
            raise ValueError("unless_busy needs a meeting_id")
        with self._lock:
            if self._stopping:
                raise RuntimeError("job runner is shut down")
            if unless_busy and any(
                j.meeting_id == meeting_id and j.state in ("queued", "running")
                for j in self._jobs.values()
            ):
                raise MeetingBusy(meeting_id)
            job = Job(
                id=f"job_{uuid.uuid4().hex}",
                kind=kind,
                meeting_id=meeting_id,
                state="queued",
                stage=None,
                percent=None if kind == "summary" else 0,
                tracks=None,
                whisper_model=whisper_model,
                message=None,
                error=None,
                created_at=self._clock(),
                started_at=None,
                finished_at=None,
            )
            self._jobs[job.id] = job
            self._items[job.id] = (work, on_failed)
            if kind not in self._threads:
                t = threading.Thread(
                    target=self._worker, args=(kind,), name=f"tala-jobs-{kind}", daemon=True
                )
                self._threads[kind] = t
                t.start()
            self._queues[kind].put(job.id)
            snap = job.model_copy(deep=True)
            self._progress(snap)  # inside the lock: lock order is runner, hub, subscriber
        return snap

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def list_active(self) -> list[Job]:
        """Queued and running jobs, oldest first."""
        with self._lock:
            active = [j for j in self._jobs.values() if j.state in ("queued", "running")]
            active.sort(key=lambda j: j.created_at)  # stable: same-second jobs keep submit order
            return [j.model_copy(deep=True) for j in active]

    def active_job_for(self, meeting_id: str) -> Job | None:
        return next((j for j in self.list_active() if j.meeting_id == meeting_id), None)

    def update(self, job_id: str, changes: dict[str, Any]) -> None:
        if not changes.keys() <= _UPDATABLE:
            raise TypeError(f"cannot update {sorted(changes.keys() - _UPDATABLE)}")
        changes = copy.deepcopy(changes)  # no aliasing of the caller's TrackProgress objects
        with self._lock:
            old = self._jobs[job_id]
            if old.state in ("done", "failed"):
                return
            new = Job.model_validate({**old.model_dump(), **changes})
            if new == old:
                return
            self._jobs[job_id] = new
            self._progress(new.model_copy(deep=True))

    def shutdown(self, wait: bool = True, timeout: float = 5.0) -> None:
        """Stop the workers. Queued jobs that haven't started are abandoned (state `failed`,
        no events, no hooks; start-up recovery fixes the meeting rows). A running job gets
        `ctx.cancelled` and `timeout` seconds to finish; a thread can't be killed, so a job
        that ignores it is left behind (the threads are daemons). `timeout` is one budget shared
        by all the workers."""
        with self._lock:
            self._stopping = True
            for q in self._queues.values():
                while True:
                    try:
                        job_id = q.get_nowait()
                    except queue.Empty:
                        break
                    if job_id:
                        self._abandon(job_id)
                q.put(None)
            threads = list(self._threads.values())
        if wait:
            deadline = time.monotonic() + timeout  # one budget for all workers, not `timeout` each
            for t in threads:
                t.join(max(0.0, deadline - time.monotonic()))

    # -- worker side ---------------------------------------------------------------------

    def _worker(self, kind: str) -> None:
        q = self._queues[kind]
        while (job_id := q.get()) is not None:
            try:
                self._run(job_id)
            except BaseException as e:  # noqa: BLE001  the worker must outlive any job
                log.error("job %s: runner error %s", job_id, type(e).__name__)

    def _abandon(self, job_id: str) -> None:
        job = self._jobs[job_id]
        self._jobs[job_id] = job.model_copy(
            update={
                "state": "failed",
                "error": JobErrorInfo(code="INTERNAL_ERROR", message=ABANDONED_MESSAGE),
                "finished_at": self._clock(),
            }
        )
        self._items.pop(job_id, None)

    def _run(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            if job.state != "queued":
                return
            if self._stopping:
                self._abandon(job_id)
                return
            work, on_failed = self._items.pop(job_id)
            running = job.model_copy(
                update={
                    "state": "running",
                    "stage": _FIRST_STAGE[job.kind],
                    "started_at": self._clock(),
                }
            )
            self._jobs[job_id] = running
            self._progress(running.model_copy(deep=True))
        ctx = JobContext(self, job_id)
        try:
            status = work(ctx)
        except BaseException as e:  # noqa: BLE001  SystemExit too: a job always ends failed
            self._fail(job_id, on_failed, self._error_for(e, job_id, running.kind))
            return
        if ctx.cancelled and status is None:  # a returned status means its writes finished
            code, message = _INTERRUPTED[running.kind]
            self._fail(job_id, on_failed, JobErrorInfo(code=code, message=message))
        else:
            self._finish(job_id, status)

    @staticmethod
    def _error_for(e: BaseException, job_id: str, kind: str) -> JobErrorInfo:
        if isinstance(e, JobError):
            try:
                return JobErrorInfo(code=e.code, message=e.message, details=e.details)
            except Exception:  # noqa: BLE001  bad details must not lose the failure
                log.error("job %s (%s): invalid JobError fields", job_id, kind)
        else:
            # Type only: SDK exceptions carry request headers (the API key) in their cause.
            log.error("job %s (%s) failed: %s", job_id, kind, type(e).__name__)
        return JobErrorInfo(code="INTERNAL_ERROR", message=INTERNAL_MESSAGE)

    def _finish(self, job_id: str, status: MeetingStatus | None) -> None:
        with self._lock:
            job = self._jobs[job_id]
            patch: dict[str, Any] = {"state": "done", "finished_at": self._clock()}
            if job.percent is not None:
                patch["percent"] = 100
            done = job.model_copy(update=patch)
            self._jobs[job_id] = done
        if done.meeting_id and status:  # after the job is done, so the meeting is no longer busy
            self._hub.publish("meeting.updated", {"meeting_id": done.meeting_id, "status": status})
        self._hub.publish(
            "job.done",
            {"job_id": done.id, "kind": done.kind, "meeting_id": done.meeting_id, "status": status},
        )

    def _fail(self, job_id: str, on_failed: OnFailed | None, error: JobErrorInfo) -> None:
        with self._lock:
            failed = self._jobs[job_id].model_copy(
                update={"state": "failed", "error": error, "finished_at": self._clock()}
            )
            self._jobs[job_id] = failed
        if on_failed:
            try:
                on_failed(failed.model_copy(deep=True), error.model_copy(deep=True))
            except Exception as e:
                log.error("on_failed hook of job %s raised %s", job_id, type(e).__name__)
        self._hub.publish(
            "job.failed",
            {
                "job_id": failed.id,
                "kind": failed.kind,
                "meeting_id": failed.meeting_id,
                "error": error.model_dump(mode="json"),
            },
        )

    def _progress(self, job: Job) -> None:
        self._hub.publish("job.progress", job.model_dump(mode="json"))
