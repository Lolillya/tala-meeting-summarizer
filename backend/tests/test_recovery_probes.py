# ruff: noqa: F811
"""B17 probes: start-up crash recovery, end to end. A crash is simulated by leaving the files and
rows exactly as a killed process would (stale WAV headers, rows still "recording"), then booting
a new app. No sleeps; the network, hardware, Whisper and Claude are all fakes.

Tests marked xfail(strict=True) pin a known bug: when it is fixed the test passes and strict mode
fails the run until the marker is removed.
"""

import errno
import logging
import os
import re
import sqlite3
import stat
import struct
import subprocess
import time
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala import config, recovery, storage
from tala import pipeline_transcribe as pt
from tala.api.app import create_app
from tala.api.routes_meetings import OURS
from tala.audio_files import TrackWriter
from tala.jobs import JobRunner
from tests.fakes.claude import FakeAnthropic
from tests.fakes.whisper import FakeWhisperModel
from tests.test_api_meetings import seed
from tests.test_events_jobs import AUTH, RecordingHub
from tests.test_pipeline_transcribe import capture
from tests.test_recording import (
    Rig,
    _release_devices,  # noqa: F401  (autouse fixture)
    registry,  # noqa: F401  (fixture used by rig)
    rig,  # noqa: F401  (fixture)
)
from tests.test_recovery import AT, NOW, get, names, zero_header
from tests.test_transcribe_job import (
    _env,  # noqa: F401  (autouse fixture: token, origin, model cache)
    ensured,  # noqa: F401  (fixture)
    long_segments,
    uses,
    wait_ended,
    wav,
)

M = "/api/v1/meetings"
TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
WORD = "min" + "utes"  # the UI says "summary", never this word


@pytest.fixture
def root() -> Path:
    r = config.default_output_folder()
    r.mkdir(parents=True)
    return r


@contextmanager
def boot() -> Iterator[tuple[TestClient, RecordingHub]]:
    """A fresh app (its own hub and runner); the lifespan runs recovery before the first request."""
    hub = RecordingHub()
    runner = JobRunner(hub)
    with TestClient(create_app(hub=hub, runner=runner), "http://127.0.0.1", headers=AUTH) as c:
        yield c, hub


def body(c: TestClient, meeting_id: str) -> dict[str, Any]:
    r = c.get(f"{M}/{meeting_id}")
    assert r.status_code == 200
    out: dict[str, Any] = r.json()
    return out


def try_again(c: TestClient, hub: RecordingHub, meeting_id: str) -> dict[str, Any]:
    r = c.post(f"{M}/{meeting_id}/transcribe")
    assert r.status_code == 202, r.text
    wait_ended(hub, r.json()["job_id"])
    return body(c, meeting_id)


def track_rows(m: storage.Meeting, others: bool = True) -> None:
    """The rows the recorder writes when a recording starts (one per track it opened)."""
    storage.upsert_track(m.id, "me", file="mic.wav", device_name="mic")
    if others:
        storage.upsert_track(m.id, "others", file="computer.wav", device_name="speakers")


def stale_header(raw: bytes) -> bool:
    return struct.unpack_from("<I", raw, 40)[0] < len(raw) - 44


# ---------------------------------------------------------------- crash simulations


