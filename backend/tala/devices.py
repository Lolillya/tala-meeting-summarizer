"""Audio devices, the blocked-microphone check and the sound check (contract section 4).

Reused by B11 (recording): `new_pyaudio`, `open_sources`, `close_streams`, `peak`, and
`claim_for_recording()` / `release_recording()`. PyAudioWPatch is looked up at call time (tests
fake it).

PortAudio handle lifetime: one PyAudio instance per session (a sound check, a recording, or one
short probe). The session closes its streams first, then calls `terminate()` exactly once.

Locking: one module-level RLock, `_audio_lock`, guards `_current`, the recording claim and every
PortAudio lifecycle call (PyAudio(), open, start_stream, stop_stream, close, terminate). The
PortAudio callback must never take it.
"""

import array
import datetime as dt
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

log = logging.getLogger(__name__)

SOUNDCHECK_TIMEOUT_S = 60.0
LEVEL_INTERVAL_S = 0.1  # about 10 level events a second
State = Literal["ok", "not_found", "blocked"]
StopReason = Literal["timeout", "request", "recording_started", "error"]
Publish = Callable[[str, dict[str, Any]], None]
_HOST_ERROR = -9999  # paUnanticipatedHostError: how WASAPI "access denied" surfaces
_CONSENT_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
)


@dataclass(frozen=True)
class Source:
    state: State
    name: str | None = None


@dataclass(frozen=True)
class Devices:
    microphone: Source
    computer_audio: Source


@dataclass(frozen=True)
class Found:
    speakers: dict[str, Any] | None
    loopback: dict[str, Any] | None
    mic: dict[str, Any] | None


@dataclass
class OpenedInput:
    stream: Any  # opened but not started: the caller calls stream.start_stream()
    device: dict[str, Any]
    channels: int
    rate: int


@dataclass
class Opened:
    mic: OpenedInput | None
    computer: OpenedInput | None
    devices: Devices


class NoAudioDevice(Exception):
    """Neither source could be opened. `devices` says why (blocked or not found)."""

    def __init__(self, devices: Devices) -> None:
        super().__init__("no audio device")
        self.devices = devices


class RecordingActive(Exception):
    """A recording owns the audio devices."""


def mic_blocked_by_windows() -> bool:
    """True if the Windows microphone privacy setting says Deny (user, desktop apps or machine)."""
    try:
        import winreg  # only exists on Windows; elsewhere nothing blocks the mic
    except ImportError:
        return False
    places = [
        (winreg.HKEY_CURRENT_USER, _CONSENT_KEY),
        (winreg.HKEY_CURRENT_USER, _CONSENT_KEY + r"\NonPackaged"),
        (winreg.HKEY_LOCAL_MACHINE, _CONSENT_KEY),
    ]
    for hive, path in places:
        try:
            with winreg.OpenKey(hive, path) as key:
                value, _ = winreg.QueryValueEx(key, "Value")
        except OSError:
            continue  # key or value missing: Windows hasn't recorded a choice here
        if str(value).lower() == "deny":
            return True
    return False


def new_pyaudio() -> Any:
    import pyaudiowpatch as pyaudio

    return pyaudio.PyAudio()


def discover(pa: Any) -> Found:
    """Default speakers, their loopback device and the default mic (prototype `find_devices`).
    Never raises: a PortAudio error while listing counts as "not found"."""
    import pyaudiowpatch as pyaudio

    try:
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
    except OSError:
        return Found(None, None, None)  # no WASAPI host API at all
    speakers = loopback = mic = None
    try:
        if wasapi.get("defaultOutputDevice", -1) >= 0:
            speakers = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if speakers.get("isLoopbackDevice"):
                loopback = speakers
            else:
                loopbacks = list(pa.get_loopback_device_info_generator())
                exact = f"{speakers['name']} [Loopback]"
                loopback = next((d for d in loopbacks if d["name"] == exact), None) or next(
                    (d for d in loopbacks if speakers["name"] in d["name"]), None
                )
    except OSError:
        log.warning("Listing the speakers failed", exc_info=True)
        speakers = loopback = None
    try:
        if wasapi.get("defaultInputDevice", -1) >= 0:
            mic = pa.get_device_info_by_index(wasapi["defaultInputDevice"])
    except OSError:
        log.warning("Listing the microphone failed", exc_info=True)
    return Found(speakers, loopback, mic)


