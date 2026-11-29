"""B10 probes: edge cases around devices, the blocked-microphone check and the sound check.

No sleeps and no hardware. Threads are gated with Events and always joined with a timeout, so a bug
fails instead of hanging.

The real-hardware guard lives in conftest (`_no_real_hardware`).
"""

import datetime as dt
import sys
import threading
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala import devices, status
from tala.api.app import create_app
from tests.conftest import RealHardwareTouched
from tests.fakes import audio
from tests.test_devices import AUTH, BASE, HKCU, HKLM, TOKEN, Clock, Pub, fake_winreg

WAIT = 5.0


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fresh module lock and state per test, so a deadlock bug cannot wedge the rest of the run."""
    monkeypatch.setattr(devices, "_audio_lock", threading.RLock())
    monkeypatch.setattr(devices, "_current", None)
    monkeypatch.setattr(devices, "_recording_claimed", False)
    yield
    sc = devices._current
    if sc is not None:  # best effort, never hang the run
        t = threading.Thread(target=sc.stop, args=("request",), daemon=True)
        t.start()
        t.join(WAIT)


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    values: dict[tuple[str, str], str] = {}
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg(values))
    return values


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    return TestClient(create_app(), base_url="http://127.0.0.1", headers=AUTH)


def start(pub: Pub, clock: Clock | None = None) -> devices.SoundCheck:
    return devices.start_soundcheck(pub, clock=clock or Clock(), run_thread=False)


def run_thread(fn: Callable[[], Any]) -> threading.Thread:
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t


# --- the guard itself ------------------------------------------------------------------------


def test_guard_trips_on_real_pyaudio() -> None:
    with pytest.raises(RealHardwareTouched):
        devices.new_pyaudio()
    # probe_devices swallows Exception, but not this: the guard stays loud
    with pytest.raises(RealHardwareTouched):
        devices.probe_devices()


@pytest.mark.skipif(sys.platform != "win32", reason="winreg is Windows only")
def test_guard_trips_on_real_registry() -> None:
    with pytest.raises(RealHardwareTouched):
        devices.mic_blocked_by_windows()


# --- registry ----------------------------------------------------------------------------------


def test_allow_at_user_deny_at_machine_is_blocked(registry: dict) -> None:
    registry[(HKCU, BASE)] = "Allow"
    registry[(HKLM, BASE)] = "Deny"
    assert devices.mic_blocked_by_windows()


def test_deny_at_user_allow_at_machine_is_blocked(registry: dict) -> None:
    registry[(HKCU, BASE)] = "Deny"
    registry[(HKLM, BASE)] = "Allow"
    assert devices.mic_blocked_by_windows()


@pytest.mark.parametrize("value", [0, 1, 2, None, b"Deny", "", "Prompt", "DENIED"])
def test_odd_registry_values_are_not_blocked(registry: dict, value: object) -> None:
    registry[(HKCU, BASE)] = value  # type: ignore[assignment]
    assert not devices.mic_blocked_by_windows()


def test_uppercase_deny_is_blocked(registry: dict) -> None:
    registry[(HKCU, BASE)] = "DENY"
    assert devices.mic_blocked_by_windows()


def test_value_missing_in_existing_key(monkeypatch: pytest.MonkeyPatch, registry: dict) -> None:
    """Key exists, but it has no Value entry (QueryValueEx raises FileNotFoundError)."""
    registry[(HKCU, BASE)] = "Deny"

    def missing(key: object, name: str) -> tuple[str, int]:
        raise FileNotFoundError(name)

    monkeypatch.setattr(sys.modules["winreg"], "QueryValueEx", missing)
    assert not devices.mic_blocked_by_windows()


def test_permission_error_on_machine_key_keeps_user_deny(
    monkeypatch: pytest.MonkeyPatch, registry: dict
) -> None:
    registry[(HKCU, BASE)] = "Deny"
    winreg = sys.modules["winreg"]
    orig = winreg.OpenKey

    def open_key(hive: str, path: str) -> object:
        if hive == HKLM:
            raise PermissionError("denied")
        return orig(hive, path)

    monkeypatch.setattr(winreg, "OpenKey", open_key)
    assert devices.mic_blocked_by_windows()
    del registry[(HKCU, BASE)]
    assert not devices.mic_blocked_by_windows()  # unreadable is not "blocked"


def test_registry_is_read_for_every_probe(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    """Try again must see a changed privacy setting: nothing is cached."""
    assert devices.probe_devices().microphone.state == "ok"
    registry[(HKCU, BASE)] = "Deny"
    assert devices.probe_devices().microphone.state == "blocked"
    del registry[(HKCU, BASE)]
    assert devices.probe_devices().microphone.state == "ok"


# --- discover / open ---------------------------------------------------------------------------


def test_default_output_minus_one_keeps_mic(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.get_host_api_info_by_type = lambda _a: {  # type: ignore[method-assign]
        "defaultInputDevice": 1,
        "defaultOutputDevice": -1,
    }
    d = devices.probe_devices()
    assert d.microphone == devices.Source("ok", audio.MIC["name"])
    assert d.computer_audio == devices.Source("not_found", None)


def test_missing_default_keys(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.get_host_api_info_by_type = lambda _a: {}  # type: ignore[method-assign]
    d = devices.probe_devices()
    assert (d.microphone.state, d.computer_audio.state) == ("not_found", "not_found")


def test_default_output_that_is_already_loopback(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    fake_audio.devices = [audio.MIC, audio.LOOPBACK]
    fake_audio.get_host_api_info_by_type = lambda _a: {  # type: ignore[method-assign]
        "defaultInputDevice": 1,
        "defaultOutputDevice": 3,
    }
    fake_audio.get_loopback_device_info_generator = lambda: iter([])  # type: ignore[method-assign]
    d = devices.probe_devices()
    assert d.computer_audio == devices.Source("ok", audio.LOOPBACK["name"])


def test_loopback_for_a_different_speaker_is_not_used(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    other = {**audio.LOOPBACK, "index": 9, "name": "Headset (USB) [Loopback]"}
    fake_audio.get_loopback_device_info_generator = lambda: iter([other])  # type: ignore[method-assign]
    assert devices.probe_devices().computer_audio == devices.Source("not_found", None)


def test_loopback_found_after_non_matching_ones(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    other = {**audio.LOOPBACK, "index": 9, "name": "Headset (USB) [Loopback]"}
    fake_audio.get_loopback_device_info_generator = lambda: iter([other, audio.LOOPBACK])  # type: ignore[method-assign]
    got = devices.discover(fake_audio)
    assert got.loopback == audio.LOOPBACK


def test_short_speaker_name_does_not_match_another_loopback(
    fake_audio: audio.FakePyAudio,
) -> None:
    other = {**audio.LOOPBACK, "index": 9, "name": "Speakers (USB Audio) [Loopback]"}
    fake_audio.devices = [audio.MIC, {**audio.SPEAKERS, "name": "Speakers"}, audio.LOOPBACK, other]
    fake_audio.get_loopback_device_info_generator = lambda: iter(
        [other, {**audio.LOOPBACK, "name": "Speakers [Loopback]"}]
    )  # type: ignore[method-assign]
    assert devices.discover(fake_audio).loopback["name"] == "Speakers [Loopback]"  # type: ignore[index]


def test_substring_match_is_the_fallback(fake_audio: audio.FakePyAudio) -> None:
    only = {**audio.LOOPBACK, "name": "Speakers (Realtek) 2 [Loopback]"}
    fake_audio.get_loopback_device_info_generator = lambda: iter([only])  # type: ignore[method-assign]
    assert devices.discover(fake_audio).loopback == only


@pytest.mark.parametrize(
    "which", ["get_device_info_by_index", "get_loopback_device_info_generator"]
)
def test_portaudio_error_while_listing_is_not_found_not_500(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("[Errno -9999] Unanticipated host error")

    monkeypatch.setattr(fake_audio, which, boom)
    d = devices.probe_devices()
    assert d.microphone.state in ("not_found", "blocked") or d.computer_audio.state == "not_found"
    assert fake_audio.terminated == 1


def test_probe_terminates_even_when_listing_fails(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("x")

    monkeypatch.setattr(fake_audio, "get_device_info_by_index", boom)
    assert devices.probe_devices() == devices.Devices(
        devices.Source("not_found"), devices.Source("not_found")
    )
    assert fake_audio.terminated == 1  # no PortAudio handle leaked even on that path


def test_mic_with_zero_input_channels(fake_audio: audio.FakePyAudio) -> None:
    got = devices.open_input(fake_audio, {**audio.MIC, "maxInputChannels": 0}, lambda b: None)
    assert got.channels == 1


def test_open_input_single_attempt_when_channels_equal(fake_audio: audio.FakePyAudio) -> None:
    calls: list[int] = []

    def boom(**kw: Any) -> Any:
        calls.append(kw["channels"])
        raise OSError("bad")

    fake_audio.open = boom  # type: ignore[method-assign]
    with pytest.raises(OSError):
        devices.open_input(fake_audio, audio.MIC, lambda b: None)
    assert calls == [1]  # 1 == device channels: no pointless retry
    calls.clear()
    with pytest.raises(OSError):
        devices.open_input(fake_audio, audio.LOOPBACK, lambda b: None)
    assert calls == [2]


def test_open_input_does_not_start_and_callback_continues(fake_audio: audio.FakePyAudio) -> None:
    import pyaudiowpatch as pyaudio  # patched PyAudio only; constants are real

    seen: list[bytes] = []
    got = devices.open_input(fake_audio, audio.MIC, seen.append)
    cb = got.stream.cb
    assert cb(b"\x01\x00", 1, {}, 0) == (None, pyaudio.paContinue)
    assert seen == [b"\x01\x00"]


def test_open_sources_non_oserror_on_mic_is_not_blocked(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    fake_audio.open_error = ValueError("weird driver")
    d = devices.open_sources(fake_audio, lambda b: None, lambda b: None).devices
    assert d.microphone == devices.Source("not_found", None)
    assert d.computer_audio.state == "ok"


def test_registry_deny_wins_even_with_no_mic_device(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    registry[(HKCU, BASE)] = "Deny"
    fake_audio.get_host_api_info_by_type = lambda _a: {  # type: ignore[method-assign]
        "defaultInputDevice": -1,
        "defaultOutputDevice": 2,
    }
    assert devices.probe_devices().microphone.state == "blocked"


# --- peak / meter ------------------------------------------------------------------------------


def test_peak_odd_length_and_extremes() -> None:
    assert devices.peak(b"\x00") == 0.0
    assert devices.peak(audio.pcm_chunk(1, 16384) + b"\xff") == 0.5  # trailing byte ignored
    assert devices.peak(audio.pcm_chunk(3, 32767)) == pytest.approx(32767 / 32768)
    assert devices.peak(audio.pcm_chunk(3, -32768)) == 1.0
    assert devices.peak(audio.pcm_chunk(2, 100) + audio.pcm_chunk(2, -300)) == pytest.approx(
        300 / 32768
    )
    assert devices.peak(bytearray(audio.pcm_chunk(4, 8192))) == 0.25  # type: ignore[arg-type]


def test_meter_keeps_the_loudest_and_resets() -> None:
    m = devices.Meter()
    for amp in (100, 20000, 300):
        m.feed(audio.pcm_chunk(4, amp))
    assert m.read() == pytest.approx(20000 / 32768)
    assert m.read() == 0.0


def test_meter_threads_lose_no_peak() -> None:
    m = devices.Meter()
    loudest = [0.0] * 4
    barrier = threading.Barrier(5)

    def feeder(n: int) -> None:
        barrier.wait(WAIT)
        for i in range(500):
            m.feed(audio.pcm_chunk(2, (n + 1) * 1000 + i))

    threads = [threading.Thread(target=feeder, args=(n,), daemon=True) for n in range(4)]
    for t in threads:
        t.start()
    barrier.wait(WAIT)
    reads: list[float] = []
    while any(t.is_alive() for t in threads):
        reads.append(m.read())
    for t in threads:
        t.join(WAIT)
    reads.append(m.read())
    del loudest
    assert max(reads) == pytest.approx((4 * 1000 + 499) / 32768)


def test_meter_and_session_keep_no_audio(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    sc = start(Pub())
    mic, loop = fake_audio.streams
    mic.push(1000, n=200)
    loop.push(1000, n=200)

    def holds_bytes(obj: object) -> bool:
        return any(
            isinstance(v, bytes | bytearray | memoryview)
            or (isinstance(v, list | tuple | dict | set) and v)
            for v in vars(obj).values()
        )

    assert not holds_bytes(sc._me) and not holds_bytes(sc._others)
    assert not any(isinstance(v, bytes | bytearray) for v in vars(sc).values())
    assert isinstance(sc._me._peak, float)


# --- sound check: levels, files, status ---------------------------------------------------------


def test_levels_null_for_blocked_mic_and_zero_for_silent_track(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    registry[(HKCU, BASE)] = "Deny"
    pub = Pub()
    sc = start(pub)
    assert len(fake_audio.streams) == 1
    sc.tick()
    assert pub.events[-1][1] == {"source": "soundcheck", "me": None, "others": 0.0}
    fake_audio.streams[0].push(0)
    sc.tick()
    assert pub.events[-1][1]["others"] == 0.0  # silent but open stays 0.0, never null


def test_levels_payload_is_json_numbers_in_range(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub = Pub()
    sc = start(pub)
    fake_audio.streams[0].push(-32768)
    fake_audio.streams[1].push(32767)
    sc.tick()
    data = pub.events[0][1]
    assert set(data) == {"source", "me", "others"}
    assert data["me"] == 1.0 and 0 < data["others"] < 1


def test_cadence_is_ten_hertz_and_loop_ends_on_stop(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub = Pub()
    sc = start(pub)
    assert sc._interval == devices.LEVEL_INTERVAL_S == 0.1

    class Ev:
        def __init__(self) -> None:
            self.waits: list[float] = []

        def wait(self, timeout: float) -> bool:
            self.waits.append(timeout)
            return len(self.waits) > 3

        def is_set(self) -> bool:
            return False

        def set(self) -> None:
            return None

    ev = Ev()
    sc._stopped = ev  # type: ignore[assignment]
    sc._loop()
    assert ev.waits == [0.1] * 4
    assert pub.names() == ["audio.levels"] * 3


def test_no_file_written_anywhere(
    client: TestClient,
    fake_audio: audio.FakePyAudio,
    registry: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = {p: p.stat().st_size for p in tmp_path.rglob("*")}
    assert client.get("/api/v1/devices").status_code == 200
    assert client.post("/api/v1/soundcheck").status_code == 200

    def no_files(*a: Any, **k: Any) -> Any:
        raise AssertionError("the sound check opened a file")

    with monkeypatch.context() as m:
        m.setattr("wave.open", no_files)
        m.setattr("builtins.open", no_files)
        fake_audio.streams[-2].push(5000, n=50)
        fake_audio.streams[-1].push(5000, n=50)
        sc = devices._current
        assert sc is not None
        sc.tick()
    assert client.delete("/api/v1/soundcheck").status_code == 204
    assert {p: p.stat().st_size for p in tmp_path.rglob("*")} == before


def test_status_follows_a_timeout_stop(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    assert client.post("/api/v1/soundcheck").status_code == 200
    sc = devices._current
    assert sc is not None and client.get("/api/v1/status").json()["soundcheck"] is True
    sc._deadline = -1.0  # as if the clock passed it
    sc.tick()
    assert client.get("/api/v1/status").json()["soundcheck"] is False
    assert client.delete("/api/v1/soundcheck").status_code == 204
    assert fake_audio.terminated == 1


def test_post_after_timeout_starts_a_fresh_session(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    client.post("/api/v1/soundcheck")
    first = devices._current
    assert first is not None
    first._deadline = -1.0
    first.tick()
    assert client.post("/api/v1/soundcheck").status_code == 200
    assert devices._current is not first and devices._current is not None
    assert len(fake_audio.streams) == 4


def test_post_with_blocked_mic_and_working_computer_audio_is_200(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    registry[(HKCU, BASE)] = "Deny"
    r = client.post("/api/v1/soundcheck")
    assert r.status_code == 200
    assert r.json()["devices"]["microphone"] == {"state": "blocked", "name": None}


def test_error_body_has_both_sources(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    fake_audio.loopback = False
    registry[(HKCU, BASE)] = "Deny"
    r = client.post("/api/v1/soundcheck")
    assert r.status_code == 409
    assert r.json()["error"]["details"]["devices"] == {
        "microphone": {"state": "blocked", "name": None},
        "computer_audio": {"state": "not_found", "name": None},
    }
    assert not status.soundcheck_active()
    assert fake_audio.terminated == 1


# --- expiry and renewal ---------------------------------------------------------------------------


def test_renew_exactly_at_expiry_before_the_tick_keeps_it(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub, clock = Pub(), Clock()
    sc = start(pub, clock)
    clock.t += 60  # exactly the deadline
    assert start(pub, clock) is sc  # POST wins the race
    sc.tick()
    assert pub.names() == ["audio.levels"]
    clock.t += 59.999
    sc.tick()
    assert pub.names() == ["audio.levels"] * 2


def test_post_exactly_at_expiry_after_the_tick_starts_new(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub, clock = Pub(), Clock()
    sc = start(pub, clock)
    clock.t += 60
    sc.tick()
    assert pub.events[-1] == ("soundcheck.stopped", {"reason": "timeout"})
    again = start(pub, clock)
    assert again is not sc and soundcheck_alive()
    assert fake_audio.terminated == 1 and len(fake_audio.streams) == 4


def soundcheck_alive() -> bool:
    return devices.soundcheck_active()


def test_clock_going_backwards_does_not_stop_early(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub, clock = Pub(), Clock()
    sc = start(pub, clock)
    clock.t -= 500
    sc.tick()
    assert pub.names() == ["audio.levels"]


def test_expires_at_never_beyond_timeout(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    clock = Clock()
    sc = start(Pub(), clock)
    clock.t -= 500
    when = dt.datetime.strptime(sc.expires_at(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    assert when <= dt.datetime.now(dt.UTC) + dt.timedelta(seconds=sc.timeout_s + 1)


def test_expires_at_is_utc_whole_seconds_and_counts_down(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    clock = Clock()
    sc = start(Pub(), clock)
    first = dt.datetime.strptime(sc.expires_at(), "%Y-%m-%dT%H:%M:%SZ")
    clock.t += 30
    left = (first - dt.datetime.strptime(sc.expires_at(), "%Y-%m-%dT%H:%M:%SZ")).total_seconds()
    assert 29 <= left <= 31  # 30 s less time left, give or take the second rounding
    clock.t += 1000
    assert sc.expires_at().endswith("Z")  # past the deadline: never raises


# --- concurrency -------------------------------------------------------------------------------


def test_concurrent_posts_share_one_session(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[int] = []

    def factory() -> audio.FakePyAudio:
        built.append(1)
        return fake_audio

    monkeypatch.setattr("pyaudiowpatch.PyAudio", factory)
    barrier = threading.Barrier(8)
    got: list[devices.SoundCheck] = []

    def post() -> None:
        barrier.wait(WAIT)
        got.append(devices.start_soundcheck(Pub(), clock=Clock(), run_thread=False))

    threads = [run_thread(post) for _ in range(8)]
    for t in threads:
        t.join(WAIT)
    assert len(got) == 8 and all(s is got[0] for s in got)
    assert len(built) == 1 and len(fake_audio.streams) == 2


def test_stop_races_deliver_one_stopped_event(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub = Pub()
    sc = start(pub)
    barrier = threading.Barrier(6)

    def stopper(reason: devices.StopReason) -> Callable[[], None]:
        def go() -> None:
            barrier.wait(WAIT)
            devices.stop_soundcheck(reason)
            sc.tick()  # a late level tick races too

        return go

    reasons: list[devices.StopReason] = ["timeout", "request", "recording_started"]
    threads = [run_thread(stopper(r)) for r in reasons * 2]
    for t in threads:
        t.join(WAIT)
    assert not any(t.is_alive() for t in threads)
    assert pub.names().count("soundcheck.stopped") == 1
    assert fake_audio.terminated == 1
    assert all(s.closed for s in fake_audio.streams)
    assert not devices.soundcheck_active()


def test_stop_from_the_level_thread_does_not_deadlock(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    done = threading.Event()
    pub = Pub()

    def publish(name: str, data: dict[str, Any]) -> None:
        pub(name, data)
        if name == "soundcheck.stopped":
            done.set()

    clock = Clock()
    sc = devices.start_soundcheck(publish, clock=clock, interval_s=0.001)
    thread = sc.thread
    assert thread is not None
    clock.t += 1000  # the real level thread notices on its next tick and stops itself
    assert done.wait(WAIT)
    assert pub.events[-1] == ("soundcheck.stopped", {"reason": "timeout"})
    thread.join(WAIT)
    assert not thread.is_alive()
    assert not devices.soundcheck_active() and fake_audio.terminated == 1


def test_post_while_stop_in_progress_does_not_deadlock(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    pub = Pub()
    sc = start(pub)
    in_close, release = threading.Event(), threading.Event()
    orig_close = audio.FakeStream.close

    def slow_close(self: audio.FakeStream) -> None:
        in_close.set()
        release.wait(WAIT)
        orig_close(self)

    monkeypatch.setattr(audio.FakeStream, "close", slow_close)
    stopper = run_thread(lambda: sc.stop("request"))
    assert in_close.wait(WAIT)  # stop() holds the audio lock, inside close_streams
    poster = run_thread(lambda: start(pub))
    release.set()
    stopper.join(2)
    poster.join(2)
    assert not stopper.is_alive() and not poster.is_alive()
    assert pub.names().count("soundcheck.stopped") == 1
    assert devices.soundcheck_active()  # the POST waited, then started a fresh session


def test_tick_and_audio_callback_never_take_the_audio_lock(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub = Pub()
    sc = start(pub)
    mic = fake_audio.streams[0]
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with devices._audio_lock:
            held.set()
            done.wait(WAIT)

    holder = run_thread(hold)
    assert held.wait(WAIT)
    worker = run_thread(lambda: (mic.push(1000), sc.tick()))
    worker.join(2)
    finished = not worker.is_alive()
    done.set()
    holder.join(WAIT)
    assert finished and pub.names() == ["audio.levels"]


# --- failures while stopping and starting ------------------------------------------------------


def test_close_raising_on_one_stream_still_closes_the_other_and_terminates(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    pub = Pub()
    start(pub)
    orig = audio.FakeStream.close

    def close(self: audio.FakeStream) -> None:
        if self.device_index == audio.MIC["index"]:
            raise OSError("close failed")
        orig(self)

    monkeypatch.setattr(audio.FakeStream, "close", close)
    devices.stop_soundcheck("request")
    mic, loop = fake_audio.streams
    assert loop.closed and not mic.closed
    assert fake_audio.terminated == 1
    assert pub.names() == ["soundcheck.stopped"]
    assert not devices.soundcheck_active()


def test_stop_stream_raising_still_closes_that_stream(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(Pub())
    orig = audio.FakeStream.stop_stream

    def stop_stream(self: audio.FakeStream) -> None:
        if self.device_index == audio.MIC["index"]:
            raise OSError("Stream is stopped")
        orig(self)

    monkeypatch.setattr(audio.FakeStream, "stop_stream", stop_stream)
    devices.stop_soundcheck("request")
    assert all(s.closed for s in fake_audio.streams)


def test_terminate_raising_still_ends_the_session(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    pub = Pub()
    start(pub)

    def boom() -> None:
        raise OSError("PortAudio not initialized")

    monkeypatch.setattr(fake_audio, "terminate", boom)
    try:
        devices.stop_soundcheck("request")
    except OSError:
        pass
    assert not devices.soundcheck_active()
    assert pub.names() == ["soundcheck.stopped"]


def test_terminate_raising_closes_streams_first(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(Pub())
    monkeypatch.setattr(fake_audio, "terminate", lambda: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(OSError):
        devices.stop_soundcheck("request")
    assert all(s.closed and not s.active for s in fake_audio.streams)


def test_start_stream_raising_leaves_nothing_behind(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: audio.FakeStream) -> None:
        raise OSError("Device unavailable")

    monkeypatch.setattr(audio.FakeStream, "start_stream", boom)
    with pytest.raises(OSError):
        start(Pub())
    assert not devices.soundcheck_active()
    assert all(s.closed for s in fake_audio.streams)
    assert fake_audio.terminated == 1


def test_stop_during_start_never_restarts_a_closed_stream(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    orig = audio.FakeStream.start_stream
    deleters: list[threading.Thread] = []

    def start_stream(self: audio.FakeStream) -> None:
        if not deleters:  # a DELETE lands right now, from another thread
            deleters.append(run_thread(lambda: devices.stop_soundcheck("request")))
        orig(self)

    monkeypatch.setattr(audio.FakeStream, "start_stream", start_stream)
    start(Pub())
    deleters[0].join(WAIT)
    assert not deleters[0].is_alive()
    # the DELETE waited for the start to finish, then closed every stream: none restarted after
    assert all(s.closed and not s.active for s in fake_audio.streams)
    assert not devices.soundcheck_active()


def test_publish_raising_ends_the_session_cleanly(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    def publish(name: str, data: dict[str, Any]) -> None:
        raise RuntimeError("hub down")

    sc = devices.start_soundcheck(publish, clock=Clock(), run_thread=False, interval_s=0)
    try:
        sc._loop()  # first tick fails, stop("error") publishes and fails too
    except RuntimeError:
        pass
    assert not devices.soundcheck_active()
    assert all(s.closed for s in fake_audio.streams)
    assert fake_audio.terminated == 1


def test_open_sources_failure_terminates_pyaudio(
    fake_audio: audio.FakePyAudio, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("x")

    monkeypatch.setattr(fake_audio, "get_device_info_by_index", boom)
    with pytest.raises(devices.NoAudioDevice):
        start(Pub())
    assert fake_audio.terminated == 1 and not devices.soundcheck_active()


def test_new_pyaudio_failing_leaves_no_session(
    registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> Any:
        raise OSError("PortAudio init failed")

    monkeypatch.setattr("pyaudiowpatch.PyAudio", boom)
    with pytest.raises(devices.NoAudioDevice):
        start(Pub())
    assert not devices.soundcheck_active()
    assert devices.probe_devices() == devices.Devices(
        devices.Source("not_found"), devices.Source("not_found")
    )


# --- GET /devices while a sound check runs ---------------------------------------------------


class ExclusiveAudio(audio.FakePyAudio):
    """A driver that lets only one open stream per device (WASAPI exclusive mode, some USB mics)."""

    def open(self, **kw: Any) -> audio.FakeStream:
        idx = kw.get("input_device_index")
        if any(s.device_index == idx and not s.closed for s in self.streams):
            raise OSError("[Errno -9985] Device unavailable")
        return super().open(**kw)


def test_get_devices_during_soundcheck_matches_the_session(
    client: TestClient, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    pa = ExclusiveAudio()
    monkeypatch.setattr("pyaudiowpatch.PyAudio", lambda: pa)
    assert client.post("/api/v1/soundcheck").status_code == 200
    body = client.get("/api/v1/devices").json()
    assert body["microphone"]["state"] == "ok"
    assert body["computer_audio"]["state"] == "ok"


def test_get_devices_during_soundcheck_restarts_the_session(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    client.post("/api/v1/soundcheck")
    sc = devices._current
    assert sc is not None
    deadline, old_streams = sc._deadline, list(fake_audio.streams)
    pub = Pub()
    sc._publish = pub
    assert client.get("/api/v1/devices").json()["microphone"]["state"] == "ok"
    assert devices._current is sc and sc._deadline == deadline  # same session, same deadline
    assert all(s.closed for s in old_streams)
    live = [s for s in fake_audio.streams if s.active and not s.closed]
    assert len(live) == 2 and status.soundcheck_active()
    assert pub.names() == []  # no soundcheck.stopped for the pause
    live[0].push(3000)
    sc.tick()
    assert pub.events[-1][1]["me"] is not None  # levels flow from the new streams


def test_get_devices_during_soundcheck_sees_changed_devices(
    client: TestClient, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PortAudio freezes its list per instance: each probe must use a fresh PyAudio."""
    first = audio.FakePyAudio(loopback=False)
    second = audio.FakePyAudio()
    third = audio.FakePyAudio()
    queue = [first, second, third]  # sound check, probe, restarted sound check
    monkeypatch.setattr("pyaudiowpatch.PyAudio", lambda: queue.pop(0))
    assert client.post("/api/v1/soundcheck").json()["devices"]["computer_audio"]["state"] == (
        "not_found"
    )
    body = client.get("/api/v1/devices").json()
    assert body["computer_audio"]["state"] == "ok"
    assert (first.terminated, second.terminated, third.terminated) == (1, 1, 0)
    sc = devices._current
    assert sc is not None and sc.devices.computer_audio.state == "ok"
    assert len(third.streams) == 2 and all(s.active for s in third.streams)


