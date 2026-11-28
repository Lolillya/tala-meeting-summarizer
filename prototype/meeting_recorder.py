"""
Tala: meeting notes for Windows
=================================

Records your microphone and your computer's audio (what you hear in Teams,
Zoom, Meet...) at the same time, transcribes both locally with Whisper, and
asks Claude to write meeting minutes from the transcript.

Because your mic and the computer audio are recorded as separate tracks, the
transcript can tell "you" apart from "everyone else" without a meeting bot.

Usage
-----
    python meeting_recorder.py                  open the app window
    python meeting_recorder.py --file call.mp3  transcribe + summarize an existing recording
    python meeting_recorder.py --process DIR    re-run transcription/minutes for a recorded meeting folder
    python meeting_recorder.py --summarize DIR  re-run only the Claude minutes (keeps the transcript)
    python meeting_recorder.py --devices        list audio devices
"""

from __future__ import annotations

import argparse
import array
import datetime as dt
import difflib
import json
import os
import re
import shutil
import sys
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"

DEFAULT_CONFIG = {
    # Where meeting folders are saved.
    "output_folder": "~/Documents/Meeting Notes",
    # Your name, used as the speaker label for your microphone track.
    "your_name": "Me",
    # Label for everything heard through the computer (other participants).
    "others_label": "Others",
    # Whisper model: tiny, base, small, medium, large-v3, large-v3-turbo.
    # Bigger = more accurate but slower. "small" is a good start on a laptop CPU.
    "whisper_model": "small",
    # "auto" uses an NVIDIA GPU if one is available, otherwise the CPU.
    "whisper_device": "auto",
    # Spoken language code, e.g. "en" or "tl". null = detect automatically.
    "language": None,
    # Claude model used to write the minutes.
    "claude_model": "claude-sonnet-5-5",
    "max_summary_tokens": 4000,
    # Language the minutes are written in.
    "minutes_language": "English",
    # Drop mic lines that are just the other people's voices leaking from
    # your speakers into your mic (happens when you don't wear headphones).
    "remove_echo": True,
    # Keep the .wav files after the minutes are written.
    "keep_audio": True,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def output_root(cfg: dict) -> Path:
    root = Path(os.path.expandvars(os.path.expanduser(cfg["output_folder"])))
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_name(text: str, fallback: str = "Meeting") -> str:
    text = re.sub(r"[/\\|]", "-", text)
    text = re.sub(r'[<>:"?*\x00-\x1f]', "", text).strip().rstrip(".")
    return (text or fallback)[:60]


def new_meeting_folder(cfg: dict, title: str) -> Path:
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H%M")
    folder = output_root(cfg) / f"{stamp} {safe_name(title)}"
    n = 2
    base = folder
    while folder.exists():
        folder = base.with_name(f"{base.name} ({n})")
        n += 1
    folder.mkdir(parents=True)
    return folder


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------

class TrackWriter:
    """Writes one audio source to a 16-bit WAV file.

    Windows only delivers computer-audio (loopback) frames while something is
    actually playing. Without correction, every silent stretch would be cut out
    of the file and the timestamps of that track would drift away from the
    mic track. So each chunk is placed by wall-clock time, and gaps are filled
    with silence.
    """

    GAP_TOLERANCE_S = 0.2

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

    def start(self, t0: float) -> None:
        self._t0 = t0

    def _expected_frames(self, now: float) -> int:
        return int((now - self._t0) * self.rate)

    def _write_silence(self, frames: int) -> None:
        chunk = 1 << 15
        while frames > 0:
            n = min(frames, chunk)
            self._wf.writeframes(b"\x00" * (n * self.frame_bytes))
            self.frames_written += n
            frames -= n

    def write(self, data: bytes, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        n = len(data) // self.frame_bytes
        if n == 0:
            return
        with self._lock:
            if self._t0 is None or self.closed:
                return
            # This chunk ended at `now`, so it should start n frames earlier.
            gap = self._expected_frames(now) - n - self.frames_written
            if gap > self.rate * self.GAP_TOLERANCE_S:
                self._write_silence(gap)
            self._wf.writeframes(data[: n * self.frame_bytes])
            self.frames_written += n
            samples = array.array("h", data[: n * self.frame_bytes])
            peak = max(max(samples), -min(samples)) / 32768.0
            self.level = max(self.level, peak)

    def read_level(self) -> float:
        lvl, self.level = self.level, 0.0
        return lvl

    def close(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if self.closed:
                return
            if self._t0 is not None:
                gap = self._expected_frames(now) - self.frames_written
                if gap > 0:
                    self._write_silence(gap)
            self._wf.close()
            self.closed = True


class Recorder:
    """Records the default microphone and the default speakers (WASAPI loopback)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.mic_writer: TrackWriter | None = None
        self.sys_writer: TrackWriter | None = None
        self._streams = []
        self._pa = None
        self.started_at: float | None = None
        self.warnings: list[str] = []

    @staticmethod
    def find_devices(pa):
        import pyaudiowpatch as pyaudio

        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        speakers = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
        loopback = None
        if speakers.get("isLoopbackDevice"):
            loopback = speakers
        else:
            for dev in pa.get_loopback_device_info_generator():
                if speakers["name"] in dev["name"]:
                    loopback = dev
                    break
        mic = None
        if wasapi.get("defaultInputDevice", -1) >= 0:
            mic = pa.get_device_info_by_index(wasapi["defaultInputDevice"])
        return speakers, loopback, mic

    def _open(self, dev: dict, writer: TrackWriter):
        import pyaudiowpatch as pyaudio

        def callback(in_data, frame_count, time_info, status):
            writer.write(in_data)
            return (None, pyaudio.paContinue)

        return self._pa.open(
            format=pyaudio.paInt16,
            channels=writer.channels,
            rate=writer.rate,
            input=True,
            input_device_index=dev["index"],
            frames_per_buffer=max(256, writer.rate // 20),
            stream_callback=callback,
        )

    def _try_open(self, dev: dict, writer: TrackWriter) -> TrackWriter | None:
        """Open a stream for `dev`; if the driver rejects the channel count, retry with
        the device's own channel count. Returns the writer in use, or None."""
        candidates = [writer.channels]
        if int(dev["maxInputChannels"]) not in candidates:
            candidates.append(int(dev["maxInputChannels"]))
        for i, ch in enumerate(candidates):
            if i > 0:
                writer.close()
                writer.path.unlink(missing_ok=True)
                writer = TrackWriter(writer.path, ch, writer.rate)
            try:
                self._streams.append(self._open(dev, writer))
                return writer
            except Exception:
                continue
        writer.close()
        writer.path.unlink(missing_ok=True)
        return None

    def start(self) -> None:
        try:
            import pyaudiowpatch as pyaudio
        except ImportError as e:
            raise RuntimeError(
                "PyAudioWPatch is not installed. Run setup.bat first."
            ) from e

        self._pa = pyaudio.PyAudio()
        speakers, loopback, mic = self.find_devices(self._pa)

        pairs = []
        if loopback is None:
            self.warnings.append(
                f"Couldn't find a loopback device for '{speakers['name']}'. "
                "Computer audio will not be recorded."
            )
        else:
            self.sys_writer = TrackWriter(
                self.folder / "system.wav",
                max(1, int(loopback["maxInputChannels"])),
                int(loopback["defaultSampleRate"]),
            )
            pairs.append((loopback, self.sys_writer))
        if mic is None:
            self.warnings.append("No microphone found. Only computer audio will be recorded.")
        else:
            self.mic_writer = TrackWriter(
                self.folder / "mic.wav",
                max(1, min(2, int(mic["maxInputChannels"]))),
                int(mic["defaultSampleRate"]),
            )
            pairs.append((mic, self.mic_writer))

        for dev, writer in pairs:
            is_mic = writer is self.mic_writer
            opened = self._try_open(dev, writer)
            if opened is None:
                self.warnings.append(f"Couldn't open '{dev['name']}'.")
            if is_mic:
                self.mic_writer = opened
            else:
                self.sys_writer = opened

        if not self._streams:
            self._pa.terminate()
            raise RuntimeError("Couldn't open any audio device. " + " ".join(self.warnings))

        t0 = time.monotonic()
        self.started_at = t0
        for w in (self.mic_writer, self.sys_writer):
            if w:
                w.start(t0)
        for s in self._streams:
            s.start_stream()

    def elapsed(self) -> float:
        return 0.0 if self.started_at is None else time.monotonic() - self.started_at

    def stop(self) -> float:
        now = time.monotonic()
        for s in self._streams:
            try:
                s.stop_stream()
                s.close()
            except Exception:
                pass
        self._streams = []
        for w in (self.mic_writer, self.sys_writer):
            if w:
                w.close(now)
        if self._pa:
            self._pa.terminate()
            self._pa = None
        return now - (self.started_at or now)


def list_devices() -> None:
    import pyaudiowpatch as pyaudio

    pa = pyaudio.PyAudio()
    try:
        speakers, loopback, mic = Recorder.find_devices(pa)
        print("Default speakers :", speakers["name"])
        print("Loopback capture :", loopback["name"] if loopback else "NOT FOUND")
        print("Default mic      :", mic["name"] if mic else "NOT FOUND")
        print("\nAll WASAPI devices:")
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        for i in range(pa.get_device_count()):
            d = pa.get_device_info_by_index(i)
            if d["hostApi"] == wasapi["index"]:
                kind = "loopback" if d.get("isLoopbackDevice") else (
                    "input" if d["maxInputChannels"] else "output")
                print(f"  [{i}] {d['name']}  ({kind}, {int(d['defaultSampleRate'])} Hz)")
    finally:
        pa.terminate()


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------

@dataclass
class Segment:
    start: float
    end: float
    speaker: str
    text: str


_whisper_cache: dict = {}


def load_whisper(cfg: dict, status: Callable[[str], None] = print):
    key = (cfg["whisper_model"], cfg["whisper_device"])
    if key in _whisper_cache:
        return _whisper_cache[key]
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise RuntimeError("faster-whisper is not installed. Run setup.bat first.") from e

    device = cfg["whisper_device"]
    if device == "auto":
        device = "cpu"
        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                device = "cuda"
        except Exception:
            pass
    compute = "float16" if device == "cuda" else "int8"
    status(f"Loading Whisper '{cfg['whisper_model']}' on {device.upper()} "
           "(the first time, this downloads the model)...")
    try:
        model = WhisperModel(cfg["whisper_model"], device=device, compute_type=compute)
    except Exception:
        if device != "cuda":
            raise
        status("GPU didn't work, falling back to CPU...")
        model = WhisperModel(cfg["whisper_model"], device="cpu", compute_type="int8")
    _whisper_cache[key] = model
    return model


def wav_has_sound(path: Path, threshold: float = 0.01) -> bool:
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


def transcribe_track(model, path: Path, speaker: str, language, status, label: str) -> list[Segment]:
    segments, info = model.transcribe(
        str(path),
        language=language,
        vad_filter=True,
        beam_size=5,
        condition_on_previous_text=False,  # reduces repeated/hallucinated lines
    )
    total = max(getattr(info, "duration", 0) or 0, 1)
    out = []
    last_pct = -10
    for s in segments:
        text = s.text.strip()
        if text:
            out.append(Segment(float(s.start), float(s.end), speaker, text))
        pct = int(100 * s.end / total)
        if pct >= last_pct + 10:
            status(f"Transcribing {label}... {min(pct, 100)}%")
            last_pct = pct
    return out


_WORD = re.compile(r"[\w']+", re.UNICODE)


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def remove_echo(mine: list[Segment], others: list[Segment], pad: float = 1.5,
                min_match: float = 0.6) -> list[Segment]:
    """Drop mic segments that mostly repeat what the computer audio said at the same time.

    Without headphones, your mic also picks up the other participants from your
    speakers, which would otherwise show up twice in the transcript.
    """
    kept = []
    for m in mine:
        mw = _words(m.text)
        if not mw:
            continue
        near = [o for o in others if o.start < m.end + pad and o.end > m.start - pad]
        if near:
            ow = _words(" ".join(o.text for o in near))
            sm = difflib.SequenceMatcher(None, mw, ow, autojunk=False)
            matched = sum(b.size for b in sm.get_matching_blocks())
            if matched / len(mw) >= min_match:
                continue
        kept.append(m)
    return kept


def merge_segments(segments: list[Segment], join_gap: float = 1.5) -> list[Segment]:
    """Sort by time and join consecutive lines from the same speaker."""
    merged: list[Segment] = []
    for s in sorted(segments, key=lambda x: (x.start, x.end)):
        if merged and merged[-1].speaker == s.speaker and s.start - merged[-1].end <= join_gap:
            last = merged[-1]
            merged[-1] = Segment(last.start, max(last.end, s.end), last.speaker, f"{last.text} {s.text}")
        else:
            merged.append(s)
    return merged


def fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def format_transcript(segments: list[Segment]) -> str:
    return "\n".join(f"[{fmt_time(s.start)}] {s.speaker}: {s.text}" for s in segments) + "\n"


# ---------------------------------------------------------------------------
# Minutes with Claude
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """You turn meeting transcripts into clear, accurate meeting minutes.

Rules:
- Use only what is in the transcript and the notes provided. Never invent names, dates, numbers or decisions.
- The transcript was made by speech recognition, so it has errors. If something is unclear, say so instead of guessing.
- Speaker labels: "{me}" is the person who recorded the meeting (their microphone). "{others}" is everyone heard through the computer, which may be several different people. When the conversation makes it clear who is speaking or who owns a task (for example someone is addressed by name), use the name. Otherwise write "{others}" or "a participant".
- Write the minutes in {language}, even if the meeting mixed languages.
- Be concise. Busy people will skim this.

Format the minutes in Markdown with exactly these sections:

## Summary
3-5 sentences: the purpose of the meeting and the main outcomes.

## Key decisions
Bulleted list. Write "None recorded." if there were none.

## Action items
A table with columns: Action | Owner | Due. Use "Unassigned" or "Not stated" when the transcript doesn't say. Write "None recorded." if there were none.

## Open questions and risks
Bulleted list of unresolved questions, blockers and concerns. Write "None recorded." if there were none.

## Discussion notes
Short bullet points grouped under bold topic names, in the order they were discussed. Include the [hh:mm:ss] timestamp where each topic starts."""


def build_user_message(meta: dict, transcript: str) -> str:
    parts = []
    if meta.get("title"):
        parts.append(f"Meeting title: {meta['title']}")
    if meta.get("date"):
        parts.append(f"Date: {meta['date']}")
    if meta.get("attendees"):
        parts.append(f"Attendees (from the organizer): {meta['attendees']}")
    if meta.get("notes", "").strip():
        parts.append(f"Organizer's own notes / agenda:\n<notes>\n{meta['notes'].strip()}\n</notes>")
    parts.append(f"<transcript>\n{transcript.strip()}\n</transcript>")
    parts.append("Write the meeting minutes.")
    return "\n\n".join(parts)


def summarize(cfg: dict, meta: dict, transcript: str) -> str:
    try:
        import anthropic
    except ImportError as e:
        raise RuntimeError("The anthropic package is not installed. Run setup.bat first.") from e
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. See README.md, step 2. "
            "The transcript was saved; run --summarize later to make the minutes."
        )
    client = anthropic.Anthropic()
    system = SYSTEM_PROMPT.format(
        me=cfg["your_name"], others=cfg["others_label"], language=cfg["minutes_language"]
    )
    msg = client.messages.create(
        model=cfg["claude_model"],
        max_tokens=int(cfg["max_summary_tokens"]),
        system=system,
        messages=[{"role": "user", "content": build_user_message(meta, transcript)}],
    )
    return "".join(getattr(b, "text", "") for b in msg.content).strip()


def minutes_header(meta: dict) -> str:
    lines = [f"# {meta.get('title') or 'Meeting'}", ""]
    info = []
    if meta.get("date"):
        info.append(f"**Date:** {meta['date']}")
    if meta.get("duration_s"):
        info.append(f"**Length:** {fmt_time(meta['duration_s'])}")
    if meta.get("attendees"):
        info.append(f"**Attendees:** {meta['attendees']}")
    if info:
        lines.append("  \n".join(info))
        lines.append("")
    lines.append("_Minutes drafted by Claude from an automatic transcript. Check names, figures and owners before sharing._")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def read_meta(folder: Path) -> dict:
    p = folder / "meeting.json"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {"title": folder.name}


def write_meta(folder: Path, meta: dict) -> None:
    with open(folder / "meeting.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)


def transcribe_meeting(folder: Path, cfg: dict, status: Callable[[str], None] = print) -> str:
    """Transcribe the audio in a meeting folder and save transcript.txt."""
    folder = Path(folder)
    tracks = []
    mic, system = folder / "mic.wav", folder / "system.wav"
    if mic.exists():
        tracks.append((mic, cfg["your_name"], "your microphone"))
    if system.exists():
        tracks.append((system, cfg["others_label"], "computer audio"))
    for f in sorted(folder.iterdir()):
        if f.name.startswith("source") and f.is_file():
            tracks.append((f, "Speaker", "recording"))
    if not tracks:
        raise RuntimeError(f"No audio found in {folder}")

    tracks = [t for t in tracks if wav_has_sound(t[0])]
    if not tracks:
        raise RuntimeError("The recording is silent. Check that the right mic and speakers are the Windows defaults.")

    model = load_whisper(cfg, status)
    by_speaker: dict[str, list[Segment]] = {}
    for path, speaker, label in tracks:
        status(f"Transcribing {label}...")
        by_speaker.setdefault(speaker, []).extend(
            transcribe_track(model, path, speaker, cfg["language"], status, label)
        )

    mine = by_speaker.get(cfg["your_name"], [])
    others = by_speaker.get(cfg["others_label"], [])
    if cfg.get("remove_echo", True) and mine and others:
        before = len(mine)
        by_speaker[cfg["your_name"]] = remove_echo(mine, others)
        dropped = before - len(by_speaker[cfg["your_name"]])
        if dropped:
            status(f"Removed {dropped} echoed line(s) picked up by your mic.")

    segments = merge_segments([s for segs in by_speaker.values() for s in segs])
    if not segments:
        raise RuntimeError("No speech was detected in the recording.")
    text = format_transcript(segments)
    (folder / "transcript.txt").write_text(text, encoding="utf-8")
    return text


def summarize_meeting(folder: Path, cfg: dict, status: Callable[[str], None] = print) -> Path:
    folder = Path(folder)
    transcript_path = folder / "transcript.txt"
    if not transcript_path.exists():
        raise RuntimeError("No transcript.txt in this folder yet.")
    meta = read_meta(folder)
    status(f"Writing minutes with {cfg['claude_model']}...")
    body = summarize(cfg, meta, transcript_path.read_text(encoding="utf-8"))
    out = folder / "minutes.md"
    out.write_text(minutes_header(meta) + "\n" + body + "\n", encoding="utf-8")
    return out


def process_meeting(folder: Path, cfg: dict, status: Callable[[str], None] = print) -> Path:
    folder = Path(folder)
    transcribe_meeting(folder, cfg, status)
    out = summarize_meeting(folder, cfg, status)
    if not cfg.get("keep_audio", True):
        for name in ("mic.wav", "system.wav"):
            (folder / name).unlink(missing_ok=True)
    status(f"Done. Minutes saved to {out}")
    return out


def import_audio_file(src: Path, cfg: dict, title: str | None = None) -> Path:
    src = Path(src)
    if not src.exists():
        raise FileNotFoundError(src)
    title = title or src.stem
    folder = new_meeting_folder(cfg, title)
    shutil.copy2(src, folder / f"source{src.suffix.lower()}")
    write_meta(folder, {
        "title": title,
        "date": dt.datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        "attendees": "",
        "notes": "",
        "source_file": str(src),
    })
    return folder


# ---------------------------------------------------------------------------
# App window
# ---------------------------------------------------------------------------

def run_gui(cfg: dict) -> None:
    import queue
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("Tala")
    root.geometry("520x560")
    root.minsize(460, 520)

    events: "queue.Queue[tuple[str, object]]" = queue.Queue()
    state = {"recorder": None, "folder": None, "busy": False, "last_output": None}

    pad = {"padx": 12, "pady": 4}
    frm = ttk.Frame(root)
    frm.pack(fill="both", expand=True)

    ttk.Label(frm, text="Meeting title").pack(anchor="w", **pad)
    title_var = tk.StringVar()
    ttk.Entry(frm, textvariable=title_var).pack(fill="x", **pad)

    ttk.Label(frm, text="Attendees (optional, helps Claude assign action items)").pack(anchor="w", **pad)
    att_var = tk.StringVar()
    ttk.Entry(frm, textvariable=att_var).pack(fill="x", **pad)

    ttk.Label(frm, text="Agenda or your own notes (optional, you can type during the meeting)").pack(anchor="w", **pad)
    notes = tk.Text(frm, height=7, wrap="word")
    notes.pack(fill="both", expand=True, **pad)

    consent_var = tk.BooleanVar()
    ttk.Checkbutton(
        frm, variable=consent_var,
        text="I've told everyone in the meeting that it's being recorded",
    ).pack(anchor="w", **pad)

    meters = ttk.Frame(frm)
    meters.pack(fill="x", **pad)
    ttk.Label(meters, text="Your mic", width=14).grid(row=0, column=0, sticky="w")
    mic_bar = ttk.Progressbar(meters, maximum=100)
    mic_bar.grid(row=0, column=1, sticky="ew", pady=2)
    ttk.Label(meters, text="Computer audio", width=14).grid(row=1, column=0, sticky="w")
    sys_bar = ttk.Progressbar(meters, maximum=100)
    sys_bar.grid(row=1, column=1, sticky="ew", pady=2)
    meters.columnconfigure(1, weight=1)

    timer_var = tk.StringVar(value="00:00:00")
    ttk.Label(frm, textvariable=timer_var, font=("Segoe UI", 20)).pack(**pad)

    btns = ttk.Frame(frm)
    btns.pack(fill="x", **pad)
    rec_btn = ttk.Button(btns, text="Start recording")
    rec_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))
    file_btn = ttk.Button(btns, text="Transcribe a file...")
    file_btn.pack(side="left", expand=True, fill="x", padx=4)
    open_btn = ttk.Button(btns, text="Open notes folder")
    open_btn.pack(side="left", expand=True, fill="x", padx=(4, 0))

    status_var = tk.StringVar(value="Ready. Join your meeting, then press Start recording.")
    ttk.Label(frm, textvariable=status_var, wraplength=480, foreground="#444").pack(anchor="w", **pad)

    def set_busy(busy: bool) -> None:
        state["busy"] = busy
        file_btn.state(["disabled"] if busy else ["!disabled"])
        if state["recorder"] is None:
            rec_btn.state(["disabled"] if busy else ["!disabled"])

    def worker(target: Callable[[], Path]) -> None:
        def run():
            try:
                out = target()
                events.put(("done", out))
            except Exception as e:
                events.put(("error", str(e)))
        threading.Thread(target=run, daemon=True).start()

    def start_recording() -> None:
        if not consent_var.get():
            messagebox.showwarning(
                "Consent", "Please tell everyone the meeting is being recorded, then tick the box.")
            return
        folder = new_meeting_folder(cfg, title_var.get())
        rec = Recorder(folder)
        try:
            rec.start()
        except Exception as e:
            shutil.rmtree(folder, ignore_errors=True)
            messagebox.showerror("Couldn't start recording", str(e))
            return
        state["recorder"], state["folder"] = rec, folder
        state["started_wall"] = dt.datetime.now()
        rec_btn.config(text="Stop recording")
        file_btn.state(["disabled"])
        msg = "Recording... Keep this window open."
        if rec.warnings:
            msg += "\n" + "\n".join(rec.warnings)
        status_var.set(msg)

    def stop_recording() -> None:
        rec, folder = state["recorder"], state["folder"]
        duration = rec.stop()
        state["recorder"] = None
        rec_btn.config(text="Start recording")
        mic_bar["value"] = sys_bar["value"] = 0
        write_meta(folder, {
            "title": title_var.get().strip() or "Meeting",
            "date": state["started_wall"].strftime("%Y-%m-%d %H:%M"),
            "duration_s": round(duration),
            "attendees": att_var.get().strip(),
            "notes": notes.get("1.0", "end").strip(),
        })
        set_busy(True)
        status_var.set("Recording saved. Transcribing (this can take a few minutes)...")
        worker(lambda: process_meeting(folder, cfg, lambda m: events.put(("status", m))))

    def toggle() -> None:
        if state["recorder"] is None:
            start_recording()
        else:
            stop_recording()

    def pick_file() -> None:
        path = filedialog.askopenfilename(
            title="Choose a meeting recording",
            filetypes=[("Audio/video", "*.mp3 *.m4a *.wav *.mp4 *.aac *.ogg *.flac *.webm *.mkv"),
                       ("All files", "*.*")],
        )
        if not path:
            return
        folder = import_audio_file(Path(path), cfg, title_var.get().strip() or None)
        meta = read_meta(folder)
        meta["attendees"] = att_var.get().strip()
        meta["notes"] = notes.get("1.0", "end").strip()
        write_meta(folder, meta)
        state["folder"] = folder
        set_busy(True)
        status_var.set(f"Transcribing {Path(path).name}...")
        worker(lambda: process_meeting(folder, cfg, lambda m: events.put(("status", m))))

    def open_folder() -> None:
        target = state["last_output"].parent if state["last_output"] else output_root(cfg)
        if sys.platform == "win32":
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            messagebox.showinfo("Notes folder", str(target))

    def tick() -> None:
        rec = state["recorder"]
        if rec is not None:
            timer_var.set(fmt_time(rec.elapsed()))
            if rec.mic_writer:
                mic_bar["value"] = min(100, rec.mic_writer.read_level() * 150)
            if rec.sys_writer:
                sys_bar["value"] = min(100, rec.sys_writer.read_level() * 150)
        while True:
            try:
                kind, payload = events.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                status_var.set(str(payload))
            elif kind == "done":
                state["last_output"] = payload
                set_busy(False)
                status_var.set(f"Done. Minutes saved to:\n{payload}")
                if sys.platform == "win32":
                    os.startfile(payload)  # type: ignore[attr-defined]
            elif kind == "error":
                set_busy(False)
                status_var.set(f"Problem: {payload}")
                messagebox.showerror("Something went wrong", f"{payload}\n\nYour audio is kept in:\n{state['folder']}")
        root.after(150, tick)

    def on_close() -> None:
        if state["recorder"] is not None:
            if not messagebox.askyesno("Recording", "Stop the recording and quit? The audio so far is kept."):
                return
            state["recorder"].stop()
        elif state["busy"]:
            if not messagebox.askyesno("Still working", "Transcription is still running. Quit anyway?"):
                return
        root.destroy()

    rec_btn.config(command=toggle)
    file_btn.config(command=pick_file)
    open_btn.config(command=open_folder)
    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(150, tick)
    root.mainloop()


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record, transcribe and summarize meetings.")
    ap.add_argument("--file", type=Path, help="transcribe and summarize an existing audio/video file")
    ap.add_argument("--title", help="meeting title to use with --file")
    ap.add_argument("--process", type=Path, metavar="DIR", help="re-run transcription and minutes for a meeting folder")
    ap.add_argument("--summarize", type=Path, metavar="DIR", help="re-run only the minutes for a meeting folder")
    ap.add_argument("--devices", action="store_true", help="list audio devices")
    args = ap.parse_args(argv)
    cfg = load_config()

    try:
        if args.devices:
            list_devices()
        elif args.file:
            folder = import_audio_file(args.file, cfg, args.title)
            process_meeting(folder, cfg)
        elif args.process:
            process_meeting(args.process, cfg)
        elif args.summarize:
            out = summarize_meeting(args.summarize, cfg)
            print(f"Done. Minutes saved to {out}")
        else:
            run_gui(cfg)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
