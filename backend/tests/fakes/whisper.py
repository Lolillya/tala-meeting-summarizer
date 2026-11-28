"""Fake faster-whisper: segments are a lazy generator, like the real one."""

from collections.abc import Iterator
from types import SimpleNamespace as NS
from typing import Any


def seg(start: float, end: float, text: str) -> NS:
    return NS(start=start, end=end, text=text)


MIC_SEGMENTS = [
    seg(842.0, 849.0, " Let's talk about the consent wording before we lock 2.4."),
    seg(861.0, 870.0, " That's true today, so we can say it plainly."),
]
LOOPBACK_SEGMENTS = [
    seg(849.0, 860.5, " Legal wants the line to say the recording stays on this computer."),
]


class FakeWhisperModel:
    def __init__(
        self,
        *_a: Any,
        segments_by_file: dict[str, list[NS]] | None = None,
        fail_after: int | None = None,
        **_kw: Any,
    ) -> None:
        self.segments_by_file = segments_by_file or {}
        self.fail_after = fail_after
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def transcribe(self, path: Any, **kw: Any) -> tuple[Iterator[NS], NS]:
        self.calls.append((str(path), kw))
        segs = self.segments_by_file.get(str(path).replace("\\", "/").split("/")[-1], [])

        def gen() -> Iterator[NS]:
            for i, s in enumerate(segs):
                if self.fail_after is not None and i >= self.fail_after:
                    raise MemoryError("Whisper ran out of memory")
                yield s

        return gen(), NS(language="en", duration=(segs[-1].end if segs else 0.0))