def test_real_recorder_crash_then_recovery_then_try_again(
    rig: Rig, root: Path, fake_whisper: FakeWhisperModel, fake_claude: FakeAnthropic, ensured: Any
) -> None:
    started = rig.start()
    mid, folder = started.meeting_id, rig.folder(started.meeting_id)
    rig.feed("me", 101.0, 16000, amp=3000)
    rig.feed("others", 101.0, 48000, amp=3000)
    rig.rec.drain()
    s = rig.rec._session
    assert s is not None
    for t in s.tracks.values():  # what reached the disk before the process was killed
        t.writer._wf._file.flush()  # type: ignore[attr-defined]
    snap = {p.name: p.read_bytes() for p in folder.glob("*.capture.wav")}
    assert set(snap) == {"mic.capture.wav", "computer.capture.wav"}
    for name, raw in snap.items():  # a killed process never patched the header sizes
        snap[name] = raw[:4] + bytes(4) + raw[8:40] + bytes(4) + raw[44:]
        assert stale_header(snap[name]) and len(raw) > 44
    rig.clock.t = 102.0
    rig.rec.stop()  # only to release the fake devices; the files are put back below
    for p in folder.glob("*.wav"):
        p.unlink()
    for name, raw in snap.items():
        (folder / name).write_bytes(raw)
    storage.update_meeting(mid, status="recording", error=None, ended_at=None, duration_s=None)

    with boot() as (c, hub):
        got = body(c, mid)
        assert got["status"] == "transcription_failed"
        assert got["error"]["code"] == "RECORDING_INTERRUPTED"
        assert got["error"]["details"] == {"recorded_s": 1}
        assert got["duration_s"] == 1 and got["ended_at"]
        assert sorted(f["name"] for f in got["files"]) == ["computer.wav", "mic.wav"]
        for f in got["files"]:
            assert f["size_bytes"] == (folder / f["name"]).stat().st_size > 44
        assert {t["track"]: t["size_bytes"] for t in got["tracks"]} == {
            "me": (folder / "mic.wav").stat().st_size,
            "others": (folder / "computer.wav").stat().st_size,
        }
        assert names(str(folder)) == ["computer.wav", "mic.wav"]
        assert hub.names() == []  # no job, no event
        done = try_again(c, hub, mid)
        assert done["status"] == "transcript_ready" and done["error"] is None
    assert fake_claude.messages.calls == []


def test_crash_mid_transcription_try_again_redoes_only_the_unfinished_track(
    root: Path, fake_whisper: FakeWhisperModel, fake_claude: FakeAnthropic, ensured: Any
) -> None:
    m = seed(root, status="transcribing")
    folder = Path(m.folder_path)
    for track, name in (("me", "mic.wav"), ("others", "computer.wav")):
        wav(folder / name)
        storage.upsert_track(m.id, track, file=name, device_name="dev")
    fake_whisper.segments_by_file["computer.wav"] = long_segments(4, 10)
    fake_whisper.fail_after = 2
    with boot() as (c, hub):  # a real run that leaves "me" done with its segments saved
        storage.update_meeting(m.id, status="transcribing")
        assert try_again(c, hub, m.id)["status"] == "transcription_failed"
    fake_whisper.fail_after, fake_whisper.calls = None, []
    # the process dies while the computer track is running
    storage.update_meeting(m.id, status="transcribing", error=None)
    storage.upsert_track(m.id, "others", state="running", percent=40)
    with boot() as (c, hub):
        got = body(c, m.id)
        assert got["error"]["code"] == "TRANSCRIPTION_INTERRUPTED"
        assert got["error"]["details"] == {"track": "others", "percent": 40}
        rows = {t["track"]: t for t in got["tracks"]}
        assert (rows["me"]["state"], rows["others"]["state"]) == ("done", "pending")
        assert rows["others"]["percent"] == 0
        assert fake_whisper.calls == []  # recovery transcribes nothing
        done = try_again(c, hub, m.id)
        assert done["status"] == "transcript_ready"
        assert uses(fake_whisper) == ["computer.wav"]
    assert fake_claude.messages.calls == []


def test_all_tracks_done_when_the_crash_hit_is_merged_by_try_again(
    root: Path, fake_whisper: FakeWhisperModel, ensured: Any
) -> None:
    m = seed(root, status="transcribing")
    for track, name in (("me", "mic.wav"), ("others", "computer.wav")):
        wav(Path(m.folder_path) / name)
        storage.upsert_track(m.id, track, file=name, state="done", percent=100, words=2)
        storage.save_track_segments(
            m.id, track, [storage.RawSegment(1.0, 2.0, "hello there")], "small", None
        )
    with boot() as (c, hub):
        got = body(c, m.id)
        assert got["status"] == "transcription_failed"
        assert got["error"]["code"] == "TRANSCRIPTION_INTERRUPTED"
        assert got["error"]["details"]["track"] in ("me", "others")
        assert try_again(c, hub, m.id)["status"] == "transcript_ready"
        assert uses(fake_whisper) == []  # nothing left to transcribe


