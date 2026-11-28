import socket

import pytest

from tests.fakes.audio import FakePyAudio
from tests.fakes.claude import FakeAnthropic
from tests.fakes.whisper import FakeWhisperModel


def test_package_imports() -> None:
    import tala

    assert tala.__doc__


def test_fakes_import() -> None:
    assert FakePyAudio().get_default_wasapi_loopback()["isLoopbackDevice"]
    assert FakeWhisperModel().transcribe("x/mic.wav")[1].duration == 0.0
    assert FakeAnthropic().messages.create(model="m").stop_reason == "end_turn"


def test_socket_connect_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="Network call blocked"):
        socket.socket().connect(("203.0.113.1", 9))
