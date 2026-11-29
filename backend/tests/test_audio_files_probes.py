"""B4 probes: edge cases around TrackWriter, convert_to_16k_mono and repair_wav_header."""

import errno
import io
import logging
import os
import struct
import wave
from pathlib import Path
from typing import Any

import av
import pytest

from tala import audio_files, fsutil
from tala.audio_files import TrackWriter, convert_to_16k_mono, is_disk_full, repair_wav_header


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fsutil, "RETRY_DELAY", 0)


def pcm(frames: int, amp: int = 0, channels: int = 1) -> bytes:
    return amp.to_bytes(2, "little", signed=True) * (frames * channels)


def raw_wav(
    data: bytes,
    *,
    rate: int = 16000,
    channels: int = 1,
    bits: int = 16,
    tag: int = 1,
    before_data: bytes = b"",
    after_data: bytes = b"",
    sizes: bool = True,
) -> bytes:
    """Build a WAV byte string by hand. sizes=False zeroes the RIFF and data sizes (crash)."""
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + before_data
    body += b"data" + struct.pack("<I", len(data) if sizes else 0) + data + after_data
    return b"RIFF" + struct.pack("<I", len(body) if sizes else 0) + body


def nframes(path: Path) -> int:
    with wave.open(str(path), "rb") as w:
        return w.getnframes()


def put(tmp_path: Path, name: str, blob: bytes) -> Path:
    p = tmp_path / name
    p.write_bytes(blob)
    return p


# ---- TrackWriter ----------------------------------------------------------------------------


def test_one_hour_gap_is_written_in_small_chunks(tmp_path: Path) -> None:
    # Laptop sleep: 1 h at 48 kHz stereo is 691 MB of silence. It must not be one huge write.
    w = TrackWriter(tmp_path / "t.wav", 2, 48000)
    w.start(0.0)
    sizes: list[int] = []
    w._wf.writeframes = lambda b: sizes.append(len(b))  # type: ignore[method-assign]
    w.write(pcm(480, channels=2), now=3600.0)
    assert w.frames_written == 3600 * 48000
    assert max(sizes) <= (1 << 15) * 4 and len(sizes) > 100
    w._wf.close = lambda: None  # type: ignore[method-assign]


