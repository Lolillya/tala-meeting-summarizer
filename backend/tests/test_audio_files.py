"""B4: track writer, 16 kHz mono conversion, header repair. Synthetic WAVs in tmp_path only."""

import errno
import math
import wave
from pathlib import Path

import pytest

from tala import audio_files
from tala.audio_files import TrackWriter, convert_to_16k_mono, repair_wav_header

RATE = 1000  # small rate keeps the arithmetic readable
CHUNK = 100  # frames per chunk = 0.1 s


def pcm(frames: int, amp: int = 0) -> bytes:
    return amp.to_bytes(2, "little", signed=True) * frames


def read(path: Path) -> tuple[int, int, int]:
    with wave.open(str(path), "rb") as w:
        return w.getnchannels(), w.getframerate(), w.getnframes()


def fail_with(err: OSError):
    def boom(_data: bytes) -> None:
        raise err

    return boom


@pytest.fixture
def writer(tmp_path: Path) -> TrackWriter:
    w = TrackWriter(tmp_path / "t.wav", 1, RATE)
    w.start(0.0)
    return w


def test_contiguous_chunks_have_no_padding(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK), now=0.1)
    writer.write(pcm(CHUNK), now=0.2)
    writer.close(now=0.2)
    assert read(writer.path)[2] == 200


def test_gap_over_tolerance_is_filled_with_silence(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK), now=0.1)
    writer.write(pcm(CHUNK), now=1.1)  # chunk should start at 1.0 s: 0.9 s of silence before
    assert writer.frames_written == 1100


def test_gap_within_tolerance_is_not_padded(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK), now=0.1)
    writer.write(pcm(CHUNK), now=0.3)  # 0.1 s gap, under GAP_TOLERANCE_S
    assert writer.frames_written == 200


def test_close_pads_to_wall_clock(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK), now=0.1)
    writer.close(now=2.0)
    assert read(writer.path)[2] == 2000


def test_write_before_start_or_after_close_is_ignored(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, RATE)
    w.write(pcm(CHUNK), now=0.1)  # not started
    assert w.frames_written == 0
    w.start(0.0)
    w.close(now=0.0)
    w.close(now=5.0)  # second close is a no-op
    w.write(pcm(CHUNK), now=0.1)
    assert read(w.path)[2] == 0


def test_level_peak_resets_after_read(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK, 16384), now=0.1)
    writer.write(pcm(CHUNK, -8192), now=0.2)
    assert writer.read_level() == pytest.approx(0.5)
    assert writer.read_level() == 0.0


def test_stereo_frame_size(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "s.wav", 2, RATE)
    w.start(0.0)
    w.write(pcm(CHUNK * 2), now=0.1)  # 200 samples = 100 stereo frames
    w.close(now=0.1)
    assert read(w.path) == (2, RATE, 100)


def test_disk_full_keeps_written_audio_and_stops(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK, 100), now=0.1)
    writer._wf.writeframes = fail_with(OSError(errno.ENOSPC, "No space left on device"))  # type: ignore[method-assign]
    writer.write(pcm(CHUNK, 100), now=0.2)
    assert writer.disk_full and writer.closed
    assert writer.frames_written == CHUNK
    writer.write(pcm(CHUNK, 100), now=0.3)  # ignored, no crash
    writer.close(now=9.0)  # no padding after disk full
    assert read(writer.path)[2] == CHUNK


@pytest.mark.parametrize("winerror", [112, 39])
def test_windows_disk_full_codes(writer: TrackWriter, winerror: int) -> None:
    err = OSError(0, "disk full")
    err.winerror = winerror  # type: ignore[attr-defined]
    writer._wf.writeframes = fail_with(err)  # type: ignore[method-assign]
    writer.write(pcm(CHUNK), now=0.1)
    assert writer.disk_full


def test_disk_full_while_padding_at_close(writer: TrackWriter) -> None:
    writer.write(pcm(CHUNK), now=0.1)
    writer._wf.writeframes = fail_with(OSError(errno.ENOSPC, "full"))  # type: ignore[method-assign]
    writer.close(now=5.0)
    assert writer.disk_full and writer.closed


def make_wav(path: Path, rate: int, channels: int, seconds: float) -> int:
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        for i in range(0, n, 4800):
            frames = b"".join(
                int(8000 * math.sin(2 * math.pi * 440 * (i + k) / rate)).to_bytes(
                    2, "little", signed=True
                )
                * channels
                for k in range(min(4800, n - i))
            )
            w.writeframes(frames)
    return n


def zero_header_sizes(path: Path) -> None:
    raw = bytearray(path.read_bytes())
    raw[4:8] = bytes(4)  # RIFF size
    raw[40:44] = bytes(4)  # data size
    path.write_bytes(raw)


def test_convert_48k_stereo_to_16k_mono(tmp_path: Path) -> None:
    src, dst = tmp_path / "mic.capture.wav", tmp_path / "mic.wav"
    n = make_wav(src, 48000, 2, 3.0)
    frames = convert_to_16k_mono(src, dst)
    channels, rate, count = read(dst)
    assert (channels, rate) == (1, 16000)
    assert abs(count / 16000 - n / 48000) < 0.02
    assert frames == count
    assert not src.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["mic.wav"]


def test_convert_failure_keeps_capture_and_old_dst(tmp_path: Path) -> None:
    src, dst = tmp_path / "cap.wav", tmp_path / "mic.wav"
    src.write_bytes(b"not audio at all")
    dst.write_bytes(b"old")
    with pytest.raises(Exception):  # noqa: B017  PyAV's error type depends on the file
        convert_to_16k_mono(src, dst)
    assert src.read_bytes() == b"not audio at all"
    assert dst.read_bytes() == b"old"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cap.wav", "mic.wav"]


def test_convert_rejects_same_file(tmp_path: Path) -> None:
    make_wav(tmp_path / "a.wav", 16000, 1, 0.1)
    with pytest.raises(ValueError):
        convert_to_16k_mono(tmp_path / "a.wav", tmp_path / "a.wav")
    assert (tmp_path / "a.wav").exists()


def test_repair_zeroed_header(tmp_path: Path) -> None:
    p = tmp_path / "crash.wav"
    make_wav(p, 16000, 1, 0.5)
    zero_header_sizes(p)
    with open(p, "ab") as f:
        f.write(b"\x01")  # a partial frame left by the crash
    assert repair_wav_header(p) == 8000
    assert read(p) == (1, 16000, 8000)


def test_repair_keeps_a_good_file_as_is(tmp_path: Path) -> None:
    p = tmp_path / "ok.wav"
    make_wav(p, 16000, 1, 0.25)
    before = p.read_bytes()
    repair_wav_header(p)
    assert p.read_bytes() == before


def test_repair_rejects_non_wav(tmp_path: Path) -> None:
    p = tmp_path / "x.wav"
    p.write_bytes(b"hello")
    with pytest.raises(ValueError):
        repair_wav_header(p)


def test_repaired_capture_converts(tmp_path: Path) -> None:
    # The B17 path: crashed capture -> repair -> convert.
    src, dst = tmp_path / "cap.wav", tmp_path / "mic.wav"
    make_wav(src, 48000, 2, 1.0)
    zero_header_sizes(src)
    repair_wav_header(src)
    convert_to_16k_mono(src, dst)
    assert abs(read(dst)[2] - 16000) <= 320


def test_is_disk_full() -> None:
    assert audio_files.is_disk_full(OSError(errno.ENOSPC, "x"))
    assert not audio_files.is_disk_full(OSError(errno.EACCES, "x"))
