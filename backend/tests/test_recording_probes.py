# ruff: noqa: F811
"""B11 probes: consent, races, timing, titles, events and privacy around the recording session.

No sleeps and no hardware. Threads are gated with Events or Barriers and always joined with a
timeout, so a bug fails instead of hanging. Tests marked xfail(strict=True) pin a known bug: when
the bug is fixed the test starts passing and strict mode makes the run fail until the marker goes.
"""

import errno
import json
import logging
import re
import socket
import struct
import threading
import types
import wave
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from tala import config, devices, pipeline_transcribe, recording, storage
from tala.jobs import JobRunner, MeetingBusy
from tala.recording import Recorder, RecordingError
from tests.fakes import audio
from tests.fakes.claude import FakeAnthropic
from tests.test_recording import (
    AUTH,
    BODY,
    GB,
    TOKEN,
    Clock,
    Pub,
    Rig,
    StubRunner,
    _release_devices,  # noqa: F401  (autouse fixture)
    api,  # noqa: F401  (fixture)
    refusal,
    registry,  # noqa: F401  (fixture used by rig)
    rig,  # noqa: F401  (fixture)
    wav_seconds,
)

WAIT = 10.0
ROUTE = "/api/v1/recordings"
JSON = {"Content-Type": "application/json"}
TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


def sess(rig: Rig) -> recording._Session:
    s = rig.rec._session
    assert s is not None
    return s


def samples(path: Path) -> tuple[int, ...]:
    with wave.open(str(path), "rb") as w:
        raw = w.readframes(w.getnframes())
    return struct.unpack(f"<{len(raw) // 2}h", raw)


def no_residue(rig: Rig) -> None:
    """A refused start leaves nothing behind: no rows, no folder, every stream closed, no claim."""
    assert storage.list_meetings() == []
    root = config.default_output_folder()
    assert not root.exists() or list(root.iterdir()) == []
    assert all(s.closed for s in rig.pa.streams)
    assert not devices.recording_claimed() and rig.rec.current() is None
    assert rig.runner.calls == [] and rig.pub.events == []


# --- consent: the request body can't talk its way past it ----------------------------------------

NOT_TRUE = [
    b'{"title": "x"}',
    b"{}",
    b'{"consent_confirmed": null}',
    b'{"consent_confirmed": false}',
    b'{"consent_confirmed": "true"}',
    b'{"consent_confirmed": "True"}',
    b'{"consent_confirmed": ""}',
    b'{"consent_confirmed": 1}',
    b'{"consent_confirmed": 1.0}',
    b'{"consent_confirmed": 0}',
    b'{"consent_confirmed": NaN}',
    b'{"consent_confirmed": [true]}',
    b'{"consent_confirmed": [true, true]}',
    b'{"consent_confirmed": {"consent_confirmed": true}}',
    b'{"consent_confirmed": {}}',
    b'{"consent_confirmed": true, "consent_confirmed": false}',
    b'{"consent_confirmed": false, "consent_confirmed": null}',
    b'{"title": "consent_confirmed: true", "notes": "{\\"consent_confirmed\\": true}"}',
]


# A misspelt or nested consent key is an unknown field: refused as VALIDATION_ERROR, never started.
UNKNOWN_KEYS = [
    b'{"Consent_Confirmed": true}',
    b'{"consent_confirmed ": true}',
    b'{"consentConfirmed": true}',
    b'{"consent": true}',
    b'{"data": {"consent_confirmed": true}}',
    b'{"consent_confirmed": true, "unknown": [1, 2], "title": "t"}',
]


@pytest.mark.parametrize("raw", UNKNOWN_KEYS)
def test_unknown_body_fields_are_a_validation_error(api: TestClient, rig: Rig, raw: bytes) -> None:
    r = api.post(ROUTE, content=raw, headers=JSON)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")
    assert r.json()["error"]["details"]["fields"]
    no_residue(rig)


@pytest.mark.parametrize("raw", NOT_TRUE)
def test_only_the_json_value_true_passes_consent(api: TestClient, rig: Rig, raw: bytes) -> None:
    r = api.post(ROUTE, content=raw, headers=JSON)
    assert (r.status_code, r.json()["error"]["code"]) == (400, "CONSENT_REQUIRED")
    assert r.json()["error"]["details"] == {}
    no_residue(rig)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"consent_confirmed":true}',
        b'  {\n\t"consent_confirmed"  :\r\n  true  }\n\n',
        b'{"consent_confirmed": false, "consent_confirmed": true}',  # JSON: the last key wins
    ],
)
def test_the_real_true_in_any_layout_is_accepted(api: TestClient, rig: Rig, raw: bytes) -> None:
    assert api.post(ROUTE, content=raw, headers=JSON).status_code == 201
    assert len(rig.pa.streams) == 2


@pytest.mark.parametrize(
    "raw",
    [b"", b"null", b"true", b'"consent_confirmed"', b"[]", b'[{"consent_confirmed": true}]', b"{"],
)
def test_a_body_that_is_not_an_object_never_starts_a_recording(
    api: TestClient, rig: Rig, raw: bytes
) -> None:
    r = api.post(ROUTE, content=raw, headers=JSON)
    assert r.status_code in (400, 422)
    assert set(r.json()["error"]) == {"code", "message", "details"}
    no_residue(rig)


@pytest.mark.parametrize(
    "content_type",
    [
        "text/plain",
        "application/x-www-form-urlencoded",
        "multipart/form-data; boundary=x",
        "application/xml",
        "",
    ],
)
def test_content_type_tricks_do_not_start_without_consent(
    api: TestClient, rig: Rig, content_type: str
) -> None:
    for raw in (
        b'{"consent_confirmed": false}',
        b"consent_confirmed=true",
        b'{"consent_confirmed": "true"}',
        b'--x\r\nContent-Disposition: form-data; name="consent_confirmed"\r\n\r\ntrue\r\n--x--\r\n',
    ):
        headers = {"Content-Type": content_type} if content_type else {}
        r = api.post(ROUTE, content=raw, headers=headers)
        assert r.status_code in (400, 422), (content_type, raw, r.text)
    no_residue(rig)