def test_crash_mid_summary_keeps_the_old_summary_and_never_calls_claude(
    root: Path, fake_claude: FakeAnthropic
) -> None:
    text = "## Overview\nCafé ☕ — 3 decisions\n"
    m = seed(root, status="writing_summary", files={"summary.md": text.encode("utf-8")})
    storage.update_meeting(
        m.id,
        summary_markdown=text,
        summary_model="claude-sonnet-5-5",
        summary_written_at="2026-11-24T11:00:00Z",
    )
    before = (Path(m.folder_path) / "summary.md").read_bytes()
    seen = []
    for _ in range(2):  # a second start-up must change nothing and call nothing
        with boot() as (c, _hub):
            got = body(c, m.id)
            seen.append(got["error"])
            assert got["status"] == "summary_failed"
            assert got["summary_markdown"] == text and got["has_summary"] is True
            assert got["error"]["code"] == "SUMMARY_INTERRUPTED" and got["error"]["details"] == {}
        assert fake_claude.messages.calls == []
        assert (Path(m.folder_path) / "summary.md").read_bytes() == before
    assert seen[0] == seen[1]  # same error, same `at`


# ---------------------------------------------------------------- contract shapes


def test_every_error_matches_the_contract_shape(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = seed(root, "R", status="recording")
    capture(Path(rec.folder_path) / "mic.capture.wav", seconds=1.0)
    full = seed(root, "F", status="stopping")
    capture(Path(full.folder_path) / "mic.capture.wav", seconds=1.0)
    tr = seed(root, "T", status="transcribing")
    sm = seed(root, "S", status="writing_summary")
    real = pt.convert_to_16k_mono

    def convert(src: Path, dst: Path) -> int:
        if Path(src).parent.name.endswith(" F"):
            raise OSError(errno.ENOSPC, "full")
        return real(src, dst)

    monkeypatch.setattr(pt, "convert_to_16k_mono", convert)
    keys = {
        "RECORDING_INTERRUPTED": {"recorded_s"},
        "DISK_FULL": {"free_bytes"},
        "TRANSCRIPTION_INTERRUPTED": {"track", "percent"},
        "SUMMARY_INTERRUPTED": set(),
    }
    with boot() as (c, _hub):
        for m, code in (
            (rec, "RECORDING_INTERRUPTED"),
            (full, "DISK_FULL"),
            (tr, "TRANSCRIPTION_INTERRUPTED"),
            (sm, "SUMMARY_INTERRUPTED"),
        ):
            err = body(c, m.id)["error"]
            assert err["code"] == code
            assert set(err) == {"code", "message", "at", "details"}
            assert TS.match(err["at"]) and set(err["details"]) == keys[code]
            assert err["message"].strip().endswith(".") and WORD not in err["message"].lower()
            assert code not in err["message"] and "Traceback" not in err["message"]
            for k, v in err["details"].items():
                assert (v in ("me", "others")) if k == "track" else (type(v) is int and v >= 0)
        assert body(c, full.id)["status"] == "transcription_failed"
        assert body(c, sm.id)["status"] == "summary_failed"
        listed = {r["id"]: r["status"] for r in c.get(M).json()["items"]}
        assert listed[rec.id] == listed[full.id] == listed[tr.id] == "transcription_failed"


# ---------------------------------------------------------------- odd captures


def test_both_captures_missing_then_try_again_fails_plainly(
    root: Path, fake_whisper: FakeWhisperModel, ensured: Any
) -> None:
    m = seed(root, status="recording")
    track_rows(m)
    with boot() as (c, hub):
        got = body(c, m.id)
        assert got["error"]["code"] == "RECORDING_INTERRUPTED"
        assert got["error"]["details"] == {"recorded_s": 0}
        assert all(t["size_bytes"] is None for t in got["tracks"])
        again = try_again(c, hub, m.id)
        assert again["status"] == "transcription_failed"
        assert again["error"]["code"] != "INTERNAL_ERROR"
        assert again["error"]["message"] and WORD not in again["error"]["message"].lower()


def test_zero_byte_capture_is_kept_and_try_again_does_not_crash(
    root: Path, fake_whisper: FakeWhisperModel, ensured: Any
) -> None:
    m = seed(root, status="recording", files={"mic.capture.wav": b""})
    track_rows(m, others=False)
    with boot() as (c, hub):
        got = body(c, m.id)
        assert got["error"]["code"] == "RECORDING_INTERRUPTED"
        assert names(m.folder_path) == ["mic.capture.wav"]  # audio (what there is) never deleted
        again = try_again(c, hub, m.id)
        assert again["status"] == "transcription_failed"
        assert again["error"]["code"] != "INTERNAL_ERROR"


def test_header_only_capture_becomes_a_silent_recording(
    root: Path, fake_whisper: FakeWhisperModel, ensured: Any
) -> None:
    m = seed(root, status="recording")
    track_rows(m, others=False)
    capture(Path(m.folder_path) / "mic.capture.wav", seconds=0.0)
    assert (Path(m.folder_path) / "mic.capture.wav").stat().st_size == 44
    with boot() as (c, hub):
        got = body(c, m.id)
        assert got["error"]["details"] == {"recorded_s": 0}
        again = try_again(c, hub, m.id)
        assert again["status"] == "transcription_failed"
        assert again["error"]["code"] in ("SILENT_RECORDING", "NO_SPEECH")
        assert fake_whisper.calls == []


def test_crash_during_conversion_leaves_a_partial_tmp_and_the_capture(root: Path) -> None:
    m = seed(root, status="stopping", files={"mic.wav.tmp": b"half a conversion"})
    capture(Path(m.folder_path) / "mic.capture.wav", rate=48000, seconds=1.0)
    recovery.recover(now=NOW)
    assert names(m.folder_path) == ["mic.wav"]
    with wave.open(str(Path(m.folder_path) / "mic.wav"), "rb") as w:
        assert w.getframerate() == 16000 and w.getnframes() >= 15000


def test_crash_after_the_final_wav_was_written_but_before_the_capture_was_removed(
    root: Path,
) -> None:
    m = seed(root, status="stopping")
    capture(Path(m.folder_path) / "mic.capture.wav", rate=48000, seconds=1.0)
    src = Path(m.folder_path) / "mic.capture.wav"
    (Path(m.folder_path) / "mic.wav").write_bytes(src.read_bytes())  # stale 48 kHz copy
    recovery.recover(now=NOW)
    assert names(m.folder_path) == ["mic.wav"]
    with wave.open(str(Path(m.folder_path) / "mic.wav"), "rb") as w:
        assert w.getframerate() == 16000


def test_huge_capture_converts_within_budget(root: Path) -> None:
    """~30 s of stereo 48 kHz (the computer track). Extrapolate x120 for one hour."""
    m = seed(root, status="recording")
    w = TrackWriter(Path(m.folder_path) / "computer.capture.wav", 2, 48000)
    w.start(0.0)
    w.write(b"\x10\x00\xf0\xff" * 48000 * 30, now=30.0)
    w.close(30.0)
    zero_header(Path(m.folder_path) / "computer.capture.wav")
    t0 = time.perf_counter()
    recovery.recover(now=NOW)
    took = time.perf_counter() - t0
    print(
        f"\nrecover() of a 30 s stereo capture: {took:.2f} s (x120 = {took * 120:.0f} s per hour)"
    )
    assert took < 10
    assert get(m.id).error == {
        "code": "RECORDING_INTERRUPTED",
        "message": recovery.RECORDING_INTERRUPTED_MESSAGE,
        "at": AT,
        "details": {"recorded_s": 30},
    }


# ---------------------------------------------------------------- folders and paths


def test_a_folder_in_a_past_output_root_is_still_recovered(tmp_path: Path, root: Path) -> None:
    old = tmp_path / "old-root"
    old.mkdir()
    config.update_settings({"past_output_folders": (str(old),)})
    m = seed(old, "Old", status="recording", files={"mic.wav.tmp": b"x"})
    capture(Path(m.folder_path) / "mic.capture.wav", rate=48000, seconds=1.0)
    recovery.recover(now=NOW)
    assert names(m.folder_path) == ["mic.wav"]
    assert get(m.id).status == "transcription_failed"


@pytest.mark.parametrize("status", ["recording", "stopping", "transcribing", "writing_summary"])
def test_a_folder_that_was_moved_or_deleted_does_not_stop_recovery(
    root: Path, status: storage.MeetingStatus
) -> None:
    m = seed(root, status=status)
    Path(m.folder_path).rmdir()
    other = seed(root, "Other", status="writing_summary")
    report = recovery.recover(now=NOW)
    assert report.failed == []
    assert get(m.id).status != status and get(other.id).status == "summary_failed"


def test_a_row_pointing_at_the_working_folder_deletes_nothing(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "mic.wav.tmp").write_bytes(b"x")
    (cwd / "mic.capture.wav").write_bytes(b"x")
    monkeypatch.chdir(cwd)
    for folder in (Path(""), Path("."), root, root.parent):
        storage.create_meeting(
            title="Weird",
            folder=folder,
            started_at="2026-11-24T10:00:00Z",
            consent_confirmed_at="2026-11-24T10:00:00Z",
            status="recording",
        )
    (root.parent / "mic.wav.tmp").write_bytes(b"x")
    recovery.recover(now=NOW)
    assert names(str(cwd)) == ["mic.capture.wav", "mic.wav.tmp"]
    assert (root.parent / "mic.wav.tmp").exists()


def test_a_junction_named_like_a_meeting_folder_is_not_followed(root: Path, tmp_path: Path) -> None:
    target = tmp_path / "precious"
    target.mkdir()
    (target / "mic.wav.tmp").write_bytes(b"keep")
    (target / "mic.capture.wav").write_bytes(b"keep")
    link = root / "2026-11-24 1000 Evil"
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False
    )
    if made.returncode != 0:
        pytest.skip("can't make a junction here")
    m = storage.create_meeting(
        title="Evil",
        folder=link,
        started_at="2026-11-24T10:00:00Z",
        consent_confirmed_at="2026-11-24T10:00:00Z",
        status="recording",
    )
    recovery.recover(now=NOW)
    assert names(str(target)) == ["mic.capture.wav", "mic.wav.tmp"]
    assert get(m.id).status == "transcription_failed"
    os.rmdir(link)


