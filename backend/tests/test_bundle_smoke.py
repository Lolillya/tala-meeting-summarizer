"""P1 bundle smoke test: the FROZEN `tala-backend.exe`, driven only through its real API.

Skipped unless TALA_BUNDLE_EXE points at the built exe (dist/tala-backend/tala-backend.exe),
and it is `slow`, so the normal run never touches it:

    $env:TALA_BUNDLE_EXE = "$PWD\\dist\\tala-backend\\tala-backend.exe"
    .venv\\Scripts\\python.exe -m pytest -m slow tests/test_bundle_smoke.py

Needs internet (downloads the `tiny` Whisper model through the bundle) and Windows' own
text-to-speech. Never calls Claude: the child gets no ANTHROPIC_API_KEY.
"""

import json
import os
import subprocess
import time
import tomllib
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest

from tala import storage
from tala.pipeline_transcribe import FILES
from tests.test_main_probes import TOKEN, Proc, kill_tree

EXE = Path(os.environ["TALA_BUNDLE_EXE"]) if os.environ.get("TALA_BUNDLE_EXE") else None
BACKEND = Path(__file__).resolve().parent.parent
API = "/api/v1"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SPEECH = "This is a Tala test meeting about the budget."

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(EXE is None or not EXE.exists(), reason="TALA_BUNDLE_EXE is not set"),
]

# Taken at import, before conftest points the env at tmp_path: the child sees the REAL
# environment, so a write to the real data or meeting folders would show up in the check below.
REAL_ENV = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
REAL_PLACES = [
    Path(REAL_ENV.get("LOCALAPPDATA", "")) / "Tala",
    Path(REAL_ENV.get("USERPROFILE", "")) / "Documents" / "Meeting Notes",
]


def _names(root: Path) -> set[tuple[str, int, int]]:
    # name, size and mtime, so a write to an existing tala.db or tala.log shows up too.
    # A real Tala running on this PC at the same time would trip it: close Tala first.
    if not root.is_dir():
        return set()
    return {
        (str(p.relative_to(root)), st.st_size, st.st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file() and (st := p.stat())
    }


@pytest.fixture(autouse=True)
def nothing_written_to_the_real_folders() -> Iterator[None]:
    before = [_names(p) for p in REAL_PLACES]
    yield
    for place, was in zip(REAL_PLACES, before, strict=True):
        assert _names(place) == was, f"the bundle wrote to {place}"


def _start(tmp: Path, *, token: bool = True, stderr_name: str = "stderr.txt") -> Proc:
    assert EXE is not None
    env = dict(REAL_ENV, TALA_DATA_DIR=str(tmp / "data"))
    # `import tala` above already set these in this process; the bundle must pick its own.
    for k in (
        "HF_HOME",
        "HF_HUB_DISABLE_TELEMETRY",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN",
        "HF_XET_TELEMETRY_ENABLED",
    ):
        env.pop(k, None)
    env.pop("TALA_SESSION_TOKEN", None)
    env.pop("TALA_ALLOWED_ORIGIN", None)
    if token:
        env["TALA_SESSION_TOKEN"], env["TALA_ALLOWED_ORIGIN"] = TOKEN, "app://tala"
    err = tmp / stderr_name
    with err.open("wb") as f:  # the child keeps its own handle
        popen = subprocess.Popen(
            [str(EXE), "--port", "0"],
            cwd=EXE.parent,  # as Electron starts it
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=f,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    return Proc(popen, err)


def _speech_wav(path: Path) -> None:
    """Spoken SPEECH from Windows' built-in synthesizer (no model, no network)."""
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "$s.SetOutputToWaveFile($env:TALA_TTS_PATH); $s.Speak($env:TALA_TTS_TEXT); $s.Dispose()"
    )
    env = dict(REAL_ENV, TALA_TTS_PATH=str(path), TALA_TTS_TEXT=SPEECH)
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        check=True,
        timeout=60,
    )


def _silent_copy(src: Path, dst: Path) -> None:
    with wave.open(str(src), "rb") as r, wave.open(str(dst), "wb") as w:
        w.setparams(r.getparams())
        w.writeframes(b"\0" * r.getnframes() * r.getsampwidth() * r.getnchannels())


def _json(pr: Proc, method: str, path: str) -> dict:  # type: ignore[type-arg]
    status, body = pr.request(method, API + path, AUTH)
    assert status in (200, 202), f"{method} {path} -> {status} {body[:200]!r}"
    return json.loads(body)


