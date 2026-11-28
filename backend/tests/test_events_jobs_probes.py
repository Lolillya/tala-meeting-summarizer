"""B9 probes: edge cases around the event hub, the job runner and their routes.

No sleeps: threads are gated with threading.Event and completion is awaited on a Condition or a
join, always with a timeout so a bug fails instead of hanging. Tests marked xfail(strict=True)
document a bug (none are open).
"""

import asyncio
import http.client
import json
import logging
import re
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from tala.api.app import close_streams_and_stop, create_app
from tala.events import Event, EventHub, Subscription
from tala.jobs import (
    INTERNAL_MESSAGE,
    JobContext,
    JobError,
    JobErrorInfo,
    JobRunner,
    MeetingBusy,
    TrackProgress,
)
from tala.storage import MeetingStatus
from tests.test_events_jobs import AUTH, TOKEN, WAIT, RecordingHub, _blocked_on

FAKE_KEY = "sk-ant-api03-PROBE-SECRET-0123456789"
ORIGIN = "app://tala"
HOST = "http://127.0.0.1"


@pytest.fixture
def hub() -> RecordingHub:
    return RecordingHub()


@pytest.fixture
def app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)


@pytest.fixture
def runner(hub: RecordingHub) -> Any:
    r = JobRunner(hub)
    yield r
    r.shutdown(wait=True, timeout=1.0)


def _drain(sub: Subscription) -> list[Event]:
    return list(sub._q)  # noqa: SLF001


def _parse_frame(frame: str) -> tuple[str, dict[str, Any]]:
    """Parse one SSE frame the way a spec-following client does (data lines joined with \\n)."""
    name, data = "", []
    for line in re.split(r"\r\n|\r|\n", frame):
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    return name, json.loads("\n".join(data))


# ================================================================ events: hub