@pytest.mark.parametrize(
    "title",
    ["a/b: c? d*", "日本語 😀", "x" * 500, "CON", "trailing dot.", "..", '<>|"\\'],
)
def test_meeting_titles_with_special_characters_recover(root: Path, title: str) -> None:
    m = seed(root, title, status="recording")
    capture(Path(m.folder_path) / "mic.capture.wav", rate=48000, seconds=1.0)
    (Path(m.folder_path) / "mic.wav.tmp").write_bytes(b"x")
    assert recovery.recover(now=NOW).failed == []
    assert names(m.folder_path) == ["mic.wav"]
    err = get(m.id).error
    assert err is not None and err["code"] == "RECORDING_INTERRUPTED"


def test_read_only_captures_are_kept_and_the_row_is_still_made_honest(root: Path) -> None:
    m = seed(root, status="recording")
    p = Path(m.folder_path) / "mic.capture.wav"
    capture(p, rate=48000, seconds=1.0)
    p.chmod(stat.S_IREAD)
    try:
        report = recovery.recover(now=NOW)
        assert report.failed == []
        assert get(m.id).status == "transcription_failed"
        assert p.exists() or (Path(m.folder_path) / "mic.wav").exists()  # audio never lost
    finally:
        for f in Path(m.folder_path).iterdir():
            f.chmod(stat.S_IWRITE | stat.S_IREAD)


