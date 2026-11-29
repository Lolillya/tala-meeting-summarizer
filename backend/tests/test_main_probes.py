"""B18 QA probes: REAL `python -m tala` subprocesses (start, stop, logging, bad environment).

Every process gets its own TALA_DATA_DIR under tmp_path, a piped stdin and hard timeouts; the
fixture kills anything still alive. Skipped when the venv python is missing. Recording-while-
shutting-down stays in-process (test_main.py): a subprocess can't have fake audio.
"""

import http.client
import json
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

BACKEND = Path(__file__).resolve().parent.parent
PYTHON = BACKEND / ".venv" / "Scripts" / "python.exe"
TOKEN = "k" * 8 + "SeCrEtToKeN" + "z" * 24  # 43 chars, recognisable in a log
ORIGIN = "http://127.0.0.1:5173"
API_KEY = "sk-test-PROBE-KEY-0123456789"
API = "/api/v1"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
START_S = 60.0  # cold imports on a busy machine
EXIT_S = 10.0

pytestmark = [
    pytest.mark.slow,  # real processes: run with `pytest -m slow`
    pytest.mark.skipif(not PYTHON.exists(), reason="backend venv python not found"),
]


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


# The variations (short, blank, "*", "null", paths, lists) are in-process in test_main.py.
def test_a_bad_environment_exits_2_with_one_plain_line(spawn: Spawn) -> None:
    err = _plain_failure(spawn("--port", "0", env={"TALA_SESSION_TOKEN": None}), 2)
    assert len(err.strip().splitlines()) == 1 and err.startswith("Tala can't start:")
    assert TOKEN not in err


def test_a_taken_port_exits_3_with_one_plain_line(spawn: Spawn) -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        port = busy.getsockname()[1]
        err = _plain_failure(spawn("--port", str(port)), 3)
    assert len(err.strip().splitlines()) == 1 and str(port) in err


def test_bad_arguments_exit_2_and_never_bind(spawn: Spawn) -> None:
    assert "usage:" in _plain_failure(spawn("--port", "70000"), 2)


# ---- the log file: rotation, UTF-8, no tracebacks -------------------------------------------