def _wait_job(pr: Proc, job_id: str, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        job = _json(pr, "GET", f"/jobs/{job_id}")
        if job["state"] == "failed":
            pytest.fail(f"job {job['kind']} failed: {job['error']}")
        if job["state"] == "done":
            return
        time.sleep(1)
    pytest.fail(f"job {job_id} did not finish in {timeout_s:.0f} s")


def test_frozen_backend_recovers_downloads_transcribes_and_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1-2. Seed a meeting the way a crash leaves it, using the dev venv's own storage module.
    data, out = tmp_path / "data", tmp_path / "meetings"
    out.mkdir()
    data.mkdir()
    (data / "settings.json").write_text(
        json.dumps({"whisper_model": "tiny", "output_folder": str(out)}), encoding="utf-8"
    )
    monkeypatch.setenv("TALA_DATA_DIR", str(data))  # so storage seeds the same db the exe reads
    folder = storage.new_meeting_folder(out, "Bundle smoke test")
    _speech_wav(folder / "mic.capture.wav")
    _silent_copy(folder / "mic.capture.wav", folder / "computer.capture.wav")
    now = storage.utc_now_iso()
    meeting = storage.create_meeting(
        title="Bundle smoke test",
        folder=folder,
        started_at=now,
        consent_confirmed_at=now,
        status="recording",
    )
    for track, (_capture, final) in FILES.items():  # recording.py adds one row per opened track
        storage.upsert_track(meeting.id, track, file=final)

    # 3. Start the frozen exe; TALA_PORT= within 60 s.
    pr = _start(tmp_path)
    try:
        pr.port_cached = pr.port
        # 4. Health, with the version from the bundled dist-info.
        status, body = pr.request("GET", f"{API}/health")
        assert status == 200, body
        want = tomllib.loads((BACKEND / "pyproject.toml").read_text("utf-8"))["project"]["version"]
        assert json.loads(body)["version"] == want

        # 5. Start-up recovery made the crashed meeting honest.
        got = _json(pr, "GET", f"/meetings/{meeting.id}")
        assert got["status"] == "transcription_failed"
        assert got["error"]["code"] == "RECORDING_INTERRUPTED"

        # 5b. PyAudioWPatch loads inside the bundle (no devices needed: CI reports not_found).
        _json(pr, "GET", "/devices")
        assert "PyAudio could not start" not in (data / "logs" / "tala.log").read_text("utf-8")

        # 6. Real model download through the bundle (httpx2 + truststore, huggingface_hub, xet).
        started = _json(pr, "POST", "/models/whisper/tiny/download")
        if started["job_id"]:
            _wait_job(pr, started["job_id"], 600)

        # 7. Try again: 16 kHz conversion, PyAV decode, VAD onnx and ctranslate2, all frozen.
        job = _json(pr, "POST", f"/meetings/{meeting.id}/transcribe")
        _wait_job(pr, job["job_id"], 300)
        assert _json(pr, "GET", f"/meetings/{meeting.id}")["status"] == "transcript_ready"
        text = (folder / "transcript.txt").read_text("utf-8")
        assert "meeting" in text.lower(), text

        # 8. Word export (python-docx template inside the bundle). Seed a summary: no Claude.
        storage.update_meeting(
            meeting.id,
            summary_markdown="## Overview\nA smoke test.",
            summary_model="claude-sonnet-5-5",
            summary_written_at=storage.utc_now_iso(),
        )
        status, docx = pr.request("GET", f"{API}/meetings/{meeting.id}/export?format=docx", AUTH)
        assert status == 200 and docx[:2] == b"PK" and len(docx) > 1000

        # 9. Clean stop through the API.
        status, _ = pr.request("POST", f"{API}/shutdown", AUTH)
        assert status == 202
        assert pr.wait(30) == 0
    finally:
        if pr.p.poll() is None:  # never taskkill a PID that may already be reused
            kill_tree(pr.p.pid)
        pr.p.wait(10)


def test_closing_stdin_stops_the_frozen_backend(tmp_path: Path) -> None:
    pr = _start(tmp_path)
    try:
        pr.port_cached = pr.port
        assert pr.p.stdin is not None
        pr.p.stdin.close()
        assert pr.wait(30) == 0
    finally:
        if pr.p.poll() is None:  # never taskkill a PID that may already be reused
            kill_tree(pr.p.pid)
        pr.p.wait(10)


def test_no_token_exits_2_with_a_plain_line_on_stderr(tmp_path: Path) -> None:
    pr = _start(tmp_path, token=False)
    try:
        assert pr.wait(30) == 2
        assert pr.stderr().startswith("Tala can't start:"), pr.stderr()
    finally:
        if pr.p.poll() is None:  # never taskkill a PID that may already be reused
            kill_tree(pr.p.pid)
        pr.p.wait(10)