def test_clock_going_backwards_writes_data_without_padding(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.start(10.0)
    w.write(pcm(100), now=5.0)  # now before t0
    w.write(pcm(100), now=4.0)
    w.close(now=1.0)  # close must not pad or fail
    assert nframes(w.path) == 200


def test_gap_exactly_at_tolerance_is_not_padded(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.start(0.0)
    w.write(pcm(100), now=0.5)  # chunk should start at 0.4 s: padded to 500 frames
    assert w.frames_written == 500
    w.write(pcm(100), now=0.8)  # gap = 800 - 100 - 500 = 200, not > 200
    assert w.frames_written == 600
    w.close(now=0.6)


def test_level_for_16_bit_stereo_uses_both_channels_and_full_scale(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 2, 1000)
    w.start(0.0)
    frames = struct.pack("<hhhh", 0, -32768, 100, 0)  # right channel hits full-scale negative
    w.write(frames, now=0.002)
    assert w.read_level() == 1.0
    w.close(now=0.002)


def test_silent_chunk_has_level_zero(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.start(0.0)
    w.write(pcm(100), now=0.1)
    assert w.read_level() == 0.0
    w.close(now=0.1)


def test_odd_byte_length_drops_the_trailing_byte(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 2, 1000)
    w.start(0.0)
    w.write(pcm(3, 1000, 2) + b"\x7f", now=0.003)  # 3 stereo frames + 1 stray byte
    w.close(now=0.003)
    assert nframes(w.path) == 3


def test_chunk_smaller_than_a_frame_is_ignored(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 2, 1000)
    w.start(0.0)
    w.write(b"\x01\x02\x03", now=0.1)
    assert w.frames_written == 0 and w.read_level() == 0.0
    w.close(now=0.0)


def test_close_after_disk_full_is_a_no_op(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.start(0.0)
    w.write(pcm(100), now=0.1)

    def boom(_b: bytes) -> None:
        raise OSError(errno.ENOSPC, "full")

    w._wf.writeframes = boom  # type: ignore[method-assign]
    w.write(pcm(100), now=0.2)
    assert w.disk_full and w.closed
    w.close(now=9.0)  # must not raise or pad
    assert nframes(w.path) == 100


def test_other_oserror_is_stored_not_raised(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.start(0.0)
    w.write(pcm(100), now=0.1)
    err = OSError(errno.EACCES, "denied")

    def boom(_b: bytes) -> None:
        raise err

    w._wf.writeframes = boom  # type: ignore[method-assign]
    w.write(pcm(100), now=0.2)  # must not raise: it runs in the audio callback
    assert w.error is err and w.closed and not w.disk_full
    w.write(pcm(100), now=0.3)  # ignored
    w.close(now=9.0)  # no padding over lost audio
    assert nframes(w.path) == 100


def test_size_limit_stops_cleanly_before_the_wav_limit(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.MAX_DATA_BYTES = 400  # 200 frames
    w.start(0.0)
    w.write(pcm(100), now=0.1)
    w.write(pcm(100), now=0.2)
    assert not w.size_limit
    w.write(pcm(100), now=0.3)
    assert w.size_limit and w.closed and w.error is None
    w.close(now=9.0)
    assert nframes(w.path) == 200


def test_size_limit_counts_the_silence_padding(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.MAX_DATA_BYTES = 400
    w.start(0.0)
    w.write(pcm(100), now=0.1)
    w.write(pcm(100), now=5.0)  # 4.8 s of padding would pass the limit
    assert w.size_limit and nframes(w.path) == 100


def test_close_releases_the_file_when_padding_fails_unexpectedly(tmp_path: Path) -> None:
    w = TrackWriter(tmp_path / "t.wav", 1, 1000)
    w.start(0.0)

    def boom(_b: bytes) -> None:
        raise RuntimeError("boom")

    w._wf.writeframes = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        w.close(now=5.0)
    assert w.closed
    w.path.unlink()  # Windows would refuse if the handle were still open


# ---- is_disk_full ---------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="winerror only exists on Windows")
def test_is_disk_full_handle_disk_full_without_errno() -> None:
    assert is_disk_full(OSError(0, "disk full", None, 39))
    assert is_disk_full(OSError(0, "disk full", None, 112))
    assert not is_disk_full(OSError(0, "access denied", None, 5))
    assert not is_disk_full(OSError(errno.EACCES, "denied"))


# ---- convert_to_16k_mono --------------------------------------------------------------------


def silence_wav(path: Path, rate: int, channels: int, seconds: float) -> int:
    n = int(rate * seconds)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(n * channels * 2))
    return n


@pytest.mark.parametrize(
    ("rate", "channels"), [(44100, 1), (16000, 1), (16000, 2), (8000, 1), (96000, 2)]
)
def test_convert_other_rates_keep_length(tmp_path: Path, rate: int, channels: int) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    n = silence_wav(src, rate, channels, 3.0)
    frames = convert_to_16k_mono(src, dst)
    with wave.open(str(dst), "rb") as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, 16000, 2)
        assert w.getnframes() == frames
    assert abs(frames - n * 16000 / rate) <= 320  # 20 ms
    assert not src.exists()


@pytest.mark.parametrize(
    ("bits", "tag", "sample"),
    [(8, 1, b"\x80"), (24, 1, b"\x00\x00\x00"), (32, 1, bytes(4)), (32, 3, bytes(4))],
    ids=["u8", "s24", "s32", "float32"],
)
def test_convert_other_sample_formats(tmp_path: Path, bits: int, tag: int, sample: bytes) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    src.write_bytes(raw_wav(sample * 48000 * 2, rate=48000, channels=2, bits=bits, tag=tag))
    frames = convert_to_16k_mono(src, dst)
    assert abs(frames - 16000) <= 320
    assert nframes(dst) == frames


def test_convert_zero_frame_capture(tmp_path: Path) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    src.write_bytes(raw_wav(b"", rate=48000, channels=2))
    assert convert_to_16k_mono(src, dst) == 0
    assert nframes(dst) == 0


def test_convert_capture_with_odd_trailing_bytes(tmp_path: Path) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    src.write_bytes(raw_wav(bytes(48000 * 4) + b"\x01\x02\x03", rate=48000, channels=2))
    assert abs(convert_to_16k_mono(src, dst) - 16000) <= 320


def test_convert_300_seconds_of_44k_has_no_drift(tmp_path: Path) -> None:
    # 44.1 -> 16 kHz is a non-integer ratio: per-block rounding would add up over a long file.
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    silence_wav(src, 44100, 1, 300.0)
    frames = convert_to_16k_mono(src, dst)
    assert abs(frames - 300 * 16000) <= 320


def test_convert_decodes_lazily(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Frames must be pulled one at a time, not all decoded up front (2 h of audio is ~5 GB).
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    silence_wav(src, 48000, 2, 30.0)
    pulled = {"n": 0, "at_first_write": None}
    real_av_open, real_wave_open = av.open, wave.open

    class FakeContainer:
        def __init__(self, real: Any) -> None:
            self.real = real

        def __enter__(self) -> "FakeContainer":
            return self

        def __exit__(self, *a: object) -> None:
            self.real.close()

        def decode(self, **kw: int):  # noqa: ANN202
            for frame in self.real.decode(**kw):
                pulled["n"] += 1
                yield frame

    class Out:
        def __init__(self, w: wave.Wave_write) -> None:
            self.w = w

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self.w, name)

        def __enter__(self) -> "Out":
            return self

        def __exit__(self, *a: object) -> None:
            self.w.close()

        def writeframes(self, b: bytes) -> None:
            if pulled["at_first_write"] is None:
                pulled["at_first_write"] = pulled["n"]
            self.w.writeframes(b)

    monkeypatch.setattr(av, "open", lambda p: FakeContainer(real_av_open(p)))
    monkeypatch.setattr(
        audio_files.wave,
        "open",
        lambda p, m="rb": Out(real_wave_open(p, m)) if m == "wb" else real_wave_open(p, m),
    )
    convert_to_16k_mono(src, dst)
    assert pulled["n"] > 100  # the file really has many frames
    assert pulled["at_first_write"] is not None and pulled["at_first_write"] <= 5


def test_convert_with_src_held_open_keeps_dst_and_returns(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Windows refuses to delete a file another handle has open. dst is complete, so convert
    # returns normally, logs only the file name and leaves the capture for later cleanup.
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    silence_wav(src, 48000, 1, 1.0)
    with caplog.at_level(logging.WARNING), open(src, "rb"):
        assert convert_to_16k_mono(src, dst) == 16000
        assert src.exists()
    assert nframes(dst) == 16000
    assert not (tmp_path / "b.wav.tmp").exists()
    if os.name == "nt":
        assert src.name in caplog.text and str(tmp_path) not in caplog.text  # name only


def test_convert_retries_a_sharing_violation_on_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    silence_wav(src, 48000, 1, 1.0)
    real, calls = os.replace, {"n": 0}

    def flaky(a: object, b: object) -> None:
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(13, "sharing violation")
        real(a, b)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", flaky)
    assert convert_to_16k_mono(src, dst) == 16000
    assert nframes(dst) == 16000


def test_convert_unrepaired_crash_capture_still_converts(tmp_path: Path) -> None:
    # PyAV reads a zero data size as "until end of file", so repair is not strictly required.
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    src.write_bytes(raw_wav(pcm(48000), rate=48000, sizes=False))
    assert abs(convert_to_16k_mono(src, dst) - 16000) <= 320


def test_convert_with_dst_open_by_a_reader_keeps_src_and_cleans_tmp(tmp_path: Path) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    silence_wav(src, 48000, 1, 1.0)
    silence_wav(dst, 16000, 1, 0.5)
    with open(dst, "rb"):
        try:
            convert_to_16k_mono(src, dst)
        except PermissionError:
            assert src.exists()
            assert not (tmp_path / "b.wav.tmp").exists()
            assert nframes(dst) == 8000
        else:  # a platform that lets replace win
            assert not src.exists()


def test_convert_disk_full_midway_keeps_src_and_old_dst(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src, dst = tmp_path / "a.wav", tmp_path / "b.wav"
    silence_wav(src, 48000, 2, 2.0)
    silence_wav(dst, 16000, 1, 0.5)
    real_open = wave.open

    class Full:
        def __init__(self, w: wave.Wave_write) -> None:
            self.w = w

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self.w, name)

        def __enter__(self) -> "Full":
            return self

        def __exit__(self, *a: object) -> None:
            self.w.close()

        def writeframes(self, _b: bytes) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

    def fake_open(p, mode="rb"):  # noqa: ANN001, ANN202
        w = real_open(p, mode)
        return Full(w) if mode == "wb" else w

    monkeypatch.setattr(audio_files.wave, "open", fake_open)
    with pytest.raises(OSError) as ei:
        convert_to_16k_mono(src, dst)
    assert is_disk_full(ei.value)
    monkeypatch.undo()
    assert src.exists() and nframes(dst) == 8000
    assert not (tmp_path / "b.wav.tmp").exists()


def test_convert_missing_src_raises_and_leaves_no_tmp(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        convert_to_16k_mono(tmp_path / "nope.wav", tmp_path / "b.wav")
    assert list(tmp_path.iterdir()) == []


# ---- repair_wav_header ----------------------------------------------------------------------


def test_repair_skips_list_chunk_before_data(tmp_path: Path) -> None:
    list_chunk = b"LIST" + struct.pack("<I", 5) + b"INFOx" + b"\x00"  # odd size + pad byte
    p = put(tmp_path, "a.wav", raw_wav(pcm(100), before_data=list_chunk, sizes=False))
    assert repair_wav_header(p) == 100
    assert nframes(p) == 100


def test_repair_cuts_trailing_partial_frame(tmp_path: Path) -> None:
    p = put(tmp_path, "a.wav", raw_wav(pcm(10, 5, 2) + b"\x01\x02", channels=2, sizes=False))
    assert repair_wav_header(p) == 10
    assert nframes(p) == 10


def test_repair_header_only_file_gives_zero_frames(tmp_path: Path) -> None:
    p = put(tmp_path, "a.wav", raw_wav(b"", sizes=False))
    assert repair_wav_header(p) == 0
    assert nframes(p) == 0


@pytest.mark.parametrize("blob", [b"", b"RIFF", b"RIFF\0\0\0\0WAVE", b"RIFF\0\0\0\0WAVEfmt "])
def test_repair_truncated_files_raise_value_error(tmp_path: Path, blob: bytes) -> None:
    with pytest.raises(ValueError):
        repair_wav_header(put(tmp_path, "a.wav", blob))


def test_repair_file_cut_inside_fmt_chunk_raises_value_error(tmp_path: Path) -> None:
    good = raw_wav(pcm(10), sizes=False)
    p = put(tmp_path, "a.wav", good[:30])  # fmt chunk only half there
    with pytest.raises(ValueError):
        repair_wav_header(p)


def test_repair_data_before_fmt_raises_value_error(tmp_path: Path) -> None:
    blob = b"RIFF\0\0\0\0WAVE" + b"data" + struct.pack("<I", 4) + bytes(4)
    with pytest.raises(ValueError):
        repair_wav_header(put(tmp_path, "a.wav", blob))


def test_repair_then_convert_roundtrip_with_list_chunk(tmp_path: Path) -> None:
    list_chunk = b"LIST" + struct.pack("<I", 4) + b"INFO"
    blob = raw_wav(pcm(4800, 100, 2), rate=48000, channels=2, before_data=list_chunk, sizes=False)
    p = put(tmp_path, "a.wav", blob)
    repair_wav_header(p)
    assert abs(convert_to_16k_mono(p, tmp_path / "o.wav") - 1600) <= 320


def test_repair_leaves_a_valid_file_with_trailing_chunk_alone(tmp_path: Path) -> None:
    tail = b"LIST" + struct.pack("<I", 4) + b"INFO"
    blob = raw_wav(pcm(100), after_data=tail)
    p = put(tmp_path, "a.wav", blob)
    assert repair_wav_header(p) == 100
    assert p.read_bytes() == blob


def test_repair_over_4gb_raises_value_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class FakeFile(io.BytesIO):
        def fileno(self) -> int:
            return 99

        def truncate(self, size: int | None = None) -> int:
            return 0

        def __enter__(self) -> "FakeFile":
            return self

        def __exit__(self, *a: object) -> None:
            return None

    f = FakeFile(raw_wav(pcm(10), sizes=False))
    monkeypatch.setattr(audio_files, "open", lambda *a, **k: f, raising=False)

    class St:
        st_size = 5 * 2**30

    monkeypatch.setattr(audio_files.os, "fstat", lambda _fd: St())
    with pytest.raises(ValueError):
        repair_wav_header(tmp_path / "x.wav")


def test_repair_header_claiming_more_than_the_file_holds(tmp_path: Path) -> None:
    blob = bytearray(raw_wav(pcm(100)))
    blob[40:44] = struct.pack("<I", 100_000)  # data size field
    p = put(tmp_path, "a.wav", bytes(blob))
    assert repair_wav_header(p) == 100
    assert nframes(p) == 100


def test_repair_keeps_declared_size_when_it_fits(tmp_path: Path) -> None:
    tail = b"LIST" + struct.pack("<I", 4) + b"INFO"
    blob = bytearray(raw_wav(pcm(100), after_data=tail))
    blob[40:44] = struct.pack("<I", 150)  # 75 frames declared, 100 on disk, chunk after
    p = put(tmp_path, "a.wav", bytes(blob))
    assert repair_wav_header(p) == 75
    assert p.stat().st_size == len(blob)  # nothing cut