def open_input(
    pa: Any, dev: dict[str, Any], on_data: Callable[[bytes], None], *, max_channels: int = 2
) -> OpenedInput:
    """Open (not start) an input stream. `on_data(bytes)` runs on PortAudio's real-time thread:
    keep it cheap (queue or peak only). Tries min(max_channels, device channels) first, then the
    device's own count, because some drivers reject the first choice (prototype `_try_open`).
    Fewer channels first keeps loopback WAVs small (8 channels would hit the 4 GiB limit)."""
    import pyaudiowpatch as pyaudio

    device_channels = max(1, int(dev["maxInputChannels"]))
    rate = int(dev["defaultSampleRate"])

    def callback(in_data: bytes, frame_count: int, time_info: Any, status: Any) -> tuple[None, int]:
        on_data(in_data)
        return (None, pyaudio.paContinue)

    last: Exception | None = None
    for channels in dict.fromkeys([min(max_channels, device_channels), device_channels]):
        try:
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                input=True,
                input_device_index=dev["index"],
                frames_per_buffer=max(256, rate // 20),
                stream_callback=callback,
                start=False,
            )
            return OpenedInput(stream, dev, channels, rate)
        except Exception as e:  # noqa: BLE001 - PortAudio raises OSError; the caller decides
            last = e
    assert last is not None
    raise last


def open_sources(
    pa: Any, on_mic: Callable[[bytes], None], on_computer: Callable[[bytes], None]
) -> Opened:
    """Find and open both sources, and say how each one went. Never raises for a device problem.

    B11: if `devices.microphone.state` is "blocked", close the opened loopback (close_streams)
    before refusing the recording with MICROPHONE_BLOCKED, so nothing stays open."""
    found = discover(pa)
    mic: OpenedInput | None = None
    computer: OpenedInput | None = None
    mic_state: State = "not_found"
    if mic_blocked_by_windows():
        mic_state = "blocked"
    elif found.mic is not None:
        try:
            mic = open_input(pa, found.mic, on_mic)
            mic_state = "ok"
        except OSError as e:
            # Only PortAudio's host error means blocked. Log the errno and device name, no more.
            log.warning("Opening the microphone failed (errno %s): %s", e.errno, found.mic["name"])
            if e.errno == _HOST_ERROR:
                mic_state = "blocked"
        except Exception:
            log.warning("Opening the microphone failed", exc_info=True)
    if found.loopback is not None:
        try:
            computer = open_input(pa, found.loopback, on_computer)
        except Exception:
            log.warning("Opening computer audio failed", exc_info=True)
    speakers = found.speakers
    return Opened(
        mic,
        computer,
        Devices(
            Source(mic_state, mic.device["name"] if mic else None),
            Source(
                "ok" if computer else "not_found",
                speakers["name"] if computer and speakers else None,
            ),
        ),
    )


def close_streams(*streams: Any) -> None:
    for s in streams:
        if s is None:
            continue
        for step in (s.stop_stream, s.close):  # a failing stop_stream must not skip close
            try:
                step()
            except Exception:
                log.warning("Closing an audio stream failed", exc_info=True)


def probe_devices() -> Devices:
    """GET /devices: open both for an instant, then close. Catches driver refusals too.

    During a sound check PortAudio's device list is frozen while its PyAudio is alive, so the
    check is paused, probed on a fresh instance and restarted (same deadline, new devices)."""
    with _audio_lock:
        if _recording_claimed:
            # A second PyAudio would fight the recording's: report what the recording opened.
            return _recording_devices or Devices(Source("not_found"), Source("not_found"))
        if _current is not None:
            return _current.refresh()
        return _probe()


