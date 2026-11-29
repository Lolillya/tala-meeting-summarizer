"""Capture-file writing, 16 kHz mono conversion and WAV crash repair (contract v1.0, files).

Import style: `import av` at module level and `av.open(...)` / `av.AudioResampler(...)` at call
time, so tests can patch `av.open` (see tests/conftest.py).
"""

import array
import errno
import itertools
import logging
import os
import struct
import threading
import time
import wave
from pathlib import Path

import av

from tala.fsutil import retry_on_permission_error

log = logging.getLogger(__name__)

TARGET_RATE = 16000
# Windows codes for "disk full": ERROR_HANDLE_DISK_FULL (39) and ERROR_DISK_FULL (112).
_WIN_DISK_FULL = (39, 112)


def is_disk_full(err: OSError) -> bool:
    return err.errno == errno.ENOSPC or getattr(err, "winerror", None) in _WIN_DISK_FULL


class TrackWriter:
    """Writes one audio source to a 16-bit WAV file.

    Windows only delivers computer-audio (loopback) frames while something is
    actually playing. Without correction, every silent stretch would be cut out
    of the file and the timestamps of that track would drift away from the
    mic track. So each chunk is placed by wall-clock time, and gaps are filled
    with silence.

    write() runs in the audio callback, so it never raises. If a write fails, the writer closes
    the file (keeping what was written) and ignores further data. It sets `disk_full` for a full
    disk, `error` (the OSError) for any other failure, and `size_limit` when the next write would
    pass the 4 GiB WAV limit.
    """

    GAP_TOLERANCE_S = 0.2
    MAX_DATA_BYTES: int = 0xFFFFFFFF - 44  # WAV sizes are 32-bit; 44 bytes of header

    def __init__(self, path: Path, channels: int, rate: int):
        self.path = Path(path)
        self.channels = channels
        self.rate = rate
        self.frame_bytes = channels * 2
        self._wf = wave.open(str(self.path), "wb")
        self._wf.setnchannels(channels)
        self._wf.setsampwidth(2)
        self._wf.setframerate(rate)
        self._lock = threading.Lock()
        self._t0: float | None = None
        self.frames_written = 0
        self.level = 0.0  # peak level since last read, 0..1
        self.closed = False
        self.disk_full = False
        self.error: OSError | None = None
        self.size_limit = False

    def start(self, t0: float) -> None:
        self._t0 = t0

    def _expected_frames(self, now: float) -> int:
        assert self._t0 is not None
        return int((now - self._t0) * self.rate)

    def _write_silence(self, frames: int) -> None:
        chunk = 1 << 15
        while frames > 0:
            n = min(frames, chunk)
            self._wf.writeframes(b"\x00" * (n * self.frame_bytes))
            self.frames_written += n
            frames -= n

    def _close_file(self) -> None:
        # Closing patches the header in place; it can fail on a full disk, but the file handle
        # is released anyway and repair_wav_header() can fix the sizes later.
        try:
            self._wf.close()
        except OSError:
            pass
        self.closed = True

    def _on_write_error(self, err: OSError) -> None:
        if is_disk_full(err):
            self.disk_full = True
        else:
            self.error = err
            log.warning("capture write failed for %s: %s", self.path.name, type(err).__name__)
        self._close_file()

    def _over_limit(self, frames: int) -> bool:
        """True (and the file is closed) if `frames` more would pass the WAV size limit."""
        if (self.frames_written + frames) * self.frame_bytes <= self.MAX_DATA_BYTES:
            return False
        self.size_limit = True
        self._close_file()
        return True

    def write(self, data: bytes, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        n = len(data) // self.frame_bytes
        if n == 0:
            return
        with self._lock:
            if self._t0 is None or self.closed:
                return
            try:
                # This chunk ended at `now`, so it should start n frames earlier.
                gap = self._expected_frames(now) - n - self.frames_written
                pad = gap if gap > self.rate * self.GAP_TOLERANCE_S else 0
                if self._over_limit(pad + n):
                    return
                if pad:
                    self._write_silence(pad)
                self._wf.writeframes(data[: n * self.frame_bytes])
                self.frames_written += n
            except OSError as e:
                self._on_write_error(e)
                return
            samples = array.array("h", data[: n * self.frame_bytes])
            peak = max(max(samples), -min(samples)) / 32768.0
            self.level = max(self.level, peak)

    def read_level(self) -> float:
        with self._lock:
            lvl, self.level = self.level, 0.0
        return lvl

    def close(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if self.closed:
                return
            try:
                if self._t0 is not None:
                    gap = self._expected_frames(now) - self.frames_written
                    if gap > 0 and not self._over_limit(gap):
                        self._write_silence(gap)
            except OSError as e:
                self._on_write_error(e)
            finally:
                if not self.closed:  # always release the file, or Windows keeps it locked
                    self._close_file()


def convert_to_16k_mono(src: Path, dst: Path) -> int:
    """Stream the capture file `src` into a 16 kHz mono 16-bit WAV `dst`, then delete `src`.

    Decodes frame by frame, so a 480 MB capture never sits in memory. `dst` is written to a temp
    file and swapped in with `os.replace`: a crash or error leaves the old `dst` (if any) and the
    capture untouched. If `src` can't be deleted afterwards (another program holds it), `dst` is
    still good: a warning is logged and the capture is left for later cleanup. Returns the number
    of 16 kHz frames written.
    """
    src, dst = Path(src), Path(dst)
    if src.resolve() == dst.resolve():
        raise ValueError("src and dst must be different files")
    tmp = dst.with_name(dst.name + ".tmp")
    frames = 0
    try:
        with av.open(str(src)) as container, wave.open(str(tmp), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(TARGET_RATE)
            resampler = av.AudioResampler(format="s16", layout="mono", rate=TARGET_RATE)
            for decoded in itertools.chain(
                container.decode(audio=0), [None]
            ):  # None flushes the resampler
                for frame in resampler.resample(decoded):
                    # The plane can be padded past the real samples; keep only the samples.
                    out.writeframes(bytes(frame.planes[0])[: frame.samples * 2])
                    frames += frame.samples
        retry_on_permission_error(lambda: os.replace(tmp, dst))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        retry_on_permission_error(src.unlink)
    except PermissionError:
        log.warning("could not delete capture file %s", src.name)
    return frames


def repair_wav_header(path: Path) -> int:
    """Rebuild the RIFF and data sizes from the file size after a crash. Returns the frame count.

    After a crash the header sizes are stale: `wave` patches them on every write, so they can
    lag behind what reached the disk, or claim more than the file holds. If the declared data
    size is non-zero and fits inside the file, it is kept (a chunk after the data is not audio).
    Otherwise the data runs to the end of the file. A trailing partial frame is cut off. Raises
    ValueError when the file is not a PCM WAV with a data chunk, is cut inside fmt or is over
    4 GiB.
    """
    with open(path, "r+b") as f:
        size = os.fstat(f.fileno()).st_size
        head = f.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError("Not a WAV file")
        block_align = 0
        pos = 12
        while pos + 8 <= size:
            f.seek(pos)
            chunk_id, chunk_size = struct.unpack("<4sI", f.read(8))
            if chunk_id == b"fmt ":
                fmt = f.read(16)
                if len(fmt) < 16:
                    raise ValueError("WAV fmt chunk is cut short")
                block_align = struct.unpack("<H", fmt[12:14])[0]
            elif chunk_id == b"data":
                if not block_align:
                    raise ValueError("WAV has no fmt chunk before its data")
                declared_fits = 0 < chunk_size <= size - pos - 8
                data_len = (chunk_size if declared_fits else size - pos - 8) // block_align
                data_len *= block_align
                if pos + data_len > 0xFFFFFFFF:
                    raise ValueError("WAV is over 4 GiB")
                if not declared_fits:
                    f.truncate(pos + 8 + data_len)
                f.seek(pos + 4)
                f.write(struct.pack("<I", data_len))
                f.seek(4)
                f.write(struct.pack("<I", (size if declared_fits else pos + 8 + data_len) - 8))
                return data_len // block_align
            pos += 8 + chunk_size + (chunk_size & 1)
    raise ValueError("WAV has no data chunk")
