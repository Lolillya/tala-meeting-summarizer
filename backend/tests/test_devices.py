"""B10: devices, blocked microphone, sound check. No hardware, no registry, no sleeps."""

import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala import devices, status
from tala.api.app import create_app
from tests.fakes import audio

BASE = devices._CONSENT_KEY
HKCU, HKLM = "HKCU", "HKLM"
TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeKey:
    def __init__(self, value: str) -> None:
        self.value = value

    def __enter__(self) -> "FakeKey":
        return self

    def __exit__(self, *a: object) -> None:
        return None


def fake_winreg(values: dict[tuple[str, str], str]) -> types.SimpleNamespace:
    def open_key(hive: str, path: str) -> FakeKey:
        if (hive, path) not in values:
            raise FileNotFoundError(path)
        return FakeKey(values[(hive, path)])

    return types.SimpleNamespace(
        HKEY_CURRENT_USER=HKCU,
        HKEY_LOCAL_MACHINE=HKLM,
        OpenKey=open_key,
        QueryValueEx=lambda key, name: (key.value, 1),
    )


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    """Empty fake registry (never the real one); tests add entries."""
    values: dict[tuple[str, str], str] = {}
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg(values))
    return values


class Pub:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, name: str, data: dict[str, Any]) -> None:
        self.events.append((name, data))

    def names(self) -> list[str]:
        return [n for n, _ in self.events]


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture(autouse=True)
def _no_leftover_soundcheck() -> Iterator[None]:
    yield
    devices.stop_soundcheck("request")


def start(pub: Pub, clock: Clock | None = None) -> devices.SoundCheck:
    return devices.start_soundcheck(pub, clock=clock or Clock(), run_thread=False)


# --- device states ---------------------------------------------------------------------------


