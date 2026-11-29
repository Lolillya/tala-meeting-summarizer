"""B17: start-up crash recovery. Every leftover state is built in tmp_path; nothing is queued,
nothing is sent to Claude, nothing is published."""

import datetime as dt
import errno
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tala import config, recovery, storage
from tala import pipeline_transcribe as pt
from tala.api.app import create_app
from tala.events import EventHub
from tala.jobs import SUMMARY_INTERRUPTED_MESSAGE, JobRunner
from tests.test_api_meetings import seed
from tests.test_events_jobs import AUTH, TOKEN
from tests.test_pipeline_transcribe import capture

NOW = dt.datetime(2026, 11, 29, 9, 30, tzinfo=dt.UTC)
AT = "2026-11-29T09:30:00Z"


@pytest.fixture
def root() -> Path:
    r = config.default_output_folder()
    r.mkdir(parents=True)
    return r


@pytest.fixture
def client_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    yield


def get(meeting_id: str) -> storage.Meeting:
    m = storage.get_meeting(meeting_id)
    assert m is not None
    return m


def names(folder: str) -> list[str]:
    return sorted(p.name for p in Path(folder).iterdir())


def zero_header(path: Path) -> None:
    raw = bytearray(path.read_bytes())
    raw[4:8] = bytes(4)
    raw[40:44] = bytes(4)
    path.write_bytes(raw)


def test_recording_is_repaired_converted_and_marked(root: Path) -> None:
    m = seed(root, status="recording")
    folder = Path(m.folder_path)
    capture(folder / "mic.capture.wav", rate=48000, seconds=2.0)
    capture(folder / "computer.capture.wav", rate=48000, seconds=2.0)
    zero_header(folder / "mic.capture.wav")  # zeroed sizes after the crash
    report = recovery.recover(now=NOW)
    assert report.recovered == [m.id] and report.failed == []
    assert names(m.folder_path) == ["computer.wav", "mic.wav"]
    with wave.open(str(folder / "mic.wav"), "rb") as w:
        assert w.getframerate() == 16000 and w.getnframes() > 0
    got = get(m.id)
    assert got.status == "transcription_failed"
    assert got.error == {
        "code": "RECORDING_INTERRUPTED",
        "message": recovery.RECORDING_INTERRUPTED_MESSAGE,
        "at": AT,
        "details": {"recorded_s": 2},
    }
    assert got.duration_s == 2 and got.ended_at == AT


def test_stopping_with_converted_files_keeps_its_duration(root: Path) -> None:
    m = seed(root, status="stopping", files={})
    capture(Path(m.folder_path) / "mic.capture.wav")
    storage.update_meeting(m.id, duration_s=61, ended_at="2026-11-24T10:01:01Z")
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.error and got.error["details"] == {"recorded_s": 61}
    assert got.ended_at == "2026-11-24T10:01:01Z"
    assert names(m.folder_path) == ["mic.wav"]


def test_recording_with_no_audio_at_all_still_fails_cleanly(root: Path) -> None:
    m = seed(root, status="recording")
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.status == "transcription_failed" and got.error
    assert got.error["details"] == {"recorded_s": 0}


def test_disk_full_while_converting_keeps_the_captures(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, status="recording")
    capture(Path(m.folder_path) / "mic.capture.wav")

    def full(src: Path, dst: Path) -> int:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(pt, "convert_to_16k_mono", full)
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.status == "transcription_failed" and got.error
    assert got.error["code"] == "DISK_FULL"
    assert isinstance(got.error["details"]["free_bytes"], int)
    assert names(m.folder_path) == ["mic.capture.wav"]


def test_other_conversion_failure_is_still_recoverable(root: Path) -> None:
    m = seed(root, status="recording")
    (Path(m.folder_path) / "mic.capture.wav").write_bytes(b"not a wav")
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.status == "transcription_failed" and got.error
    assert got.error["code"] == "RECORDING_INTERRUPTED"
    assert names(m.folder_path) == ["mic.capture.wav"]  # kept


