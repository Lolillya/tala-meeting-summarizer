# ruff: noqa: F811
"""B13 probes: the transcription job end to end, retries, progress, events, files and privacy.

FakeWhisperModel only, the model download is patched out, no sleeps (gates are Events with a
timeout, jobs run on the real runner and tests wait on events).
"""

import errno
import os
import re
import threading
import types
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from tala import config, devices, models, storage, transcription
from tala import pipeline_transcribe as pt
from tala.jobs import JobError, JobRunner
from tala.recording import Current, Recorder
from tests.fakes import audio
from tests.fakes.whisper import FakeWhisperModel, seg
from tests.test_events_jobs import WAIT, RecordingHub
from tests.test_recording import GB, Clock, Pub, Rig, StubRunner, _release_devices, registry  # noqa: F401
from tests.test_transcribe_job import (
    URL,
    _env,  # noqa: F401  (autouse fixture)
    api,  # noqa: F401
    ensured,  # noqa: F401
    hub,  # noqa: F401
    long_segments,
    make_meeting,
    meeting,
    meeting_updates,
    run,
    runner,  # noqa: F401
    tracks,
    uses,
    wait_ended,
)


@pytest.fixture(autouse=True)
def _claude_never_called(fake_claude: Any) -> Iterator[None]:
    """Transcription never reaches Claude, whatever the outcome."""
    yield
    assert fake_claude.messages.calls == []


def folder_of(m: storage.Meeting) -> Path:
    return Path(m.folder_path)


def job_percents(hub: RecordingHub, job_id: str) -> list[int]:
    return [
        e.data["percent"]
        for e in hub.events
        if e.name == "job.progress" and e.data["id"] == job_id and e.data["percent"] is not None
    ]


# ---------------------------------------------------------------- real Recorder stop to ready