def test_both_ok(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    d = devices.probe_devices()
    assert d.microphone == devices.Source("ok", audio.MIC["name"])
    assert d.computer_audio == devices.Source("ok", audio.SPEAKERS["name"])
    assert all(s.closed for s in fake_audio.streams)  # the probe closes what it opens
    assert fake_audio.terminated == 1


def test_no_loopback_is_not_found(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.loopback = False
    d = devices.probe_devices()
    assert d.computer_audio == devices.Source("not_found", None)
    assert d.microphone.state == "ok"


@pytest.mark.parametrize(
    ("hive", "suffix"),
    [(HKCU, ""), (HKCU, r"\NonPackaged"), (HKLM, "")],
    ids=["user", "apps", "machine"],
)
def test_registry_deny_blocks_mic(
    fake_audio: audio.FakePyAudio, registry: dict, hive: str, suffix: str
) -> None:
    registry[(hive, BASE + suffix)] = "Deny"
    assert devices.mic_blocked_by_windows()
    d = devices.probe_devices()
    assert d.microphone.state == "blocked"
    assert d.computer_audio.state == "ok"
    assert len(fake_audio.streams) == 1  # the mic was never opened


def test_registry_allow_or_missing_is_not_blocked(registry: dict) -> None:
    assert not devices.mic_blocked_by_windows()
    registry[(HKCU, BASE)] = "Allow"
    registry[(HKLM, BASE)] = "allow"
    assert not devices.mic_blocked_by_windows()


def test_no_winreg_is_not_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "winreg", None)  # import raises ImportError
    assert not devices.mic_blocked_by_windows()


def test_host_error_opening_mic_is_blocked(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.open_error = OSError(-9999, "Unanticipated host error")
    d = devices.probe_devices()
    assert d.microphone == devices.Source("blocked", None)
    assert d.computer_audio.state == "ok"


@pytest.mark.parametrize("errno", [-9997, -9996, -9985])
def test_other_oserror_opening_mic_is_not_found(
    fake_audio: audio.FakePyAudio, registry: dict, errno: int, caplog: pytest.LogCaptureFixture
) -> None:
    fake_audio.open_error = OSError(errno, "Invalid sample rate: secret details")
    d = devices.probe_devices()
    assert d.microphone == devices.Source("not_found", None)
    assert d.computer_audio.state == "ok"
    assert str(errno) in caplog.text and "secret details" not in caplog.text


def test_no_mic_device_is_not_found(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.devices = [audio.SPEAKERS, audio.LOOPBACK]
    fake_audio.get_host_api_info_by_type = lambda _a: {  # type: ignore[method-assign]
        "defaultInputDevice": -1,
        "defaultOutputDevice": 2,
    }
    assert devices.probe_devices().microphone == devices.Source("not_found", None)


def test_channel_fallback_and_loopback_first_choice(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pa = fake_audio
    got = devices.open_input(pa, {**audio.LOOPBACK, "maxInputChannels": 8}, lambda b: None)
    assert got.channels == 2  # min(2, channels) first: keeps the WAV small
    assert got.rate == 48000
    seen: list[int] = []
    real_open = pa.open

    def picky(**kw: Any) -> Any:
        seen.append(kw["channels"])
        if kw["channels"] == 2:
            raise OSError("bad channel count")
        return real_open(**kw)

    pa.open = picky  # type: ignore[method-assign]
    got = devices.open_input(pa, {**audio.LOOPBACK, "maxInputChannels": 8}, lambda b: None)
    assert seen == [2, 8] and got.channels == 8


def test_peak() -> None:
    assert devices.peak(b"") == 0.0
    assert devices.peak(audio.pcm_chunk(10, 0)) == 0.0
    assert devices.peak(audio.pcm_chunk(10, 16384)) == 0.5
    assert devices.peak(audio.pcm_chunk(10, -32768)) == 1.0


# --- sound check -----------------------------------------------------------------------------


def test_levels_from_push_and_no_files(
    fake_audio: audio.FakePyAudio, registry: dict, tmp_path: Path
) -> None:
    before = {p for p in tmp_path.rglob("*")}
    pub = Pub()
    sc = start(pub)
    assert devices.soundcheck_active() and status.soundcheck_active()
    mic, loop = fake_audio.streams
    mic.push(16384)
    loop.push(8192)
    sc.tick()
    assert pub.events == [("audio.levels", {"source": "soundcheck", "me": 0.5, "others": 0.25})]
    sc.tick()  # levels reset between events
    assert pub.events[-1][1] == {"source": "soundcheck", "me": 0.0, "others": 0.0}
    assert {p for p in tmp_path.rglob("*")} == before


def test_null_for_missing_track(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.loopback = False
    pub = Pub()
    sc = start(pub)
    sc.tick()
    assert pub.events[0][1] == {"source": "soundcheck", "me": 0.0, "others": None}


def test_stops_after_timeout_and_post_extends(
    fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    pub, clock = Pub(), Clock()
    sc = start(pub, clock)
    clock.t += 59
    sc.tick()
    assert pub.names() == ["audio.levels"]
    clock.t += 30
    assert start(pub, clock) is sc  # POST again: same session, renewed
    clock.t += 59
    sc.tick()
    assert pub.names() == ["audio.levels"] * 2
    clock.t += 2
    sc.tick()
    assert pub.events[-1] == ("soundcheck.stopped", {"reason": "timeout"})
    assert not devices.soundcheck_active()
    assert all(s.closed for s in fake_audio.streams)
    assert fake_audio.terminated == 1


@pytest.mark.parametrize("reason", ["request", "recording_started"])
def test_stop_closes_streams_once(
    fake_audio: audio.FakePyAudio, registry: dict, reason: devices.StopReason
) -> None:
    pub = Pub()
    sc = start(pub)
    devices.stop_soundcheck(reason)
    devices.stop_soundcheck(reason)  # safe when not running
    sc.tick()  # a late tick publishes nothing
    assert pub.names() == ["soundcheck.stopped"]
    assert pub.events[0][1] == {"reason": reason}
    assert len(fake_audio.streams) == 2 and all(
        s.closed and not s.active for s in fake_audio.streams
    )
    assert fake_audio.terminated == 1
    assert not status.soundcheck_active()


def test_tick_error_stops_with_error(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    pub = Pub()
    sc = start(pub)

    def boom() -> None:
        raise RuntimeError("x")

    sc.tick = boom  # type: ignore[method-assign]
    sc._interval = 0
    sc._loop()  # runs on this thread; the failing tick must end it with "error"
    assert pub.events[-1] == ("soundcheck.stopped", {"reason": "error"})
    assert all(s.closed for s in fake_audio.streams)


def test_level_thread_runs_and_stops(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    """Real thread, real wait, but stopped at once: proves the loop exits on stop."""
    pub = Pub()
    sc = devices.start_soundcheck(pub, interval_s=0.001)
    devices.stop_soundcheck("request")
    assert sc._stopped.is_set()
    assert pub.names()[-1] == "soundcheck.stopped"


def test_nothing_opens_raises(fake_audio: audio.FakePyAudio, registry: dict) -> None:
    fake_audio.loopback = False
    fake_audio.open_error = OSError(-9999, "denied")
    with pytest.raises(devices.NoAudioDevice) as e:
        start(Pub())
    assert e.value.devices.microphone.state == "blocked"
    assert not devices.soundcheck_active()
    assert fake_audio.terminated == 1


# --- routes ----------------------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    return TestClient(create_app(), base_url="http://127.0.0.1", headers=AUTH)


def test_routes_need_token(client: TestClient, fake_audio: audio.FakePyAudio) -> None:
    for method, path in [("get", "/devices"), ("post", "/soundcheck"), ("delete", "/soundcheck")]:
        r = getattr(client, method)(f"/api/v1{path}", headers={"Authorization": "Bearer no"})
        assert r.status_code == 401


def test_get_devices(client: TestClient, fake_audio: audio.FakePyAudio, registry: dict) -> None:
    registry[(HKLM, BASE)] = "Deny"
    r = client.get("/api/v1/devices")
    assert r.json() == {
        "microphone": {"state": "blocked", "name": None},
        "computer_audio": {"state": "ok", "name": audio.SPEAKERS["name"]},
    }


def test_soundcheck_lifecycle(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    r = client.post("/api/v1/soundcheck")
    assert r.status_code == 200
    body = r.json()
    assert body["timeout_s"] == 60
    assert body["expires_at"].endswith("Z")
    assert body["devices"]["microphone"]["state"] == "ok"
    assert client.get("/api/v1/status").json()["soundcheck"] is True
    assert client.post("/api/v1/soundcheck").status_code == 200  # extends
    assert len(fake_audio.streams) == 2
    assert client.delete("/api/v1/soundcheck").status_code == 204
    assert client.delete("/api/v1/soundcheck").status_code == 204
    assert client.get("/api/v1/status").json()["soundcheck"] is False
    assert all(s.closed for s in fake_audio.streams)


def test_soundcheck_refused_while_recording(
    client: TestClient,
    fake_audio: audio.FakePyAudio,
    registry: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with devices.claim_for_recording():
        pass
    try:
        r = client.post("/api/v1/soundcheck")
    finally:
        devices.release_recording()
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_RECORDING"
    assert fake_audio.streams == []
    assert client.post("/api/v1/soundcheck").status_code == 200  # released: allowed again


def test_soundcheck_no_device_error(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    fake_audio.devices = []
    fake_audio.get_host_api_info_by_type = lambda _a: {  # type: ignore[method-assign]
        "defaultInputDevice": -1,
        "defaultOutputDevice": -1,
    }
    r = client.post("/api/v1/soundcheck")
    err = r.json()["error"]
    assert r.status_code == 409 and err["code"] == "NO_AUDIO_DEVICE"
    assert err["details"]["devices"]["microphone"]["state"] == "not_found"


def test_soundcheck_blocked_error(
    client: TestClient, fake_audio: audio.FakePyAudio, registry: dict
) -> None:
    fake_audio.loopback = False
    registry[(HKCU, BASE)] = "Deny"
    err = client.post("/api/v1/soundcheck").json()["error"]
    assert err["code"] == "MICROPHONE_BLOCKED"
    assert err["message"] == (
        "Windows is blocking your microphone. Turn on microphone access for desktop apps "
        "in Windows settings, then try again."
    )
