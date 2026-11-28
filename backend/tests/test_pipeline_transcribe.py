"""The B13/B17 seam (`tala.pipeline_transcribe`) and the shared shutdown helper."""

import errno
import types
import wave
from pathlib import Path
from typing import Any, cast

import pytest

from tala import pipeline_transcribe as pt
from tala import storage
from tala.api.app import shutdown_all
from tala.audio_files import TrackWriter
from tala.events import EventHub
from tala.jobs import Job, JobError, JobErrorInfo, JobRunner
from tala.recording import Recorder


def capture(path: Path, rate: int = 16000, seconds: float = 0.5) -> None:
    w = TrackWriter(path, 1, rate)
    w.start(0.0)
    w.write(b"\x01\x00" * int(rate * seconds), now=seconds)
    w.close(seconds)


def test_finish_captures_converts_what_it_finds(tmp_path: Path) -> None:
    capture(tmp_path / "mic.capture.wav")  # no computer track at all
    done = pt.finish_captures(tmp_path)
    assert done == [tmp_path / "mic.wav"]
    assert [p.name for p in tmp_path.iterdir()] == ["mic.wav"]


def test_finish_captures_repairs_a_stale_header_first(tmp_path: Path) -> None:
    src = tmp_path / "computer.capture.wav"
    capture(src, rate=48000, seconds=1.0)
    raw = src.read_bytes()
    src.write_bytes(raw[:4] + b"\x00\x00\x00\x00" + raw[8:40] + b"\x00\x00\x00\x00" + raw[44:])
    pt.finish_captures(tmp_path)
    with wave.open(str(tmp_path / "computer.wav"), "rb") as w:
        assert w.getframerate() == 16000 and w.getnframes() > 0


def test_finish_captures_does_every_track_then_raises_the_first_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture(tmp_path / "mic.capture.wav")
    capture(tmp_path / "computer.capture.wav")
    real = pt.convert_to_16k_mono

    def flaky(src: Path, dst: Path) -> int:
        if src.name.startswith("mic"):
            raise OSError(errno.ENOSPC, "full")
        return real(src, dst)

    monkeypatch.setattr(pt, "convert_to_16k_mono", flaky)
    with pytest.raises(OSError) as e:  # noqa: PT011
        pt.finish_captures(tmp_path)
    assert e.value.errno == errno.ENOSPC
    assert sorted(p.name for p in tmp_path.iterdir()) == ["computer.wav", "mic.capture.wav"]


def test_the_default_work_fails_plainly() -> None:
    with pytest.raises(JobError) as e:
        pt.make_transcribe_work("mtg_1")(cast(Any, None))
    assert (e.value.code, e.value.message) == (
        "TRANSCRIPTION_ERROR",
        "Transcription isn't available yet.",
    )


def test_the_default_failure_hook_marks_the_meeting(tmp_path: Path) -> None:
    m = storage.create_meeting(
        title="T",
        folder=tmp_path,
        started_at="2026-01-01T00:00:00Z",
        consent_confirmed_at="2026-01-01T00:00:00Z",
        attendees="",
        notes="",
    )
    job = cast(Job, types.SimpleNamespace(meeting_id=m.id))
    pt.on_transcribe_failed(job, JobErrorInfo(code="X", message="no"))
    got = storage.get_meeting(m.id)
    assert got is not None and got.status == "transcription_failed"
    assert got.error is not None and got.error["code"] == "X"
    pt.on_transcribe_failed(
        cast(Job, types.SimpleNamespace(meeting_id=None)), JobErrorInfo(code="X", message="no")
    )


def test_shutdown_all_goes_recorder_then_hub_then_runner() -> None:
    order: list[tuple[str, Any]] = []

    class Rec:
        def shutdown(self, timeout: float) -> None:
            order.append(("recorder", timeout))

    class Hub:
        def close(self) -> None:
            order.append(("hub", None))

    class Runner:
        def shutdown(self, wait: bool = True, timeout: float = 0) -> None:
            order.append(("runner", timeout))

    shutdown_all(
        cast(Recorder, Rec()),
        cast(JobRunner, Runner()),
        cast(EventHub, Hub()),
        recorder_timeout=7,
        runner_timeout=3,
    )
    assert order == [("recorder", 7), ("hub", None), ("runner", 3)]


def test_shutdown_all_still_stops_the_runner_when_the_recorder_fails() -> None:
    order: list[str] = []

    class Rec:
        def shutdown(self, timeout: float) -> None:
            raise RuntimeError("boom")

    class Hub:
        def close(self) -> None:
            order.append("hub")

    class Runner:
        def shutdown(self, wait: bool = True, timeout: float = 0) -> None:
            order.append("runner")

    with pytest.raises(RuntimeError):
        shutdown_all(cast(Recorder, Rec()), cast(JobRunner, Runner()), cast(EventHub, Hub()))
    assert order == ["hub", "runner"]
