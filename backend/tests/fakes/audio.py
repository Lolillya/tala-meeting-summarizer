"""Fake PyAudioWPatch: no hardware. push() drives the stream callback by hand.

Simplification: pcm is always mono 16-bit, even for the 2-channel loopback device."""

import struct
from collections.abc import Callable, Iterator
from typing import Any

MIC: dict[str, Any] = {
    "index": 1,
    "name": "Microphone Array (Realtek)",
    "maxInputChannels": 1,
    "defaultSampleRate": 16000.0,
}
SPEAKERS: dict[str, Any] = {
    "index": 2,
    "name": "Speakers (Realtek)",
    "maxInputChannels": 0,
    "defaultSampleRate": 48000.0,
}
LOOPBACK: dict[str, Any] = {
    "index": 3,
    "name": "Speakers (Realtek) [Loopback]",
    "maxInputChannels": 2,
    "defaultSampleRate": 48000.0,
    "isLoopbackDevice": True,
}


def pcm_chunk(frames: int, amplitude: int = 0) -> bytes:
    """Mono 16-bit PCM; amplitude 0 is silence."""
    return struct.pack(f"<{frames}h", *([amplitude] * frames))


class FakeStream:
    def __init__(
        self,
        cb: Callable[..., Any] | None,
        frames: int,
        device_index: int | None = None,
        start: bool = True,
    ) -> None:
        self.cb, self.frames, self.device_index = cb, frames, device_index
        self.active, self.closed = start, False

    def start_stream(self) -> None:
        self.active = True

    def push(self, amplitude: int = 0, n: int = 1) -> None:
        assert self.cb is not None
        for _ in range(n):
            self.cb(pcm_chunk(self.frames, amplitude), self.frames, {}, 0)

    def is_active(self) -> bool:
        return self.active

    def stop_stream(self) -> None:
        self.active = False

    def close(self) -> None:
        self.closed = True


class FakePyAudio:
    """streams[0] = mic, streams[1] = loopback, in open() order."""

    def __init__(
        self,
        devices: tuple[dict[str, Any], ...] = (MIC, SPEAKERS, LOOPBACK),
        loopback: bool = True,
        open_error: Exception | None = None,
        open_error_index: int = MIC["index"],
    ) -> None:
        self.devices, self.loopback = list(devices), loopback
        # Set open_error (e.g. OSError("Windows blocked the microphone")) to make open() of
        # input_device_index == open_error_index fail.
        self.open_error, self.open_error_index = open_error, open_error_index
        self.streams: list[FakeStream] = []
        self.terminated = 0

    def get_host_api_info_by_type(self, _api: int) -> dict[str, int]:
        return {"defaultInputDevice": 1, "defaultOutputDevice": 2}

    def get_device_info_by_index(self, i: int) -> dict[str, Any]:
        return next(d for d in self.devices if d["index"] == i)

    def get_default_wasapi_loopback(self) -> dict[str, Any]:
        if not self.loopback:
            raise OSError("No loopback device found")
        return LOOPBACK

    def get_loopback_device_info_generator(self) -> Iterator[dict[str, Any]]:
        return iter([LOOPBACK] if self.loopback else [])

    def get_sample_size(self, _fmt: int) -> int:
        return 2

    def open(
        self,
        *,
        stream_callback: Callable[..., Any] | None = None,
        frames_per_buffer: int = 1024,
        input_device_index: int | None = None,
        start: bool = True,
        **_kw: Any,
    ) -> FakeStream:
        if self.open_error is not None and input_device_index == self.open_error_index:
            raise self.open_error
        s = FakeStream(stream_callback, frames_per_buffer, input_device_index, start)
        self.streams.append(s)
        return s

    def terminate(self) -> None:
        self.terminated += 1
