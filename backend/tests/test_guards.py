"""B1 guards: network block, env isolation, fakes API, repo hygiene."""

import asyncio
import os
import re
import socket
import tomllib
from pathlib import Path

import pytest

from tests.fakes import audio, whisper
from tests.fakes.claude import FakeAnthropic

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = "Network call blocked"


# --- network block -------------------------------------------------------------------------
OUTSIDE = "203.0.113.1"  # TEST-NET-3, never routable


def test_create_connection_blocked() -> None:
    with pytest.raises(RuntimeError, match=BLOCKED):
        socket.create_connection((OUTSIDE, 9))


def test_connect_ex_blocked() -> None:
    with pytest.raises(RuntimeError, match=BLOCKED):
        socket.socket().connect_ex((OUTSIDE, 9))


def test_loopback_allowed() -> None:
    with socket.socket() as s:  # refused, not blocked: the guard let it through
        assert s.connect_ex(("127.0.0.1", 9)) != 0


def test_httpx_blocked() -> None:
    import httpx

    with pytest.raises(RuntimeError, match=BLOCKED):
        httpx.get(f"http://{OUTSIDE}")


def test_dns_lookup_blocked() -> None:
    with pytest.raises(RuntimeError, match=BLOCKED):
        socket.getaddrinfo("tala.invalid", 80)
    assert socket.getaddrinfo("localhost", 80)


def test_udp_sendto_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        with pytest.raises(RuntimeError, match=BLOCKED):
            s.sendto(b"x", (OUTSIDE, 9))
        if sendmsg := getattr(s, "sendmsg", None):  # not on Windows
            with pytest.raises(RuntimeError, match=BLOCKED):
                sendmsg([b"x"], [], 0, (OUTSIDE, 9))
        assert s.sendto(b"x", ("127.0.0.1", 9)) == 1


async def test_async_tests_can_run() -> None:
    await asyncio.sleep(0)


async def test_async_connect_outside_blocked() -> None:
    with socket.socket() as s:
        s.setblocking(False)
        with pytest.raises(RuntimeError, match=BLOCKED):
            await asyncio.get_running_loop().sock_connect(s, (OUTSIDE, 80))


async def test_async_connect_loopback_passes_guard() -> None:
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    _, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.close()
    server.close()


def test_testclient_loop_works() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/ping").json() == {"ok": True}


def test_env_isolated(tmp_path: Path) -> None:
    assert "ANTHROPIC_API_KEY" not in os.environ
    for name in ("TALA_DATA_DIR", "LOCALAPPDATA", "USERPROFILE", "HOME"):
        assert Path(os.environ[name]).is_relative_to(tmp_path)


def test_fakes_patch_the_libraries(
    fake_audio: audio.FakePyAudio,
    fake_whisper: whisper.FakeWhisperModel,
    fake_claude: FakeAnthropic,
) -> None:
    import anthropic
    import faster_whisper
    import pyaudiowpatch

    assert pyaudiowpatch.PyAudio() is fake_audio
    assert faster_whisper.WhisperModel("small") is fake_whisper
    assert anthropic.Anthropic() is fake_claude


# --- fakes match the tala-test-mocks API ---------------------------------------------------
def test_stream_callback_shape_and_close() -> None:
    pa = audio.FakePyAudio()
    got: list[tuple[int, int, object, int]] = []

    def cb(data: bytes, frames: int, ti: object, status: int) -> None:
        got.append((len(data), frames, ti, status))

    mic = pa.open(stream_callback=cb, frames_per_buffer=4)
    pa.open(frames_per_buffer=4)
    mic.push(amplitude=5, n=2)
    assert got == [(8, 4, {}, 0)] * 2
    assert pa.streams[0] is mic and len(pa.streams) == 2
    mic.stop_stream()
    mic.close()
    assert not mic.is_active() and mic.closed


