"""B9: event hub, SSE route and job runner. No sleeps: threads are gated with threading.Event and
completion is awaited on a Condition (with a timeout so a bug fails instead of hanging)."""

import asyncio
import json
import logging
import re
import threading
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala.api.app import create_app
from tala.events import Event, EventHub, Subscription, SubscriptionClosed
from tala.jobs import (
    INTERNAL_MESSAGE,
    Job,
    JobContext,
    JobError,
    JobErrorInfo,
    JobRunner,
)
from tala.storage import MeetingStatus

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
WAIT = 10.0


class RecordingHub(EventHub):
    """Keeps every published event and lets a test wait for one without sleeping."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.events: list[Event] = []
        self.cond = threading.Condition()

    def publish(self, name: str, data: dict[str, Any]) -> None:
        with self.cond:
            self.events.append(Event(name, data))
            self.cond.notify_all()
        super().publish(name, data)

    def wait_for(self, name: str, count: int = 1) -> list[Event]:
        def seen() -> bool:
            return sum(e.name == name for e in self.events) >= count

        with self.cond:
            assert self.cond.wait_for(seen, WAIT), f"no {name} event"
            return [e for e in self.events if e.name == name]

    def names(self) -> list[str]:
        with self.cond:
            return [e.name for e in self.events]


@pytest.fixture
def hub() -> RecordingHub:
    return RecordingHub()


@pytest.fixture
def runner(hub: RecordingHub) -> Any:
    r = JobRunner(hub)
    yield r
    r.shutdown(wait=True)


# ---------------------------------------------------------------- events


def test_published_events_reach_subscriber_in_order() -> None:
    hub = EventHub()
    sub = hub.subscribe()
    for i in range(5):
        hub.publish("meeting.updated", {"n": i})

    async def read() -> list[int]:
        return [(await sub.get(1)).data["n"] for _ in range(5)]  # type: ignore[union-attr]

    assert asyncio.run(read()) == [0, 1, 2, 3, 4]


def test_each_subscriber_gets_every_event_and_unsubscribed_gets_none() -> None:
    hub = EventHub()
    a, b = hub.subscribe(), hub.subscribe()
    hub.unsubscribe(b)
    hub.publish("meeting.deleted", {"meeting_id": "m"})
    assert len(a._q) == 1 and len(b._q) == 0  # noqa: SLF001
    assert hub.subscriber_count == 1


def test_publish_from_worker_thread_wakes_async_consumer() -> None:
    hub = EventHub()

    async def main() -> Event | None:
        sub = hub.subscribe()
        waiting = asyncio.create_task(sub.get(WAIT))
        await asyncio.sleep(0)  # let the consumer start waiting
        t = threading.Thread(target=hub.publish, args=("meeting.updated", {"x": 1}))
        t.start()
        got = await waiting
        t.join()
        return got

    got = asyncio.run(main())
    assert got is not None and got.data == {"x": 1}


def test_slow_subscriber_never_blocks_publishers() -> None:
    hub = EventHub(queue_maxsize=10)
    sub = hub.subscribe()  # never read
    for i in range(1000):
        hub.publish("audio.levels", {"i": i})
    assert len(sub._q) == 10  # noqa: SLF001
    assert sub.dropped == 990
    assert sub._q[-1].data == {"i": 999}  # noqa: SLF001  newest kept, oldest dropped


def test_overflow_drops_levels_then_progress_but_never_done_or_failed() -> None:
    sub = Subscription(maxsize=4)
    sub.put(Event("job.done", {"n": 0}))
    sub.put(Event("job.failed", {"n": 1}))
    sub.put(Event("job.progress", {"n": 2}))
    sub.put(Event("audio.levels", {"n": 3}))
    sub.put(Event("meeting.updated", {"n": 4}))  # over: oldest audio.levels goes
    assert [e.name for e in sub._q] == ["job.done", "job.failed", "job.progress", "meeting.updated"]  # noqa: SLF001
    sub.put(Event("meeting.deleted", {"n": 5}))  # over: no levels left, oldest job.progress goes
    assert "job.progress" not in [e.name for e in sub._q]  # noqa: SLF001
    for i in range(20):  # a flood of done/failed is kept even past the bound
        sub.put(Event("job.done", {"n": 10 + i}))
    names = [e.name for e in sub._q]  # noqa: SLF001
    assert names.count("job.done") == 21 and names.count("job.failed") == 1
    assert "meeting.updated" not in names and "meeting.deleted" not in names


def test_ping_when_idle_and_interval_injectable() -> None:
    async def main() -> list[str]:
        gen = EventHub(ping_interval=0).stream()
        out = [await anext(gen) for _ in range(3)]
        await gen.aclose()
        return out

    assert asyncio.run(main()) == [
        ": connected\n\n",
        "event: ping\ndata: {}\n\n",
        "event: ping\ndata: {}\n\n",
    ]


def test_default_ping_interval_is_15_seconds() -> None:
    assert EventHub().ping_interval == 15


def test_stream_formats_sse_and_cleans_up_on_close() -> None:
    hub = EventHub(ping_interval=WAIT)

    async def main() -> str:
        gen = hub.stream()
        await anext(gen)
        assert hub.subscriber_count == 1
        hub.publish("meeting.updated", {"meeting_id": "mtg_1", "status": "done", "t": "é"})
        frame = await anext(gen)
        await gen.aclose()
        return frame

    frame = asyncio.run(main())
    assert (
        frame
        == 'event: meeting.updated\ndata: {"meeting_id": "mtg_1", "status": "done", "t": "é"}\n\n'
    )
    assert hub.subscriber_count == 0


def test_close_ends_stream_after_queued_events_are_read() -> None:
    hub = EventHub(ping_interval=WAIT)

    async def main() -> list[str]:
        gen = hub.stream()
        await anext(gen)
        hub.publish("job.done", {"job_id": "j"})
        hub.close()
        return [frame async for frame in gen]

    frames = asyncio.run(main())
    assert len(frames) == 1 and frames[0].startswith("event: job.done")
    assert hub.subscriber_count == 0


def test_subscribe_after_close_ends_at_once() -> None:
    hub = EventHub()
    hub.close()

    async def main() -> None:
        with pytest.raises(SubscriptionClosed):
            await hub.subscribe().get(1)

    asyncio.run(main())


# ---------------------------------------------------------------- jobs


def _blocked_on(gate: threading.Event) -> Callable[[JobContext], None]:
    def work(ctx: JobContext) -> None:
        gate.wait(WAIT)

    return work


def test_job_runs_and_publishes_progress_then_done(hub: RecordingHub, runner: JobRunner) -> None:
    def work(ctx: JobContext) -> MeetingStatus:
        ctx.update(stage="transcribing", percent=40, message="Transcribing…")
        return "transcript_ready"

    job = runner.submit("transcribe", work, meeting_id="mtg_1", whisper_model="small")
    assert re.fullmatch(r"job_[0-9a-f]{32}", job.id)
    assert job.state == "queued"
    done = hub.wait_for("job.done")[0]
    assert done.data == {
        "job_id": job.id,
        "kind": "transcribe",
        "meeting_id": "mtg_1",
        "status": "transcript_ready",
    }
    final = runner.get(job.id)
    assert final is not None and final.state == "done" and final.percent == 100
    assert final.started_at and final.finished_at and final.error is None
    progress = [e.data for e in hub.events if e.name == "job.progress"]
    assert [p["state"] for p in progress] == ["queued", "running", "running"]
    assert progress[-1]["percent"] == 40 and progress[-1]["stage"] == "transcribing"


def test_unchanged_update_publishes_nothing(hub: RecordingHub, runner: JobRunner) -> None:
    def work(ctx: JobContext) -> None:
        ctx.update(percent=10)
        ctx.update(percent=10)

    runner.submit("model_download", work, whisper_model="base")
    hub.wait_for("job.done")
    assert [e.data["percent"] for e in hub.events if e.name == "job.progress"] == [0, 0, 10]


def test_summary_job_has_null_percent_and_job_done_status_null_for_download(
    hub: RecordingHub, runner: JobRunner
) -> None:
    s = runner.submit("summary", lambda ctx: "done", meeting_id="m")
    assert s.percent is None and s.stage is None and s.tracks is None  # queued: no stage yet
    d = runner.submit("model_download", lambda ctx: None, whisper_model="base")
    hub.wait_for("job.done", 2)
    assert runner.get(d.id).percent == 100  # type: ignore[union-attr]
    assert runner.get(s.id).percent is None  # type: ignore[union-attr]
    assert runner.get(s.id).stage == "writing_summary"  # type: ignore[union-attr]
    assert runner.get(d.id).stage == "downloading_model"  # type: ignore[union-attr]
    status = {e.data["kind"]: e.data["status"] for e in hub.events if e.name == "job.done"}
    assert status == {"summary": "done", "model_download": None}


def test_update_rejects_unknown_fields_and_bad_values(hub: RecordingHub, runner: JobRunner) -> None:
    errors: list[type[Exception]] = []

    def work(ctx: JobContext) -> None:
        for bad in ({"state": "done"}, {"stage": "nonsense"}):
            try:
                ctx.update(**bad)
            except Exception as e:
                errors.append(type(e))
        ctx.update(
            tracks=[{"track": "me", "state": "running", "percent": 5, "words": None}], percent=3
        )

    runner.submit("transcribe", work, meeting_id="m")
    hub.wait_for("job.done")
    assert errors[0] is TypeError and len(errors) == 2
    tracks = [e.data["tracks"] for e in hub.events if e.name == "job.progress"][-1]
    assert tracks == [{"track": "me", "state": "running", "percent": 5, "words": None}]


def test_two_transcribe_jobs_run_one_after_the_other(hub: RecordingHub, runner: JobRunner) -> None:
    gate = threading.Event()
    order: list[str] = []

    def first(ctx: JobContext) -> None:
        order.append("first start")
        assert gate.wait(WAIT)
        order.append("first end")

    def second(ctx: JobContext) -> None:
        order.append("second start")

    a = runner.submit("transcribe", first, meeting_id="a")
    b = runner.submit("transcribe", second, meeting_id="b")
    hub.wait_for("job.progress", 3)  # a queued, b queued, a running
    snapshot = runner.get(b.id)
    assert snapshot is not None and snapshot.state == "queued"
    assert [j.id for j in runner.list_active()] == [a.id, b.id]
    gate.set()
    hub.wait_for("job.done", 2)
    assert order == ["first start", "first end", "second start"]


def test_summary_does_not_wait_behind_a_running_transcription(
    hub: RecordingHub, runner: JobRunner
) -> None:
    gate = threading.Event()
    t = runner.submit("transcribe", _blocked_on(gate), meeting_id="a")
    s = runner.submit("summary", lambda ctx: "done", meeting_id="b")
    hub.wait_for("job.done")  # the summary finishes while the transcription is still blocked
    got_t, got_s = runner.get(t.id), runner.get(s.id)
    assert got_s is not None and got_s.state == "done"
    assert got_t is not None and got_t.state in ("queued", "running")
    assert [j.id for j in runner.list_active()] == [t.id]
    gate.set()
    hub.wait_for("job.done", 2)


def test_failing_job_ends_failed_with_plain_message_and_logs_type_only(
    hub: RecordingHub, runner: JobRunner, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "sk-ant-SECRET-IN-EXCEPTION"

    def boom(ctx: JobContext) -> None:
        raise RuntimeError(f"401 for x-api-key {secret}")

    caplog.set_level(logging.DEBUG)
    job = runner.submit("summary", boom, meeting_id="m")
    failed = hub.wait_for("job.failed")[0]
    assert failed.data == {
        "job_id": job.id,
        "kind": "summary",
        "meeting_id": "m",
        "error": {"code": "INTERNAL_ERROR", "message": INTERNAL_MESSAGE, "details": {}},
    }
    got = runner.get(job.id)
    assert got is not None and got.state == "failed" and got.error is not None
    assert got.error.message == INTERNAL_MESSAGE and got.finished_at
    assert "RuntimeError" in caplog.text
    assert secret not in caplog.text and secret not in json.dumps(failed.data)
    assert "Traceback" not in caplog.text
    assert runner.list_active() == []


def test_job_error_message_and_details_pass_through_and_hook_runs_first(
    hub: RecordingHub, runner: JobRunner
) -> None:
    hook_saw: list[tuple[str, list[str]]] = []

    def work(ctx: JobContext) -> None:
        raise JobError(
            "CLAUDE_TIMEOUT", "Claude didn't answer within 3 minutes.", {"timeout_s": 180}
        )

    def on_failed(job: Job, error: JobErrorInfo) -> None:
        hook_saw.append((error.code, hub.names()))

    runner.submit("summary", work, meeting_id="m", on_failed=on_failed)
    failed = hub.wait_for("job.failed")[0]
    assert failed.data["error"] == {
        "code": "CLAUDE_TIMEOUT",
        "message": "Claude didn't answer within 3 minutes.",
        "details": {"timeout_s": 180},
    }
    assert hook_saw == [("CLAUDE_TIMEOUT", ["job.progress", "job.progress"])]  # before job.failed


def test_raising_hook_is_ignored_and_worker_keeps_going(
    hub: RecordingHub, runner: JobRunner, caplog: pytest.LogCaptureFixture
) -> None:
    def bad(ctx: JobContext) -> None:
        raise JobError("NO_SPEECH", "No speech found.")

    def hook(job: Job, error: JobErrorInfo) -> None:
        raise ValueError("hook secret")

    runner.submit("transcribe", bad, on_failed=hook)
    runner.submit("transcribe", lambda ctx: "transcript_ready")
    hub.wait_for("job.done")
    hub.wait_for("job.failed")
    assert "ValueError" in caplog.text and "hook secret" not in caplog.text


def test_get_unknown_job_is_none(runner: JobRunner) -> None:
    assert runner.get("job_nope") is None


def test_shutdown_abandons_queued_cancels_running_and_refuses_new_jobs(
    hub: RecordingHub,
) -> None:
    runner = JobRunner(hub)
    started, release = threading.Event(), threading.Event()
    seen: list[bool] = []

    def long(ctx: JobContext) -> None:
        started.set()
        assert release.wait(WAIT)
        seen.append(ctx.cancelled)

    running = runner.submit("transcribe", long, meeting_id="a")
    queued = runner.submit("transcribe", lambda ctx: "done", meeting_id="b")
    assert started.wait(WAIT)
    before = hub.names().count("job.failed")
    runner.shutdown(wait=False)  # stop first, then let the running job finish
    release.set()
    hub.wait_for("job.failed")
    runner.shutdown(wait=True)
    assert seen == [True]
    q = runner.get(queued.id)
    assert q is not None and q.state == "failed" and q.error is not None
    assert q.error.code == "INTERNAL_ERROR"
    assert hub.names().count("job.failed") == before + 1  # only the running job; abandoned: none
    r = runner.get(running.id)  # returned normally after a cancel: failed as interrupted
    assert r is not None and r.state == "failed" and r.error is not None
    assert r.error.code == "TRANSCRIPTION_INTERRUPTED"
    with pytest.raises(RuntimeError):
        runner.submit("summary", lambda ctx: None)


# ---------------------------------------------------------------- API


@pytest.fixture
def app_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")


JOB_KEYS = {
    "id", "kind", "meeting_id", "state", "stage", "percent", "tracks", "whisper_model",
    "message", "error", "created_at", "started_at", "finished_at",
}  # fmt: skip


def test_jobs_routes_match_contract(app_env: None, hub: RecordingHub) -> None:
    app = create_app(hub=hub)
    runner: JobRunner = app.state.jobs
    gate = threading.Event()
    client = TestClient(app, base_url="http://127.0.0.1", headers=AUTH)
    try:
        done = runner.submit("summary", lambda ctx: "done", meeting_id="m1")
        running = runner.submit("transcribe", _blocked_on(gate), meeting_id="m2")
        queued = runner.submit(
            "transcribe", lambda ctx: None, meeting_id="m3", whisper_model="small"
        )

        one = client.get(f"/api/v1/jobs/{queued.id}").json()
        assert set(one) == JOB_KEYS
        assert one["kind"] == "transcribe" and one["whisper_model"] == "small"
        assert one["error"] is None and one["finished_at"] is None
        assert one["state"] == "queued" and one["stage"] is None and one["tracks"] is None
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", one["created_at"])

        ids = [j["id"] for j in client.get("/api/v1/jobs").json()["items"]]
        assert ids[-2:] == [running.id, queued.id]
        assert client.get("/api/v1/jobs").json().keys() == {"items"}

        gate.set()
        hub.wait_for("job.done", 3)  # let every job finish before shutdown cancels them
    finally:
        runner.shutdown(wait=True)

    finished = client.get(f"/api/v1/jobs/{done.id}").json()  # finished jobs stay readable
    assert finished["state"] == "done" and finished["percent"] is None


def test_unknown_job_is_404_in_the_error_shape(app_env: None) -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1", headers=AUTH)
    r = client.get("/api/v1/jobs/job_missing")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_events_and_jobs_need_the_token(app_env: None) -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")
    for path in ("/api/v1/jobs", "/api/v1/jobs/job_x", "/api/v1/events"):
        r = client.get(path)
        assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    assert client.get("/api/v1/events?token=" + TOKEN).status_code == 401  # query token: audio only


def test_apps_do_not_share_hub_or_runner(app_env: None) -> None:
    a, b = create_app(), create_app()
    assert a.state.hub is not b.state.hub and a.state.jobs is not b.state.jobs


def test_injected_hub_and_runner_are_used(app_env: None, hub: RecordingHub) -> None:
    runner = JobRunner(hub)
    app = create_app(hub=hub, runner=runner)
    assert app.state.hub is hub and app.state.jobs is runner


def test_lifespan_exit_closes_hub_and_stops_runner(app_env: None) -> None:
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1"):
        pass
    assert app.state.jobs.stopping
    with pytest.raises(RuntimeError):
        app.state.jobs.submit("summary", lambda ctx: None)


async def _drive_sse(
    app: Any, hub: EventHub, step: Callable[[Callable[[], Any], list[str]], Any]
) -> tuple[dict[str, Any], list[str]]:
    """Run GET /events through the real ASGI stack. `step(next_chunk, chunks)` drives the test."""
    sent: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    disconnect = asyncio.Event()

    async def receive() -> dict[str, Any]:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": "/api/v1/events", "raw_path": b"/api/v1/events",
        "query_string": b"", "root_path": "", "server": ("127.0.0.1", 80),
        "client": ("127.0.0.1", 5000),
        "headers": [(b"host", b"127.0.0.1"), (b"authorization", AUTH["Authorization"].encode())],
    }  # fmt: skip
    task = asyncio.create_task(app(scope, receive, sent.put))
    start = await asyncio.wait_for(sent.get(), WAIT)

    async def chunk() -> str:
        msg = await asyncio.wait_for(sent.get(), WAIT)
        return msg["body"].decode()

    chunks = [await chunk()]  # ": connected"
    await step(chunk, chunks)
    disconnect.set()
    await asyncio.wait_for(task, WAIT)
    return start, chunks


def test_events_route_streams_sse_with_headers_and_cleans_up_on_disconnect(app_env: None) -> None:
    app = create_app(hub=EventHub(ping_interval=WAIT))
    hub: EventHub = app.state.hub

    async def step(chunk: Callable[[], Any], chunks: list[str]) -> None:
        assert hub.subscriber_count == 1
        hub.publish("recording.stopping", {"meeting_id": "mtg_1", "reason": "user"})
        chunks.append(await chunk())

    start, chunks = asyncio.run(_drive_sse(app, hub, step))
    headers = {k.decode(): v.decode() for k, v in start["headers"]}
    assert start["status"] == 200
    assert headers["content-type"].startswith("text/event-stream")
    assert headers["cache-control"] == "no-cache"
    assert chunks[0] == ": connected\n\n"
    assert (
        chunks[1]
        == 'event: recording.stopping\ndata: {"meeting_id": "mtg_1", "reason": "user"}\n\n'
    )
    assert hub.subscriber_count == 0
