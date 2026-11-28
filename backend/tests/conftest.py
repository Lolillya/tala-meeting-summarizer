import socket
from typing import Any

import pytest

from tests.fakes import audio, claude, whisper


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("Network call blocked in tests: mock it instead (see tala-test-mocks).")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


# Targets are tala.<module>.<name>. They work once those modules exist (B4 onward).
@pytest.fixture
def fake_audio(monkeypatch: pytest.MonkeyPatch) -> audio.FakePyAudio:
    pa = audio.FakePyAudio()
    monkeypatch.setattr("tala.recording.pyaudio.PyAudio", lambda: pa)
    return pa


@pytest.fixture
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> whisper.FakeWhisperModel:
    model = whisper.FakeWhisperModel(
        segments_by_file={
            "mic.wav": whisper.MIC_SEGMENTS,
            "computer.wav": whisper.LOOPBACK_SEGMENTS,
        }
    )
    monkeypatch.setattr("tala.transcription.WhisperModel", lambda *a, **kw: model)
    return model


@pytest.fixture
def fake_claude(monkeypatch: pytest.MonkeyPatch) -> claude.FakeAnthropic:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    client = claude.FakeAnthropic()
    monkeypatch.setattr("tala.summary.anthropic.Anthropic", lambda *a, **kw: client)
    return client
