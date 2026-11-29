"""B18 QA probes: REAL `python -m tala` subprocesses (start, stop, logging, bad environment).

Every process gets its own TALA_DATA_DIR under tmp_path, a piped stdin and hard timeouts; the
fixture kills anything still alive. Skipped when the venv python is missing. Recording-while-
shutting-down stays in-process (test_main.py): a subprocess can't have fake audio.
"""

import http.client
import json
import logging
import logging.config
import os
import queue
import re
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tala import logsetup

BACKEND = Path(__file__).resolve().parent.parent
PYTHON = BACKEND / ".venv" / "Scripts" / "python.exe"
TOKEN = "k" * 8 + "SeCrEtToKeN" + "z" * 24  # 43 chars, recognisable in a log
ORIGIN = "http://127.0.0.1:5173"
API_KEY = "sk-test-PROBE-KEY-0123456789"
API = "/api/v1"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
START_S = 60.0  # cold imports on a busy machine
EXIT_S = 10.0

pytestmark = pytest.mark.skipif(not PYTHON.exists(), reason="backend venv python not found")


class Proc:
    def __init__(self, popen: subprocess.Popen[bytes], err_path: Path) -> None:
        self.p = popen
        self.err_path = err_path
        self.lines: queue.Queue[str] = queue.Queue()
        self.stdout: list[str] = []
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        assert self.p.stdout is not None
        for raw in self.p.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            self.stdout.append(line)
            self.lines.put(line)

    @property
    def port(self) -> int:
        line = self.lines.get(timeout=START_S)
        m = re.fullmatch(r"TALA_PORT=(\d+)", line)
        assert m, f"first stdout line was {line!r}"
        return int(m.group(1))

    def stderr(self) -> str:
        return self.err_path.read_text("utf-8", "replace") if self.err_path.exists() else ""

    def wait(self, timeout: float = EXIT_S) -> int:
        code = self.p.wait(timeout)
        if self.p.stdout:
            self.p.stdout.close()
        return code

    def request(
        self, method: str, path: str, headers: dict[str, str] | None = None, timeout: float = 15.0
    ) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port_cached, timeout=timeout)
        try:
            conn.request(method, path, headers=headers or {})
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    port_cached = 0


Spawn = Callable[..., Proc]


@pytest.fixture
def spawn(tmp_path: Path) -> Iterator[Spawn]:
    procs: list[Proc] = []

    def make(
        *args: str,
        env: dict[str, str | None] | None = None,
        data: Path | None = None,
        stdin: int = subprocess.PIPE,
        flags: int = 0,
        good_env: bool = True,
    ) -> Proc:
        e = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        e["TALA_DATA_DIR"] = str(data or tmp_path / "data")
        if good_env:
            e["TALA_SESSION_TOKEN"], e["TALA_ALLOWED_ORIGIN"] = TOKEN, ORIGIN
        for k, v in (env or {}).items():
            if v is None:
                e.pop(k, None)
            else:
                e[k] = v
        err = tmp_path / f"stderr{len(procs)}.txt"
        popen = subprocess.Popen(
            [str(PYTHON), "-m", "tala", *args],
            cwd=BACKEND,
            env=e,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=err.open("wb"),
            creationflags=flags,
        )
        procs.append(Proc(popen, err))
        return procs[-1]

    yield make
    for pr in procs:
        kill_tree(pr.p.pid)  # also reaps the real interpreter behind the venv launcher
        pr.p.wait(10)
        if pr.p.stdout:
            pr.p.stdout.close()
        if pr.p.stdin:
            pr.p.stdin.close()


def running(spawn: Spawn, *args: str, **kw: Any) -> Proc:
    pr = spawn("--port", "0", *args, **kw)
    pr.port_cached = pr.port
    return pr


def lan_ip() -> str | None:
    """Outbound IPv4, found by a child (a UDP connect sends no packet)."""
    code = (
        "import socket;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);"
        "s.connect(('203.0.113.1',9));print(s.getsockname()[0])"
    )
    try:
        out = subprocess.run(  # noqa: S603
            [str(PYTHON), "-I", "-c", code], capture_output=True, text=True, timeout=15
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out if out and not out.startswith("127.") else None


def listeners(port: int) -> list[str]:
    """Local addresses listening on `port`. The venv python.exe is a launcher that starts the real
    interpreter as a child, so the server's pid is not Popen's: look it up by port."""
    out = subprocess.run(  # noqa: S603
        ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=30
    ).stdout
    rows = [ln.split() for ln in out.splitlines() if "LISTENING" in ln]
    return [r[1] for r in rows if r[1].rsplit(":", 1)[-1] == str(port)]


def kill_tree(pid: int) -> None:
    """TerminateProcess on the launcher and its child (what Electron's kill does to the exe)."""
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=30)  # noqa: S603, S607