def _probe() -> Devices:
    off = Source("not_found")
    try:
        pa = new_pyaudio()
    except Exception:
        log.warning("PyAudio could not start", exc_info=True)
        return Devices(off, off)
    try:
        opened = open_sources(pa, _ignore, _ignore)
        close_streams(*(o.stream for o in (opened.mic, opened.computer) if o))
        return opened.devices
    finally:
        pa.terminate()


def _ignore(_data: bytes) -> None:
    return None


def peak(data: bytes) -> float:
    """Loudest sample in a 16-bit PCM buffer, 0-1."""
    samples = array.array("h", data[: len(data) // 2 * 2])
    if not samples:
        return 0.0
    return min(1.0, max(max(samples), -min(samples)) / 32768.0)


class Meter:
    """Loudest peak since the last read. The audio callback only calls `feed`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._peak = 0.0

    def feed(self, data: bytes) -> None:
        p = peak(data)
        with self._lock:
            self._peak = max(self._peak, p)

    def read(self) -> float:
        with self._lock:
            p, self._peak = self._peak, 0.0
        return p


def _release(pa: Any, opened: Opened | None) -> None:
    """Close the streams, then terminate. Never raises (used on failure paths)."""
    if opened:
        close_streams(*(o.stream for o in (opened.mic, opened.computer) if o))
    try:
        pa.terminate()
    except Exception:
        log.warning("Terminating PortAudio failed", exc_info=True)


def _start_streams(opened: Opened) -> None:
    for o in (opened.mic, opened.computer):
        if o:
            o.stream.start_stream()


class SoundCheck:
    """Opens both devices and publishes levels. Writes no file and keeps no audio.

    The PortAudio callback (Meter.feed) and tick()'s meter reads never take `_audio_lock`."""

    def __init__(
        self,
        pa: Any,
        opened: Opened,
        publish: Publish,
        me: Meter,
        others: Meter,
        *,
        clock: Callable[[], float] = time.monotonic,
        timeout_s: float = SOUNDCHECK_TIMEOUT_S,
        interval_s: float = LEVEL_INTERVAL_S,
    ) -> None:
        self._pa: Any | None = pa
        self._opened, self._publish = opened, publish
        self._me, self._others = me, others
        self._clock, self.timeout_s, self._interval = clock, timeout_s, interval_s
        self._stopped = threading.Event()
        self._deadline = clock() + timeout_s
        self.devices = opened.devices
        self.thread: threading.Thread | None = None

    def start(self, *, run_thread: bool = True) -> None:
        """Caller holds `_audio_lock`."""
        _start_streams(self._opened)
        if run_thread:
            self.thread = threading.Thread(target=self._loop, name="soundcheck", daemon=True)
            self.thread.start()

    def extend(self) -> None:
        self._deadline = self._clock() + self.timeout_s

    def expires_at(self) -> str:
        left = min(self.timeout_s, max(0.0, self._deadline - self._clock()))
        when = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=left)
        return when.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _loop(self) -> None:
        # Its own thread: audio callbacks stay cheap and the API never waits on this.
        while not self._stopped.wait(self._interval):
            try:
                self.tick()
            except Exception:
                log.exception("Sound check failed")
                self.stop("error")

    def tick(self) -> None:
        """One level event, or the timeout stop. Tests call this directly. Takes no lock."""
        if self._stopped.is_set():
            return
        if self._clock() >= self._deadline:
            self.stop("timeout")
            return
        opened = self._opened
        me = self._me.read() if opened.mic else None
        others = self._others.read() if opened.computer else None
        self._publish("audio.levels", {"source": "soundcheck", "me": me, "others": others})

    def refresh(self) -> Devices:
        """Probe on a fresh PyAudio, then restart this session. Caller holds `_audio_lock`."""
        if self._pa is not None:
            _release(self._pa, self._opened)
            self._pa = None
        fresh = _probe()
        pa: Any | None = None
        opened: Opened | None = None
        try:
            pa = new_pyaudio()
            opened = open_sources(pa, self._me.feed, self._others.feed)
            if not (opened.mic or opened.computer):
                raise NoAudioDevice(opened.devices)
            _start_streams(opened)
        except Exception:
            log.warning("Restarting the sound check failed", exc_info=True)
            if pa is not None:
                _release(pa, opened)
            self._opened = Opened(None, None, self.devices)  # old streams are already closed
            self.stop("error")
            return fresh
        self._pa, self._opened, self.devices = pa, opened, opened.devices
        return fresh

    def stop(self, reason: StopReason) -> None:
        with _audio_lock:
            if self._stopped.is_set():
                return
            self._stopped.set()
            try:
                close_streams(*(o.stream for o in (self._opened.mic, self._opened.computer) if o))
                if self._pa is not None:
                    self._pa.terminate()
            finally:  # a raising terminate() must not leave a dead session registered
                _clear(self)
                self._publish("soundcheck.stopped", {"reason": reason})


_audio_lock = threading.RLock()
_current: SoundCheck | None = None
_recording_claimed = False
_recording_devices: Devices | None = None


def _clear(sc: SoundCheck) -> None:
    global _current
    if _current is sc:
        _current = None


def soundcheck_active() -> bool:
    return _current is not None


def recording_claimed() -> bool:
    return _recording_claimed


@contextmanager
def claim_for_recording() -> Iterator[None]:
    """B11: `with devices.claim_for_recording(): open and start the recording streams`.

    Holds `_audio_lock` for the body, stops a running sound check ("recording_started") and marks
    the devices as owned by a recording. The claim stays after the block ends, until
    `release_recording()`; if the body raises, the claim is dropped. Raises RecordingActive if a
    recording already holds it. B11 opens and closes its PyAudio under `_audio_lock` too."""
    global _recording_claimed, _recording_devices
    with _audio_lock:
        if _recording_claimed:
            raise RecordingActive
        stop_soundcheck("recording_started")
        _recording_claimed = True
        try:
            yield
        except BaseException:
            _recording_claimed = False
            _recording_devices = None
            raise


def set_recording_devices(d: Devices) -> None:
    """B11: what the recording opened, for GET /devices while it runs."""
    global _recording_devices
    with _audio_lock:
        _recording_devices = d


def release_recording() -> None:
    """B11: the recording has fully stopped and closed its streams."""
    global _recording_claimed, _recording_devices
    with _audio_lock:
        _recording_claimed = False
        _recording_devices = None


def start_soundcheck(
    publish: Publish,
    *,
    clock: Callable[[], float] = time.monotonic,
    timeout_s: float = SOUNDCHECK_TIMEOUT_S,
    interval_s: float = LEVEL_INTERVAL_S,
    run_thread: bool = True,
) -> SoundCheck:
    """Start the sound check, or extend the running one. Raises NoAudioDevice if nothing opens,
    RecordingActive while a recording holds the devices."""
    global _current
    with _audio_lock:
        if _recording_claimed:
            raise RecordingActive
        if _current is not None:
            _current.extend()
            return _current
        try:
            pa = new_pyaudio()
        except Exception:
            log.warning("PyAudio could not start", exc_info=True)
            raise NoAudioDevice(Devices(Source("not_found"), Source("not_found"))) from None
        opened: Opened | None = None
        try:
            me, others = Meter(), Meter()
            opened = open_sources(pa, me.feed, others.feed)
            if not (opened.mic or opened.computer):
                raise NoAudioDevice(opened.devices)
            sc = SoundCheck(
                pa,
                opened,
                publish,
                me,
                others,
                clock=clock,
                timeout_s=timeout_s,
                interval_s=interval_s,
            )
            sc.start(run_thread=run_thread)
        except BaseException:
            _release(pa, opened)
            raise
        _current = sc
        return sc


def stop_soundcheck(reason: StopReason) -> None:
    """Stop the sound check if one runs. B11 uses `claim_for_recording` instead."""
    with _audio_lock:
        if _current is not None:
            _current.stop(reason)
