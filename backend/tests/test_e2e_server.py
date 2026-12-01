"""F4a: run `python -m tests.e2e_server` for real and drive record -> summary over HTTP.

Everything is written under tmp_path (the data dir is under the system temp folder).
"""

import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

BACKEND = Path(__file__).resolve().parent.parent
PYTHON = BACKEND / ".venv" / "Scripts" / "python.exe"
TOKEN = "e" * 40
ORIGIN = "app://tala"
API = "/api/v1"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not PYTHON.exists(), reason="backend venv python not found"),
]


def _env(data: Path, **extra: str) -> dict[str, str]:
    e = {k: v for k, v in os.environ.items() if k != "TALA_DATA_DIR"}
    e.update(
        TALA_SESSION_TOKEN=TOKEN, TALA_ALLOWED_ORIGIN=ORIGIN, ANTHROPIC_API_KEY="sk-test-dummy"
    )
    e["TALA_DATA_DIR"] = str(data)
    e.update(extra)
    return e


def _spawn(env: dict[str, str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [str(PYTHON), "-m", "tests.e2e_server", "--port", "0"],
        cwd=BACKEND,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[subprocess.Popen[bytes], Path, int]]:
    data = tmp_path / "data"
    data.mkdir()
    p = _spawn(_env(data))
    lines: queue.Queue[str] = queue.Queue()

    def pump() -> None:
        assert p.stdout
        for raw in p.stdout:
            lines.put(raw.decode().strip())

    threading.Thread(target=pump, daemon=True).start()
    err: list[bytes] = []
    assert p.stderr
    threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()  # type: ignore[union-attr]
    try:
        try:
            first = lines.get(timeout=90)
        except queue.Empty:
            raise AssertionError(
                f"no TALA_PORT line in 90 s; stderr: {b''.join(err).decode(errors='replace')}"
            ) from None
        m = re.fullmatch(r"TALA_PORT=(\d+)", first)
        assert m, f"first stdout line was {first!r}"
        yield p, data, int(m.group(1))
    finally:
        if p.stdin:
            p.stdin.close()  # the backend shuts down when stdin closes
        try:
            p.wait(30)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
            p.wait(10)


def _call(port: int, method: str, path: str, body: Any = None) -> Any:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{API}{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 - loopback only
        raw = r.read()
        return json.loads(raw) if raw else None


def _wait_status(port: int, mid: str, want: str, timeout: float = 60) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        m = _call(port, "GET", f"/meetings/{mid}")
        if m["status"] == want:
            return m  # type: ignore[no-any-return]
        assert m["status"] not in ("transcription_failed", "summary_failed"), m
        time.sleep(0.25)
    raise AssertionError(f"never reached {want}")


def test_record_stop_transcript_ready_then_summary(
    server: tuple[subprocess.Popen[bytes], Path, int], tmp_path: Path
) -> None:
    _, data, port = server
    calls = data / "claude_calls.txt"
    started = _call(port, "POST", "/recordings", {"title": "E2E", "consent_confirmed": True})
    mid = started["meeting_id"]
    time.sleep(3.5)  # real time: the pump feeds audio at real-time pace
    _call(port, "POST", "/recordings/current/stop")
    m = _wait_status(port, mid, "transcript_ready")
    assert m["summary_markdown"] is None
    assert calls.read_text() == "0"  # no Claude call before the click
    assert Path(m["folder_path"]).is_relative_to(data)

    _call(port, "POST", f"/meetings/{mid}/summary")
    m = _wait_status(port, mid, "done")
    assert m["summary_markdown"].startswith("## Overview")
    assert calls.read_text() == "1"
    names = {f.name for f in Path(m["folder_path"]).iterdir()}
    assert {"mic.wav", "computer.wav", "transcript.txt", "summary.md"} <= names
    # Nothing outside the temp folders: the child's USERPROFILE is tmp_path/home (conftest).
    home = tmp_path / "home"
    assert not (home / "Documents").exists()
    assert not home.exists() or not any(home.iterdir())


@pytest.mark.parametrize("data", [None, "outside"])
def test_refuses_data_dir_missing_or_outside_temp(data: str | None, tmp_path: Path) -> None:
    env = _env(tmp_path)
    env.pop("TALA_DATA_DIR")
    if data:
        env["TALA_DATA_DIR"] = str(Path(BACKEND.anchor) / "tala-e2e-not-temp")
    p = _spawn(env)
    try:
        assert p.wait(60) == 2
    finally:
        if p.poll() is None:
            p.kill()
        for s in (p.stdin, p.stdout, p.stderr):
            if s:
                s.close()
    assert not (Path(BACKEND.anchor) / "tala-e2e-not-temp").exists()
