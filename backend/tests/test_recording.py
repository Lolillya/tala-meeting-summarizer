"""B11: recording session. FakePyAudio, injected clock and disk, a stub job runner. No sleeps:
writer queues are drained by hand (run_threads=False) or threads are joined."""

import errno
import struct
import sys
import types
import wave
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from tala import config, devices, pipeline_transcribe, recording, storage
from tala.api.app import create_app
from tala.events import EventHub
from tala.jobs import Job, JobError, JobErrorInfo, JobRunner
from tala.recording import Recorder, RecordingError
from tests.fakes import audio
from tests.fakes.claude import FakeAnthropic

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
GB = 1024**3


class Clock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Pub:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, name: str, data: dict[str, Any]) -> None:
        self.events.append((name, data))

    def of(self, name: str) -> list[dict[str, Any]]:
        return [d for n, d in self.events if n == name]

    def statuses(self) -> list[str]:
        return [d["status"] for d in self.of("meeting.updated")]


class StubRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error: Exception | None = None
        self.shut_down = False

    def submit(self, kind: str, work: Any, **kw: Any) -> Any:
        if self.error:
            raise self.error
        self.calls.append({"kind": kind, "work": work, **kw})
        return types.SimpleNamespace(id=f"job_{len(self.calls)}")

    def shutdown(self, wait: bool = True, timeout: float = 5.0) -> None:
        self.shut_down = True