def test_get_devices_during_soundcheck_ends_it_if_nothing_reopens(
    client: TestClient, registry: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = audio.FakePyAudio(devices=(), loopback=False)
    gone.get_host_api_info_by_type = lambda _a: {}  # type: ignore[method-assign]
    queue = [audio.FakePyAudio(), gone, gone]
    monkeypatch.setattr("pyaudiowpatch.PyAudio", lambda: queue.pop(0))
    client.post("/api/v1/soundcheck")
    pub = Pub()
    sc = devices._current
    assert sc is not None
    sc._publish = pub
    assert client.get("/api/v1/devices").json()["microphone"]["state"] == "not_found"
    assert pub.events == [("soundcheck.stopped", {"reason": "error"})]
    assert not devices.soundcheck_active()


# --- recording claim (B11) -------------------------------------------------------------------


def test_claim_stops_a_running_soundcheck_once(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub = Pub()
    start(pub)
    with devices.claim_for_recording():
        assert not devices.soundcheck_active()
    assert pub.events == [("soundcheck.stopped", {"reason": "recording_started"})]
    assert fake_audio.terminated == 1
    assert status.recording_active()
    devices.release_recording()
    assert not status.recording_active()


def test_start_soundcheck_refused_while_claimed(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    with devices.claim_for_recording():
        pass
    with pytest.raises(devices.RecordingActive):
        start(Pub())
    assert fake_audio.streams == []
    with pytest.raises(devices.RecordingActive):
        with devices.claim_for_recording():
            pass  # a second recording is refused too
    devices.release_recording()
    start(Pub())
    assert devices.soundcheck_active()


def test_claim_is_dropped_when_the_body_fails() -> None:
    with pytest.raises(OSError):
        with devices.claim_for_recording():
            raise OSError("could not open")
    assert not status.recording_active()


def test_post_waits_for_a_claim_in_progress(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    inside, release = threading.Event(), threading.Event()
    result: list[object] = []

    def claimer() -> None:
        with devices.claim_for_recording():
            inside.set()
            release.wait(WAIT)

    def poster() -> None:
        try:
            start(Pub())
        except devices.RecordingActive as e:
            result.append(e)

    c = run_thread(claimer)
    assert inside.wait(WAIT)
    p = run_thread(poster)  # takes the lock only after the claim body, then sees the flag
    release.set()
    c.join(WAIT)
    p.join(WAIT)
    assert len(result) == 1 and not devices.soundcheck_active()
    devices.release_recording()


def test_open_input_leaves_the_stream_stopped(fake_audio: audio.FakePyAudio) -> None:
    got = devices.open_input(fake_audio, audio.MIC, lambda b: None)
    assert not got.stream.is_active()  # started only by start_stream()


def test_get_devices_opens_nothing_when_blocked_and_closes_everything(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    registry[(HKLM, BASE)] = "Deny"
    client.get("/api/v1/devices")
    assert len(fake_audio.streams) == 1  # mic never opened
    assert all(s.closed for s in fake_audio.streams)
    assert fake_audio.terminated == 1


def test_types_of_module_api(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    """The public seam B11 relies on keeps its shape."""
    opened = devices.open_sources(fake_audio, lambda b: None, lambda b: None)
    assert isinstance(opened, devices.Opened)
    assert opened.mic is not None and opened.computer is not None
    assert isinstance(opened.mic.stream, audio.FakeStream)
    assert not isinstance(devices.Found, types.FunctionType)
    devices.close_streams(opened.mic.stream, None, opened.computer.stream)
    assert all(s.closed for s in fake_audio.streams)