# ---- lifecycle, binding, auth and the log of one real run -----------------------------------


def test_real_run_binds_loopback_only_guards_the_token_logs_safely_and_exits_on_shutdown(
    spawn: Spawn, tmp_path: Path
) -> None:
    data = tmp_path / "Tala Dätä ñ 日本 data"  # spaces and non-ASCII
    pr = running(spawn, data=data, env={"ANTHROPIC_API_KEY": API_KEY})
    assert pr.request("GET", f"{API}/health")[0] == 200
    # the socket is on 127.0.0.1 and nowhere else
    addrs = listeners(pr.port_cached)
    assert addrs == [f"127.0.0.1:{pr.port_cached}"], addrs
    ip = lan_ip()
    if ip:
        # from a child (the in-process network guard blocks non-loopback): refused, not reachable
        probe = f"import socket;socket.create_connection(({ip!r},{pr.port_cached}),timeout=3)"
        res = subprocess.run([str(PYTHON), "-I", "-c", probe], capture_output=True, timeout=30)  # noqa: S603
        assert res.returncode != 0, "the LAN address answered: the server is not loopback-only"
    # auth: no token and ?token= on a non-audio route are both 401; Bearer works
    assert pr.request("GET", f"{API}/status")[0] == 401
    assert pr.request("GET", f"{API}/status?token={TOKEN}")[0] == 401
    status, body = pr.request("GET", f"{API}/status", AUTH)
    assert status == 200 and API_KEY not in body.decode()
    assert pr.request("GET", f"{API}/nope?token={TOKEN}", AUTH)[0] == 404
    # /shutdown needs the token, then answers 202 and the process exits 0
    assert pr.request("POST", f"{API}/shutdown")[0] == 401
    status, body = pr.request("POST", f"{API}/shutdown", AUTH)
    assert (status, json.loads(body)) == (202, {"stopping_recording": False})
    assert pr.wait() == 0
    assert pr.stdout == [f"TALA_PORT={pr.port_cached}"]  # the only stdout line, ever
    # logs: created under the data dir, request lines without query strings, no secrets
    log = (data / "logs" / "tala.log").read_text("utf-8")
    assert "GET /api/v1/status -> 401" in log and "GET /api/v1/status -> 200" in log
    assert "GET /api/v1/nope -> 404" in log
    for text in (log, pr.stderr()):
        assert TOKEN not in text and "SeCrEtToKeN" not in text
        assert "sk-test" not in text and API_KEY not in text
        assert "?token" not in text and "Traceback" not in text
    assert "Bearer" not in log


def test_tala_port_is_printed_before_the_server_answers_and_health_still_works_straight_after(
    spawn: Spawn,
) -> None:
    """Order: bind, print TALA_PORT, then lifespan (start-up recovery), then serving. The socket is
    already listening, so a request sent right after the line just waits in the backlog."""
    pr = running(spawn)
    status, body = pr.request("GET", f"{API}/health", timeout=START_S)
    assert status == 200 and json.loads(body)["status"] == "ok"
    pr.request("POST", f"{API}/shutdown", AUTH)
    assert pr.wait() == 0


def test_a_second_shutdown_is_harmless(spawn: Spawn) -> None:
    pr = running(spawn)
    codes = []
    for _ in range(2):
        try:
            codes.append(pr.request("POST", f"{API}/shutdown", AUTH)[0])
        except OSError:
            codes.append(0)  # the process was already gone
    assert codes[0] == 202 and codes[1] in (0, 202)
    assert pr.wait() == 0
    assert "Traceback" not in pr.stderr()


def test_shutdown_ends_an_open_events_stream_from_a_real_client_and_the_process_exits(
    spawn: Spawn,
) -> None:
    pr = running(spawn)
    stream = http.client.HTTPConnection("127.0.0.1", pr.port_cached, timeout=EXIT_S * 2)
    stream.request("GET", f"{API}/events", headers=AUTH)
    resp = stream.getresponse()
    assert resp.status == 200 and resp.readline().startswith(b": connected")
    assert pr.request("POST", f"{API}/shutdown", AUTH)[0] == 202
    resp.read()  # ends when the hub closes
    assert pr.wait() == 0
    stream.close()


# ---- stdin and signals ----------------------------------------------------------------------


