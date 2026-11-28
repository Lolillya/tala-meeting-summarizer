"""B13: the transcription job and POST /meetings/{id}/transcribe. FakeWhisperModel only; the model
download is patched out; no sleeps (jobs run on the real runner and tests wait on events)."""

import errno
import os
import threading
import wave
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala import config, models, storage, transcription
from tala import pipeline_transcribe as pt
from tala.api.app import create_app
from tala.audio_files import TrackWriter
from tala.jobs import Job, JobRunner
from tests.fakes.whisper import FakeWhisperModel, seg
from tests.test_events_jobs import AUTH, TOKEN, WAIT, RecordingHub

STARTED = "2026-11-24T10:00:00Z"
URL = "/api/v1/meetings/{}/transcribe"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    transcription.clear_model_cache()
    yield
    transcription.clear_model_cache()


@pytest.fixture
def ensured(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []

    def fake(name: str, ctx: Any, cancel_code: str = "") -> None:
        names.append(name)

    monkeypatch.setattr(models, "ensure_model", fake)
    return names


@pytest.fixture
def hub() -> RecordingHub:
    return RecordingHub()


@pytest.fixture
def runner(hub: RecordingHub) -> Iterator[JobRunner]:
    r = JobRunner(hub)
    yield r
    r.shutdown(wait=True)


def wav(path: Path, amplitude: int = 3000, seconds: int = 1) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(int(amplitude).to_bytes(2, "little", signed=True) * 16000 * seconds)


def make_meeting(
    tmp_path: Path, status: storage.MeetingStatus = "transcribing", **amps: int
) -> storage.Meeting:
    folder = tmp_path / "meeting"
    folder.mkdir(parents=True, exist_ok=True)
    m = storage.create_meeting(
        title="Sync",
        folder=folder,
        started_at=STARTED,
        consent_confirmed_at=STARTED,
        attendees="",
        notes="",
    )
    for track, name in (("me", "mic.wav"), ("others", "computer.wav")):
        wav(folder / name, amps.get(track, 3000))
        storage.upsert_track(m.id, track, file=name, device_name="dev")
    storage.update_meeting(m.id, status=status)
    return m


def wait_ended(hub: RecordingHub, job_id: str) -> str:
    """Wait for `job.done` or `job.failed` of this job and return which one came."""
    with hub.cond:
        assert hub.cond.wait_for(
            lambda: any(
                e.name in ("job.done", "job.failed") and e.data["job_id"] == job_id
                for e in hub.events
            ),
            WAIT,
        )
        return next(
            e.name
            for e in hub.events
            if e.name in ("job.done", "job.failed") and e.data["job_id"] == job_id
        )


def run(runner: JobRunner, hub: RecordingHub, meeting_id: str, **kw: Any) -> Job:
    """Queue the real job and wait for it to end (done or failed)."""
    job = runner.submit(
        "transcribe",
        pt.make_transcribe_work(meeting_id, **kw),
        meeting_id=meeting_id,
        on_failed=pt.on_transcribe_failed,
        unless_busy=True,
    )
    wait_ended(hub, job.id)
    done = runner.get(job.id)
    assert done is not None
    return done


def meeting(meeting_id: str) -> storage.Meeting:
    m = storage.get_meeting(meeting_id)
    assert m is not None
    return m


def tracks(meeting_id: str) -> dict[str, storage.TrackRow]:
    return {t.track: t for t in storage.get_tracks(meeting_id)}


def uses(model: FakeWhisperModel) -> list[str]:
    # The CUDA warm-up (when a GPU exists) transcribes an array, not a file: leave it out.
    return [Path(p).name for p, _ in model.calls if str(p).endswith(".wav")]


def long_segments(n: int, step: int = 5) -> list[NS]:
    return [seg(i * step, (i + 1) * step, f" line number {i} here") for i in range(n)]


def test_full_run_ends_transcript_ready(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    fake_claude: Any,
) -> None:
    m = make_meeting(tmp_path)
    job = run(runner, hub, m.id)
    assert job.state == "done" and ensured == ["small"]
    got = meeting(m.id)
    assert got.status == "transcript_ready" and got.error is None
    assert got.transcript_whisper_model == "small"
    segs = storage.get_segments(m.id)
    assert {s.speaker for s in segs} == {"me", "others"} and all(s.end_s > s.start_s for s in segs)
    assert [s.start_s for s in segs] == sorted(s.start_s for s in segs)
    text = (tmp_path / "meeting" / "transcript.txt").read_text(encoding="utf-8")
    assert "Me: Let's talk about the consent" in text and "Others: Legal wants" in text
    assert not list((tmp_path / "meeting").glob("*.tmp"))
    tr = tracks(m.id)
    assert tr["me"].state == tr["others"].state == "done"
    assert (tr["me"].words, tr["others"].words) == (19, 12)  # raw counts
    assert (tr["me"].talk_s, tr["others"].talk_s) == (16.0, 11.5)
    assert (tr["me"].whisper_model, tr["me"].language) == ("small", None)
    assert len(storage.get_track_segments(m.id, "me")) == 2
    assert storage.list_meetings(q="consent wording")[0].id == m.id  # search entry
    done = next(e.data for e in hub.events if e.name == "job.done")
    assert done["status"] == "transcript_ready"
    assert {"meeting_id": m.id, "status": "transcript_ready"} in [
        e.data for e in hub.events if e.name == "meeting.updated"
    ]
    assert fake_claude.messages.calls == []  # Claude is never called by transcription


def test_progress_at_least_every_ten_percent_and_never_repeated(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file = {
        "mic.wav": long_segments(20),
        "computer.wav": long_segments(11, 9),
    }
    run(runner, hub, m.id)
    snaps = [e.data for e in hub.events if e.name == "job.progress" and e.data["tracks"]]
    for track in ("me", "others"):
        seen = [next(t for t in s["tracks"] if t["track"] == track)["percent"] for s in snaps]
        assert seen == sorted(seen) and seen[0] == 0 and seen[-1] == 100
        assert all(b - a <= 10 for a, b in zip(seen, seen[1:], strict=False)), seen
    assert all(a != b for a, b in zip(snaps, snaps[1:], strict=False))  # publish only on change
    stages = [s["stage"] for s in snaps]
    assert "loading_model" in stages and "transcribing" in stages and stages[-1] == "merging"


def test_failure_on_the_computer_track_keeps_the_mic_result(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file["computer.wav"] = long_segments(4, 10)
    fake_whisper.fail_after = 2  # the mic has two segments, so only the computer track fails
    job = run(runner, hub, m.id)
    assert job.state == "failed" and job.error is not None
    assert job.error.code == "WHISPER_OUT_OF_MEMORY"
    assert job.error.details == {"track": "others", "percent": 50, "whisper_model": "small"}
    got = meeting(m.id)
    assert got.status == "transcription_failed" and got.error is not None
    assert got.error["details"]["track"] == "others"
    tr = tracks(m.id)
    assert (tr["me"].state, tr["me"].percent) == ("done", 100)
    assert (tr["others"].state, tr["others"].percent) == ("failed", 50)
    assert len(storage.get_track_segments(m.id, "me")) == 2
    folder = tmp_path / "meeting"
    assert (folder / "mic.wav").exists() and (folder / "computer.wav").exists()
    assert not (folder / "transcript.txt").exists() and storage.get_segments(m.id) == []


def test_retry_transcribes_only_the_failed_track(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file["computer.wav"] = long_segments(4, 10)
    fake_whisper.fail_after = 2
    assert run(runner, hub, m.id).state == "failed"
    fake_whisper.fail_after, fake_whisper.calls = None, []
    job = run(runner, hub, m.id)
    assert job.state == "done" and uses(fake_whisper) == ["computer.wav"]
    assert meeting(m.id).status == "transcript_ready" and meeting(m.id).error is None
    assert {s.speaker for s in storage.get_segments(m.id)} == {"me", "others"}


def test_one_off_model_and_a_changed_language_redo_every_track(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    run(runner, hub, m.id)
    fake_whisper.calls.clear()
    run(runner, hub, m.id)
    assert uses(fake_whisper) == []  # same model and language: nothing to redo
    run(runner, hub, m.id, whisper_model="base")
    assert sorted(uses(fake_whisper)) == ["computer.wav", "mic.wav"]
    assert ensured[-1] == "base" and meeting(m.id).transcript_whisper_model == "base"
    assert config.load_settings().whisper_model == "small"  # a one-off
    fake_whisper.calls.clear()
    config.update_settings({"language": "tl"})
    run(runner, hub, m.id)
    assert sorted(uses(fake_whisper)) == ["computer.wav", "mic.wav"]
    assert all(kw["language"] == "tl" for p, kw in fake_whisper.calls if str(p).endswith(".wav"))
    assert tracks(m.id)["me"].language == "tl"


def test_a_track_with_zero_words_is_transcribed_again(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file["computer.wav"] = []
    assert run(runner, hub, m.id).state == "done"
    assert tracks(m.id)["others"].words == 0
    fake_whisper.calls.clear()
    run(runner, hub, m.id)
    assert uses(fake_whisper) == ["computer.wav"]


def test_both_tracks_silent_is_silent_recording_and_no_model_is_touched(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, me=0, others=0)
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == "SILENT_RECORDING"
    assert job.error.details == {}
    assert ensured == [] and fake_whisper.calls == []
    assert meeting(m.id).status == "transcription_failed"
    assert {t.state for t in tracks(m.id).values()} == {"silent"}


def test_one_silent_track_is_skipped(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, others=0)
    assert run(runner, hub, m.id).state == "done"
    assert uses(fake_whisper) == ["mic.wav"]
    assert tracks(m.id)["others"].state == "silent"
    assert {s.speaker for s in storage.get_segments(m.id)} == {"me"}


def test_no_segments_is_no_speech_and_keeps_the_audio(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file = {}
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == "NO_SPEECH" and job.error.details == {}
    assert meeting(m.id).status == "transcription_failed"
    assert (tmp_path / "meeting" / "mic.wav").exists()
    assert not (tmp_path / "meeting" / "transcript.txt").exists()


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (MemoryError("x"), "WHISPER_OUT_OF_MEMORY"),
        (RuntimeError("CUDA failed with error out of memory"), "WHISPER_OUT_OF_MEMORY"),
        (ValueError("bad model"), "TRANSCRIPTION_ERROR"),
    ],
)
def test_load_errors_are_classified_on_the_first_pending_track(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
    code: str,
) -> None:
    def boom(*a: Any, **kw: Any) -> None:
        raise exc

    monkeypatch.setattr("faster_whisper.WhisperModel", boom)
    m = make_meeting(tmp_path)
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == code
    want: dict[str, Any] = {"track": "me", "percent": 0}
    if code == "WHISPER_OUT_OF_MEMORY":
        want["whisper_model"] = "small"
    assert job.error.details == want
    assert tracks(m.id)["me"].state == "failed"


def test_cancel_between_segments_is_interrupted(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file["mic.wav"] = long_segments(4, 10)
    real = fake_whisper.transcribe

    def transcribe(path: Any, **kw: Any) -> Any:
        segs, info = real(path, **kw)

        def gen() -> Iterator[Any]:
            for i, s in enumerate(segs):
                if i == 2:
                    runner.shutdown(wait=False)  # Tala is closing
                yield s

        return gen(), info

    fake_whisper.transcribe = transcribe  # type: ignore[method-assign]
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == "TRANSCRIPTION_INTERRUPTED"
    assert job.error.details == {"track": "me", "percent": 50}
    assert meeting(m.id).status == "transcription_failed"
    assert (tmp_path / "meeting" / "mic.wav").exists()


def test_header_is_repaired_before_the_sound_check(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    real_repair, real_sound = pt.repair_wav_header, transcription.wav_has_sound

    def repair(p: Path) -> int:
        order.append("repair")
        return real_repair(p)

    def sound(p: Path) -> bool:
        order.append("sound")
        return real_sound(p)

    monkeypatch.setattr(pt, "repair_wav_header", repair)
    monkeypatch.setattr(transcription, "wav_has_sound", sound)
    m = make_meeting(tmp_path)
    run(runner, hub, m.id)
    assert order == ["sound", "sound"]  # sizes match: nothing to repair
    order.clear()
    for name in ("mic.wav", "computer.wav"):  # a crash leaves data the header doesn't count
        with open(tmp_path / "meeting" / name, "ab") as f:
            f.write(b"\x00\x00")
    run(runner, hub, m.id, whisper_model="base")
    assert order == ["repair", "sound", "repair", "sound"]


def test_the_work_starts_by_converting_leftover_captures(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    folder = tmp_path / "meeting"
    (folder / "mic.wav").unlink()
    (folder / "computer.wav").unlink()
    for name in ("mic.capture.wav", "computer.capture.wav"):
        w = TrackWriter(folder / name, 1, 16000)
        w.start(0.0)
        w.write((3000).to_bytes(2, "little") * 8000, now=0.5)  # loud enough to pass the check
        w.close(0.5)
    run(runner, hub, m.id)
    assert (folder / "mic.wav").exists() and not list(folder.glob("*.capture.wav"))
    assert sorted(uses(fake_whisper)) == ["computer.wav", "mic.wav"]


def test_disk_full_while_converting_is_disk_full(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def full(_: Path) -> list[Path]:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(pt, "finish_captures", full)
    m = make_meeting(tmp_path)
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == "DISK_FULL"
    assert isinstance(job.error.details["free_bytes"], int)
    assert meeting(m.id).status == "transcription_failed"


def test_a_failed_transcript_write_leaves_the_old_file_and_no_temp(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)
    target = tmp_path / "meeting" / "transcript.txt"
    target.write_text("old", encoding="utf-8")

    def full(src: Any, dst: Any) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(os, "replace", full)
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == "DISK_FULL"
    assert target.read_text(encoding="utf-8") == "old"
    assert not list((tmp_path / "meeting").glob("*.tmp"))


# ---------------------------------------------------------------- the Try again route


@pytest.fixture
def api(hub: RecordingHub, runner: JobRunner) -> Iterator[TestClient]:
    app = create_app(hub=hub, runner=runner)
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as client:
        yield client


def meeting_updates(hub: RecordingHub) -> list[str]:
    return [e.data["status"] for e in hub.events if e.name == "meeting.updated"]


def test_try_again_runs_the_job_and_announces_the_status(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    r = api.post(URL.format(m.id))
    assert r.status_code == 202
    assert wait_ended(hub, r.json()["job_id"]) == "job.done"
    assert meeting(m.id).status == "transcript_ready"
    assert meeting_updates(hub) == ["transcribing", "transcript_ready"]
    job = api.get(f"/api/v1/jobs/{r.json()['job_id']}").json()
    assert job["kind"] == "transcribe" and job["whisper_model"] == "small"


def test_try_again_with_base_model_is_a_one_off(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    r = api.post(URL.format(m.id), json={"whisper_model": "base"})
    assert r.status_code == 202
    wait_ended(hub, r.json()["job_id"])
    assert ensured == ["base"] and meeting(m.id).transcript_whisper_model == "base"
    assert api.get("/api/v1/settings").json()["whisper_model"] == "small"
    assert api.get(f"/api/v1/jobs/{r.json()['job_id']}").json()["whisper_model"] == "base"


def test_try_again_failure_updates_the_row_and_announces_it(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    fake_whisper.segments_by_file = {}
    r = api.post(URL.format(m.id))
    assert wait_ended(hub, r.json()["job_id"]) == "job.failed"
    err = meeting(m.id).error
    assert err is not None and err["code"] == "NO_SPEECH"
    assert meeting_updates(hub) == ["transcribing", "transcription_failed"]


def test_try_again_errors(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    assert api.post(URL.format("mtg_missing")).status_code == 404
    ready = make_meeting(tmp_path, status="transcript_ready")
    r = api.post(URL.format(ready.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert r.json()["error"]["details"] == {"status": "transcript_ready"}
    failed = make_meeting(tmp_path / "b", status="transcription_failed")
    assert api.post(URL.format(failed.id), json={"whisper_model": "huge"}).status_code == 422
    assert api.post(URL.format(failed.id), json={"x": 1}).status_code == 422
    assert meeting(failed.id).status == "transcription_failed"  # nothing changed
    assert meeting_updates(hub) == []


def test_try_again_is_busy_while_a_job_runs_and_for_a_live_row(
    tmp_path: Path,
    api: TestClient,
    runner: JobRunner,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    gate = threading.Event()
    m = make_meeting(tmp_path, status="transcription_failed")
    runner.submit("transcribe", lambda ctx: (gate.wait(WAIT), None)[1], meeting_id=m.id)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
    gate.set()
    stale = make_meeting(tmp_path / "c", status="writing_summary")
    assert api.post(URL.format(stale.id)).json()["error"]["code"] == "MEETING_BUSY"


@pytest.mark.parametrize("status", ["transcribing", "stopping"])
def test_a_stale_row_with_no_job_can_be_retried(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    status: storage.MeetingStatus,
) -> None:
    m = make_meeting(tmp_path, status=status)
    r = api.post(URL.format(m.id))
    assert r.status_code == 202
    assert wait_ended(hub, r.json()["job_id"]) == "job.done"


def test_create_app_wires_the_real_job_into_the_recorder(
    hub: RecordingHub, runner: JobRunner
) -> None:
    app = create_app(hub=hub, runner=runner)
    rec = app.state.recorder
    assert rec.transcribe_on_failed is pt.on_transcribe_failed
    assert callable(rec.transcribe_work_factory("mtg_x"))
