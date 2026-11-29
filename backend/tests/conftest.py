"""Shared fixtures.

Network guard: only loopback (127.0.0.0/8, ::1, localhost) is allowed, so asyncio, TestClient
and a local uvicorn still work; anything else raises RuntimeError. It is session-scoped, so
module/session fixtures are covered too.

Mock import style (later modules MUST follow it): the fakes patch the libraries themselves
(pyaudiowpatch.PyAudio, faster_whisper.WhisperModel, anthropic.Anthropic). Code under test must
look the class up at call time: `import faster_whisper` then `faster_whisper.WhisperModel(...)`,
or a function-local import. A module-top `from faster_whisper import WhisperModel` keeps the real
class and bypasses the fake.
"""

import ipaddress
import socket
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.fakes import audio, claude, whisper


def _blocked(target: object) -> RuntimeError:
    return RuntimeError(f"Network call blocked in tests ({target!r}): mock it (tala-test-mocks).")


def _is_local(host: object) -> bool:
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def _check_address(address: object) -> None:
    # AF_UNIX paths and other non-tuple addresses never leave the PC.
    if isinstance(address, tuple) and address and not _is_local(address[0]):
        raise _blocked(address)


def _guard(orig: Callable[..., Any], pick: Callable[..., Any]) -> Callable[..., Any]:
    def wrapper(*a: Any, **kw: Any) -> Any:
        _check_address(pick(*a, **kw))
        return orig(*a, **kw)

    return wrapper


@pytest.fixture(scope="session", autouse=True)
def _block_network() -> Iterator[None]:
    mp = pytest.MonkeyPatch()
    sock = socket.socket
    mp.setattr(sock, "connect", _guard(sock.connect, lambda self, addr: addr))
    mp.setattr(sock, "connect_ex", _guard(sock.connect_ex, lambda self, addr: addr))
    mp.setattr(sock, "sendto", _guard(sock.sendto, lambda self, *a: a[-1]))
    if sendmsg := getattr(sock, "sendmsg", None):  # absent on Windows
        mp.setattr(
            sock,
            "sendmsg",
            _guard(sendmsg, lambda self, bufs, anc=(), flags=0, address=None: address),
        )

    orig_gai = socket.getaddrinfo

    def getaddrinfo(host: Any, *a: Any, **kw: Any) -> Any:
        if not _is_local(host):
            raise _blocked(host)
        return orig_gai(host, *a, **kw)

    mp.setattr(socket, "getaddrinfo", getaddrinfo)

    if sys.platform == "win32":
        # Async connects use ConnectEx and never touch socket.connect.
        from asyncio import windows_events

        iocp = windows_events.IocpProactor
        mp.setattr(iocp, "connect", _guard(iocp.connect, lambda self, conn, addr: addr))
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No real API key, and no writes to the real Documents/AppData/home."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for name, sub in [
        ("TALA_DATA_DIR", "data"),
        ("LOCALAPPDATA", "localappdata"),
        ("USERPROFILE", "home"),
        ("HOME", "home"),
    ]:
        monkeypatch.setenv(name, str(tmp_path / sub))


class RealHardwareTouched(BaseException):
    """BaseException on purpose: `except Exception` in the app cannot swallow it."""


@pytest.fixture(autouse=True)
def _no_real_hardware(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real PyAudio, or the real microphone consent key, fails loudly. `fake_audio` and the
    registry fixture override it. Other registry reads (httpx's proxy lookup reads Internet
    Settings) pass through to the real winreg: only the consent key is guarded."""

    def real_pyaudio(*a: Any, **k: Any) -> Any:
        raise RealHardwareTouched("real PyAudio constructed in a test: use fake_audio")

    monkeypatch.setattr("pyaudiowpatch.PyAudio", real_pyaudio)
    if sys.platform == "win32":
        import winreg

        real_open_key = winreg.OpenKey

        def open_key(key: Any, sub_key: Any, *a: Any, **k: Any) -> Any:
            if "CapabilityAccessManager" in str(sub_key):
                raise RealHardwareTouched("real registry read in a test: use the registry fixture")
            return real_open_key(key, sub_key, *a, **k)

        monkeypatch.setattr(winreg, "OpenKey", open_key)


@pytest.fixture
def fake_audio(monkeypatch: pytest.MonkeyPatch) -> audio.FakePyAudio:
    pa = audio.FakePyAudio()
    monkeypatch.setattr("pyaudiowpatch.PyAudio", lambda: pa)
    return pa


@pytest.fixture
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> whisper.FakeWhisperModel:
    model = whisper.FakeWhisperModel(
        segments_by_file={
            "mic.wav": whisper.MIC_SEGMENTS,
            "computer.wav": whisper.LOOPBACK_SEGMENTS,
        }
    )
    monkeypatch.setattr("faster_whisper.WhisperModel", lambda *a, **kw: model)
    return model


@pytest.fixture
def fake_claude(monkeypatch: pytest.MonkeyPatch) -> claude.FakeAnthropic:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    client = claude.FakeAnthropic()
    monkeypatch.setattr("anthropic.Anthropic", lambda *a, **kw: client)
    return client


@pytest.fixture
def restore_logging() -> Iterator[None]:
    """Undo what `logging.config` and `logsetup.install_excepthooks` do to the process."""
    import logging
    import threading

    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    levels = {n: logging.getLogger(n).level for n in names}
    hooks = sys.excepthook, threading.excepthook, sys.unraisablehook
    yield
    for h in list(root.handlers):
        if h not in handlers:
            root.removeHandler(h)
            h.close()
    root.setLevel(level)
    for n, lv in levels.items():
        logging.getLogger(n).setLevel(lv)
    sys.excepthook, threading.excepthook, sys.unraisablehook = hooks
