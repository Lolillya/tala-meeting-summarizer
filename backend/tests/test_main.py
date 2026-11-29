"""B18: `python -m tala`, logging and POST /shutdown. A real uvicorn runs only on a pre-bound
loopback socket and is stopped through the app; waits are bounded joins, never sleeps."""

import http.client
import io
import json
import logging
import logging.config
import re
import socket
import sys
import threading
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from tala import __main__ as tala_main
from tala import devices, logsetup
from tala.__main__ import build_server, main, watch_stdin
from tala.api.app import ROUTERS, create_app, shutdown_all
from tala.api.routes_shutdown import router as shutdown_router
from tala.events import EventHub
from tests.test_recording import (  # noqa: F401  (fixtures)
    Rig,
    registry,
    rig,
    threaded,
    wav_seconds,
)

TOKEN = "t" * 40
ORIGIN = "app://tala"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
API = "/api/v1"
WAIT = 20.0
START = {"title": "T", "attendees": "", "notes": "", "consent_confirmed": True}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)


# ---- the command line -----------------------------------------------------------------------


def fake_run(seen: dict[str, Any]) -> Any:
    def run(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        assert sockets
        seen.update(config=self.config, name=sockets[0].getsockname())

    return run


def test_serves_127_0_0_1_only_with_the_access_log_off_and_prints_the_port(
    env: None,
    restore_logging: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn.Server, "run", fake_run(seen))
    monkeypatch.setattr(tala_main, "watch_stdin", lambda *a: seen.update(watched=True))
    monkeypatch.setattr(logsetup, "log_config", lambda: None)
    assert main(["--port", "0"]) == 0
    host, port = seen["name"]
    assert host == "127.0.0.1" and port > 0
    assert seen["config"].host == "127.0.0.1" and seen["config"].access_log is False
    assert seen["config"].timeout_graceful_shutdown == 3
    assert capsys.readouterr().out.splitlines() == [f"TALA_PORT={port}"]
    assert seen["watched"]


def test_there_is_no_host_option_and_the_port_is_checked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    for bad in (
        ["--host", "0.0.0.0"],
        ["--ho", "0.0.0.0"],
        ["--port", "70000"],
        ["--port", "-1"],
        ["--port", "x"],
    ):
        with pytest.raises(SystemExit) as e:
            main(bad)
        assert e.value.code == 2
    assert "--host" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("token", "origin", "message"),
    [
        (None, ORIGIN, "TALA_SESSION_TOKEN is not set"),
        ("short", ORIGIN, "too short"),
        (TOKEN, None, "TALA_ALLOWED_ORIGIN is not set"),
        ("   ", ORIGIN, "TALA_SESSION_TOKEN"),
        (TOKEN, "*", "one origin"),
        (TOKEN, "null", "TALA_ALLOWED_ORIGIN"),
        (TOKEN, "NULL", "TALA_ALLOWED_ORIGIN"),
        (TOKEN, "app://tala/path", "TALA_ALLOWED_ORIGIN"),
        (TOKEN, "app://a,app://b", "TALA_ALLOWED_ORIGIN"),
    ],
)
def test_refuses_to_start_without_a_valid_token_or_origin(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    token: str | None,
    origin: str | None,
    message: str,
) -> None:
    for name, value in (("TALA_SESSION_TOKEN", token), ("TALA_ALLOWED_ORIGIN", origin)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setattr(uvicorn.Server, "run", lambda *a, **k: pytest.fail("must not serve"))
    assert main(["--port", "0"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("Tala can't start: ") and message in err
    assert err.count("\n") == 1 and "Traceback" not in err


def test_a_busy_port_is_a_plain_message(env: None, capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        assert main(["--port", str(taken.getsockname()[1])]) == 3
    err = capsys.readouterr().err
    assert "is not available" in err and "Traceback" not in err


@pytest.mark.skipif(sys.platform != "win32", reason="SO_EXCLUSIVEADDRUSE is Windows-only")
def test_the_port_cannot_be_taken_over_with_reuseaddr(
    env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def run(self: uvicorn.Server, sockets: list[socket.socket] | None = None) -> None:
        assert sockets
        thief = socket.socket()
        thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            with pytest.raises(OSError):
                thief.bind(sockets[0].getsockname())
        finally:
            thief.close()
        seen["ok"] = True

    monkeypatch.setattr(uvicorn.Server, "run", run)
    monkeypatch.setattr(tala_main, "watch_stdin", lambda *a: None)
    monkeypatch.setattr(logsetup, "log_config", lambda: None)
    assert main(["--port", "0"]) == 0 and seen["ok"]


def test_an_unwritable_data_folder_is_a_plain_message(
    env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom() -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(logsetup, "log_config", boom)
    monkeypatch.setattr(uvicorn.Server, "run", lambda *a, **k: pytest.fail("must not serve"))
    assert main(["--port", "0"]) == 3
    out = capsys.readouterr()
    assert out.err.startswith("Tala can't start: ") and "Traceback" not in out.err
    assert out.err.count("\n") == 1 and out.out == ""


def test_no_stdout_exits_3_with_one_line(
    env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    assert main(["--port", "0"]) == 3
    assert capsys.readouterr().err.count("\n") == 1


def test_no_stdin_only_logs_a_warning(
    env: None,
    restore_logging: None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(uvicorn.Server, "run", lambda *a, **k: None)
    monkeypatch.setattr(logsetup, "log_config", lambda: None)
    monkeypatch.setattr(sys, "stdin", None)
    with caplog.at_level(logging.WARNING):
        assert main(["--port", "0"]) == 0
    assert "won't notice" in caplog.text


def test_unhandled_exceptions_are_logged_as_their_type_only(
    restore_logging: None, caplog: pytest.LogCaptureFixture
) -> None:
    logsetup.install_excepthooks()
    err = ValueError("x-api-key: FAKEKEY")
    with caplog.at_level(logging.ERROR):
        sys.excepthook(ValueError, err, err.__traceback__)
        worker = threading.Thread(name="tala-x")
        threading.excepthook(threading.ExceptHookArgs((ValueError, err, None, worker)))
        threading.excepthook(threading.ExceptHookArgs((SystemExit, SystemExit(), None, worker)))
        sys.unraisablehook(types.SimpleNamespace(exc_type=ValueError, exc_value=err))  # type: ignore[arg-type]
    assert "unhandled ValueError in thread tala-x" in caplog.text
    assert "unraisable ValueError" in caplog.text and "SystemExit" not in caplog.text
    assert "FAKEKEY" not in caplog.text


def test_a_log_file_that_cannot_be_opened_is_a_plain_message(
    env: None, restore_logging: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (logsetup.log_file()).mkdir(
        parents=True
    )  # a folder where the file should be: real dictConfig fails
    assert main(["--port", "0"]) == 3
    out = capsys.readouterr()
    assert out.err.strip() == "Tala can't start: it can't write to its data folder."
    assert out.out == ""


def test_dev_factory_command_still_loads(env: None) -> None:
    config = uvicorn.Config(
        "tala.api.app:create_app", factory=True, host="127.0.0.1", log_config=None
    )
    config.load()
    assert config.loaded_app is not None


# ---- stdin ----------------------------------------------------------------------------------


@pytest.mark.parametrize("stream", [io.StringIO(""), io.StringIO("abc"), io.BytesIO(b"abc")])
def test_stdin_eof_runs_the_shutdown(stream: io.StringIO | io.BytesIO) -> None:
    done = threading.Event()
    watch_stdin(stream, done.set)
    assert done.wait(WAIT)


def test_stdin_watcher_survives_a_closed_stream_and_a_missing_one() -> None:
    closed = io.StringIO("abc")
    closed.close()
    done = threading.Event()
    watch_stdin(closed, done.set)
    assert done.wait(WAIT)
    watch_stdin(None, lambda: pytest.fail("no stdin means nothing to watch"))


# ---- POST /shutdown -------------------------------------------------------------------------


def test_shutdown_route_is_registered_and_needs_the_token(env: None) -> None:
    assert shutdown_router in ROUTERS
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.post(f"{API}/shutdown").status_code == 401
        assert c.post(f"{API}/shutdown", headers={"Authorization": "Bearer no"}).status_code == 401
        assert app.state.shutdown_thread is None
        r = c.post(f"{API}/shutdown", headers=AUTH)
        assert r.status_code == 202 and r.json() == {"stopping_recording": False}
        assert app.state.shutdown_thread is not None
        app.state.shutdown_thread.join(WAIT)
        assert c.post(f"{API}/shutdown", headers=AUTH).status_code == 202  # twice is fine


@pytest.fixture
def threaded_app(env: None, rig: Rig) -> Iterator[tuple[Any, Rig, threading.Event]]:  # noqa: F811
    app = create_app(hub=EventHub(), runner=rig.runner, recorder=threaded(rig))  # type: ignore[arg-type]
    exited = threading.Event()
    app.state.exit_server = exited.set
    yield app, rig, exited
    devices.release_recording()
    devices.stop_soundcheck("request")


def record(app: Any, rig: Rig) -> Path:  # noqa: F811
    started = app.state.recorder.start(**START)
    rig.feed("me", 101.0, 16000, amp=700)
    rig.feed("others", 101.0, 16000, amp=700)
    rig.clock.t = 103.0
    return rig.folder(started.meeting_id)


def test_shutdown_during_a_recording_closes_and_converts_both_files(
    threaded_app: tuple[Any, Rig, threading.Event],
) -> None:
    app, rg, exited = threaded_app
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as c:
        folder = record(app, rg)
        r = c.post(f"{API}/shutdown")
        assert r.status_code == 202 and r.json() == {"stopping_recording": True}
        app.state.shutdown_thread.join(WAIT)
    assert exited.is_set()
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]
    assert wav_seconds(folder / "mic.wav") > 0 and wav_seconds(folder / "computer.wav") > 0
    assert rg.pub.of("recording.stopped")[0]["reason"] == "shutdown"
    assert [c["kind"] for c in rg.runner.calls] == ["transcribe"] and rg.runner.shut_down
    assert not devices.recording_claimed()


def test_shutdown_with_a_stopped_runner_leaves_the_meeting_for_recovery(
    threaded_app: tuple[Any, Rig, threading.Event],
) -> None:
    app, rg, exited = threaded_app
    rg.runner.error = RuntimeError("runner is shut down")
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as c:
        folder = record(app, rg)
        assert c.post(f"{API}/shutdown").status_code == 202
        app.state.shutdown_thread.join(WAIT)
    assert exited.is_set() and rg.runner.calls == []
    assert wav_seconds(folder / "mic.wav") > 0 and wav_seconds(folder / "computer.wav") > 0


def test_shutdown_stops_the_sound_check(
    threaded_app: tuple[Any, Rig, threading.Event],
) -> None:
    app, rg, exited = threaded_app
    devices.start_soundcheck(app.state.hub.publish, run_thread=False)
    assert devices.soundcheck_active()
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as c:
        assert c.post(f"{API}/shutdown").status_code == 202
        app.state.shutdown_thread.join(WAIT)
    assert exited.is_set() and not devices.soundcheck_active()


# ---- a real uvicorn -------------------------------------------------------------------------


def serve(app: Any, log_config: dict[str, Any] | None = None) -> tuple[uvicorn.Server, Any, int]:
    """Bound and listening before the thread starts: a request queues until the server accepts."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    server = build_server(app, log_config)
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]))
    thread.start()
    return server, (thread, sock), sock.getsockname()[1]


def finish(server: uvicorn.Server, handle: Any) -> None:
    thread, sock = handle
    server.should_exit = True
    thread.join(WAIT)
    sock.close()
    assert not thread.is_alive()


def test_shutdown_ends_an_open_event_stream_and_the_server_exits(env: None) -> None:
    app = create_app()
    server, handle, port = serve(app)
    try:
        stream = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT)
        stream.request("GET", f"{API}/events", headers=AUTH)
        resp = stream.getresponse()
        assert resp.status == 200 and resp.readline().startswith(b": connected")
        other = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT)
        other.request("POST", f"{API}/shutdown", headers=AUTH)
        assert other.getresponse().status == 202
        resp.read()  # the hub closed, so the stream ends
        thread = handle[0]
        thread.join(WAIT)  # uvicorn exits by itself: nothing here sets should_exit
        assert not thread.is_alive() and server.should_exit
        stream.close()
        other.close()
    finally:
        finish(server, handle)


def test_the_log_file_has_request_lines_without_secrets(env: None, restore_logging: None) -> None:
    app = create_app()

    @app.get(f"{API}/_boom")
    def boom() -> None:
        try:
            raise ValueError("headers x-api-key: FAKEKEY")
        except ValueError as e:
            raise RuntimeError("wrapped") from e

    config = logsetup.log_config()
    path = logsetup.log_file()
    assert path == Path(config["handlers"]["file"]["filename"])
    assert path.parent.name == "logs" and path.name == "tala.log"
    server, handle, port = serve(app, config)
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=WAIT)
        for target, headers in (
            (f"{API}/health?token=SECRETQ", {}),
            (f"{API}/_boom?token=SECRETQ", AUTH),
        ):
            c.request("GET", target, headers=headers)
            c.getresponse().read()
        c.close()
    finally:
        finish(server, handle)
    text = path.read_text(encoding="utf-8")
    assert "GET /api/v1/health -> 200" in text and "GET /api/v1/_boom -> 500" in text
    assert re.search(r"unexpected RuntimeError in request \w+", text)
    for forbidden in ("SECRETQ", "FAKEKEY", "x-api-key", "Traceback", TOKEN):
        assert forbidden not in text


def test_formatter_never_writes_a_traceback() -> None:
    try:
        try:
            raise ValueError("x-api-key: FAKEKEY")
        except ValueError as e:
            raise RuntimeError("wrapped") from e
    except RuntimeError:
        record = logging.LogRecord("t", logging.ERROR, "f", 1, "failed", None, sys.exc_info())
        record.stack_info = "stack FAKEKEY"
    out = logsetup.SafeFormatter(logsetup.FORMAT).format(record)
    assert "[RuntimeError: traceback not logged]" in out and "stack" not in out
    assert "FAKEKEY" not in out and "Traceback" not in out


def test_log_config_names_the_rotating_utf8_file_and_stderr() -> None:
    cfg = logsetup.log_config()
    handler = cfg["handlers"]["file"]
    assert handler["class"] == "logging.handlers.RotatingFileHandler"
    assert handler["encoding"] == "utf-8" and handler["maxBytes"] > 0
    assert cfg["handlers"]["stderr"]["stream"] == "ext://sys.stderr"
    assert json.dumps(cfg)  # plain data, so uvicorn can apply it


def test_formatter_ignores_a_cached_traceback_and_keeps_the_record_unchanged() -> None:
    try:
        raise ValueError("FAKEKEY")
    except ValueError:
        record = logging.LogRecord("t", logging.ERROR, "f", 1, "failed", None, sys.exc_info())
    record.exc_text = "Traceback (most recent call last): FAKEKEY"
    out = logsetup.SafeFormatter(logsetup.FORMAT).format(record)
    assert "FAKEKEY" not in out and "[ValueError: traceback not logged]" in out
    assert record.exc_text == "Traceback (most recent call last): FAKEKEY"


def test_formatter_survives_an_empty_exc_info() -> None:
    empty: Any = (None, None, None)
    record = logging.LogRecord("t", logging.ERROR, "f", 1, "failed", None, empty)
    out = logsetup.SafeFormatter(logsetup.FORMAT).format(record)
    assert "failed" in out and "traceback not logged" in out


# ---- one shutdown deadline ------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_shutdown_all_shares_one_budget_between_recorder_and_workers() -> None:
    clock = Clock()
    seen: dict[str, float] = {}

    class Rec:
        def shutdown(self, timeout: float) -> None:
            seen["recorder"] = timeout
            clock.t += timeout  # the recorder uses all it is given

    class Hub:
        def close(self) -> None: ...

    class Runner:
        def shutdown(self, wait: bool = True, timeout: float = 0) -> None:
            seen["runner"] = timeout

    shutdown_all(Rec(), Runner(), Hub(), clock=clock)  # type: ignore[arg-type]
    assert seen == {"recorder": 20.0, "runner": 2.0}  # 22 s, plus 3 s for uvicorn: under 30 s


def test_runner_shutdown_gives_all_workers_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    from tala import jobs

    clock = Clock()
    waited: list[float] = []
    monkeypatch.setattr(jobs.time, "monotonic", clock)

    class Worker:
        def join(self, timeout: float) -> None:
            waited.append(timeout)
            clock.t += timeout  # a worker that never finishes

    runner = jobs.JobRunner(EventHub())
    runner._threads = {k: Worker() for k in ("a", "b", "c")}  # type: ignore[misc]
    runner.shutdown(wait=True, timeout=5.0)
    assert waited == [5.0, 0.0, 0.0]


def test_the_lifespan_does_not_repeat_a_shutdown_that_already_ran(env: None) -> None:
    app = create_app()
    calls: list[str] = []
    app.state.recorder.shutdown = lambda *a, **k: calls.append("recorder")
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as c:
        assert c.post(f"{API}/shutdown").status_code == 202
        app.state.shutdown_thread.join(WAIT)
        assert calls == ["recorder"]
    assert calls == ["recorder"]


# ---- the log file: rotation, UTF-8, no tracebacks ----------------------------------------


API_KEY = "sk-test-PROBE-KEY-0123456789"


def test_the_log_rotates_at_1_mb_and_keeps_three_old_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    monkeypatch.setenv("TALA_DATA_DIR", str(tmp_path / "rot Ünï"))
    logging.config.dictConfig(logsetup.log_config())
    log = logging.getLogger("tala.probe")
    line = "x" * 1000 + " é日本"
    for _ in range(5200):  # ~5.5 MB
        log.info(line)
    folder = logsetup.log_file().parent
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["tala.log", "tala.log.1", "tala.log.2", "tala.log.3"], names
    for p in folder.iterdir():
        assert p.stat().st_size <= logsetup.MAX_BYTES + 2000
        assert "é日本" in p.read_text("utf-8")


def test_an_exception_with_a_secret_in_its_cause_is_logged_as_its_type_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    monkeypatch.setenv("TALA_DATA_DIR", str(tmp_path))
    logging.config.dictConfig(logsetup.log_config())
    try:
        try:
            raise ValueError(f"headers: x-api-key: {API_KEY}")
        except ValueError as cause:
            raise RuntimeError("wrapped") from cause
    except RuntimeError:
        logging.getLogger("tala.probe").exception("boom", stack_info=True)
    text = logsetup.log_file().read_text("utf-8")
    assert "boom" in text and "RuntimeError" in text
    assert API_KEY not in text and "Traceback" not in text and 'File "' not in text


def test_the_lifespan_waits_for_a_shutdown_that_is_still_running(env: None) -> None:
    app = create_app()
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow_shutdown(*a: Any, **k: Any) -> None:
        started.set()
        release.wait(WAIT)
        finished.set()

    app.state.recorder.shutdown = slow_shutdown
    exited = threading.Event()

    def run() -> None:
        with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as c:
            c.post(f"{API}/shutdown")
            assert started.wait(WAIT)
        exited.set()  # the lifespan has ended

    t = threading.Thread(target=run)
    t.start()
    assert started.wait(WAIT)
    assert not exited.wait(0.2) and not finished.is_set()  # uvicorn leaving must not cut it short
    release.set()
    t.join(WAIT)
    assert finished.is_set() and exited.is_set()
