"""Local transcription logic (B5): Whisper loading, per-track transcription, echo removal, merging.

Reused from prototype/meeting_recorder.py (Segment, load_whisper, wav_has_sound, transcribe_track,
remove_echo, merge_segments, fmt_time, format_transcript). Changes: speakers are the keys "me" and
"others" (display names are applied only at read time), progress goes through a callback, failures
carry the track and percent reached, and echo removal is always on.

Import style: `import faster_whisper` and `faster_whisper.WhisperModel(...)` at call time, so the
test fakes (which patch the library itself) are used. Never import WhisperModel by name at the top.
"""

import array
import difflib
import logging
import re
import threading
import wave
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import faster_whisper
import faster_whisper.utils
import httpx2
import huggingface_hub.errors
import numpy as np

from tala import config
from tala.storage import RawSegment, StoredSegment

log = logging.getLogger(__name__)

Track = Literal["me", "others"]
# Fixed labels in transcript.txt; the "Me" display name from Settings is never written to files.
LABELS: dict[str, str] = {"me": "Me", "others": "Others"}

# Callback (track, percent 0-100, words so far). Called from the worker thread.
ProgressCallback = Callable[[Track, int, int], None]

WHISPER_OUT_OF_MEMORY = "WHISPER_OUT_OF_MEMORY"
TRANSCRIPTION_ERROR = "TRANSCRIPTION_ERROR"


class TranscriptionFailed(Exception):
    """A track stopped early. `code` is the contract error code; `partial` keeps what was done."""

    def __init__(
        self, code: str, track: Track, percent: int, partial: list[RawSegment], cause: BaseException
    ) -> None:
        super().__init__(f"{code} on {track} at {percent}%: {cause}")
        self.code = code
        self.track = track
        self.percent = percent
        self.partial = partial


def is_out_of_memory(exc: BaseException) -> bool:
    """MemoryError, or a CTranslate2 RuntimeError such as "CUDA failed with error out of memory"."""
    if isinstance(exc, MemoryError):
        return True
    text = str(exc).lower()
    needles = ("out of memory", "bad_alloc", "bad allocation", "alloc_failed")  # last: cuBLAS/cuDNN
    return isinstance(exc, RuntimeError) and any(n in text for n in needles)


# ---------- model loading ----------

_whisper_cache: dict[tuple[str, str], Any] = {}
_cache_lock = threading.Lock()


def models_dir() -> Path:
    # Under the data dir, not the Hugging Face cache, so the packaged app finds the models (B12).
    return config.data_dir() / "models"


def _cuda_available() -> bool:
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:  # noqa: BLE001 - no CUDA build or driver: just use the CPU
        return False


def clear_model_cache() -> None:
    with _cache_lock:
        _whisper_cache.clear()


def model_ready(name: str) -> bool:
    """True when the model files are already on disk (B12). Never downloads, never loads."""
    try:
        path = faster_whisper.utils.download_model(
            name, cache_dir=str(models_dir()), local_files_only=True
        )
        # A half-downloaded model has a folder but no weights file.
        return (Path(path) / "model.bin").is_file()
    except Exception:  # noqa: BLE001 - any failure means "not ready"
        return False


# Not a GPU problem: a retry on the CPU would hit the same missing files or network.
_NOT_GPU_ERRORS = (
    huggingface_hub.errors.LocalEntryNotFoundError,
    huggingface_hub.errors.HfHubHTTPError,
    httpx2.TransportError,
    ConnectionError,
)


def _warm_up(model: Any) -> None:
    """Transcribe 1 s of silence so a broken CUDA setup (missing cuBLAS DLL) fails here."""
    segments, _ = model.transcribe(np.zeros(16000, np.float32), language="en", vad_filter=False)
    list(segments)


def load_whisper(model_name: str, device: str = "auto", local_files_only: bool = True) -> Any:
    """Load and cache one model (loading a different one replaces it and frees its memory).

    `local_files_only=True` (default) never downloads and never touches the network; the one-time
    download is an explicit `local_files_only=False`. To ask "is the model on disk?" without
    loading it, use `model_ready()`.
    """
    key = (model_name, device)
    with _cache_lock:
        if key in _whisper_cache:
            return _whisper_cache[key]
        _whisper_cache.clear()
        if device == "auto":
            device = "cuda" if _cuda_available() else "cpu"
        compute = "float16" if device == "cuda" else "int8"
        kw: dict[str, Any] = {
            "download_root": str(models_dir()),
            "local_files_only": local_files_only,
        }
        log.info("Loading Whisper %s on %s", model_name, device)
        try:
            model = faster_whisper.WhisperModel(
                model_name, device=device, compute_type=compute, **kw
            )
            if device == "cuda":
                _warm_up(model)
        except Exception as e:
            if device != "cuda" or isinstance(e, _NOT_GPU_ERRORS):
                raise
            # GPU present but unusable (driver, CUDA libs, out of VRAM): fall back to the CPU.
            log.warning("GPU did not work for Whisper, falling back to CPU", exc_info=True)
            model = faster_whisper.WhisperModel(model_name, device="cpu", compute_type="int8", **kw)
        _whisper_cache[key] = model
        return model


# ---------- per-track transcription ----------


def wav_has_sound(path: Path, threshold: float = 0.002) -> bool:
    """Quick check so a silent track isn't sent through Whisper."""
    try:
        with wave.open(str(path), "rb") as wf:
            if wf.getsampwidth() != 2:
                return True
            while True:
                data = wf.readframes(wf.getframerate() * 10)
                if not data:
                    return False
                samples = array.array("h", data)
                if max(max(samples), -min(samples)) / 32768.0 > threshold:
                    return True
    except (wave.Error, EOFError):
        return True  # not a plain WAV; let Whisper decide


