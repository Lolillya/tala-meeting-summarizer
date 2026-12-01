"""Test-only backend entry: `python -m tests.e2e_server --port 0` (run from `backend/`).

Runs the real `tala.__main__.main` with fake audio, Whisper and Claude, so a browser or Electron
e2e can record, transcribe and summarize with no hardware, model download or API cost.

Safety: refuses to start unless TALA_DATA_DIR is under the system temp folder; the output folder
is seeded to a temp folder (never Documents); sockets may only reach loopback. The fake Claude
writes its call count to `<TALA_DATA_DIR>/claude_calls.txt` so an e2e can assert 0 calls before
Generate summary. No HTTP route is added to the real app.
"""

import os
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.conftest import _check_address, _guard
from tests.fakes import audio, claude, whisper

CLAUDE_CALLS_FILE = "claude_calls.txt"
PUMP_TICK_S = 0.05
CLAUDE_DELAY_S = 1.5  # fake Claude answers after this long
WHISPER_SEGMENT_DELAY_S = 0.22  # 8 segments over 2 tracks: about 1.8 s of percent events
AMPLITUDE = 3000  # loud enough for levels and wav_has_sound
RATES = {audio.MIC["index"]: 16000, audio.LOOPBACK["index"]: 48000}


class RefusedToStart(Exception):
    pass


def temp_data_dir() -> Path:
    raw = os.environ.get("TALA_DATA_DIR", "").strip()
    if not raw:
        raise RefusedToStart("TALA_DATA_DIR is not set.")
    data = Path(os.path.realpath(raw))
    # The guard trusts tempfile.gettempdir(), which follows the TEMP/TMP environment variables.
    tmp = Path(os.path.realpath(tempfile.gettempdir()))
    if tmp not in data.parents:
        raise RefusedToStart(f"TALA_DATA_DIR must be under the temp folder ({tmp}).")
    return data


def _seed_settings(data: Path) -> None:
    from tala import config

    out = data / "meetings"
    out.mkdir(parents=True, exist_ok=True)
    config.save_settings(replace(config.load_settings(), output_folder=str(out)))


class CountingMessages(claude.FakeMessages):
    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path, self.count = path, 0
        path.write_text("0", encoding="utf-8")

    def create(self, **kw: Any) -> Any:
        self.count += 1
        self.path.write_text(str(self.count), encoding="utf-8")
        time.sleep(CLAUDE_DELAY_S)  # keeps "Writing summary" on screen long enough to see
        return super().create(**kw)


class SlowWhisperModel(whisper.FakeWhisperModel):
    """Yields each segment after a delay, so real per-segment percent events spread over time."""

    def transcribe(self, path: Any, **kw: Any) -> tuple[Iterator[Any], Any]:
        segments, info = super().transcribe(path, **kw)

        def slow() -> Iterator[Any]:
            for s in segments:
                time.sleep(WHISPER_SEGMENT_DELAY_S)
                yield s

        return slow(), info


def _track(start: float, texts: Sequence[str]) -> list[Any]:
    """Equal 1 s segments; percent is end / last end, so each one reports a rising percent."""
    return [whisper.seg(start + i, start + i + 0.9, t) for i, t in enumerate(texts)]


def _pump(pa: audio.FakePyAudio) -> None:
    """Push loud chunks into every live stream at real-time pace."""
    owed: dict[int, float] = {}
    while True:
        time.sleep(PUMP_TICK_S)
        for s in list(pa.streams):
            if s.closed or not s.active or s.cb is None:
                continue
            rate = RATES.get(s.device_index or 0, 16000)
            owed[id(s)] = owed.get(id(s), 0.0) + rate * PUMP_TICK_S
            while owed[id(s)] >= s.frames and s.active and not s.closed:
                owed[id(s)] -= s.frames
                s.push(AMPLITUDE)


def _block_network() -> None:
    sock = socket.socket
    sock.connect = _guard(sock.connect, lambda self, addr: addr)  # type: ignore[method-assign]
    sock.connect_ex = _guard(sock.connect_ex, lambda self, addr: addr)  # type: ignore[method-assign]
    sock.sendto = _guard(sock.sendto, lambda self, *a: a[-1])  # type: ignore[method-assign]
    orig = socket.getaddrinfo

    def getaddrinfo(host: Any, *a: Any, **kw: Any) -> Any:
        _check_address((host,))
        return orig(host, *a, **kw)

    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
    if sys.platform == "win32":
        from asyncio import windows_events

        iocp = windows_events.IocpProactor
        iocp.connect = _guard(iocp.connect, lambda self, conn, addr: addr)  # type: ignore[method-assign]


def install_fakes(data: Path) -> None:
    import anthropic
    import faster_whisper
    import pyaudiowpatch

    from tala import devices, transcription

    pa = audio.FakePyAudio()
    pyaudiowpatch.PyAudio = lambda: pa  # type: ignore[assignment,misc]
    threading.Thread(target=_pump, args=(pa,), name="e2e-audio-pump", daemon=True).start()

    devices.mic_blocked_by_windows = lambda: False  # type: ignore[assignment]

    model = SlowWhisperModel(
        segments_by_file={
            "mic.wav": _track(
                0.2,
                [
                    " Let's talk about the consent wording.",
                    " Does everyone know it is recorded?",
                    " I will tell them at the start.",
                    " Then we can begin.",
                ],
            ),
            "computer.wav": _track(
                4.2,
                [
                    " Legal wants the line to be plain.",
                    " It should say the audio stays here.",
                    " Only the text goes to Claude.",
                    " That is the whole story.",
                ],
            ),
        }
    )
    faster_whisper.WhisperModel = lambda *a, **kw: model  # type: ignore[assignment,misc]
    transcription.model_ready = lambda name: True  # type: ignore[assignment]

    client = claude.FakeAnthropic()
    client.messages = CountingMessages(data / CLAUDE_CALLS_FILE)
    anthropic.Anthropic = lambda *a, **kw: client  # type: ignore[assignment,misc]

    _block_network()


def main(argv: Sequence[str] | None = None) -> int:
    try:
        data = temp_data_dir()
    except RefusedToStart as e:
        print(f"Tala e2e server refused to start: {e}", file=sys.stderr)
        return 2
    _seed_settings(data)
    install_fakes(data)
    from tala.__main__ import main as real_main

    return real_main(argv)


if __name__ == "__main__":
    sys.exit(main())