def test_transcribing_reports_the_first_unfinished_track_and_resets_it(root: Path) -> None:
    m = seed(root, status="transcribing", files={"mic.wav": b"x", "computer.wav": b"y"})
    storage.upsert_track(m.id, "me", file="mic.wav", state="done", percent=100)
    storage.upsert_track(m.id, "others", file="computer.wav", state="running", percent=40)
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.status == "transcription_failed" and got.error
    assert got.error["code"] == "TRANSCRIPTION_INTERRUPTED"
    assert got.error["details"] == {"track": "others", "percent": 40}
    rows = {t.track: t for t in storage.get_tracks(m.id)}
    assert (rows["me"].state, rows["me"].percent) == ("done", 100)
    assert (rows["others"].state, rows["others"].percent) == ("pending", 0)
    assert names(m.folder_path) == ["computer.wav", "mic.wav"]  # audio kept


def test_transcribing_without_track_rows(root: Path) -> None:
    m = seed(root, status="transcribing")
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.error and got.error["details"] == {"track": "me", "percent": 0}


def test_writing_summary_keeps_the_old_summary_byte_for_byte(root: Path) -> None:
    text = "## Overview\nCafé ☕ notes\n\n- a  \n"
    m = seed(root, status="writing_summary", files={"summary.md": text.encode()})
    storage.update_meeting(
        m.id,
        summary_markdown=text,
        summary_model="claude-sonnet-5-5",
        summary_written_at="2026-11-24T11:00:00Z",
        actions_missing_owner_or_due=2,
    )
    before = get(m.id)
    recovery.recover(now=NOW)
    got = get(m.id)
    assert got.status == "summary_failed" and got.error
    assert got.error["code"] == "SUMMARY_INTERRUPTED"
    assert got.error["message"] == SUMMARY_INTERRUPTED_MESSAGE
    assert got.error["details"] == {}
    for f in (
        "summary_markdown",
        "summary_model",
        "summary_written_at",
        "actions_missing_owner_or_due",
        "transcript_whisper_model",
    ):
        assert getattr(got, f) == getattr(before, f)
    assert (Path(m.folder_path) / "summary.md").read_bytes() == text.encode()


def test_stale_tmp_files_go_but_users_files_stay(root: Path) -> None:
    tmp = ["mic.wav.tmp", "computer.wav.tmp", "transcript.txt.tmp", "summary.md.tmp"]
    m = seed(
        root, status="done", files={**{n: b"t" for n in tmp}, "summary.md": b"s", "my.tmp": b"u"}
    )
    recovery.recover(now=NOW)
    assert names(m.folder_path) == ["my.tmp", "summary.md"]
    assert get(m.id).status == "done"