def test_concurrent_publishers_keep_per_publisher_order_and_lose_nothing() -> None:
    hub = EventHub(queue_maxsize=100_000)
    sub = hub.subscribe()
    publishers, each = 8, 300
    barrier = threading.Barrier(publishers)

    def go(p: int) -> None:
        barrier.wait(WAIT)
        for n in range(each):
            hub.publish("meeting.updated", {"p": p, "n": n})

    threads = [threading.Thread(target=go, args=(p,)) for p in range(publishers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    events = _drain(sub)
    assert len(events) == publishers * each
    for p in range(publishers):
        assert [e.data["n"] for e in events if e.data["p"] == p] == list(range(each))


def test_done_and_failed_survive_a_flood_from_many_threads() -> None:
    hub = EventHub(queue_maxsize=5)
    sub = hub.subscribe()
    barrier = threading.Barrier(5)

    def flood() -> None:
        barrier.wait(WAIT)
        for i in range(500):
            hub.publish("audio.levels", {"i": i})

    def finish(name: str) -> None:
        barrier.wait(WAIT)
        for i in range(100):
            hub.publish(name, {"i": i})

    threads = [threading.Thread(target=flood) for _ in range(3)]
    threads += [threading.Thread(target=finish, args=(n,)) for n in ("job.done", "job.failed")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    names = [e.name for e in _drain(sub)]
    assert names.count("job.done") == 100 and names.count("job.failed") == 100


async def test_threaded_publisher_never_loses_a_wakeup() -> None:
    hub = EventHub(queue_maxsize=100_000)
    sub = hub.subscribe()
    total = 2000
    t = threading.Thread(
        target=lambda: [hub.publish("meeting.updated", {"n": n}) for n in range(total)]
    )
    t.start()
    got = []
    for _ in range(total):
        event = await sub.get(WAIT)
        assert event is not None, "consumer timed out: a wake-up was lost"
        got.append(event.data["n"])
    t.join(WAIT)
    assert got == list(range(total))


def test_publish_before_any_subscriber_is_not_replayed() -> None:
    hub = EventHub()
    hub.publish("job.done", {"job_id": "early"})
    sub = hub.subscribe()
    assert _drain(sub) == []
    hub.publish("job.done", {"job_id": "later"})
    assert [e.data["job_id"] for e in _drain(sub)] == ["later"]


def test_publish_after_close_does_not_raise_or_queue() -> None:
    hub = EventHub()
    sub = hub.subscribe()
    hub.close()
    hub.publish("job.done", {"job_id": "late"})
    assert _drain(sub) == []
    hub.close()  # closing twice is harmless


async def test_cancelled_stream_frees_its_subscriber() -> None:
    hub = EventHub(ping_interval=WAIT)
    gen = hub.stream()
    await anext(gen)
    assert hub.subscriber_count == 1
    waiting = asyncio.create_task(anext(gen))
    await asyncio.sleep(0)  # let it block inside sub.get
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert hub.subscriber_count == 0
    hub.publish("job.done", {"job_id": "x"})  # nobody left to hold it


async def test_stream_that_is_created_but_never_read_holds_no_subscriber() -> None:
    hub = EventHub()
    hub.stream()
    assert hub.subscriber_count == 0


async def test_a_thousand_subscribers_all_get_the_event_and_are_freed() -> None:
    hub = EventHub(ping_interval=WAIT)
    gens = [hub.stream() for _ in range(1000)]
    for g in gens:
        await anext(g)
    assert hub.subscriber_count == 1000
    hub.publish("job.done", {"job_id": "j"})
    frames = [await anext(g) for g in gens]
    assert all(f.startswith("event: job.done") for f in frames)
    for g in gens:
        await g.aclose()
    assert hub.subscriber_count == 0


def test_flood_of_only_done_events_is_kept_in_full() -> None:
    # Documented: done/failed are never dropped, so the queue may pass the bound (they are rare).
    sub = Subscription(maxsize=10)
    for i in range(5000):
        sub.put(Event("job.done" if i % 2 else "job.failed", {"i": i}))
    assert len(_drain(sub)) == 5000 and sub.dropped == 0


def test_overflow_with_nothing_droppable_keeps_the_newest_other_events() -> None:
    sub = Subscription(maxsize=3)
    for i in range(6):
        sub.put(Event("meeting.updated", {"i": i}))
    assert [e.data["i"] for e in _drain(sub)] == [3, 4, 5]


async def test_non_ascii_payload_round_trips() -> None:
    hub = EventHub(ping_interval=WAIT)
    gen = hub.stream()
    await anext(gen)
    text = "Réunion 会议 🙂 \u2028 end"
    hub.publish("meeting.updated", {"title": text})
    name, data = _parse_frame(await anext(gen))
    await gen.aclose()
    assert name == "meeting.updated" and data == {"title": text}


async def test_newlines_in_data_never_break_the_frame() -> None:
    hub = EventHub(ping_interval=WAIT)
    gen = hub.stream()
    await anext(gen)
    nasty = "line1\nline2\r\nline3\rdata: injected\n\nevent: ping"
    hub.publish("meeting.updated", {"notes": nasty})
    frame = await anext(gen)
    await gen.aclose()
    assert frame.endswith("\n\n") and "\n\n" not in frame[:-2]
    assert "\r" not in frame
    assert [ln.split(":")[0] for ln in frame.strip().split("\n")] == ["event", "data"]
    assert _parse_frame(frame)[1] == {"notes": nasty}


async def test_nan_in_payload_is_valid_json_for_the_client() -> None:
    hub = EventHub(ping_interval=WAIT)
    gen = hub.stream()
    await anext(gen)
    hub.publish("audio.levels", {"source": "recording", "me": float("nan"), "others": 0.1})
    frame = await anext(gen)
    await gen.aclose()
    payload = frame.split("data: ", 1)[1].strip()

    def reject(constant: str) -> Any:
        raise ValueError(constant)

    json.loads(payload, parse_constant=reject)  # what a strict (browser) parser accepts


def test_publish_of_unserialisable_data_does_not_raise_in_the_publisher() -> None:
    import datetime as dt

    hub = EventHub()
    hub.subscribe()
    hub.publish("meeting.updated", {"when": dt.datetime(2026, 1, 1)})  # must not hit the worker


async def test_unserialisable_event_does_not_end_the_stream() -> None:
    import datetime as dt

    hub = EventHub(ping_interval=WAIT)
    gen = hub.stream()
    await anext(gen)
    hub.publish("meeting.updated", {"when": dt.datetime(2026, 1, 1)})
    hub.publish("meeting.deleted", {"meeting_id": "mtg_ok"})
    frames: list[str] = []
    try:
        while not any("mtg_ok" in f for f in frames):
            frames.append(await asyncio.wait_for(anext(gen), 2))
    finally:
        await gen.aclose()


@pytest.mark.parametrize(
    "name", ["a\ndata: {}\n\nevent: job.done", "a\r", "job.done\n", "", "Job Done"]
)
def test_bad_event_names_are_dropped_and_logged(
    name: str, caplog: pytest.LogCaptureFixture
) -> None:
    hub = EventHub()
    sub = hub.subscribe()
    hub.publish(name, {"x": 1})
    assert _drain(sub) == []
    assert "dropped event" in caplog.text


def test_dropped_event_logs_the_error_type_only(caplog: pytest.LogCaptureFixture) -> None:
    hub = EventHub()
    sub = hub.subscribe()
    hub.publish("meeting.updated", {"secret": object()})
    hub.publish("audio.levels", {"me": float("inf")})
    assert _drain(sub) == []
    assert "TypeError" in caplog.text and "ValueError" in caplog.text
    assert "secret" not in caplog.text


# ================================================================ jobs: runner


def test_job_ids_have_the_contract_shape_and_are_unique(runner: JobRunner) -> None:
    jobs = [runner.submit("summary", lambda ctx: "done") for _ in range(200)]
    ids = {j.id for j in jobs}
    assert len(ids) == 200 and all(re.fullmatch(r"job_[0-9a-f]{32}", i) for i in ids)


def test_snapshots_are_copies_not_the_stored_job(hub: RecordingHub, runner: JobRunner) -> None:
    gate = threading.Event()
    started = threading.Event()

    def work(ctx: JobContext) -> None:
        ctx.update(tracks=[{"track": "me", "state": "running", "percent": 5, "words": None}])
        started.set()
        gate.wait(WAIT)

    snap = runner.submit("transcribe", work, meeting_id="m1")
    assert started.wait(WAIT)
    for copy in (snap, runner.get(snap.id), runner.list_active()[0]):
        assert copy is not None
        copy.state = "failed"
        copy.message = "hacked"
        copy.error = JobErrorInfo(code="X", message="y")
        if copy.tracks:
            copy.tracks[0].percent = 99
    stored = runner.get(snap.id)
    assert stored is not None
    assert stored.state == "running" and stored.message is None and stored.error is None
    assert stored.tracks is not None and stored.tracks[0].percent == 5
    gate.set()
    hub.wait_for("job.done")


def test_track_objects_passed_to_update_are_not_aliased(
    hub: RecordingHub, runner: JobRunner
) -> None:
    track = TrackProgress(track="me", state="running", percent=10)
    mutated = threading.Event()
    seen: dict[str, Any] = {}

    def work(ctx: JobContext) -> None:
        ctx.update(tracks=[track])
        track.percent = 77  # the caller keeps working on its own object
        mutated.set()
        job = runner.get(ctx.job_id)
        seen["percent"] = job.tracks[0].percent if job and job.tracks else None

    runner.submit("transcribe", work)
    hub.wait_for("job.done")
    assert seen["percent"] == 10


def test_hook_cannot_rewrite_the_stored_error(hub: RecordingHub, runner: JobRunner) -> None:
    def work(ctx: JobContext) -> None:
        raise JobError("WHISPER_OUT_OF_MEMORY", "Original message")

    def hook(job: Any, error: JobErrorInfo) -> None:
        error.message = "rewritten"

    job = runner.submit("transcribe", work, on_failed=hook)
    hub.wait_for("job.failed")
    stored = runner.get(job.id)
    assert stored is not None and stored.error is not None
    assert stored.error.message == "Original message"


def test_update_with_invalid_tracks_fails_the_job_without_publishing_them(
    hub: RecordingHub, runner: JobRunner, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    def work(ctx: JobContext) -> None:
        ctx.update(tracks=[{"track": "nobody", "state": "running", "percent": 1}])

    job = runner.submit("transcribe", work)
    hub.wait_for("job.failed")
    stored = runner.get(job.id)
    assert stored is not None and stored.state == "failed" and stored.tracks is None
    assert stored.error is not None and stored.error.message == INTERNAL_MESSAGE
    assert not any(e.data.get("tracks") for e in hub.events if e.name == "job.progress")
    assert "nobody" not in caplog.text  # type only


def test_update_with_an_unknown_job_id_is_a_key_error(runner: JobRunner) -> None:
    with pytest.raises(KeyError):
        runner.update("job_missing", {"message": "x"})


@pytest.mark.parametrize("bad", [150, -5])
def test_percent_outside_0_to_100_is_rejected_or_clamped(
    hub: RecordingHub, runner: JobRunner, bad: int
) -> None:
    def work(ctx: JobContext) -> None:
        try:
            ctx.update(stage="transcribing", percent=bad)
        except Exception:  # noqa: BLE001  rejecting is fine too
            pass

    runner.submit("transcribe", work)
    hub.wait_for("job.done")
    for e in hub.events:
        if e.name == "job.progress" and e.data["percent"] is not None:
            assert 0 <= e.data["percent"] <= 100


def test_track_percent_outside_0_to_100_is_rejected(hub: RecordingHub, runner: JobRunner) -> None:
    def work(ctx: JobContext) -> None:
        ctx.update(tracks=[{"track": "me", "state": "running", "percent": 400}])

    job = runner.submit("transcribe", work)
    with hub.cond:
        hub.cond.wait_for(lambda: {"job.done", "job.failed"} & {e.name for e in hub.events}, WAIT)
    stored = runner.get(job.id)
    assert stored is not None and stored.tracks is None


def test_update_after_done_is_ignored(hub: RecordingHub, runner: JobRunner) -> None:
    saved: list[JobContext] = []
    runner.submit("summary", lambda ctx: saved.append(ctx) or "done")
    hub.wait_for("job.done")
    before = len(hub.names())
    saved[0].update(message="late")
    assert len(hub.names()) == before
    job = runner.get(saved[0].job_id)
    assert job is not None and job.message is None and job.state == "done"


def test_percent_backwards_between_stages_is_allowed(hub: RecordingHub, runner: JobRunner) -> None:
    # A new stage may restart at 0 (loading_model 100 -> transcribing 0), so no monotonic rule.
    def work(ctx: JobContext) -> None:
        ctx.update(stage="loading_model", percent=100)
        ctx.update(stage="transcribing", percent=0)

    runner.submit("transcribe", work)
    hub.wait_for("job.done")
    pcts = [e.data["percent"] for e in hub.events if e.name == "job.progress"]
    assert pcts == [0, 0, 100, 0]  # queued, running, then the two updates


def test_submit_unknown_kind_raises_and_leaves_no_job(runner: JobRunner) -> None:
    with pytest.raises(ValueError, match="unknown job kind 'bogus'"):
        runner.submit("bogus", lambda ctx: None)  # type: ignore[arg-type]
    assert runner.list_active() == []


def test_unless_busy_lets_exactly_one_of_many_concurrent_submits_in(
    hub: RecordingHub, runner: JobRunner
) -> None:
    gate = threading.Event()
    barrier = threading.Barrier(8)
    won: list[str] = []
    busy: list[int] = []
    lock = threading.Lock()

    def go() -> None:
        barrier.wait(WAIT)
        try:
            job = runner.submit("summary", _blocked_on(gate), meeting_id="m1", unless_busy=True)
        except MeetingBusy:
            with lock:
                busy.append(1)
        else:
            with lock:
                won.append(job.id)

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    assert len(won) == 1 and len(busy) == 7
    other = runner.submit("summary", lambda ctx: "done", meeting_id="m2", unless_busy=True)
    assert other.meeting_id == "m2"  # another meeting is not blocked
    gate.set()
    hub.wait_for("job.done", 2)
    again = runner.submit("summary", lambda ctx: "done", meeting_id="m1", unless_busy=True)
    assert again.id != won[0]  # finished jobs don't block
    hub.wait_for("job.done", 3)


def test_unless_busy_needs_a_meeting_id(runner: JobRunner) -> None:
    with pytest.raises(ValueError, match="meeting_id"):
        runner.submit("model_download", lambda ctx: None, unless_busy=True)


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("transcribe", "TRANSCRIPTION_INTERRUPTED"),
        ("summary", "SUMMARY_INTERRUPTED"),
        ("model_download", "MODEL_DOWNLOAD_FAILED"),
    ],
)
def test_returning_normally_after_a_cancel_is_a_failed_job_and_runs_on_failed(
    hub: RecordingHub, kind: Any, code: str
) -> None:
    r = JobRunner(hub)
    started, release = threading.Event(), threading.Event()
    hooked: list[str] = []

    def work(ctx: JobContext) -> None:
        started.set()
        release.wait(WAIT)  # then returns normally although ctx.cancelled is true

    job = r.submit(kind, work, on_failed=lambda j, e: hooked.append(e.code))
    assert started.wait(WAIT)
    r.shutdown(wait=False)
    release.set()
    event = hub.wait_for("job.failed")[0]
    r.shutdown(wait=True)
    assert event.data["error"]["code"] == code and hooked == [code]
    stored = r.get(job.id)
    assert stored is not None and stored.state == "failed" and "job.done" not in hub.names()


def test_job_error_raised_after_a_cancel_passes_through(hub: RecordingHub) -> None:
    r = JobRunner(hub)
    started, release = threading.Event(), threading.Event()

    def work(ctx: JobContext) -> None:
        started.set()
        release.wait(WAIT)
        raise JobError("SUMMARY_INTERRUPTED", "Tala closed first.")

    r.submit("summary", work)
    assert started.wait(WAIT)
    r.shutdown(wait=False)
    release.set()
    err = hub.wait_for("job.failed")[0].data["error"]
    r.shutdown(wait=True)
    assert err["code"] == "SUMMARY_INTERRUPTED" and err["message"] == "Tala closed first."


def test_queued_job_has_no_stage_or_tracks_until_it_runs(
    hub: RecordingHub, runner: JobRunner
) -> None:
    gate = threading.Event()
    runner.submit("transcribe", _blocked_on(gate))
    queued = runner.submit("transcribe", lambda ctx: None)
    hub.wait_for("job.progress", 3)  # first queued, second queued, first running
    assert queued.stage is None and queued.tracks is None
    gate.set()
    hub.wait_for("job.done", 2)
    stages = [e.data["stage"] for e in hub.events if e.name == "job.progress"]
    assert stages == [None, None, "loading_model", "loading_model"]


def test_submit_racing_shutdown_leaves_every_job_terminal() -> None:
    hub = EventHub()
    r = JobRunner(hub)
    accepted: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(5)

    def submitter() -> None:
        barrier.wait(WAIT)
        for _ in range(100):
            try:
                job = r.submit("summary", lambda ctx: "done")
            except RuntimeError:
                return
            with lock:
                accepted.append(job.id)

    threads = [threading.Thread(target=submitter) for _ in range(4)]
    for t in threads:
        t.start()
    barrier.wait(WAIT)
    r.shutdown(wait=True, timeout=WAIT)
    for t in threads:
        t.join(WAIT)
    states = {r.get(i).state for i in accepted}  # type: ignore[union-attr]
    assert states <= {"done", "failed"}, states


def test_shutdown_returns_after_timeout_when_a_job_never_finishes(
    hub: RecordingHub,
) -> None:
    r = JobRunner(hub)
    gate = threading.Event()
    seen_cancel: list[bool] = []
    started = threading.Event()

    def work(ctx: JobContext) -> None:
        started.set()
        gate.wait(WAIT)
        seen_cancel.append(ctx.cancelled)

    job = r.submit("transcribe", work)
    assert started.wait(WAIT)
    t0 = time.perf_counter()
    r.shutdown(wait=True, timeout=0.05)
    assert time.perf_counter() - t0 < 5
    stuck = r.get(job.id)
    assert stuck is not None and stuck.state == "running"  # a thread can't be killed
    gate.set()
    hub.wait_for("job.failed")
    assert seen_cancel == [True]


def test_base_exception_in_work_does_not_strand_later_jobs(
    hub: RecordingHub, runner: JobRunner
) -> None:
    def boom(ctx: JobContext) -> None:
        raise SystemExit(1)

    first = runner.submit("transcribe", boom)
    second_ran = threading.Event()
    runner.submit("transcribe", lambda ctx: second_ran.set())
    assert second_ran.wait(2), "second job never started: the worker thread is dead"
    stored = runner.get(first.id)
    assert stored is not None and stored.state == "failed" and stored.error is not None
    assert stored.error.code == "INTERNAL_ERROR" and stored.error.message == INTERNAL_MESSAGE


def test_job_error_with_bad_details_does_not_kill_the_worker(
    hub: RecordingHub, runner: JobRunner
) -> None:
    def bad(ctx: JobContext) -> None:
        raise JobError("X", "message", {1: "non-string key"})  # type: ignore[dict-item]

    first = runner.submit("transcribe", bad)
    second_ran = threading.Event()
    runner.submit("transcribe", lambda ctx: second_ran.set())
    assert second_ran.wait(2), "second job never started: the worker thread is dead"
    hub.wait_for("job.failed")
    stored = runner.get(first.id)
    assert stored is not None and stored.error is not None
    assert stored.error.code == "INTERNAL_ERROR"


def test_hook_that_raises_with_a_key_in_its_text_leaks_nothing(
    hub: RecordingHub, runner: JobRunner, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    def hook(job: Any, error: JobErrorInfo) -> None:
        raise RuntimeError(f"hook saw {FAKE_KEY}")

    job = runner.submit("summary", _raise(RuntimeError(f"401 {FAKE_KEY}")), on_failed=hook)
    hub.wait_for("job.failed")
    assert FAKE_KEY not in caplog.text
    assert FAKE_KEY not in json.dumps([e.data for e in hub.events])
    assert FAKE_KEY not in (runner.get(job.id) or job).model_dump_json()


def _raise(exc: BaseException) -> Callable[[JobContext], None]:
    def work(ctx: JobContext) -> None:
        raise exc

    return work


def test_exception_text_and_cause_chain_never_reach_logs_events_or_job(
    hub: RecordingHub, runner: JobRunner, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    def work(ctx: JobContext) -> None:
        try:
            raise ConnectionError(f"Authorization: Bearer {FAKE_KEY}")
        except ConnectionError as inner:
            raise RuntimeError(f"Claude call failed (x-api-key={FAKE_KEY})") from inner

    job = runner.submit("summary", work, meeting_id="m1")
    hub.wait_for("job.failed")
    stored = runner.get(job.id)
    assert stored is not None and stored.error is not None
    assert stored.error.code == "INTERNAL_ERROR" and stored.error.message == INTERNAL_MESSAGE
    blob = caplog.text + json.dumps([e.data for e in hub.events]) + stored.model_dump_json()
    assert FAKE_KEY not in blob
    assert all(r.exc_info is None for r in caplog.records)  # no traceback in the log


def test_failed_job_event_and_snapshot_agree(hub: RecordingHub, runner: JobRunner) -> None:
    job = runner.submit(
        "transcribe", _raise(JobError("WHISPER_OUT_OF_MEMORY", "Out of memory", {"track": "me"}))
    )
    event = hub.wait_for("job.failed")[0]
    stored = runner.get(job.id)
    assert stored is not None and stored.error is not None
    assert event.data["error"] == stored.error.model_dump()
    assert event.data["error"] == {
        "code": "WHISPER_OUT_OF_MEMORY",
        "message": "Out of memory",
        "details": {"track": "me"},
    }


# ================================================================ routes


def _client(app: Any, **kw: Any) -> TestClient:
    return TestClient(app, base_url=HOST, **kw)


def test_jobs_list_holds_only_active_jobs_in_submit_order(app_env: None) -> None:
    app = create_app()
    runner: JobRunner = app.state.jobs
    gate = threading.Event()
    started = threading.Event()

    def blocker(ctx: JobContext) -> None:
        started.set()
        gate.wait(WAIT)

    client = _client(app, headers=AUTH)
    try:
        finished = runner.submit("summary", lambda ctx: "done", meeting_id="m0")
        running = runner.submit("transcribe", blocker, meeting_id="m1")
        assert started.wait(WAIT)
        queued = runner.submit("transcribe", lambda ctx: None, meeting_id="m2")
        dl = runner.submit("model_download", blocker, whisper_model="small")
        items = client.get("/api/v1/jobs").json()["items"]
        by_id = {j["id"]: j for j in items}
        assert running.id in by_id and queued.id in by_id and dl.id in by_id
        assert by_id[running.id]["state"] == "running" and by_id[running.id]["started_at"]
        assert by_id[queued.id]["state"] == "queued" and by_id[queued.id]["started_at"] is None
        assert by_id[dl.id]["meeting_id"] is None and by_id[dl.id]["whisper_model"] == "small"
        order = [j["id"] for j in items]
        assert order.index(running.id) < order.index(queued.id)
        assert not any(j["state"] in ("done", "failed") for j in items)
        gate.set()
    finally:
        runner.shutdown(wait=True)
    assert client.get(f"/api/v1/jobs/{finished.id}").json()["state"] == "done"
    assert client.get("/api/v1/jobs").json() == {"items": []}


def test_failed_and_tracked_job_shapes_match_the_contract(
    app_env: None,
    hub: RecordingHub,
) -> None:
    app = create_app(hub=hub)
    runner: JobRunner = app.state.jobs
    client = _client(app, headers=AUTH)

    def work(ctx: JobContext) -> None:
        ctx.update(
            stage="transcribing",
            percent=80,
            message="Transcribing computer audio… 60%",
            tracks=[
                {"track": "me", "state": "done", "percent": 100, "words": 1812},
                {"track": "others", "state": "running", "percent": 60},
            ],
        )
        raise JobError("WHISPER_OUT_OF_MEMORY", "Out of memory", {"track": "others", "percent": 60})

    try:
        job = runner.submit("transcribe", work, meeting_id="mtg_1", whisper_model="small")
        hub.wait_for("job.failed")
    finally:
        runner.shutdown(wait=True)
    body = client.get(f"/api/v1/jobs/{job.id}").json()
    assert body["state"] == "failed" and body["stage"] == "transcribing" and body["percent"] == 80
    assert body["tracks"] == [
        {"track": "me", "state": "done", "percent": 100, "words": 1812},
        {"track": "others", "state": "running", "percent": 60, "words": None},
    ]
    assert body["error"] == {
        "code": "WHISPER_OUT_OF_MEMORY",
        "message": "Out of memory",
        "details": {"track": "others", "percent": 60},
    }
    assert body["finished_at"] and body["message"] == "Transcribing computer audio… 60%"
    for key in ("created_at", "started_at", "finished_at"):
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", body[key])


@pytest.mark.parametrize("job_id", ["x" * 5000, "job_%00", "job_é", "..%2f..%2fetc", "job_ 1"])
def test_odd_job_ids_are_404_not_500(app_env: None, job_id: str) -> None:
    r = _client(create_app(), headers=AUTH).get(f"/api/v1/jobs/{job_id}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_events_rejects_wrong_token_and_other_schemes(app_env: None) -> None:
    hub = EventHub()
    hub.close()  # a wrongly accepted request then ends at once instead of hanging
    client = _client(create_app(hub=hub))
    for headers in (
        {"Authorization": "Bearer " + "x" * 40},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": TOKEN},
        {"X-Tala-Token": TOKEN},
    ):
        r = client.get("/api/v1/events", headers=headers)
        assert r.status_code == 401, headers
        assert r.json()["error"]["code"] == "UNAUTHORIZED"
    assert client.get(f"/api/v1/jobs?token={TOKEN}").status_code == 401


def test_events_route_with_closed_hub_streams_headers_and_ends(app_env: None) -> None:
    hub = EventHub()
    hub.close()
    r = _client(create_app(hub=hub), headers=AUTH).get("/api/v1/events")
    assert r.status_code == 200 and r.text == ": connected\n\n"
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache"
    assert hub.subscriber_count == 0


def test_events_cors_allows_only_the_app_origin(app_env: None) -> None:
    hub = EventHub()
    hub.close()
    client = _client(create_app(hub=hub))
    ok = client.get("/api/v1/events", headers={**AUTH, "Origin": ORIGIN})
    assert ok.headers["access-control-allow-origin"] == ORIGIN
    other = client.get("/api/v1/events", headers={**AUTH, "Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in other.headers
    denied = client.get("/api/v1/events", headers={"Origin": ORIGIN})
    assert denied.status_code == 401 and denied.headers["access-control-allow-origin"] == ORIGIN
    pre = client.options(
        "/api/v1/events",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == ORIGIN
    assert "authorization" in pre.headers["access-control-allow-headers"].lower()
    bad_pre = client.options(
        "/api/v1/events",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in bad_pre.headers


def test_wrong_methods_on_events_and_jobs_use_the_error_shape(app_env: None) -> None:
    client = _client(create_app(), headers=AUTH)
    for method, path in (
        ("POST", "/api/v1/events"),
        ("DELETE", "/api/v1/jobs/job_x"),
        ("POST", "/api/v1/jobs"),
    ):
        r = client.request(method, path)
        assert r.status_code in (404, 405), (method, path)
        assert set(r.json()) == {"error"}, (method, path, r.text)


def test_lifespan_exit_with_a_running_job_cancels_it_and_does_not_wait(
    app_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tala.api.app.SHUTDOWN_TIMEOUT_S", 0.05)
    app = create_app()
    runner: JobRunner = app.state.jobs
    gate = threading.Event()
    started = threading.Event()
    finished = threading.Event()
    saw_cancel: list[bool] = []

    def work(ctx: JobContext) -> MeetingStatus:
        started.set()
        gate.wait(WAIT)
        saw_cancel.append(ctx.cancelled)
        finished.set()
        return "transcript_ready"

    with _client(app):
        runner.submit("transcribe", work, meeting_id="m1")
        queued = runner.submit("transcribe", lambda ctx: "done", meeting_id="m2")
        assert started.wait(WAIT)
    # exited the app with the job still running: shutdown waited only SHUTDOWN_TIMEOUT_S for it
    assert runner.stopping and not finished.is_set()
    abandoned = runner.get(queued.id)
    assert abandoned is not None and abandoned.state == "failed"
    gate.set()
    assert finished.wait(WAIT) and saw_cancel == [True]


def test_lifespan_exit_ends_open_event_streams(app_env: None) -> None:
    app = create_app(hub=EventHub(ping_interval=WAIT))
    hub: EventHub = app.state.hub

    async def main() -> list[str]:
        gen = hub.stream()
        await anext(gen)
        waiting = asyncio.create_task(anext(gen))
        await asyncio.sleep(0)
        hub.close()  # what the lifespan does on exit
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(waiting, WAIT)
        return []

    asyncio.run(main())
    assert hub.subscriber_count == 0


def test_job_failed_event_for_a_path_in_details_is_still_streamable(
    hub: RecordingHub,
    runner: JobRunner,
) -> None:
    # JobError details with a Path (easy to write in B13/B14) must not make job.failed unsendable.
    runner.submit(
        "transcribe",
        _raise(JobError("DISK_FULL", "Disk full", {"folder": Path("C:/Meeting Notes")})),
    )
    event = hub.wait_for("job.failed")[0]
    json.loads(Event(event.name, event.data).sse().split("data: ", 1)[1])


# ================================================================ real uvicorn: shutdown helper


def test_close_streams_and_stop_ends_an_open_stream_so_uvicorn_can_exit(
    app_env: None,
) -> None:
    app = create_app()
    hub: EventHub = app.state.hub
    runner: JobRunner = app.state.jobs
    # The bound, listening socket queues our request until the server accepts: no polling needed.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, lifespan="on"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]))
    thread.start()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT)
    try:
        conn.request("GET", "/api/v1/events", headers=AUTH)
        resp = conn.getresponse()
        assert resp.status == 200 and resp.readline() == b": connected\n"
        close_streams_and_stop(runner, hub, 1.0)
        assert resp.read() == b"\n"  # the stream ended (the rest of the connected frame)
        assert runner.stopping
    finally:
        conn.close()
        server.should_exit = True
        thread.join(WAIT)
        sock.close()
    assert not thread.is_alive()