def test_closing_stdin_stops_the_backend_cleanly(spawn: Spawn) -> None:
    pr = running(spawn)
    assert pr.p.stdin is not None
    pr.p.stdin.close()
    assert pr.wait() == 0
    assert pr.stdout == [f"TALA_PORT={pr.port_cached}"]
    assert "Traceback" not in pr.stderr()


def test_stdin_that_is_already_closed_exits_straight_away_with_zero(spawn: Spawn) -> None:
    """packaging-notes: an 'ignore'd stdin must not leave an orphan."""
    pr = spawn("--port", "0", stdin=subprocess.DEVNULL)
    assert pr.wait(START_S) == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console events")
@pytest.mark.xfail(
    strict=True,
    reason="BUG nit: Ctrl+Break kills the process (exit 3) without the shutdown order; "
    "uvicorn only handles SIGINT/SIGTERM, __main__ never maps SIGBREAK",
)
def test_ctrl_break_exits_without_a_traceback(spawn: Spawn) -> None:
    pr = running(spawn, flags=subprocess.CREATE_NEW_PROCESS_GROUP)  # type: ignore[attr-defined]
    assert pr.request("GET", f"{API}/health")[0] == 200
    pr.p.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
    code = pr.wait()
    assert "Traceback" not in pr.stderr()
    assert code == 0, f"exit code {code:#x}: Ctrl+Break ends the process without a clean shutdown"


def test_a_killed_backend_leaves_nothing_that_blocks_the_next_start(
    spawn: Spawn, tmp_path: Path
) -> None:
    """TerminateProcess mid-run (what Electron does after 30 s): the next start on the same data
    dir must serve again."""
    data = tmp_path / "shared"
    first = running(spawn, data=data)
    assert first.request("GET", f"{API}/health")[0] == 200
    kill_tree(first.p.pid)
    first.wait()
    second = running(spawn, data=data)
    assert second.request("GET", f"{API}/health", timeout=START_S)[0] == 200
    assert second.request("GET", f"{API}/meetings", AUTH)[0] == 200
    second.request("POST", f"{API}/shutdown", AUTH)
    assert second.wait() == 0


# ---- bad command line and environment -------------------------------------------------------


def _plain_failure(pr: Proc, code: int) -> str:
    assert pr.wait(START_S) == code
    err = pr.stderr()
    assert pr.stdout == [] and "Traceback" not in err and err.strip()
    return err


@pytest.mark.parametrize(
    "env",
    [
        {"TALA_SESSION_TOKEN": None},
        {"TALA_SESSION_TOKEN": "short"},
        {"TALA_SESSION_TOKEN": "   "},
        {"TALA_ALLOWED_ORIGIN": None},
        {"TALA_ALLOWED_ORIGIN": "*"},
        {"TALA_ALLOWED_ORIGIN": "null"},
        {"TALA_ALLOWED_ORIGIN": "NULL"},
        {"TALA_ALLOWED_ORIGIN": "app://tala/path"},
        {"TALA_ALLOWED_ORIGIN": "app://a,app://b"},
    ],
    ids=lambda e: "{}={}".format(*next(iter(e.items()))),
)
def test_a_bad_environment_exits_2_with_one_plain_line(
    spawn: Spawn, env: dict[str, str | None]
) -> None:
    err = _plain_failure(spawn("--port", "0", env=env), 2)
    assert len(err.strip().splitlines()) == 1 and err.startswith("Tala can't start:")
    assert TOKEN not in err


def test_a_taken_port_exits_3_with_one_plain_line(spawn: Spawn) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        err = _plain_failure(spawn("--port", str(port)), 3)
    assert len(err.strip().splitlines()) == 1 and str(port) in err


@pytest.mark.parametrize(
    "args",
    [
        ["--port", "70000"],
        ["--port", "-1"],
        ["--port", "abc"],
        ["--host", "0.0.0.0"],
        ["--ho", "0.0.0.0"],
    ],
    ids=" ".join,
)
def test_bad_arguments_exit_2_and_never_bind(spawn: Spawn, args: list[str]) -> None:
    err = _plain_failure(spawn(*args), 2)
    assert "usage:" in err


# ---- the log file: rotation, UTF-8, no tracebacks -------------------------------------------


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    levels = {n: logging.getLogger(n).level for n in names}
    yield
    for h in list(root.handlers):
        if h not in handlers:
            root.removeHandler(h)
            h.close()
    root.setLevel(level)
    for n, lv in levels.items():
        logging.getLogger(n).setLevel(lv)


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