def test_consent_in_the_query_string_does_not_count(api: TestClient, rig: Rig) -> None:
    r = api.post(f"{ROUTE}?consent_confirmed=true", json={})
    assert (r.status_code, r.json()["error"]["code"]) == (400, "CONSENT_REQUIRED")
    r = api.post(f"{ROUTE}?consent_confirmed=true", content=b"", headers=JSON)
    assert r.status_code in (400, 422)
    no_residue(rig)


def test_consent_in_a_header_does_not_count(api: TestClient, rig: Rig) -> None:
    r = api.post(ROUTE, json={}, headers={"X-Consent-Confirmed": "true", "Consent-Confirmed": "1"})
    assert r.json()["error"]["code"] == "CONSENT_REQUIRED"
    no_residue(rig)


def test_consent_is_checked_before_the_other_refusals(api: TestClient, rig: Rig) -> None:
    rig.free[0] = 0  # the disk is full AND consent is missing: consent wins, 400 not 507
    r = api.post(ROUTE, json={"title": "x"})
    assert r.json()["error"]["code"] == "CONSENT_REQUIRED"
    no_residue(rig)


@pytest.mark.parametrize(
    "value",
    [1, 1.0, "true", "True", [True], {"consent_confirmed": True}, object(), b"true", float("nan")],
)
def test_the_recorder_itself_refuses_everything_but_true(rig: Rig, value: object) -> None:
    assert refusal(rig, consent_confirmed=value).code == "CONSENT_REQUIRED"
    no_residue(rig)


def test_the_recorder_never_constructs_pyaudio_without_consent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[int] = []
    monkeypatch.setattr("pyaudiowpatch.PyAudio", lambda: built.append(1))
    for value in (None, False, "true", 1):
        refusal(rig, consent_confirmed=value)
    assert built == []


def test_consent_missing_on_the_second_start_does_not_disturb_the_running_recording(
    rig: Rig,
) -> None:
    started = rig.start()
    assert refusal(rig, consent_confirmed=False).code == "CONSENT_REQUIRED"
    cur = rig.rec.current()
    assert cur is not None and cur.meeting_id == started.meeting_id
    assert len(storage.list_meetings()) == 1 and not any(s.closed for s in rig.pa.streams)


# --- every refusal path leaves nothing behind ----------------------------------------------------


def _disk_low(rig: Rig) -> None:
    rig.free[0] = 2 * GB - 1


def _disk_error(rig: Rig) -> None:
    def boom(_p: object) -> Any:
        raise OSError(errno.EIO, "I/O error")

    rig.rec._disk_usage = boom


def _mic_denied(rig: Rig, reg: dict[str, str]) -> None:
    reg["mic"] = "Deny"


def _nothing_opens(rig: Rig) -> None:
    rig.pa.loopback = False
    rig.pa.open_error = OSError("no microphone")


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (_disk_low, "DISK_FULL"),
        (_disk_error, "OUTPUT_FOLDER_UNAVAILABLE"),
        (_nothing_opens, "NO_AUDIO_DEVICE"),
    ],
)
def test_refusals_leave_nothing_and_queue_nothing(
    rig: Rig, setup: Callable[[Rig], None], code: str
) -> None:
    setup(rig)
    assert refusal(rig).code == code
    no_residue(rig)
    rig.free[0] = 50 * GB
    rig.rec._disk_usage = lambda _p: types.SimpleNamespace(free=50 * GB)
    rig.pa.loopback, rig.pa.open_error = True, None
    rig.start()  # and the next try works


def test_a_blocked_microphone_leaves_nothing(rig: Rig, registry: dict[str, str]) -> None:
    registry["mic"] = "Deny"
    assert refusal(rig).code == "MICROPHONE_BLOCKED"
    no_residue(rig)
    assert rig.pa.terminated == 1