def test_tmp_files_in_a_folder_outside_the_output_roots_are_left(
    tmp_path: Path, root: Path
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    folder = storage.new_meeting_folder(outside, "Sneaky")
    (folder / "mic.wav.tmp").write_bytes(b"x")
    (folder / "mic.capture.wav").write_bytes(b"x")
    m = storage.create_meeting(
        title="Sneaky", folder=folder, started_at=AT, consent_confirmed_at=AT, status="recording"
    )
    recovery.recover(now=NOW)
    assert names(str(folder)) == ["mic.capture.wav", "mic.wav.tmp"]  # nothing touched
    assert get(m.id).status == "transcription_failed"  # but the row is still made honest


def test_other_statuses_are_untouched(root: Path) -> None:
    states: list[storage.MeetingStatus] = [
        "transcription_failed",
        "transcript_ready",
        "summary_failed",
        "done",
    ]
    ms = [seed(root, f"M{i}", status=s) for i, s in enumerate(states)]
    before = [get(m.id) for m in ms]
    report = recovery.recover(now=NOW)
    assert report.recovered == [] and [get(m.id) for m in ms] == before


def test_staging_folders_are_swept_in_every_allowed_root(tmp_path: Path, root: Path) -> None:
    old = tmp_path / "old-root"
    old.mkdir()
    config.update_settings({"past_output_folders": (str(old),)})
    for r in (root, old):
        left = r / ".tala-deleting-abc123"
        left.mkdir()
        (left / "mic.wav").write_bytes(b"x")
    keep = old / ".tala-deleting-def456"
    keep.mkdir()
    (keep / "mine.txt").write_bytes(b"x")
    recovery.recover(now=NOW)
    assert not (root / ".tala-deleting-abc123").exists()
    assert not (old / ".tala-deleting-abc123").exists()
    assert (keep / "mine.txt").exists()  # the user's file stays


def test_one_bad_meeting_does_not_stop_the_rest(
    root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bad = seed(root, "Bad", status="transcribing", started_at="2026-11-24T12:00:00Z")
    good = seed(root, "Good", status="writing_summary")
    real = storage.get_tracks

    def boom(meeting_id: str) -> list[storage.TrackRow]:
        if meeting_id == bad.id:
            raise RuntimeError("secret transcript text")
        return real(meeting_id)

    monkeypatch.setattr(storage, "get_tracks", boom)
    report = recovery.recover(now=NOW)
    assert report.failed == [bad.id] and report.recovered == [good.id]
    assert get(good.id).status == "summary_failed"
    assert get(bad.id).status == "transcribing"
    assert bad.id in caplog.text and "RuntimeError" in caplog.text
    assert "secret" not in caplog.text


def test_recover_twice_changes_nothing_more(root: Path) -> None:
    a = seed(root, "A", status="recording")
    capture(Path(a.folder_path) / "mic.capture.wav")
    b = seed(root, "B", status="transcribing")
    c = seed(root, "C", status="writing_summary", files={"transcript.txt.tmp": b"x"})
    recovery.recover(now=NOW)
    snap = [(get(m.id), names(m.folder_path)) for m in (a, b, c)]
    again = recovery.recover(now=NOW + dt.timedelta(hours=1))
    assert again.recovered == []
    assert [(get(m.id), names(m.folder_path)) for m in (a, b, c)] == snap


def test_no_job_no_claude_no_events(root: Path, fake_claude: object, client_env: None) -> None:
    seed(root, status="transcribing")
    seed(root, "S", status="writing_summary")
    hub = EventHub()
    runner = JobRunner(hub)
    seen: list[object] = []
    hub.publish = lambda *a, **k: seen.append(a)  # type: ignore[method-assign]
    app = create_app(hub=hub, runner=runner)
    with TestClient(app, "http://127.0.0.1", headers=AUTH) as client:
        assert all(runner.active_job_for(r.id) is None for r in storage.list_meetings())
        assert client.get("/api/v1/health").status_code == 200
    runner.shutdown(wait=True)
    assert fake_claude.messages.calls == []  # type: ignore[attr-defined]
    assert seen == []


def test_the_lifespan_recovers_before_serving(root: Path, client_env: None) -> None:
    m = seed(root, status="writing_summary")
    app = create_app()
    assert get(m.id).status == "writing_summary"  # building the app changes nothing
    with TestClient(app, "http://127.0.0.1", headers=AUTH) as client:
        body = client.get(f"/api/v1/meetings/{m.id}").json()
        assert body["status"] == "summary_failed"
        assert body["error"]["code"] == "SUMMARY_INTERRUPTED"


def test_a_recovery_crash_does_not_stop_startup(
    root: Path, client_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(now: dt.datetime | None = None) -> recovery.Report:
        raise RuntimeError("x")

    monkeypatch.setattr(recovery, "recover", boom)
    with TestClient(create_app(), "http://127.0.0.1", headers=AUTH) as client:
        assert client.get("/api/v1/health").status_code == 200