@pytest.mark.xfail(
    strict=True,
    reason="B17 nit: a read-only stale *.tmp of Tala's own is skipped (unlink fails on Windows); "
    "delete's purge clears the read-only flag, recovery doesn't (recovery.py _remove_tmp)",
)
def test_read_only_stale_tmp_is_removed(root: Path) -> None:
    m = seed(root, status="done", files={"mic.wav.tmp": b"x"})
    p = Path(m.folder_path) / "mic.wav.tmp"
    p.chmod(stat.S_IREAD)
    try:
        recovery.recover(now=NOW)
        assert not p.exists()
    finally:
        if p.exists():
            p.chmod(stat.S_IWRITE | stat.S_IREAD)


# ---------------------------------------------------------------- .tmp safety


def test_every_tala_tmp_name_goes_and_look_alikes_stay(root: Path) -> None:
    ours = [n for n in OURS if n.endswith(".tmp")]
    users = ["my.tmp", "notes.txt.tmp", "mic.wav.tmp.bak", "xmic.wav.tmp", "transcript.txt.tmp.old"]
    m = seed(root, status="done", files={n: b"x" for n in [*ours, *users]})
    (Path(m.folder_path) / "summary.md.tmp").unlink()
    (Path(m.folder_path) / "summary.md.tmp").mkdir()  # a folder with Tala's tmp name stays
    recovery.recover(now=NOW)
    assert names(m.folder_path) == sorted([*users, "summary.md.tmp"])


# ---------------------------------------------------------------- start-up order and limits