def test_a_real_recorder_stop_runs_the_real_job_to_transcript_ready(
    fake_audio: audio.FakePyAudio,
    registry: dict[str, str],
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    clock = Clock()
    rec = Recorder(
        hub.publish,
        runner,
        clock=clock,
        disk_usage=lambda _p: types.SimpleNamespace(free=50 * GB),
        run_threads=False,
        transcribe_work_factory=lambda mid: pt.make_transcribe_work(mid),
        transcribe_on_failed=pt.on_transcribe_failed,
    )
    rig = Rig(rec, clock, Pub(), cast(StubRunner, runner), fake_audio)
    started = rig.start(title="Weekly: plan / budget?*")
    folder = rig.folder(started.meeting_id)
    rig.feed("me", 105.0, 8000, amp=500)
    rig.feed("others", 105.0, 24000, amp=500)
    clock.t = 110.0
    rec.stop()
    stopped = hub.wait_for("recording.stopped")[0].data
    assert wait_ended(hub, stopped["job_id"]) == "job.done"
    assert [e.data["status"] for e in hub.events if e.name == "meeting.updated"] == [
        "recording",
        "stopping",
        "transcribing",
        "transcript_ready",
    ]
    got = meeting(started.meeting_id)
    assert got.status == "transcript_ready" and got.error is None
    assert (folder / "transcript.txt").is_file() and (folder / "mic.wav").is_file()
    assert not list(folder.glob("*.capture.wav"))
    assert {t.state for t in tracks(started.meeting_id).values()} == {"done"}
    devices.release_recording()


# ---------------------------------------------------------------- retries


def test_retry_after_no_speech_transcribes_both_tracks_again(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    saved = fake_whisper.segments_by_file
    fake_whisper.segments_by_file = {}
    assert run(runner, hub, m.id).error is not None
    fake_whisper.segments_by_file, fake_whisper.calls = saved, []
    config.update_settings({"language": "tl"})
    assert run(runner, hub, m.id).state == "done"
    assert sorted(uses(fake_whisper)) == ["computer.wav", "mic.wav"]
    assert meeting(m.id).status == "transcript_ready"


def test_try_again_after_a_silent_recording_is_allowed_by_the_route_and_fails_the_same_way(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    # The contract hides the Try again button for SILENT_RECORDING; the route does not forbid it.
    m = make_meeting(tmp_path, status="transcription_failed", me=0, others=0)
    r = api.post(URL.format(m.id))
    assert r.status_code == 202
    assert wait_ended(hub, r.json()["job_id"]) == "job.failed"
    err = meeting(m.id).error
    assert err is not None and err["code"] == "SILENT_RECORDING"
    assert ensured == [] and fake_whisper.calls == []
    assert meeting_updates(hub) == ["transcribing", "transcription_failed"]


def test_interrupted_on_the_computer_track_resumes_with_only_that_track(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file["computer.wav"] = long_segments(4, 10)
    real = fake_whisper.transcribe

    def transcribe(path: Any, **kw: Any) -> Any:
        segs, info = real(path, **kw)

        def gen() -> Iterator[Any]:
            for i, s in enumerate(segs):
                if i == 2 and str(path).endswith("computer.wav"):
                    runner.shutdown(wait=False)
                yield s

        return gen(), info

    fake_whisper.transcribe = transcribe  # type: ignore[method-assign]
    first = run(runner, hub, m.id)
    assert first.error is not None and first.error.code == "TRANSCRIPTION_INTERRUPTED"
    assert first.error.details["track"] == "others"
    assert (tracks(m.id)["me"].state, tracks(m.id)["others"].state) == ("done", "failed")
    fake_whisper.transcribe = real  # type: ignore[method-assign]
    fake_whisper.calls.clear()
    second_runner = JobRunner(hub)
    try:
        assert run(second_runner, hub, m.id).state == "done"
    finally:
        second_runner.shutdown(wait=True)
    assert uses(fake_whisper) == ["computer.wav"]


def test_a_normal_retry_redoes_tracks_made_with_the_one_off_base_model(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    run(runner, hub, m.id, whisper_model="base")
    assert {t.whisper_model for t in tracks(m.id).values()} == {"base"}
    fake_whisper.calls.clear()
    run(runner, hub, m.id)  # Settings still say "small"
    assert sorted(uses(fake_whisper)) == ["computer.wav", "mic.wav"]
    assert {t.whisper_model for t in tracks(m.id).values()} == {"small"}
    assert meeting(m.id).transcript_whisper_model == "small"


def test_settings_changed_between_queue_and_run_use_the_queue_time_copy(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    gate = threading.Event()
    runner.submit("transcribe", lambda ctx: (gate.wait(WAIT), None)[1])  # keeps the worker busy
    job = runner.submit(
        "transcribe",
        pt.make_transcribe_work(m.id),
        meeting_id=m.id,
        on_failed=pt.on_transcribe_failed,
        unless_busy=True,
    )
    config.update_settings({"whisper_model": "base", "language": "tl"})
    gate.set()
    assert wait_ended(hub, job.id) == "job.done"
    assert ensured == ["small"]
    assert all(kw["language"] is None for p, kw in fake_whisper.calls if str(p).endswith(".wav"))
    assert tracks(m.id)["me"].whisper_model == "small"


def test_try_again_after_a_disk_full_transcript_write_redoes_nothing(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)

    def full(src: Any, dst: Any) -> None:
        raise OSError(errno.ENOSPC, "full")

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", full)
        err = run(runner, hub, m.id).error
    assert err is not None and err.code == "DISK_FULL"
    assert "saving the transcript" in err.message
    assert storage.get_segments(m.id) == []  # nothing half-saved
    fake_whisper.calls.clear()
    assert run(runner, hub, m.id).state == "done"
    assert uses(fake_whisper) == []
    assert (tmp_path / "meeting" / "transcript.txt").is_file()


def test_a_locked_transcript_file_fails_plainly_and_leaves_no_search_hit(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)

    def locked(src: Any, dst: Any) -> None:
        raise PermissionError(errno.EACCES, "in use")

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", locked)
        err = run(runner, hub, m.id).error
    assert err is not None and err.code == "TRANSCRIPTION_ERROR"
    assert err.details == {"track": "others", "percent": 100}
    assert "transcript.txt open" in err.message
    assert storage.get_segments(m.id) == []
    assert meeting(m.id).status == "transcription_failed"
    assert {t.state for t in tracks(m.id).values()} == {"done"}  # a retry only merges
    fake_whisper.calls.clear()
    assert run(runner, hub, m.id).state == "done"
    assert uses(fake_whisper) == []


# ---------------------------------------------------------------- progress


def test_overall_percent_never_goes_down_in_a_fresh_run(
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
    job = run(runner, hub, m.id)
    seen = job_percents(hub, job.id)
    assert seen == sorted(seen) and seen[-1] == 100


def test_overall_percent_never_goes_down_on_a_retry(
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
    fake_whisper.fail_after = None
    job = run(runner, hub, m.id)
    seen = job_percents(hub, job.id)
    assert seen == sorted(seen), seen


def test_a_two_hour_meeting_publishes_a_bounded_number_of_progress_events(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file = {
        "mic.wav": [seg(i * 7.2, i * 7.2 + 3.6, f" mic line {i} alpha") for i in range(1000)],
        "computer.wav": [
            seg(i * 7.2 + 3.6, i * 7.2 + 7.2, f" other line {i} beta") for i in range(1000)
        ],
    }
    job = run(runner, hub, m.id)
    assert job.state == "done"
    count = sum(1 for e in hub.events if e.name == "job.progress" and e.data["id"] == job.id)
    assert count <= 250, count
    assert len(storage.get_segments(m.id)) >= 1000


# ---------------------------------------------------------------- the route


def test_eight_simultaneous_try_agains_start_one_job(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    gate = threading.Event()
    real = fake_whisper.transcribe

    def held(path: Any, **kw: Any) -> Any:
        gate.wait(WAIT)
        return real(path, **kw)

    fake_whisper.transcribe = held  # type: ignore[method-assign]
    try:
        with ThreadPoolExecutor(8) as pool:
            replies = list(pool.map(lambda _: api.post(URL.format(m.id)), range(8)))
    finally:
        gate.set()
    ok = [r for r in replies if r.status_code == 202]
    assert len(ok) == 1
    assert all(
        r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
        for r in replies
        if r.status_code != 202
    )
    assert wait_ended(hub, ok[0].json()["job_id"]) == "job.done"
    assert meeting(m.id).status == "transcript_ready"
    kinds = {e.data["id"] for e in hub.events if e.name == "job.progress"}
    assert len(kinds) == 1


def test_a_busy_loser_does_not_overwrite_the_status_of_the_running_job(
    tmp_path: Path,
    api: TestClient,
    runner: JobRunner,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    gate = threading.Event()
    real = runner.submit

    def racing(kind: Any, work: Any, **kw: Any) -> Any:
        # The winner's request queues its job between this request's check and its submit.
        monkeypatch.setattr(runner, "submit", real)
        real("transcribe", lambda ctx: (gate.wait(WAIT), None)[1], meeting_id=m.id)
        storage.update_meeting(m.id, status="transcribing")  # what the winner wrote
        return real(kind, work, **kw)

    monkeypatch.setattr(runner, "submit", racing)
    try:
        r = api.post(URL.format(m.id))
        assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
        assert meeting(m.id).status == "transcribing"
    finally:
        gate.set()


def test_try_again_clears_the_old_error_and_announces_transcribing_before_the_job_runs(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    old = {"code": "NO_SPEECH", "message": "old", "at": "2026-11-24T10:00:00Z", "details": {}}
    storage.update_meeting(m.id, error=old)
    seen: dict[str, Any] = {}
    real = fake_whisper.transcribe

    def spy(path: Any, **kw: Any) -> Any:
        seen.setdefault("error", meeting(m.id).error)
        seen.setdefault("updates", meeting_updates(hub))
        return real(path, **kw)

    fake_whisper.transcribe = spy  # type: ignore[method-assign]
    r = api.post(URL.format(m.id))
    assert wait_ended(hub, r.json()["job_id"]) == "job.done"
    assert seen["error"] is None and seen["updates"] == ["transcribing"]


def test_the_status_and_error_are_restored_when_the_runner_is_shut_down(
    tmp_path: Path,
    api: TestClient,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    old = {"code": "NO_SPEECH", "message": "old", "at": "2026-11-24T10:00:00Z", "details": {}}
    storage.update_meeting(m.id, error=old)
    runner.shutdown(wait=True)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
    got = meeting(m.id)
    assert got.status == "transcription_failed" and got.error == old
    assert meeting_updates(hub) == ["transcribing", "transcription_failed"]


def test_try_again_while_the_recorder_is_stopping_that_meeting_is_busy(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path, status="stopping")
    live = Current(m.id, "stopping", "2026-11-24T10:00:00Z", 5, ["me"], [])
    monkeypatch.setattr(api.app.state.recorder, "current", lambda: live)  # type: ignore[attr-defined]
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
    assert meeting(m.id).status == "stopping" and meeting_updates(hub) == []


def test_job_failed_comes_after_the_meeting_row_and_its_event_say_failed(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path, status="transcription_failed")
    fake_whisper.segments_by_file = {}
    job_id = api.post(URL.format(m.id)).json()["job_id"]
    wait_ended(hub, job_id)
    names = [e.name for e in hub.events if e.name in ("meeting.updated", "job.failed", "job.done")]
    assert names == ["meeting.updated", "meeting.updated", "job.failed"]
    updates = [e.data for e in hub.events if e.name == "meeting.updated"]
    assert updates == [
        {"meeting_id": m.id, "status": "transcribing"},
        {"meeting_id": m.id, "status": "transcription_failed"},
    ]
    failed = next(e.data for e in hub.events if e.name == "job.failed")
    assert failed["job_id"] == job_id and failed["meeting_id"] == m.id
    assert failed["kind"] == "transcribe" and failed["error"]["code"] == "NO_SPEECH"


def test_the_meeting_is_not_busy_when_transcript_ready_is_announced(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)
    busy: list[bool] = []
    real = hub.publish

    def publish(name: str, data: dict[str, Any]) -> None:
        if name == "meeting.updated" and data["status"] == "transcript_ready":
            busy.append(runner.active_job_for(m.id) is not None)
        real(name, data)

    monkeypatch.setattr(hub, "publish", publish)
    job = run(runner, hub, m.id)
    assert job.state == "done" and busy == [False]


def test_a_shutdown_during_the_last_write_still_ends_transcript_ready_and_done(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)
    real = storage.replace_segments

    def stopping(*a: Any, **kw: Any) -> None:
        runner._stopping = True  # noqa: SLF001  Tala closes while the transcript is being saved
        real(*a, **kw)

    monkeypatch.setattr(storage, "replace_segments", stopping)
    job = run(runner, hub, m.id)
    assert job.state == "done" and job.error is None
    assert meeting(m.id).status == "transcript_ready"
    assert meeting_updates(hub)[-1] == "transcript_ready"


def test_a_shutdown_before_merging_is_interrupted_and_a_retry_only_merges(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)
    real = storage.upsert_track

    def spy(meeting_id: str, track: str, **kw: Any) -> Any:
        out = real(meeting_id, track, **kw)
        if track == "others" and kw.get("state") == "done":
            runner._stopping = True  # noqa: SLF001  the last track just finished
        return out

    monkeypatch.setattr(storage, "upsert_track", spy)
    err = run(runner, hub, m.id).error
    assert err is not None and err.code == "TRANSCRIPTION_INTERRUPTED"
    assert err.details == {"track": "others", "percent": 100}
    assert storage.get_segments(m.id) == []
    assert {t.state for t in tracks(m.id).values()} == {"done"}
    monkeypatch.setattr(storage, "upsert_track", real)
    fake_whisper.calls.clear()
    second = JobRunner(hub)
    try:
        assert run(second, hub, m.id).state == "done"
    finally:
        second.shutdown(wait=True)
    assert uses(fake_whisper) == []


def test_cancelling_during_the_model_download_reports_track_and_percent(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)

    def cancelled(name: str, ctx: Any, cancel_code: str = "") -> None:
        raise JobError(cancel_code, "stopped", {"whisper_model": name})

    monkeypatch.setattr(models, "ensure_model", cancelled)
    err = run(runner, hub, m.id).error
    assert err is not None and err.code == "TRANSCRIPTION_INTERRUPTED"
    assert err.details == {"track": "me", "percent": 0}
    assert meeting(m.id).status == "transcription_failed"


def test_the_oom_message_offers_the_base_model_only_when_it_is_smaller(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.fail_after = 0
    big = run(runner, hub, m.id).error
    small = run(runner, hub, m.id, whisper_model="base").error
    assert big is not None and "smaller base model" in big.message
    assert small is not None and "smaller base model" not in small.message
    assert small.message.endswith("Try again.")


# ---------------------------------------------------------------- files, text and search


def test_transcript_txt_is_plain_utf8_with_fixed_labels_and_no_display_name(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    config.update_settings({"your_name": "Priya"})
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file = {
        "mic.wav": [seg(0, 4, " Café plan 日本語."), seg(20, 25, " Back to me.")],
        "computer.wav": [seg(10, 14, " Others speak here.")],
    }
    run(runner, hub, m.id)
    raw = (tmp_path / "meeting" / "transcript.txt").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw and raw.endswith(b"\n")
    text = raw.decode("utf-8")
    assert "Priya" not in text and "Café plan 日本語." in text
    lines = text.splitlines()
    assert all(re.fullmatch(r"\[\d\d:\d\d:\d\d\] (Me|Others): .+", ln) for ln in lines)
    assert [(s.start_s, s.end_s, s.speaker) for s in storage.get_segments(m.id)] == [
        (0.0, 4.0, "me"),
        (10.0, 14.0, "others"),
        (20.0, 25.0, "me"),
    ]


def test_talk_time_is_after_echo_removal_and_words_are_raw(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    echo = " Legal wants the line to say the recording stays on this computer."
    fake_whisper.segments_by_file = {
        "mic.wav": [seg(10, 15, echo)],
        "computer.wav": [seg(10, 15, echo), seg(30, 32, " Next point is the budget.")],
    }
    run(runner, hub, m.id)
    tr = tracks(m.id)
    assert tr["me"].words == 12 and tr["me"].talk_s == 0.0  # raw words, echo-free talk time
    assert tr["others"].talk_s == 7.0
    assert {s.speaker for s in storage.get_segments(m.id)} == {"others"}
    assert len(storage.get_track_segments(m.id, "me")) == 1  # the raw echo line is kept


def test_search_follows_the_transcript_and_drops_stale_words_after_a_redo(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file = {"mic.wav": [seg(0, 4, " zebra crossing talk")]}
    run(runner, hub, m.id)
    assert [r.id for r in storage.list_meetings(q="zebra")] == [m.id]
    fake_whisper.segments_by_file = {"mic.wav": [seg(0, 4, " giraffe feeding talk")]}
    config.update_settings({"language": "tl"})
    run(runner, hub, m.id)
    assert storage.list_meetings(q="zebra") == []
    assert [r.id for r in storage.list_meetings(q="giraffe")] == [m.id]


def test_a_missing_track_file_fails_that_track_only(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    (tmp_path / "meeting" / "computer.wav").unlink()
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.code == "TRANSCRIPTION_ERROR"
    assert job.error.details == {"track": "others", "percent": 0}
    assert job.error.message == (
        "Tala couldn't find computer.wav in this meeting's folder. Put it back, then try again."
    )
    assert tracks(m.id)["others"].state == "failed" and tracks(m.id)["me"].state != "failed"
    assert (tmp_path / "meeting" / "mic.wav").exists()
    assert meeting(m.id).status == "transcription_failed"


def test_a_locked_track_file_says_which_program_to_close(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path)

    def locked(path: Path) -> bool:
        raise PermissionError(errno.EACCES, "in use")

    monkeypatch.setattr(pt, "_header_ok", locked)
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.details["track"] == "me"
    assert job.error.message == "Close the program playing mic.wav, then try again."


def test_a_bad_computer_capture_names_the_computer_track(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    folder = tmp_path / "meeting"
    (folder / "computer.wav").unlink()
    (folder / "computer.capture.wav").write_bytes(b"not a wav at all")
    job = run(runner, hub, m.id)
    assert job.error is not None and job.error.details["track"] == "others"
    assert (folder / "computer.capture.wav").exists()  # the capture is kept


def test_a_lone_surrogate_in_whisper_text_is_replaced_not_fatal(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
) -> None:
    m = make_meeting(tmp_path)
    fake_whisper.segments_by_file["mic.wav"] = [seg(0, 4, " hello \ud800 there")]
    job = run(runner, hub, m.id)
    assert job.state == "done" and meeting(m.id).status == "transcript_ready"
    assert "hello ? there" in (tmp_path / "meeting" / "transcript.txt").read_text("utf-8")
    assert (tmp_path / "meeting" / "mic.wav").exists()


# ---------------------------------------------------------------- the audio is never deleted


@pytest.mark.parametrize(
    "case", ["ok", "oom_others", "no_speech", "silent", "load_oom", "write_full", "interrupted"]
)
def test_no_audio_file_is_deleted_on_any_path(
    tmp_path: Path,
    runner: JobRunner,
    hub: RecordingHub,
    fake_whisper: FakeWhisperModel,
    ensured: list[str],
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    amps: dict[str, Any] = {"me": 0, "others": 0} if case == "silent" else {}
    m = make_meeting(tmp_path, **amps)
    folder = tmp_path / "meeting"
    before = {p.name: p.stat().st_size for p in folder.iterdir()}
    if case == "oom_others":
        fake_whisper.segments_by_file["computer.wav"] = long_segments(4, 10)
        fake_whisper.fail_after = 2
    elif case == "no_speech":
        fake_whisper.segments_by_file = {}
    elif case == "load_oom":

        def boom(*a: Any, **kw: Any) -> None:
            raise MemoryError

        monkeypatch.setattr("faster_whisper.WhisperModel", boom)
    elif case == "write_full":

        def full(src: Any, dst: Any) -> None:
            raise OSError(errno.ENOSPC, "full")

        monkeypatch.setattr(os, "replace", full)
    elif case == "interrupted":
        monkeypatch.setattr(type(runner), "stopping", property(lambda self: True))
    run(runner, hub, m.id)
    after = {p.name: p.stat().st_size for p in folder.iterdir()}
    assert {n: s for n, s in before.items() if n.endswith(".wav")} == {
        n: s for n, s in after.items() if n.endswith(".wav")
    }
    assert set(before) <= set(after)
    transcription.clear_model_cache()