def test_a_folder_that_fills_up_at_creation_is_a_disk_full_refusal(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(root: Path, title: str, now: Any = None) -> Path:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(storage, "new_meeting_folder", full)
    err = refusal(rig)
    assert (err.code, err.status) == ("DISK_FULL", 507)
    assert err.details["required_bytes"] == 2 * GB
    no_residue(rig)


def test_the_second_writer_failing_to_open_rolls_everything_back(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[recording.TrackWriter] = []
    real = recording.TrackWriter

    def flaky(path: Path, channels: int, rate: int) -> recording.TrackWriter:
        if len(made) == 1:
            raise PermissionError(errno.EACCES, "denied")
        made.append(real(path, channels, rate))
        return made[-1]

    monkeypatch.setattr(recording, "TrackWriter", flaky)
    assert refusal(rig).code == "OUTPUT_FOLDER_UNAVAILABLE"
    assert made[0].closed  # the first file handle was released (Windows can't delete an open file)
    no_residue(rig)


def test_a_stream_that_fails_to_start_rolls_everything_back(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = [0]

    def start(self: audio.FakeStream) -> None:
        calls[0] += 1
        if calls[0] == 2:
            raise OSError("device vanished")
        self.active = True

    monkeypatch.setattr(audio.FakeStream, "start_stream", start)
    with pytest.raises(RecordingError):
        rig.start()
    assert storage.list_meetings() == [] and list(config.default_output_folder().iterdir()) == []
    assert all(s.closed for s in rig.pa.streams) and rig.pa.terminated == 1
    assert not devices.recording_claimed() and rig.rec.current() is None
    assert rig.pub.events == []


def test_a_device_that_fails_to_start_is_not_reported_as_a_folder_problem(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def start(self: audio.FakeStream) -> None:
        raise OSError("device vanished")

    monkeypatch.setattr(audio.FakeStream, "start_stream", start)
    assert refusal(rig).code != "OUTPUT_FOLDER_UNAVAILABLE"


def test_output_folder_deleted_between_the_check_and_the_start(rig: Rig, tmp_path: Path) -> None:
    root = tmp_path / "chosen"
    root.mkdir()
    config.save_settings(config.Settings(output_folder=str(root)))

    def vanish(p: Path) -> Any:
        root.rmdir()
        return types.SimpleNamespace(free=50 * GB)

    rig.rec._disk_usage = vanish
    try:
        started = rig.start()
    except RecordingError as e:  # a clean refusal is fine too
        assert e.code == "OUTPUT_FOLDER_UNAVAILABLE"
        no_residue(rig)
        return
    assert Path(rig.folder(started.meeting_id)).is_dir()


def test_output_folder_replaced_by_a_file_between_the_check_and_the_start(
    rig: Rig, tmp_path: Path
) -> None:
    root = tmp_path / "chosen"
    root.mkdir()
    config.save_settings(config.Settings(output_folder=str(root)))

    def swap(p: Path) -> Any:
        root.rmdir()
        root.write_text("not a folder")
        return types.SimpleNamespace(free=50 * GB)

    rig.rec._disk_usage = swap
    err = refusal(rig)
    assert (err.code, err.status) == ("OUTPUT_FOLDER_UNAVAILABLE", 409)
    assert storage.list_meetings() == []
    assert rig.pa.streams == []  # the folder step fails before any device opens
    assert not devices.recording_claimed() and rig.pub.events == []


@pytest.mark.parametrize("free", [2 * GB - 1, 0, 1])
def test_free_space_just_under_two_gb_is_refused_with_the_numbers(rig: Rig, free: int) -> None:
    rig.free[0] = free
    err = refusal(rig)
    assert (err.code, err.status) == ("DISK_FULL", 507)
    assert err.details == {"free_bytes": free, "required_bytes": 2 * GB}
    no_residue(rig)


# --- concurrency ----------------------------------------------------------------------------------


def test_eight_simultaneous_starts_make_exactly_one_recording(rig: Rig) -> None:
    barrier = threading.Barrier(8)
    results: list[object] = []

    def go() -> None:
        barrier.wait(WAIT)
        try:
            results.append(rig.start())
        except RecordingError as e:
            results.append(e)

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(WAIT)
    assert not any(t.is_alive() for t in threads)
    wins = [r for r in results if isinstance(r, recording.Started)]
    losses = [r for r in results if isinstance(r, RecordingError)]
    assert len(wins) == 1 and len(losses) == 7
    assert {e.code for e in losses} == {"ALREADY_RECORDING"}
    assert len(storage.list_meetings()) == 1
    assert len(list(config.default_output_folder().iterdir())) == 1
    assert len(rig.pa.streams) == 2 and not any(s.closed for s in rig.pa.streams)
    assert len(rig.pub.of("recording.started")) == 1


def test_eight_simultaneous_posts_make_exactly_one_recording(api: TestClient, rig: Rig) -> None:
    barrier = threading.Barrier(8)

    def post(_: int) -> tuple[int, str]:
        barrier.wait(WAIT)
        r = api.post(ROUTE, json=BODY)
        return r.status_code, r.json().get("error", {}).get("code", "")

    with ThreadPoolExecutor(8) as pool:
        out = list(pool.map(post, range(8)))
    assert sorted(out) == [(201, "")] + [(409, "ALREADY_RECORDING")] * 7
    assert len(storage.list_meetings()) == 1 and len(rig.pa.streams) == 2


def test_a_sound_check_is_stopped_once_when_the_recording_starts(rig: Rig) -> None:
    check_pub = Pub()
    devices.start_soundcheck(check_pub, run_thread=False)
    assert devices.soundcheck_active()
    check_streams = list(rig.pa.streams)
    rig.start()
    assert not devices.soundcheck_active()
    assert check_pub.of("soundcheck.stopped") == [{"reason": "recording_started"}]
    assert all(s.closed for s in check_streams)
    assert len(rig.pa.streams) == 4 and not any(s.closed for s in rig.pa.streams[2:])
    rig.rec.stop()
    assert len(check_pub.of("soundcheck.stopped")) == 1  # still only once


def test_a_refused_start_leaves_a_running_sound_check_alone(rig: Rig) -> None:
    check_pub = Pub()
    devices.start_soundcheck(check_pub, run_thread=False)
    assert refusal(rig, consent_confirmed=False).code == "CONSENT_REQUIRED"
    _disk_low(rig)
    assert refusal(rig).code == "DISK_FULL"
    assert devices.soundcheck_active() and check_pub.of("soundcheck.stopped") == []


def test_a_sound_check_cannot_start_while_recording(rig: Rig) -> None:
    rig.start()
    with pytest.raises(devices.RecordingActive):
        devices.start_soundcheck(Pub(), run_thread=False)


def race(first: Callable[[], object], second: Callable[[], object]) -> None:
    """Run two callables released together by a barrier; fail if either hangs."""
    barrier = threading.Barrier(2)

    def run(fn: Callable[[], object]) -> None:
        barrier.wait(WAIT)
        fn()

    ts = [threading.Thread(target=run, args=(f,)) for f in (first, second)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(WAIT)
    assert not any(t.is_alive() for t in ts)


def test_stop_racing_start_ends_in_a_clean_state(rig: Rig) -> None:
    for i in range(8):
        outcome: dict[str, object] = {}

        def stop(outcome: dict[str, object] = outcome) -> None:
            try:
                outcome["stop"] = rig.rec.stop()
            except RecordingError as e:
                outcome["stop"] = e

        race(lambda i=i: rig.start(title=f"race {i}"), stop)
        if isinstance(outcome["stop"], RecordingError):
            assert outcome["stop"].code == "NOT_RECORDING"
            rig.rec.stop()  # the start won: end that recording
        assert rig.rec.current() is None and not devices.recording_claimed()
    stopped = rig.pub.of("recording.stopped")
    assert len(stopped) == 8 and len(rig.runner.calls) == 8
    assert len({d["meeting_id"] for d in stopped}) == 8
    assert all(s.closed for s in rig.pa.streams)


def test_stop_racing_a_disk_full_tick_stops_once(rig: Rig) -> None:
    def stop() -> None:
        try:
            rig.rec.stop("user")
        except RecordingError as e:  # the tick won and the recording is already over
            assert e.code == "NOT_RECORDING"

    for _ in range(8):
        rig.start()
        sess(rig).tracks["me"].writer.disk_full = True
        race(stop, rig.rec.tick)
        assert rig.rec.current() is None and not devices.recording_claimed()
    assert len(rig.pub.of("recording.stopping")) == 8
    assert len(rig.pub.of("recording.stopped")) == 8 and len(rig.runner.calls) == 8
    assert {d["reason"] for d in rig.pub.of("recording.stopped")} <= {"user", "disk_full"}
    assert [d["reason"] for d in rig.pub.of("recording.stopping")] == [
        d["reason"] for d in rig.pub.of("recording.stopped")
    ]


@pytest.fixture
def threaded(
    fake_audio: audio.FakePyAudio,
    registry: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> Rig:
    """A recorder with real writer and level threads."""
    clock, pub, runner = Clock(), Pub(), StubRunner()
    rec = Recorder(
        pub,
        cast(JobRunner, runner),
        clock=clock,
        disk_usage=lambda _p: types.SimpleNamespace(free=50 * GB),
        level_interval_s=0.001,
        run_threads=True,
    )
    return Rig(rec, clock, pub, runner, fake_audio)


def test_stop_returns_at_once_while_a_huge_file_converts(
    threaded: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = threaded
    inside, release = threading.Event(), threading.Event()
    real = pipeline_transcribe.convert_to_16k_mono

    def slow(src: Path, dst: Path) -> int:
        inside.set()
        assert release.wait(WAIT)
        return real(src, dst)

    monkeypatch.setattr(pipeline_transcribe, "convert_to_16k_mono", slow)
    started = rig.start()
    rig.feed("me", 105.0, 800, amp=100)
    rig.clock.t = 110.0
    stopped = rig.rec.stop()  # returned although the conversion has not finished
    assert stopped == recording.Stopped(started.meeting_id, 10)
    assert inside.wait(WAIT)
    cur = rig.rec.current()
    assert cur is not None and cur.state == "stopping" and cur.elapsed_s == 10
    rig.clock.t = 500.0  # a stopping recording's timer is frozen
    cur = rig.rec.current()
    assert cur is not None and cur.elapsed_s == 10
    assert rig.rec.stop() == stopped  # a second stop is the same answer
    assert refusal(rig).code == "ALREADY_RECORDING"
    assert devices.recording_claimed() and rig.runner.calls == []
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.status == "stopping" and m.duration_s == 10
    assert rig.pub.of("recording.stopped") == []
    # shutdown does not wait forever for a stuck conversion
    rig.rec.shutdown(timeout=0.01)
    assert rig.pub.of("recording.stopped") == []
    release.set()
    rig.rec.shutdown()  # now it waits for the real finish
    [done] = rig.pub.of("recording.stopped")
    assert done["reason"] == "user" and done["job_id"] == "job_1"  # the first stop's reason wins
    assert len(rig.pub.of("recording.stopping")) == 1 and len(rig.runner.calls) == 1
    assert not devices.recording_claimed() and rig.rec.current() is None


def test_threads_end_with_the_recording_and_no_levels_follow_stopped(threaded: Rig) -> None:
    rig = threaded
    rig.start()
    s = sess(rig)
    rig.feed("me", 101.0, 800, amp=50)
    rig.rec.stop()
    rig.rec.shutdown()  # joins the stop thread
    threads = [s.level_thread, *(t.thread for t in s.tracks.values())]
    assert all(t is not None and not t.is_alive() for t in threads)
    names = [n for n, _ in rig.pub.events]
    after = names[names.index("recording.stopped") + 1 :]
    assert "audio.levels" not in after
    assert "audio.levels" not in names[names.index("recording.stopping") :]


def test_shutdown_is_safe_when_idle_and_twice(threaded: Rig) -> None:
    threaded.rec.shutdown()
    threaded.start()
    threaded.rec.shutdown()
    threaded.rec.shutdown()
    assert len(threaded.pub.of("recording.stopped")) == 1
    assert threaded.pub.of("recording.stopped")[0]["reason"] == "shutdown"


# --- chunk timing through the queue ---------------------------------------------------------------


def test_a_stalled_writer_that_catches_up_inserts_no_false_silence(rig: Rig) -> None:
    rig.start()
    folder = rig.folder(sess(rig).meeting_id)
    for i in range(1, 11):  # ten 0.1 s chunks of non-zero sound arrive over one second
        rig.feed("me", 100.0 + i / 10, 1600, amp=1000)
    rig.clock.t = 150.0  # the writer thread was stalled for a long time ...
    rig.rec.drain()  # ... and now catches up: placement uses the callback time, not this one
    rig.clock.t = 101.0
    rig.rec.stop()
    mic = samples(folder / "mic.wav")
    assert len(mic) == 16000 and mic.count(0) == 0


def test_a_real_gap_in_the_mic_is_filled_with_silence_at_the_right_place(rig: Rig) -> None:
    rig.start()
    folder = rig.folder(sess(rig).meeting_id)
    rig.feed("me", 100.5, 8000, amp=1000)  # 0.0 to 0.5 s
    rig.feed("me", 102.0, 8000, amp=1000)  # 1.0 to 1.5 s, so 0.5 s of silence between
    rig.rec.drain()
    rig.clock.t = 102.0
    rig.rec.stop()
    mic = samples(folder / "mic.wav")
    assert len(mic) == 32000
    assert mic[:8000].count(0) == 0 and mic[24000:].count(0) == 0
    assert all(v == 0 for v in mic[8000:24000])


def test_chunks_are_written_in_arrival_order(rig: Rig) -> None:
    rig.start()
    folder = rig.folder(sess(rig).meeting_id)
    for i in range(1, 6):
        rig.feed("me", 100.0 + i * 0.1, 1600, amp=i * 100)
    rig.rec.drain()
    rig.clock.t = 100.5
    rig.rec.stop()
    mic = samples(folder / "mic.wav")
    assert [mic[i * 1600] for i in range(5)] == [100, 200, 300, 400, 500]


def test_both_tracks_end_up_the_same_length_with_ragged_chunks(rig: Rig) -> None:
    rig.start()
    folder = rig.folder(sess(rig).meeting_id)
    for i in range(1, 30):  # odd chunk sizes and arrival times on both tracks
        rig.feed("me", 100.0 + i * 0.37, 5920, amp=300)
        rig.feed("others", 100.0 + i * 0.41, 19680, amp=300)
    rig.rec.drain()
    rig.clock.t = 113.0
    rig.rec.stop()
    a, b = wav_seconds(folder / "mic.wav"), wav_seconds(folder / "computer.wav")
    assert a == pytest.approx(b, abs=0.02)
    assert a >= 13.0 - 0.02


def test_a_chunk_that_lands_after_the_stop_click_is_kept_not_lost(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = rig.start()
    folder = rig.folder(started.meeting_id)
    rig.feed("me", 105.0, 800, amp=500)
    rig.clock.t = 110.0
    real_stop = audio.FakeStream.stop_stream
    pushed = [False]

    def late(self: audio.FakeStream) -> None:
        if not pushed[0] and self.cb is not None and self.device_index == audio.MIC["index"]:
            pushed[0] = True
            rig.clock.t = 110.02
            self.cb(struct.pack("<h", 500) * 320, 320, {}, 0)  # 0.02 s after the click
        real_stop(self)

    monkeypatch.setattr(audio.FakeStream, "stop_stream", late)
    rig.rec.stop()
    # one chunk (here 20 ms) may make the mic that much longer: the tracks stay within a chunk
    assert abs(wav_seconds(folder / "mic.wav") - wav_seconds(folder / "computer.wav")) <= 0.05


# --- levels and MIC_SILENT ------------------------------------------------------------------------


@pytest.mark.parametrize("amp", [1, -1, 256, -32768])
def test_one_lsb_of_quiet_speech_is_not_silence(rig: Rig, amp: int) -> None:
    rig.start()
    rig.feed("me", 100.5, 800, amp=amp)
    rig.rec.drain()
    rig.clock.t = 110.0
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []


def test_a_single_non_zero_sample_in_a_silent_chunk_counts_as_sound(rig: Rig) -> None:
    rig.start()
    data = bytearray(1600)
    data[-2:] = struct.pack("<h", 1)
    stream = rig.stream("me")
    assert stream.cb is not None
    rig.clock.t = 100.5
    stream.cb(bytes(data), 800, {}, 0)
    rig.rec.drain()
    rig.clock.t = 110.0
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []


def test_sound_right_at_two_seconds_counts(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.5, 800, amp=0)
    rig.feed("me", 102.0, 800, amp=1)  # exactly 2.0 s after the start
    rig.rec.drain()
    rig.clock.t = 110.0
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []


def test_sound_just_after_two_seconds_does_not_count(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.5, 800, amp=0)
    rig.feed("me", 102.01, 800, amp=1)
    rig.rec.drain()
    rig.clock.t = 110.0
    rig.rec.tick()
    assert [w["warning"]["code"] for w in rig.pub.of("recording.warning")] == ["MIC_SILENT"]


def test_mic_silent_is_judged_on_the_mic_not_the_loopback(rig: Rig) -> None:
    rig.start()
    rig.feed("others", 100.5, 2400, amp=9000)
    rig.feed("me", 100.5, 800, amp=0)
    rig.rec.drain()
    rig.clock.t = 105.0
    rig.rec.tick()
    assert len(rig.pub.of("recording.warning")) == 1


def test_no_mic_track_never_warns_mic_silent(rig: Rig) -> None:
    rig.pa.open_error = OSError("no microphone")
    rig.start()
    rig.clock.t = 200.0
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []


def test_a_mic_that_never_calls_back_still_gets_the_silent_warning(rig: Rig) -> None:
    rig.start()
    rig.feed("others", 101.0, 2400, amp=1000)  # only the computer audio delivers
    rig.rec.drain()
    rig.clock.t = 103.0
    rig.rec.tick()
    assert [w["warning"]["code"] for w in rig.pub.of("recording.warning")] == ["MIC_SILENT"]


def test_a_stalled_writer_does_not_cause_a_false_silent_warning(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.1, 800, amp=0)
    rig.rec.drain()  # seen = True, heard = False
    rig.feed("me", 101.5, 800, amp=3000)  # real speech at 1.5 s, still in the queue
    rig.clock.t = 102.6  # the writer thread is 1.1 s behind when the safety check runs
    rig.rec.tick()
    assert rig.pub.of("recording.warning") == []


def test_levels_use_the_contract_payload_and_peak_since_last_event(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.1, 800, amp=16384)
    rig.feed("others", 100.1, 2400, amp=-32768)
    rig.rec.drain()
    rig.rec.tick()
    rig.rec.tick()
    first, second = rig.pub.of("audio.levels")
    assert set(first) == {"source", "me", "others"} and first["source"] == "recording"
    assert first["me"] == pytest.approx(0.5, abs=0.001) and first["others"] == pytest.approx(1.0)
    assert second["me"] == 0.0 and second["others"] == 0.0
    assert all(0.0 <= v <= 1.0 for d in (first, second) for v in (d["me"], d["others"]))


def test_no_levels_while_stopping(rig: Rig) -> None:
    rig.start()
    sess(rig).state = "stopping"
    rig.rec.tick()
    assert rig.pub.of("audio.levels") == []


# --- the meeting row, events and current ----------------------------------------------------------


def test_the_meeting_row_after_a_stop(rig: Rig) -> None:
    started = rig.start(title="Budget", attendees="Maria", notes="agenda")
    rig.feed("me", 130.0, 8000, amp=200)
    rig.clock.t = 172.9
    rig.rec.stop()
    m = storage.get_meeting(started.meeting_id)
    assert m is not None
    assert (m.title, m.attendees, m.notes) == ("Budget", "Maria", "agenda")
    assert (m.status, m.duration_s) == ("transcribing", 72)
    for stamp in (m.started_at, m.ended_at, m.consent_confirmed_at):
        assert stamp is not None and TS.match(stamp), stamp
    assert m.started_at == started.started_at == started.consent_confirmed_at
    assert m.consent_confirmed_at == m.started_at  # consent arrives with the start request
    assert m.ended_at is not None and m.ended_at >= m.started_at
    assert m.error is None
    assert {t.track: (t.file, t.device_name is not None) for t in storage.get_tracks(m.id)} == {
        "me": ("mic.wav", True),
        "others": ("computer.wav", True),
    }
    assert Path(m.folder_path).is_dir()


def test_a_start_without_a_loopback_stores_only_the_mic_track(rig: Rig) -> None:
    rig.pa.loopback = False
    started = rig.start()
    rig.clock.t = 105.0
    rig.rec.stop()
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and [t.track for t in storage.get_tracks(m.id)] == ["me"]
    assert sorted(p.name for p in rig.folder(started.meeting_id).iterdir()) == ["mic.wav"]


def test_event_order_and_payloads_follow_the_contract(rig: Rig) -> None:
    started = rig.start()
    rig.clock.t = 161.0
    rig.rec.stop()
    mid = started.meeting_id
    assert rig.pub.events == [
        ("meeting.updated", {"meeting_id": mid, "status": "recording"}),
        (
            "recording.started",
            {
                "meeting_id": mid,
                "started_at": started.started_at,
                "tracks": ["me", "others"],
                "warnings": [],
            },
        ),
        ("recording.stopping", {"meeting_id": mid, "reason": "user"}),
        (
            "meeting.updated",
            {"meeting_id": mid, "status": "stopping"},
        ),  # written on the stop thread
        ("meeting.updated", {"meeting_id": mid, "status": "transcribing"}),
        (
            "recording.stopped",
            {"meeting_id": mid, "duration_s": 61, "reason": "user", "job_id": "job_1"},
        ),
    ]
    json.dumps(rig.pub.events)  # everything is plain JSON (no bytes slipped in)


def test_started_event_carries_the_no_computer_audio_warning(rig: Rig) -> None:
    rig.pa.loopback = False
    started = rig.start()
    [event] = rig.pub.of("recording.started")
    assert event["tracks"] == ["me"] and started.tracks == ["me"]
    assert [w["code"] for w in event["warnings"]] == ["NO_COMPUTER_AUDIO"]
    assert set(event["warnings"][0]) == {"code", "message"}


def test_current_shape_idle_recording_and_stopping(api: TestClient, rig: Rig) -> None:
    idle = api.get(f"{ROUTE}/current")
    assert idle.status_code == 200 and idle.content == b"null"
    assert idle.headers["content-type"].startswith("application/json")
    mid = api.post(ROUTE, json=BODY).json()["meeting_id"]
    rig.clock.t = 105.9
    cur = api.get(f"{ROUTE}/current").json()
    assert set(cur) == {"meeting_id", "state", "started_at", "elapsed_s", "tracks", "warnings"}
    assert (cur["meeting_id"], cur["state"], cur["elapsed_s"]) == (mid, "recording", 5)
    assert TS.match(cur["started_at"]) and isinstance(cur["elapsed_s"], int)
    s = sess(rig)
    s.state, s.duration_s = "stopping", 5
    rig.clock.t = 900.0
    cur = api.get(f"{ROUTE}/current").json()
    assert (cur["state"], cur["elapsed_s"]) == ("stopping", 5)


def test_stop_route_error_and_unknown_body_are_harmless(api: TestClient, rig: Rig) -> None:
    r = api.post(f"{ROUTE}/current/stop")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "NOT_RECORDING")
    api.post(ROUTE, json=BODY)
    r = api.post(f"{ROUTE}/current/stop", json={"reason": "disk_full", "consent_confirmed": False})
    assert r.status_code == 202
    assert rig.pub.of("recording.stopping")[0]["reason"] == "user"  # the body can't pick the reason


# --- titles ---------------------------------------------------------------------------------------

TITLES = [
    "CON",
    "con",
    "NUL.txt",
    "COM1",
    "..",
    "...",
    ".",
    " ",
    "a/b:c?d*e",
    'q"u<o>t|es',
    "back\\slash",
    "trailing dot.",
    "trailing space ",
    "😀 stand-up 👩‍👩‍👧",
    "x" * 200,
    "日本語の会議",
    "tab\there",
    "\u202eevil.txt",
]


@pytest.mark.parametrize("title", TITLES)
def test_any_title_makes_a_safe_folder_and_records(rig: Rig, title: str) -> None:
    started = rig.start(title=title)
    root = config.default_output_folder()
    folder = rig.folder(started.meeting_id)
    assert folder.is_dir() and folder.parent == root
    assert not set('<>:"/\\|?*') & set(folder.name)
    assert not any(ord(c) < 32 for c in folder.name)
    assert not folder.name.endswith((" ", "."))
    assert len(folder.name) <= 17 + 60 + 5  # stamp + capped title (+ " (n)")
    assert folder.name.split(" ", 2)[-1].split(".")[0].strip().upper() not in {"CON", "NUL", "COM1"}
    rig.clock.t = 101.0
    rig.rec.stop()
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.title == (title.strip() or "Meeting")  # the row keeps the real text


def test_two_meetings_with_the_same_title_in_one_minute_get_two_folders(rig: Rig) -> None:
    a = rig.start(title="Sync")
    rig.rec.stop()
    b = rig.start(title="Sync")
    assert rig.folder(a.meeting_id) != rig.folder(b.meeting_id)


# --- Claude, secrets, audio and the network -------------------------------------------------------


def test_a_full_cycle_never_calls_claude_queues_one_transcribe_job(
    rig: Rig, fake_claude: FakeAnthropic
) -> None:
    refusal(rig, consent_confirmed=False)
    rig.start()
    rig.feed("me", 100.5, 800, amp=500)
    rig.rec.stop()
    assert fake_claude.messages.calls == []
    assert [c["kind"] for c in rig.runner.calls] == ["transcribe"]
    assert rig.pub.of("job.progress") == [] and "summary" not in rig.pub.statuses()
    m = storage.list_meetings()[0]
    assert m.status == "transcribing" and m.status != "writing_summary"


def test_nothing_audio_or_secret_reaches_events_logs_or_files(
    rig: Rig, fake_claude: FakeAnthropic, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    started = rig.start(title="Secrets")
    rig.feed("me", 100.5, 800, amp=0x5A5A)  # bytes "ZZ"
    rig.feed("others", 100.5, 2400, amp=0x5A5A)
    rig.rec.drain()
    rig.rec.tick()
    rig.rec.stop()
    sess_events = json.dumps(rig.pub.events)
    key = "sk-test-not-a-real-key"
    assert "ZZ" not in sess_events and key not in sess_events
    assert "ZZZZ" not in caplog.text and key not in caplog.text
    for f in rig.folder(started.meeting_id).iterdir():
        assert key.encode() not in f.read_bytes()


def test_a_cycle_opens_no_network_connection(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []
    real = socket.socket.connect

    def spy(self: socket.socket, addr: Any) -> Any:
        calls.append(addr)
        return real(self, addr)

    monkeypatch.setattr(socket.socket, "connect", spy)
    rig.start()
    rig.feed("me", 100.5, 800, amp=500)
    rig.rec.stop()
    assert calls == []


def test_the_recording_modules_import_no_network_or_claude_client() -> None:
    forbidden = re.compile(
        r"^\s*(import|from)\s+(socket|requests|httpx|urllib|http|aiohttp|anthropic|websockets)\b",
        re.M,
    )
    for mod in (recording, __import__("tala.api.routes_recording", fromlist=["x"])):
        src = Path(mod.__file__ or "").read_text(encoding="utf-8")
        assert forbidden.search(src) is None, mod.__name__


def test_the_stop_route_never_calls_claude(
    api: TestClient, rig: Rig, fake_claude: FakeAnthropic
) -> None:
    api.post(ROUTE, json=BODY)
    assert api.post(f"{ROUTE}/current/stop").status_code == 202
    assert fake_claude.messages.calls == []
    assert [c["kind"] for c in rig.runner.calls] == ["transcribe"]


def test_recording_routes_reject_a_missing_or_wrong_token_before_any_consent_logic(
    api: TestClient, rig: Rig
) -> None:
    r = api.post(ROUTE, json=BODY, headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    no_residue(rig)
    assert AUTH["Authorization"].endswith(TOKEN)


# --- B11 fixes: reasons, rollback, seams ---------------------------------------------------


def test_a_stream_that_will_not_start_is_a_no_audio_device_refusal_with_devices(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def start(self: audio.FakeStream) -> None:
        raise OSError("device vanished")

    monkeypatch.setattr(audio.FakeStream, "start_stream", start)
    err = refusal(rig)
    assert (err.code, err.status) == ("NO_AUDIO_DEVICE", 409)
    assert err.details["devices"]["microphone"]["state"] == "ok"
    no_residue(rig)


def test_a_silent_mic_warns_once_the_writer_is_past_the_first_two_seconds(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.1, 800, amp=0)
    rig.feed("me", 102.3, 800, amp=3000)  # speech after the 2 s window does not count
    rig.clock.t = 102.6
    rig.rec.drain()  # last processed at 102.3 > t0 + 2
    rig.feed("me", 102.5, 800, amp=3000)  # the queue is not empty, but the writer is past 2 s
    rig.rec.tick()
    assert [w["warning"]["code"] for w in rig.pub.of("recording.warning")] == ["MIC_SILENT"]


def test_a_writer_that_raises_an_odd_error_ends_the_recording_with_reason_error(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = rig.start()
    writer = sess(rig).tracks["me"].writer

    def boom(data: bytes, now: float | None = None) -> None:
        raise ValueError("odd")

    monkeypatch.setattr(writer, "write", boom)
    rig.feed("me", 100.5, 800, amp=500)
    rig.feed("me", 100.6, 800, amp=500)
    rig.feed("others", 100.6, 2400, amp=500)
    rig.rec.drain()  # keeps draining: nothing piles up
    assert sess(rig).tracks["me"].queue.empty() and sess(rig).tracks["me"].broken
    rig.clock.t = 101.0
    rig.rec.tick()
    assert rig.pub.of("recording.stopping")[0]["reason"] == "error"
    assert rig.pub.of("recording.stopped")[0]["reason"] == "error"
    folder = rig.folder(started.meeting_id)
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]


def test_a_full_disk_error_on_the_writer_is_disk_full_and_other_errors_are_not(rig: Rig) -> None:
    rig.start()
    sess(rig).tracks["me"].writer.error = OSError(errno.ENOSPC, "full")
    assert Recorder._writer_problem(sess(rig)) == "disk_full"
    sess(rig).tracks["me"].writer.error = OSError(errno.EIO, "io")
    assert Recorder._writer_problem(sess(rig)) == "error"


def test_late_chunks_after_the_stop_time_are_dropped(rig: Rig) -> None:
    rig.start()
    rig.feed("me", 100.5, 800, amp=500)
    sess(rig).stop_at = 105.0
    rig.feed("me", 106.0, 800, amp=500)  # arrived after the stop
    rig.rec.drain()
    assert (
        sess(rig).tracks["me"].writer.frames_written == 8000
    )  # 0.5 s at 16 kHz, no padding to 6 s


def _flaky_status(monkeypatch: pytest.MonkeyPatch, fail_on: str) -> None:
    real = storage.update_meeting

    def update(meeting_id: str, **changes: Any) -> Any:
        if changes.get("status") == fail_on:
            monkeypatch.setattr(storage, "update_meeting", real)  # only the first write fails
            raise OSError("database is locked")
        return real(meeting_id, **changes)

    monkeypatch.setattr(storage, "update_meeting", update)


def test_the_times_are_sent_again_when_the_stopping_write_failed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = rig.start()
    _flaky_status(monkeypatch, "stopping")
    rig.clock.t = 130.0
    rig.rec.stop()
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and (m.status, m.duration_s) == ("transcribing", 30)
    assert m.ended_at is not None


def test_the_times_are_sent_again_when_saving_failed_after_a_failed_first_write(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = rig.start()
    _flaky_status(monkeypatch, "stopping")

    def broken(folder: Path) -> list[Path]:
        raise ValueError("cannot decode")

    monkeypatch.setattr(recording, "finish_captures", broken)
    rig.clock.t = 130.0
    rig.rec.stop()
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and (m.status, m.duration_s) == ("transcription_failed", 30)
    assert m.ended_at is not None and m.error is not None


def test_a_busy_meeting_leaves_it_transcribing_with_no_job(rig: Rig) -> None:
    started = rig.start()
    rig.runner.error = MeetingBusy()
    rig.rec.stop()
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.status == "transcribing"
    assert rig.pub.of("recording.stopped")[0]["job_id"] is None


def test_a_failing_rollback_step_does_not_hide_the_original_error(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def start(self: audio.FakeStream) -> None:
        raise OSError("device vanished")

    def close_boom(*streams: Any) -> None:
        raise RuntimeError("close failed")

    monkeypatch.setattr(audio.FakeStream, "start_stream", start)
    monkeypatch.setattr(devices, "close_streams", close_boom)
    assert refusal(rig).code == "NO_AUDIO_DEVICE"
    assert rig.pa.terminated == 1  # later steps still ran
    assert not devices.recording_claimed()
    assert "rollback step failed: RuntimeError" in caplog.text
    assert storage.list_meetings() == []
    assert list(config.default_output_folder().iterdir()) == []  # writers closed, folder gone


def test_the_folder_and_row_exist_before_the_audio_lock_is_taken(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = devices.new_pyaudio
    seen: list[int] = []

    def watch() -> Any:
        seen.append(len(storage.list_meetings()))
        return real()

    monkeypatch.setattr(devices, "new_pyaudio", watch)
    rig.start()
    assert seen == [1]


def test_recording_started_is_published_inside_the_recorder_lock(rig: Rig) -> None:
    held: list[bool] = []
    lock: Any = rig.rec._lock

    def publish(name: str, data: dict[str, Any]) -> None:
        held.append(lock._is_owned())
        rig.pub(name, data)

    rig.rec._publish = publish
    rig.start()
    assert held == [True, True]  # meeting.updated and recording.started


def test_consent_time_is_when_the_request_arrived(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    n = iter(range(10, 60))
    monkeypatch.setattr(storage, "utc_now_iso", lambda: f"2026-01-01T00:00:{next(n)}Z")
    started = rig.start()
    assert started.consent_confirmed_at == "2026-01-01T00:00:10Z"
    assert started.started_at > started.consent_confirmed_at
    m = storage.get_meeting(started.meeting_id)
    assert m is not None and m.consent_confirmed_at == "2026-01-01T00:00:10Z"


def test_devices_during_a_recording_are_the_recordings_devices(api: TestClient, rig: Rig) -> None:
    api.post(ROUTE, json=BODY)
    streams = len(rig.pa.streams)
    r = api.get("/api/v1/devices")
    assert r.status_code == 200
    assert r.json() == {
        "microphone": {"state": "ok", "name": audio.MIC["name"]},
        "computer_audio": {"state": "ok", "name": audio.SPEAKERS["name"]},
    }
    assert len(rig.pa.streams) == streams and rig.pa.terminated == 0  # no second PyAudio
    api.post(f"{ROUTE}/current/stop")
    assert api.get("/api/v1/devices").status_code == 200  # probes again after the stop


def test_stop_returns_at_once_and_finishes_after_another_thread_lets_go_of_the_audio_lock(
    threaded: Rig,
) -> None:
    rig = threaded
    started = rig.start()
    folder = rig.folder(started.meeting_id)
    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with devices._audio_lock:
            holding.set()
            release.wait(WAIT)

    t = threading.Thread(target=hold)
    t.start()
    try:
        assert holding.wait(WAIT)
        rig.clock.t = 110.0
        assert rig.rec.stop() == recording.Stopped(started.meeting_id, 10)  # not blocked
        stop_thread = rig.rec._stop_thread
        assert stop_thread is not None
        stop_thread.join(0.2)
        assert stop_thread.is_alive()  # waiting for the lock
        cur = rig.rec.current()
        assert cur is not None and cur.state == "stopping"
        assert rig.pub.of("recording.stopped") == []
    finally:
        release.set()
        t.join(WAIT)
    stop_thread.join(WAIT)
    assert not stop_thread.is_alive()
    assert sorted(p.name for p in folder.iterdir()) == ["computer.wav", "mic.wav"]
    assert rig.pub.of("recording.stopped")[0]["job_id"] == "job_1"
    assert not devices.recording_claimed()


def test_stop_does_no_database_work_on_the_calling_thread(
    threaded: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = threaded
    rig.start()
    caller = threading.current_thread()
    real = storage.update_meeting
    on_caller: list[str] = []

    def update(meeting_id: str, **changes: Any) -> Any:
        if threading.current_thread() is caller:
            on_caller.append(changes["status"])
        return real(meeting_id, **changes)

    monkeypatch.setattr(storage, "update_meeting", update)
    rig.rec.stop()
    stop_thread = rig.rec._stop_thread
    assert stop_thread is not None
    stop_thread.join(WAIT)
    assert on_caller == []
    assert rig.pub.statuses()[-2:] == ["stopping", "transcribing"]