def test_recovery_runs_before_any_request_and_leaves_a_later_recording_alone(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_recording import BODY, TOKEN  # noqa: PLC0415

    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    hub = RecordingHub()
    app = create_app(hub=hub, runner=JobRunner(hub), recorder=rig.rec)
    real, order = recovery.recover, []

    def spy(now: Any = None) -> recovery.Report:
        order.append(app.state.recorder.current())
        return real(now)

    monkeypatch.setattr(recovery, "recover", spy)
    with TestClient(app, "http://127.0.0.1", headers=AUTH) as c:
        assert order == [None]  # nothing was recording when recovery ran
        r = c.post("/api/v1/recordings", json=BODY)
        assert r.status_code == 201
        assert body(c, r.json()["meeting_id"])["status"] == "recording"
        c.post("/api/v1/recordings/current/stop")


@pytest.mark.xfail(
    strict=True,
    reason="B17 nit: recover() has no live-recording guard; it is only safe because it runs once "
    "before the recorder can start. Called later it would convert files under open writers.",
)
def test_recover_called_while_a_recording_is_live_leaves_it_alone(rig: Rig, root: Path) -> None:
    started = rig.start()
    try:
        recovery.recover(now=NOW)
        m = storage.get_meeting(started.meeting_id)
        assert m is not None and m.status == "recording"
    finally:
        rig.rec.stop()


def test_a_locked_database_does_not_hang_or_crash_startup(
    root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    m = seed(root, "SECRET-TITLE-LOCK", status="writing_summary")
    monkeypatch.setattr(storage, "BUSY_TIMEOUT_S", 0.2)  # by default every write waits 30 s
    other = sqlite3.connect(storage.db_path(), isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        with caplog.at_level(logging.DEBUG), boot() as (c, _hub):
            assert c.get("/api/v1/health").status_code == 200
        assert get(m.id).status == "writing_summary"  # not changed, and not lost
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert "SECRET-TITLE" not in caplog.text
    report = recovery.recover(now=NOW)  # once the lock is gone the next start-up fixes it
    assert report.recovered == [m.id] and get(m.id).status == "summary_failed"


def test_500_meetings_recover_in_a_reasonable_time(root: Path) -> None:
    statuses: list[storage.MeetingStatus] = ["transcribing", "writing_summary", "done", "done"]
    ms = [seed(root, f"M{i}", status=statuses[i % 4]) for i in range(500)]
    t0 = time.perf_counter()
    report = recovery.recover(now=NOW)
    took = time.perf_counter() - t0
    print(f"\nrecover() with 500 meetings (250 to fix): {took:.2f} s")
    assert len(report.recovered) == 250 and report.failed == []
    assert took < 30
    assert sum(get(m.id).status in ("transcription_failed", "summary_failed") for m in ms) == 250


# ---------------------------------------------------------------- privacy


def test_logs_hold_no_titles_transcripts_summaries_paths_or_keys(
    root: Path, fake_claude: FakeAnthropic, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "SECRET-BODY-4417"
    bad = seed(root, "SECRET-TITLE-4417", status="recording", files={"mic.capture.wav": b"junk"})
    ok = seed(root, "SECRET-TITLE-9", status="stopping")
    capture(Path(ok.folder_path) / "mic.capture.wav", rate=48000, seconds=1.0)
    summ = seed(root, "SECRET-TITLE-2", status="writing_summary")
    storage.update_meeting(summ.id, summary_markdown=f"## Overview\n{secret}\n")
    tr = seed(root, "SECRET-TITLE-3", status="transcribing")
    wav(Path(tr.folder_path) / "mic.wav")
    storage.upsert_track(tr.id, "me", file="mic.wav", state="running", percent=10)
    storage.save_track_segments(tr.id, "me", [storage.RawSegment(1.0, 2.0, secret)], "small", None)
    with caplog.at_level(logging.DEBUG):
        recovery.recover(now=NOW)
        with boot():
            pass
    assert get(bad.id).status == "transcription_failed"
    for needle in (secret, "SECRET-TITLE", str(root), "sk-test", "ANTHROPIC"):
        assert needle not in caplog.text
    assert fake_claude.messages.calls == []


@pytest.mark.xfail(
    strict=True,
    reason="B17 should-fix: when conversion fails (disk full, locked capture) the capture is kept "
    "but duration_s is stored as 0 and nothing sets it again after Try again "
    "(recovery.py _recorded_s only reads converted WAVs)",
)
def test_duration_survives_a_failed_conversion(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    m = seed(root, status="recording")
    capture(Path(m.folder_path) / "mic.capture.wav", rate=48000, seconds=2.0)

    def full(src: Path, dst: Path) -> int:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(pt, "convert_to_16k_mono", full)
    recovery.recover(now=NOW)
    assert get(m.id).duration_s == 2