_CJK = re.compile("[぀-ヿ㐀-䶿一-鿿가-힯]")


def count_words(text: str) -> int:
    """Spaced words, plus one per Japanese/Chinese/Korean character (no spaces there)."""
    return len(_CJK.findall(text)) + len(_CJK.sub(" ", text).split())


def transcribe_track(
    model: Any,
    path: Path,
    track: Track,
    language: str | None,
    on_progress: ProgressCallback | None = None,
) -> list[RawSegment]:
    """Transcribe one WAV. `language` None = detect. Reports (track, percent, words) per segment.

    On failure raises TranscriptionFailed with the segments finished so far and the percent reached.
    """
    out: list[RawSegment] = []
    words = 0
    percent = 0

    callback_failed = False

    def report() -> None:
        nonlocal callback_failed
        if not on_progress:
            return
        try:
            on_progress(track, percent, words)
        except Exception:  # noqa: BLE001 - a broken listener must not abort the transcription
            if not callback_failed:
                callback_failed = True
                log.warning(
                    "Progress callback failed on %s track; continuing", track, exc_info=True
                )

    try:
        report()
        segments, info = model.transcribe(
            str(path),
            language=language,
            vad_filter=True,
            beam_size=5,
            condition_on_previous_text=False,  # reduces repeated/hallucinated lines
        )
        # The segments are a lazy generator: the work happens while we consume it.
        total = max(getattr(info, "duration", 0) or 0, 1)
        for s in segments:
            # a lone surrogate can't be saved as UTF-8: swap it for a replacement character
            text = s.text.strip().encode("utf-8", "replace").decode("utf-8")
            if text:
                out.append(RawSegment(float(s.start), float(s.end), text))
                words += count_words(text)
            percent = max(percent, min(99, int(100 * s.end / total)))  # 100 only when really done
            report()
    except Exception as e:  # noqa: BLE001 - classified below; the caller keeps the partial result
        code = WHISPER_OUT_OF_MEMORY if is_out_of_memory(e) else TRANSCRIPTION_ERROR
        log.exception("Transcription of %s track failed at %d%%", track, percent)
        raise TranscriptionFailed(code, track, percent, out, e) from e
    percent = 100
    report()
    return out


# ---------- echo removal, merging, formatting ----------

_WORD = re.compile(r"[\w'’]+", re.UNICODE)


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("’", "'"))


def remove_echo(
    mine: Sequence[StoredSegment],
    others: Sequence[StoredSegment],
    pad: float = 1.5,
    min_match: float = 0.6,
) -> list[StoredSegment]:
    """Drop mic segments that mostly repeat what the computer audio said at the same time.

    Without headphones, your mic also picks up the other participants from your
    speakers, which would otherwise show up twice in the transcript.
    """
    kept: list[StoredSegment] = []
    dropped = 0
    for m in mine:
        mw = _words(m.text)
        if not mw:
            continue
        near = [o for o in others if o.start_s < m.end_s + pad and o.end_s > m.start_s - pad]
        if near:
            if len(mw) <= 2:
                # A short reply ("Yes.") is echo only if one nearby line says the same as a whole.
                is_echo = any(
                    difflib.SequenceMatcher(None, mw, _words(o.text)).ratio() >= 0.8 for o in near
                )
            else:
                ow = _words(" ".join(o.text for o in near))
                sm = difflib.SequenceMatcher(None, mw, ow, autojunk=False)
                matched = sum(b.size for b in sm.get_matching_blocks())
                is_echo = matched / len(mw) >= min_match
            if is_echo:
                dropped += 1
                continue
        kept.append(m)
    if dropped:
        log.info("Removed %d echo lines from the mic track", dropped)  # count only, never text
    return kept


def merge_segments(segments: Iterable[StoredSegment], join_gap: float = 1.5) -> list[StoredSegment]:
    """Sort by time and join consecutive lines from the same speaker."""
    merged: list[StoredSegment] = []
    for s in sorted(segments, key=lambda x: (x.start_s, x.end_s)):
        if merged and merged[-1].speaker == s.speaker and s.start_s - merged[-1].end_s <= join_gap:
            last = merged[-1]
            merged[-1] = StoredSegment(
                last.start_s, max(last.end_s, s.end_s), last.speaker, f"{last.text} {s.text}"
            )
        else:
            merged.append(s)
    return merged


@dataclass(frozen=True)
class TranscriptResult:
    segments: list[StoredSegment]  # merged, in time order; empty means no speech
    talk_s: dict[str, float]  # per track, after echo removal, before merging
    words: dict[str, int]  # per track, after echo removal


def build_transcript(raw: dict[Track, list[RawSegment]]) -> TranscriptResult:
    """Echo removal (always on), talk time, then merge. Missing tracks count as empty."""
    per: dict[Track, list[StoredSegment]] = {
        t: [StoredSegment(r.start_s, r.end_s, t, r.text) for r in raw.get(t, [])]
        for t in ("me", "others")
    }
    per["me"] = remove_echo(per["me"], per["others"])
    # Talk time is measured before merging: merging bridges gaps that aren't speech.
    talk = {t: sum(max(0.0, s.end_s - s.start_s) for s in segs) for t, segs in per.items()}
    words = {t: sum(count_words(s.text) for s in segs) for t, segs in per.items()}
    return TranscriptResult(merge_segments(per["me"] + per["others"]), talk, words)


def fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def format_transcript(segments: Sequence[StoredSegment]) -> str:
    if not segments:
        return ""
    return (
        "\n".join(f"[{fmt_time(s.start_s)}] {LABELS[s.speaker]}: {s.text}" for s in segments) + "\n"
    )