def test_start_stream_and_open_error() -> None:
    pa = audio.FakePyAudio(open_error=OSError("blocked"))
    loop = pa.open(input_device_index=3)
    loop.stop_stream()
    loop.start_stream()
    assert loop.is_active() and loop.device_index == 3
    with pytest.raises(OSError, match="blocked"):
        pa.open(input_device_index=1)


def test_silent_chunk_is_zero_bytes() -> None:
    assert audio.pcm_chunk(3) == b"\x00" * 6


def test_no_loopback() -> None:
    pa = audio.FakePyAudio(loopback=False)
    with pytest.raises(OSError):
        pa.get_default_wasapi_loopback()
    assert list(pa.get_loopback_device_info_generator()) == []
    assert pa.get_device_info_by_index(1)["name"].startswith("Microphone")


def test_whisper_segments_lazy_and_shaped() -> None:
    m = whisper.FakeWhisperModel(segments_by_file={"mic.wav": whisper.MIC_SEGMENTS})
    segs, info = m.transcribe("C:/x/mic.wav", language="en")
    first = next(segs)
    assert (first.start, first.end) == (842.0, 849.0) and first.text.startswith(" ")
    assert info.language == "en" and info.duration == 870.0
    assert m.calls[0][1] == {"language": "en"}
    assert next(iter(m.transcribe("other.wav")[0]), None) is None  # unknown file: empty, no crash


def test_whisper_fails_partway_after_yielding() -> None:
    m = whisper.FakeWhisperModel(segments_by_file={"mic.wav": whisper.MIC_SEGMENTS}, fail_after=1)
    segs, _ = m.transcribe("mic.wav")
    assert next(segs).start == 842.0
    with pytest.raises(MemoryError):
        next(segs)


def test_claude_fake_records_calls_and_errors() -> None:
    c = FakeAnthropic()
    r = c.messages.create(model="m", messages=[{"role": "user", "content": "hi"}])
    assert r.content[0].text.startswith("## Overview") and r.content[0].type == "text"
    assert len(c.messages.calls) == 1
    c.messages.error = TimeoutError("slow")
    with pytest.raises(TimeoutError):
        c.messages.create(model="m")
    assert len(c.messages.calls) == 2


def test_fakes_are_independent() -> None:
    assert audio.FakePyAudio().streams == [] and FakeAnthropic().messages.calls == []


# --- repo hygiene --------------------------------------------------------------------------
def _without_durations(text: str, word: str) -> str:
    """ "3 minutes" is a length of time (the timeout copy), not the old name for the summary."""
    return re.sub(rf"[\d}}] {word}", "", text)


def test_no_forbidden_word_in_backend() -> None:
    word = "min" + "utes"  # built so this file does not trip itself
    files = [ROOT / "pyproject.toml"]
    for d in ("tala", "tests"):
        files += [p for p in (ROOT / d).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    hits = [
        p.name
        for p in files
        if p.name != Path(__file__).name
        and word in _without_durations(p.read_bytes().decode("utf-8", "ignore").lower(), word)
    ]
    assert hits == []


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_pyaudiowpatch_windows_only_and_python_range() -> None:
    p = _pyproject()["project"]
    deps = p["dependencies"]
    assert any(d.startswith("PyAudioWPatch") and "sys_platform == 'win32'" in d for d in deps)
    assert p["requires-python"].startswith(">=3.12")
    names = {d.split(">")[0].split(";")[0].strip().lower() for d in p["dependencies"]}
    need = {"fastapi", "uvicorn", "pydantic", "faster-whisper", "av", "anthropic", "python-docx"}
    assert need <= names


def test_gitignore_covers_secrets_audio_models_venv() -> None:
    lines = set((ROOT / ".gitignore").read_text(encoding="utf-8").split())
    assert {".venv/", "*.wav", ".env"} <= lines


def test_gitignore_covers_more() -> None:
    lines = set((ROOT / ".gitignore").read_text(encoding="utf-8").split())
    assert {".env.*", "dist/", "build/", "*.db", "/models/"} <= lines
