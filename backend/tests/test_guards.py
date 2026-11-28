"""B1 guards: network block, fakes API, repo hygiene. xfail(strict) = known bug."""

import asyncio
import socket
import tomllib
from pathlib import Path

import pytest

from tests.fakes import audio, whisper
from tests.fakes.claude import FakeAnthropic

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = "Network call blocked"


# --- network block -------------------------------------------------------------------------
def test_create_connection_blocked() -> None:
    with pytest.raises(RuntimeError, match=BLOCKED):
        socket.create_connection(("127.0.0.1", 9))


def test_connect_ex_blocked() -> None:
    with pytest.raises(RuntimeError, match=BLOCKED):
        socket.socket().connect_ex(("127.0.0.1", 9))


def test_httpx_blocked() -> None:
    import httpx

    with pytest.raises(RuntimeError, match=BLOCKED):
        httpx.get("http://127.0.0.1:9")


@pytest.mark.xfail(strict=True, reason="BUG: getaddrinfo not blocked, real DNS lookup happens")
def test_dns_lookup_blocked() -> None:
    with pytest.raises(RuntimeError, match=BLOCKED):
        socket.getaddrinfo("example.com", 80)


@pytest.mark.xfail(strict=True, reason="BUG: UDP sendto not blocked")
def test_udp_sendto_blocked() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s, pytest.raises(RuntimeError):
        s.sendto(b"x", ("127.0.0.1", 9))


@pytest.mark.xfail(
    strict=True,
    reason="BUG: blocked connect breaks asyncio loop setup on Windows (socketpair)",
)
async def test_async_tests_can_run() -> None:
    await asyncio.sleep(0)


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


def test_fakes_are_independent_per_test_a() -> None:
    assert audio.FakePyAudio().streams == [] and FakeAnthropic().messages.calls == []


# --- repo hygiene --------------------------------------------------------------------------
def test_no_forbidden_word_in_backend() -> None:
    word = "min" + "utes"  # built so this file does not trip itself
    skip = {".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", "tala.egg-info"}
    hits = [
        str(p.relative_to(ROOT))
        for p in ROOT.rglob("*")
        if p.is_file()
        and not skip & set(p.relative_to(ROOT).parts)
        and p.name != Path(__file__).name
        and word in p.read_bytes().decode("utf-8", "ignore").lower()
    ]
    assert hits == []


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_pyaudiowpatch_windows_only_and_python_range() -> None:
    p = _pyproject()["project"]
    deps = p["dependencies"]
    assert any(d.startswith("PyAudioWPatch") and "sys_platform == 'win32'" in d for d in deps)
    assert p["requires-python"] == ">=3.12,<3.14"
    names = {d.split(">")[0].split(";")[0].strip().lower() for d in p["dependencies"]}
    need = {"fastapi", "uvicorn", "pydantic", "faster-whisper", "av", "anthropic", "python-docx"}
    assert need <= names


def test_gitignore_covers_secrets_audio_models_venv() -> None:
    lines = set((ROOT / ".gitignore").read_text(encoding="utf-8").split())
    assert {".venv/", "*.wav", ".env", "models/"} <= lines


@pytest.mark.xfail(strict=True, reason="nit: .gitignore misses .env.*, dist/, build/, *.db")
def test_gitignore_covers_more() -> None:
    lines = set((ROOT / ".gitignore").read_text(encoding="utf-8").split())
    assert {".env.*", "dist/", "build/", "*.db"} <= lines