@dataclass
class Rig:
    rec: Recorder
    clock: Clock
    pub: Pub
    runner: StubRunner
    pa: audio.FakePyAudio
    free: list[int] = field(default_factory=lambda: [50 * GB])

    def start(self, **kw: Any) -> recording.Started:
        kw.setdefault("title", "Weekly sync")
        kw.setdefault("attendees", "")
        kw.setdefault("notes", "")
        kw.setdefault("consent_confirmed", True)
        return self.rec.start(**kw)

    def stream(self, track: str) -> audio.FakeStream:
        index = audio.MIC["index"] if track == "me" else audio.LOOPBACK["index"]
        return next(s for s in self.pa.streams if s.device_index == index)

    def feed(self, track: str, at: float, frames: int, amp: int = 0) -> None:
        """One callback of `frames` frames, as if it arrived at clock time `at`."""
        stream = self.stream(track)
        channels = 1 if track == "me" else 2
        self.clock.t = at
        data = struct.pack("<h", amp) * (frames * channels)
        assert stream.cb is not None
        stream.cb(data, frames, {}, 0)

    def folder(self, meeting_id: str) -> Path:
        m = storage.get_meeting(meeting_id)
        assert m is not None
        return Path(m.folder_path)


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A fake Windows registry that holds the microphone privacy value ("Deny" blocks)."""
    values: dict[str, str] = {}

    class Key:
        def __init__(self, value: str) -> None:
            self.value = value

        def __enter__(self) -> "Key":
            return self

        def __exit__(self, *a: object) -> None:
            return None

    def open_key(hive: str, path: str) -> Key:
        if "mic" not in values:
            raise FileNotFoundError(path)
        return Key(values["mic"])

    monkeypatch.setitem(
        sys.modules,
        "winreg",
        types.SimpleNamespace(
            HKEY_CURRENT_USER="HKCU",
            HKEY_LOCAL_MACHINE="HKLM",
            OpenKey=open_key,
            QueryValueEx=lambda key, name: (key.value, 1),
        ),
    )
    return values


@pytest.fixture(autouse=True)
def _release_devices() -> Iterator[None]:
    yield
    devices.release_recording()
    devices.stop_soundcheck("request")


@pytest.fixture
def rig(fake_audio: audio.FakePyAudio, registry: dict[str, str]) -> Rig:
    clock, pub, runner = Clock(), Pub(), StubRunner()
    free = [50 * GB]
    rec = Recorder(
        pub,
        cast(JobRunner, runner),
        clock=clock,
        disk_usage=lambda _p: types.SimpleNamespace(free=free[0]),
        run_threads=False,
    )
    return Rig(rec, clock, pub, runner, fake_audio, free)


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 1 and w.getframerate() == 16000
        return w.getnframes() / w.getframerate()


def refusal(rig: Rig, **kw: Any) -> RecordingError:
    with pytest.raises(RecordingError) as e:
        rig.start(**kw)
    return e.value


def nothing_created(rig: Rig) -> None:
    assert rig.pa.streams == []
    assert storage.list_meetings() == []
    root = config.default_output_folder()
    assert not root.exists() or list(root.iterdir()) == []
    assert not devices.recording_claimed()


# --- start refusals ----------------------------------------------------------------------------


@pytest.mark.parametrize("consent", [None, False, "true", 1, "yes"])
def test_no_consent_opens_nothing(rig: Rig, consent: object) -> None:
    err = refusal(rig, consent_confirmed=consent)
    assert (err.code, err.status) == ("CONSENT_REQUIRED", 400)
    nothing_created(rig)
    assert rig.pub.events == []


def test_second_start_is_refused(rig: Rig) -> None:
    rig.start()
    err = refusal(rig)
    assert (err.code, err.status) == ("ALREADY_RECORDING", 409)
    assert len(rig.pa.streams) == 2  # the second start opened nothing
    assert len(storage.list_meetings()) == 1


def test_start_during_stopping_is_refused(rig: Rig) -> None:
    rig.start()
    rig.rec._session.state = "stopping"  # type: ignore[union-attr]
    assert refusal(rig).code == "ALREADY_RECORDING"


def test_mic_blocked_refuses_and_closes_the_loopback(rig: Rig, registry: dict[str, str]) -> None:
    registry["mic"] = "Deny"
    err = refusal(rig)
    assert (err.code, err.status) == ("MICROPHONE_BLOCKED", 409)
    assert err.details["devices"]["microphone"]["state"] == "blocked"
    assert len(rig.pa.streams) == 1 and rig.pa.streams[0].closed  # the loopback
    assert rig.pa.terminated == 1
    assert storage.list_meetings() == []
    assert list(config.default_output_folder().iterdir()) == []  # no meeting folder
    assert not devices.recording_claimed()
    registry.clear()
    rig.start()  # the claim was dropped, so the next try works


def test_no_device_at_all_refuses(rig: Rig) -> None:
    rig.pa.loopback = False
    rig.pa.open_error = OSError("no microphone")
    err = refusal(rig)
    assert (err.code, err.status) == ("NO_AUDIO_DEVICE", 409)
    assert rig.pa.terminated == 1
    assert list(config.default_output_folder().iterdir()) == []
    assert not devices.recording_claimed()


def test_low_disk_is_refused_before_opening_anything(rig: Rig) -> None:
    rig.free[0] = 2 * GB - 1
    err = refusal(rig)
    assert (err.code, err.status) == ("DISK_FULL", 507)
    assert err.details == {"free_bytes": 2 * GB - 1, "required_bytes": 2 * GB}
    nothing_created(rig)


def test_exactly_2_gb_free_is_enough(rig: Rig) -> None:
    rig.free[0] = 2 * GB
    rig.start()


def test_missing_output_folder_is_refused(rig: Rig, tmp_path: Path) -> None:
    gone = tmp_path / "usb" / "Meetings"
    config.save_settings(config.Settings(output_folder=str(gone)))
    err = refusal(rig)
    assert (err.code, err.status) == ("OUTPUT_FOLDER_UNAVAILABLE", 409)
    assert err.details == {"path": str(gone)}
    assert rig.pa.streams == [] and storage.list_meetings() == []


def test_database_failure_cleans_up(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(**kw: Any) -> None:
        raise RuntimeError("db is gone")

    monkeypatch.setattr(storage, "create_meeting", boom)
    with pytest.raises(RuntimeError):
        rig.start()
    assert rig.pa.streams == []  # the row and folder come first: no device was opened
    assert list(config.default_output_folder().iterdir()) == []
    assert not devices.recording_claimed()
    assert rig.rec.current() is None


# --- a running recording -----------------------------------------------------------------------


def test_start_creates_folder_row_and_events(rig: Rig) -> None:
    started = rig.start(title="Budget: Q4/Q1?", attendees="Maria, Ken", notes="agenda")
    assert started.tracks == ["me", "others"] and started.warnings == []
    assert started.consent_confirmed_at <= started.started_at  # taken when the request arrived
    m = storage.get_meeting(started.meeting_id)
    assert m is not None
    assert (m.status, m.attendees, m.notes) == ("recording", "Maria, Ken", "agenda")
    assert m.consent_confirmed_at == started.consent_confirmed_at
    folder = Path(m.folder_path)
    assert folder.parent == config.default_output_folder()
    assert not set(folder.name) & set('/:?*"<>|')
    assert sorted(p.name for p in folder.iterdir()) == ["computer.capture.wav", "mic.capture.wav"]
    tracks = {t.track: t for t in storage.get_tracks(started.meeting_id)}
    assert tracks["me"].file == "mic.wav" and tracks["me"].device_name == audio.MIC["name"]
    assert tracks["others"].file == "computer.wav"
    assert tracks["others"].device_name == audio.SPEAKERS["name"]
    assert rig.pub.of("recording.started") == [
        {
            "meeting_id": started.meeting_id,
            "started_at": started.started_at,
            "tracks": ["me", "others"],
            "warnings": [],
        }
    ]
    assert rig.pub.statuses() == ["recording"]
    assert all(s.active for s in rig.pa.streams)


def test_empty_title_becomes_meeting(rig: Rig) -> None:
    m = storage.get_meeting(rig.start(title="  ").meeting_id)
    assert m is not None and m.title == "Meeting"


def test_loopback_opens_with_at_most_two_channels(rig: Rig) -> None:
    rig.pa.devices[2] = {**audio.LOOPBACK, "maxInputChannels": 8}
    started = rig.start()
    assert rig.rec._session.tracks["others"].writer.channels == 2  # type: ignore[union-attr]
    assert started.tracks == ["me", "others"]


def test_callback_only_queues(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.05, 800, amp=1000)
    writer = rig.rec._session.tracks["me"].writer  # type: ignore[union-attr]
    assert writer.frames_written == 0  # nothing touched the disk on the audio thread
    rig.rec.drain()
    assert writer.frames_written == 800


def test_no_loopback_records_the_mic_with_a_warning(rig: Rig) -> None:
    rig.pa.loopback = False
    started = rig.start()
    assert started.tracks == ["me"]
    assert [w["code"] for w in started.warnings] == ["NO_COMPUTER_AUDIO"]
    assert rig.pub.of("recording.started")[0]["warnings"] == started.warnings
    folder = rig.folder(started.meeting_id)
    assert [p.name for p in folder.iterdir()] == ["mic.capture.wav"]
    rig.rec.stop()
    assert [p.name for p in folder.iterdir()] == ["mic.wav"]
    assert [t.track for t in storage.get_tracks(started.meeting_id)] == ["me"]


def test_no_mic_records_computer_audio_with_a_warning(rig: Rig) -> None:
    rig.pa.open_error = OSError("mic unavailable")  # not blocked: just not there
    started = rig.start()
    assert started.tracks == ["others"]
    assert [w["code"] for w in started.warnings] == ["NO_MICROPHONE"]


def test_levels_are_published_and_reset(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.1, 800, amp=16384)
    rig.rec.drain()
    rig.rec.tick()
    rig.rec.tick()
    first, second = rig.pub.of("audio.levels")
    assert first["source"] == "recording"
    assert first["me"] == pytest.approx(0.5, abs=0.01) and first["others"] == 0.0
    assert second["me"] == 0.0


def test_level_is_null_for_a_track_that_is_not_open(rig: Rig) -> None:
    rig.pa.loopback = False
    rig.start()
    rig.rec.tick()
    assert rig.pub.of("audio.levels")[0]["others"] is None


def test_mic_silent_warning_after_two_seconds_of_exact_zero(rig: Rig) -> None:
    started = rig.start()
    rig.feed("me", 100.1, 800, amp=0)
    rig.rec.drain()
    rig.clock.t = 102.4
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []
    rig.clock.t = 102.5
    rig.rec.tick()
    rig.rec.tick()  # only once
    [event] = rig.pub.of("recording.warning")
    assert event["meeting_id"] == started.meeting_id and event["warning"]["code"] == "MIC_SILENT"
    assert [w["code"] for w in rig.rec.current().warnings] == ["MIC_SILENT"]  # type: ignore[union-attr]


def test_a_mic_with_any_sound_in_the_first_two_seconds_does_not_warn(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.1, 800, amp=0)
    rig.feed("me", 101.0, 800, amp=3)  # quiet but not exact zero
    rig.rec.drain()
    rig.clock.t = 110.0
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []


def test_current_reports_elapsed_time(rig: Rig) -> None:
    assert rig.rec.current() is None
    started = rig.start()
    rig.clock.t = 172.9
    cur = rig.rec.current()
    assert cur is not None
    assert (cur.meeting_id, cur.state, cur.elapsed_s) == (started.meeting_id, "recording", 72)


# --- stopping ----------------------------------------------------------------------------------


def test_stop_converts_both_tracks_and_queues_transcription(
    rig: Rig, fake_claude: FakeAnthropic
) -> None:
    started = rig.start()
    folder = rig.folder(started.meeting_id)
    rig.feed("me", 105.0, 800, amp=500)
    rig.feed("others", 105.0, 2400, amp=500)
    rig.clock.t = 110.0
    stopped = rig.rec.stop()
    assert stopped == recording.Stopped(started.meeting_id, 10)
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]
    assert all(s.closed and not s.active for s in rig.pa.streams)
    assert rig.pa.terminated == 1
    assert not devices.recording_claimed() and rig.rec.current() is None
    assert rig.pub.statuses() == ["recording", "stopping", "transcribing"]
    assert [n for n, _ in rig.pub.events if n.startswith("recording.")] == [
        "recording.started",
        "recording.stopping",
        "recording.stopped",
    ]
    assert rig.pub.of("recording.stopping")[0]["reason"] == "user"
    assert rig.pub.of("recording.stopped") == [
        {"meeting_id": started.meeting_id, "duration_s": 10, "reason": "user", "job_id": "job_1"}
    ]
    [call] = rig.runner.calls
    assert call["kind"] == "transcribe" and call["meeting_id"] == started.meeting_id
    assert call["unless_busy"] is True and call["whisper_model"] == "small"
    m = storage.get_meeting(started.meeting_id)
    assert m is not None
    assert (m.status, m.duration_s) == ("transcribing", 10)
    assert m.ended_at is not None and m.error is None
    assert fake_claude.messages.calls == []  # stopping never calls Claude


def test_silent_loopback_stays_in_sync_with_the_mic(rig: Rig) -> None:
    started = rig.start()
    folder = rig.folder(started.meeting_id)
    # Windows sends no loopback frames while nothing plays: the first chunk comes after 5 s.
    rig.feed("others", 105.1, 2400)
    rig.feed("me", 100.05, 800)
    rig.clock.t = 110.0
    rig.rec.stop()
    assert wav_seconds(folder / "computer.wav") == pytest.approx(10.0, abs=0.02)
    assert wav_seconds(folder / "mic.wav") == pytest.approx(10.0, abs=0.02)


def test_a_loopback_that_never_delivers_is_padded_to_the_full_length(rig: Rig) -> None:
    started = rig.start()
    rig.clock.t = 160.0
    rig.rec.stop()
    folder = rig.folder(started.meeting_id)
    assert wav_seconds(folder / "computer.wav") == pytest.approx(60.0, abs=0.02)


def test_stop_twice_gives_the_same_answer_and_one_job(rig: Rig) -> None:
    rig.start()
    rig.clock.t = 130.0
    # run_threads=False finishes inside the first call, so the second sees an idle recorder.
    first = rig.rec.stop()
    with pytest.raises(RecordingError) as e:
        rig.rec.stop()
    assert (e.value.code, e.value.status) == ("NOT_RECORDING", 409)
    assert first.duration_s == 30 and len(rig.runner.calls) == 1


def test_stop_while_stopping_is_idempotent(rig: Rig) -> None:
    rig.start()
    s = rig.rec._session
    assert s is not None
    s.state, s.duration_s = "stopping", 7
    assert rig.rec.stop() == recording.Stopped(s.meeting_id, 7)
    assert rig.runner.calls == []  # nothing was started a second time


def test_stop_with_nothing_recording(rig: Rig) -> None:
    with pytest.raises(RecordingError) as e:
        rig.rec.stop()
    assert e.value.code == "NOT_RECORDING"


def test_a_finished_recording_frees_the_devices_for_the_next_one(rig: Rig) -> None:
    rig.start()
    rig.rec.stop()
    second = rig.start(title="Second")
    assert second.meeting_id and len(storage.list_meetings()) == 2


def test_disk_full_while_recording_stops_with_the_audio_kept(rig: Rig) -> None:
    started = rig.start()
    folder = rig.folder(started.meeting_id)
    rig.feed("me", 100.5, 800, amp=700)
    rig.rec.drain()
    writer = rig.rec._session.tracks["me"].writer  # type: ignore[union-attr]

    def full(*a: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    writer._wf.writeframes = full  # type: ignore[method-assign]
    rig.feed("me", 101.0, 800, amp=700)
    rig.rec.drain()
    assert writer.disk_full
    rig.clock.t = 101.5
    rig.rec.tick()  # the level loop notices and stops the recording
    assert rig.pub.of("recording.stopping")[0]["reason"] == "disk_full"
    [stopped] = rig.pub.of("recording.stopped")
    assert stopped["reason"] == "disk_full" and stopped["job_id"] == "job_1"
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]
    with wave.open(str(folder / "mic.wav"), "rb") as w:
        assert w.getnframes() >= 800  # what was written before the disk filled is kept
    assert rig.pub.statuses()[-1] == "transcribing"
    assert not devices.recording_claimed()


def test_write_error_also_stops_the_recording(rig: Rig) -> None:
    rig.start()
    rig.rec._session.tracks["others"].writer.error = OSError(errno.EIO, "I/O error")  # type: ignore[union-attr]
    rig.rec.tick()
    assert rig.pub.of("recording.stopped")[0]["reason"] == "error"  # not a full disk


def test_four_gib_limit_ends_the_recording(rig: Rig) -> None:
    rig.start()
    rig.rec._session.tracks["others"].writer.size_limit = True  # type: ignore[union-attr]
    rig.rec.tick()
    assert rig.pub.of("recording.stopped")[0]["reason"] == "error"


def test_saving_failure_keeps_the_capture_files(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    started = rig.start()
    folder = rig.folder(started.meeting_id)

    def full(src: Path, dst: Path) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(pipeline_transcribe, "convert_to_16k_mono", full)
    rig.rec.stop()
    assert sorted(p.name for p in folder.iterdir()) == ["computer.capture.wav", "mic.capture.wav"]
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.status == "transcription_failed"
    assert m.error is not None and m.error["code"] == "DISK_FULL"
    assert m.error["details"]["free_bytes"] > 0
    assert "disk is full" in m.error["message"]
    assert rig.runner.calls == []
    assert rig.pub.of("recording.stopped")[0]["job_id"] is None
    assert not devices.recording_claimed()


def test_one_track_failing_to_convert_still_converts_the_other(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = rig.start()
    folder = rig.folder(started.meeting_id)
    real = pipeline_transcribe.convert_to_16k_mono

    def flaky(src: Path, dst: Path) -> int:
        if src.name.startswith("mic"):
            raise ValueError("cannot decode")
        return real(src, dst)

    monkeypatch.setattr(pipeline_transcribe, "convert_to_16k_mono", flaky)
    rig.rec.stop()
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.capture.wav"]
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.error is not None and m.error["code"] == "INTERNAL_ERROR"


def test_a_shut_down_runner_leaves_the_meeting_for_recovery(rig: Rig) -> None:
    started = rig.start()
    rig.runner.error = RuntimeError("job runner is shut down")
    rig.rec.stop("shutdown")
    m = storage.get_meeting(started.meeting_id)
    # Both WAVs are saved: "transcribing" with no job is the honest state for B17 to recover.
    assert m is not None and m.status == "transcribing"
    assert sorted(p.name for p in rig.folder(started.meeting_id).iterdir()) == [
        "computer.wav",
        "mic.wav",
    ]
    assert rig.pub.of("recording.stopped")[0] == {
        "meeting_id": started.meeting_id,
        "duration_s": 0,
        "reason": "shutdown",
        "job_id": None,
    }
    assert not devices.recording_claimed()


def test_default_transcribe_seam_fails_plainly_and_marks_the_meeting(rig: Rig) -> None:
    started = rig.start()
    rig.rec.stop()
    [call] = rig.runner.calls
    with pytest.raises(JobError) as e:
        call["work"](None)
    assert (e.value.code, e.value.message) == (
        "TRANSCRIPTION_ERROR",
        "Transcription isn't available yet.",
    )
    job = cast(Job, types.SimpleNamespace(meeting_id=started.meeting_id))
    call["on_failed"](job, JobErrorInfo(code=e.value.code, message=e.value.message))
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.status == "transcription_failed"
    assert m.error is not None and m.error["code"] == "TRANSCRIPTION_ERROR"


def test_b13_can_plug_in_its_own_work(rig: Rig) -> None:
    seen: list[str] = []

    def factory(meeting_id: str) -> Any:
        seen.append(meeting_id)
        return "my-work"

    rig.rec.transcribe_work_factory = factory
    started = rig.start()
    rig.rec.stop()
    assert seen == [started.meeting_id] and rig.runner.calls[0]["work"] == "my-work"


# --- real threads (joined, never slept on) -----------------------------------------------------


def threaded(rig: Rig) -> Recorder:
    return Recorder(
        rig.pub,
        cast(JobRunner, rig.runner),
        clock=rig.clock,
        disk_usage=lambda _p: types.SimpleNamespace(free=50 * GB),
        level_interval_s=3600.0,  # the level loop exists but never fires on its own
        run_threads=True,
    )


def test_threaded_stop_drains_the_writer_queues_then_converts(rig: Rig) -> None:
    rec = threaded(rig)
    started = rec.start(title="T", attendees="", notes="", consent_confirmed=True)
    folder = rig.folder(started.meeting_id)
    rig.feed("me", 101.0, 800, amp=900)
    rig.feed("others", 101.0, 2400, amp=900)
    rig.clock.t = 105.0
    assert rec.stop() == recording.Stopped(started.meeting_id, 5)
    assert rec.current() is not None  # stopping, until the thread is done
    assert rec._stop_thread is not None
    rec._stop_thread.join(30)
    assert not rec._stop_thread.is_alive()
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]
    assert wav_seconds(folder / "mic.wav") == pytest.approx(5.0, abs=0.02)
    assert rig.pub.statuses() == ["recording", "stopping", "transcribing"]
    assert rec.current() is None and not devices.recording_claimed()


def test_shutdown_saves_a_recording_in_progress(rig: Rig) -> None:
    rec = threaded(rig)
    started = rec.start(title="T", attendees="", notes="", consent_confirmed=True)
    rig.clock.t = 120.0
    rec.shutdown()
    assert rig.pub.of("recording.stopped")[0]["reason"] == "shutdown"
    assert sorted(p.name for p in rig.folder(started.meeting_id).iterdir()) == [
        "computer.wav",
        "mic.wav",
    ]
    rec.shutdown()  # nothing recording: fine


# --- routes ------------------------------------------------------------------------------------


@pytest.fixture
def api(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    app = create_app(hub=EventHub(), runner=cast(JobRunner, rig.runner), recorder=rig.rec)
    return TestClient(app, base_url="http://127.0.0.1", headers=AUTH)


BODY = {"title": "Budget", "attendees": "Maria", "notes": "", "consent_confirmed": True}


def test_routes_need_the_token(api: TestClient) -> None:
    bad = {"Authorization": "Bearer no"}
    assert api.post("/api/v1/recordings", json=BODY, headers=bad).status_code == 401
    assert api.get("/api/v1/recordings/current", headers=bad).status_code == 401
    assert api.post("/api/v1/recordings/current/stop", headers=bad).status_code == 401


def test_route_cycle(api: TestClient, rig: Rig) -> None:
    assert api.get("/api/v1/recordings/current").json() is None
    assert api.get("/api/v1/status").json()["recording"] is False
    r = api.post("/api/v1/recordings", json=BODY)
    assert r.status_code == 201
    body = r.json()
    assert set(body) == {"meeting_id", "started_at", "consent_confirmed_at", "tracks", "warnings"}
    assert body["tracks"] == ["me", "others"] and body["warnings"] == []
    assert api.get("/api/v1/status").json()["recording"] is True
    rig.clock.t = 172.0
    cur = api.get("/api/v1/recordings/current").json()
    assert cur["meeting_id"] == body["meeting_id"]
    assert (cur["state"], cur["elapsed_s"]) == ("recording", 72)
    assert api.post("/api/v1/recordings", json=BODY).json()["error"]["code"] == "ALREADY_RECORDING"
    r = api.post("/api/v1/recordings/current/stop")
    assert r.status_code == 202
    assert r.json() == {"meeting_id": body["meeting_id"], "duration_s": 72}
    assert api.get("/api/v1/recordings/current").json() is None
    assert api.get("/api/v1/status").json()["recording"] is False
    again = api.post("/api/v1/recordings/current/stop")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "NOT_RECORDING")


@pytest.mark.parametrize("body", [{"title": "x"}, {"consent_confirmed": False}, {}])
def test_route_without_consent(api: TestClient, rig: Rig, body: dict[str, Any]) -> None:
    r = api.post("/api/v1/recordings", json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (400, "CONSENT_REQUIRED")
    nothing_created(rig)


def test_route_error_shape_and_details(api: TestClient, rig: Rig) -> None:
    rig.free[0] = 1 * GB
    r = api.post("/api/v1/recordings", json=BODY)
    assert r.status_code == 507
    err = r.json()["error"]
    assert err["code"] == "DISK_FULL" and err["details"]["required_bytes"] == 2 * GB
    assert set(err) == {"code", "message", "details"}


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("title", "x" * 201),
        ("attendees", "x" * 2001),
        ("notes", "x" * 20001),
        ("title", "bad \ud800 text"),
        ("notes", "bad \udfff"),
    ],
)
def test_route_validation_creates_nothing(
    api: TestClient, rig: Rig, field_name: str, value: str
) -> None:
    r = api.post(
        "/api/v1/recordings",
        content=_json({**BODY, field_name: value}),
        headers={
            **AUTH,
            "Content-Type": "application/json",
        },
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert field_name in r.json()["error"]["details"]["fields"]
    nothing_created(rig)


def test_route_limits_are_inclusive(api: TestClient) -> None:
    body = {**BODY, "title": "x" * 200, "attendees": "y" * 2000, "notes": "z" * 20000}
    assert api.post("/api/v1/recordings", json=body).status_code == 201


def _json(body: dict[str, Any]) -> bytes:
    import json

    return json.dumps(body).encode("ascii")  # ensure_ascii writes lone surrogates as \udXXX


def test_app_shutdown_saves_the_recording(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    app = create_app(hub=EventHub(), runner=cast(JobRunner, rig.runner), recorder=rig.rec)
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as c:
        assert c.post("/api/v1/recordings", json=BODY).status_code == 201
    assert rig.pub.of("recording.stopped")[0]["reason"] == "shutdown"
    assert rig.runner.shut_down and not devices.recording_claimed()


def test_each_app_has_its_own_recorder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    a, b = create_app(), create_app()
    assert a.state.recorder is not b.state.recorder
