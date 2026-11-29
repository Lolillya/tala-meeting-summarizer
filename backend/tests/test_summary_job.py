"""B14: the summary job and POST /meetings/{id}/summary. FakeAnthropic only; no sleeps (jobs run
on the real runner and tests wait on events)."""

import errno
import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from tala import config, storage
from tala.api.app import create_app
from tala.jobs import JobRunner
from tests.fakes.claude import SUMMARY_MD, FakeAnthropic
from tests.test_events_jobs import AUTH, TOKEN, RecordingHub
from tests.test_transcribe_job import wait_ended

STARTED = "2026-11-24T10:00:00Z"
URL = "/api/v1/meetings/{}/summary"
KEY = "sk-test-not-a-real-key"
REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages", headers={"x-api-key": KEY})
SEGS = [
    storage.StoredSegment(1.0, 4.0, "me", "We should ship offline recording in 2.4."),
    storage.StoredSegment(5.0, 9.0, "others", "Agreed. Priya drafts the notes."),
]
OLD = "## Overview\nOld summary.\n"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")


@pytest.fixture
def hub() -> RecordingHub:
    return RecordingHub()


@pytest.fixture
def runner(hub: RecordingHub) -> Iterator[JobRunner]:
    r = JobRunner(hub)
    yield r
    r.shutdown(wait=True)


@pytest.fixture
def api(hub: RecordingHub, runner: JobRunner) -> Iterator[TestClient]:
    with TestClient(create_app(hub=hub, runner=runner), "http://127.0.0.1", headers=AUTH) as c:
        yield c


def make_meeting(
    tmp_path: Path, status: storage.MeetingStatus = "transcript_ready", segs: bool = True
) -> storage.Meeting:
    folder = tmp_path / "meeting"
    folder.mkdir(exist_ok=True)
    m = storage.create_meeting(
        title="Sync",
        folder=folder,
        started_at=STARTED,
        consent_confirmed_at=STARTED,
        attendees="Priya",
        notes="Agenda: release",
    )
    (folder / "transcript.txt").write_text("transcript on disk", encoding="utf-8")
    if segs:
        storage.replace_segments(m.id, SEGS)
    storage.update_meeting(m.id, status=status, duration_s=600)
    return m


def get(meeting_id: str) -> storage.Meeting:
    m = storage.get_meeting(meeting_id)
    assert m is not None
    return m


def post(api: TestClient, hub: RecordingHub, meeting_id: str) -> tuple[str, str]:
    r = api.post(URL.format(meeting_id))
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    return job_id, wait_ended(hub, job_id)


def updates(hub: RecordingHub) -> list[str]:
    return [e.data["status"] for e in hub.events if e.name == "meeting.updated"]


def test_generate_makes_one_text_only_call_and_saves(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path)
    _, ended = post(api, hub, m.id)
    assert ended == "job.done"
    calls = fake_claude.messages.calls
    assert len(calls) == 1
    content = calls[0]["messages"][0]["content"]
    assert "Me: We should ship offline recording" in content and "Others: Agreed." in content
    assert "transcript on disk" not in content  # the SQLite segments are the source
    assert "Meeting title: Sync" in content and "Attendees (from the organizer): Priya" in content
    assert calls[0]["model"] == config.load_settings().claude_model
    got = get(m.id)
    assert got.status == "done" and got.error is None
    assert got.summary_markdown == SUMMARY_MD.strip()
    assert got.summary_model == calls[0]["model"] and got.summary_written_at is not None
    assert got.actions_missing_owner_or_due == 1
    text = (tmp_path / "meeting" / "summary.md").read_text(encoding="utf-8")
    assert text.startswith("# Sync\n") and text.endswith("\n" + (got.summary_markdown or ""))
    assert "**Length:** 10 min" in text and not list((tmp_path / "meeting").glob("*.tmp"))
    assert updates(hub) == ["writing_summary", "done"]  # the runner announces done, once
    done = next(e.data for e in hub.events if e.name == "job.done")
    assert done["kind"] == "summary" and done["status"] == "done"


def test_regenerate_replaces_the_summary(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path, status="done")
    storage.update_meeting(m.id, summary_markdown=OLD, summary_model="old")
    fake_claude.messages.text = "## Overview\nNew one.\n"
    post(api, hub, m.id)
    assert get(m.id).summary_markdown == "## Overview\nNew one."
    assert get(m.id).actions_missing_owner_or_due == 0


def test_no_call_before_the_click(tmp_path: Path, fake_claude: FakeAnthropic) -> None:
    make_meeting(tmp_path)
    assert fake_claude.messages.calls == []


def test_no_key_refuses_before_a_job(
    tmp_path: Path, api: TestClient, hub: RecordingHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    m = make_meeting(tmp_path)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "API_KEY_MISSING"
    assert get(m.id).status == "transcript_ready"
    assert not any(e.name.startswith("job.") for e in hub.events) and updates(hub) == []


@pytest.mark.parametrize(
    ("status", "segs", "code"),
    [
        ("transcription_failed", True, "INVALID_STATE"),
        ("transcript_ready", False, "INVALID_STATE"),
        ("recording", True, "MEETING_BUSY"),
        ("transcribing", True, "MEETING_BUSY"),
    ],
)
def test_refused_states(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_claude: FakeAnthropic,
    status: Any,
    segs: bool,
    code: str,
) -> None:
    m = make_meeting(tmp_path, status, segs)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert get(m.id).status == status and fake_claude.messages.calls == []
    assert not any(e.name.startswith("job.") for e in hub.events)


def test_unknown_meeting_is_404(api: TestClient, fake_claude: FakeAnthropic) -> None:
    assert api.post(URL.format("nope")).status_code == 404


def test_stale_writing_summary_row_is_not_busy(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path, status="writing_summary")
    assert post(api, hub, m.id)[1] == "job.done" and get(m.id).status == "done"


def test_second_click_while_busy_is_refused_and_writes_nothing(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    runner: JobRunner,
    fake_claude: FakeAnthropic,
) -> None:
    m = make_meeting(tmp_path)
    release = __import__("threading").Event()
    entered = __import__("threading").Event()

    def hold(ctx: Any) -> None:
        entered.set()
        assert release.wait(10)

    runner.submit("summary", hold, meeting_id=m.id, unless_busy=True)
    assert entered.wait(10)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
    release.set()
    assert fake_claude.messages.calls == [] and get(m.id).status == "transcript_ready"


def test_timeout_fails_with_code_and_keeps_the_transcript(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path)
    fake_claude.messages.error = anthropic.APITimeoutError(request=REQ)
    _, ended = post(api, hub, m.id)
    assert ended == "job.failed"
    got = get(m.id)
    assert got.status == "summary_failed" and got.error is not None
    assert got.error["code"] == "CLAUDE_TIMEOUT" and got.error["details"] == {"timeout_s": 180}
    assert got.summary_markdown is None and not (tmp_path / "meeting" / "summary.md").exists()
    assert (tmp_path / "meeting" / "transcript.txt").read_text(encoding="utf-8") == (
        "transcript on disk"
    )
    assert len(storage.get_segments(m.id)) == 2
    assert updates(hub) == ["writing_summary", "summary_failed"]


def test_failed_regenerate_keeps_the_old_summary_byte_for_byte(
    tmp_path: Path, api: TestClient, hub: RecordingHub, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path, status="done")
    storage.update_meeting(
        m.id,
        summary_markdown=OLD,
        summary_model="old-model",
        summary_written_at="2026-11-24T10:44:00Z",
        actions_missing_owner_or_due=3,
    )
    path = tmp_path / "meeting" / "summary.md"
    path.write_bytes(b"# old header\r\n\n" + OLD.encode())
    before = path.read_bytes()
    fake_claude.messages.error = anthropic.APITimeoutError(request=REQ)
    assert post(api, hub, m.id)[1] == "job.failed"
    got = get(m.id)
    assert got.status == "summary_failed" and got.has_summary
    assert (got.summary_markdown, got.summary_model, got.summary_written_at) == (
        OLD,
        "old-model",
        "2026-11-24T10:44:00Z",
    )
    assert got.actions_missing_owner_or_due == 3 and path.read_bytes() == before


@pytest.mark.parametrize(
    ("make_error", "code"),
    [
        (
            lambda: anthropic.AuthenticationError(
                "bad", response=httpx2.Response(401, request=REQ), body=None
            ),
            "API_KEY_INVALID",
        ),
        (lambda: anthropic.APIConnectionError(request=REQ), "NO_INTERNET"),
        (
            lambda: anthropic.InternalServerError(
                "boom", response=httpx2.Response(500, request=REQ), body=None
            ),
            "CLAUDE_API_ERROR",
        ),
    ],
)
def test_other_claude_failures_map_to_codes(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_claude: FakeAnthropic,
    make_error: Any,
    code: str,
) -> None:
    m = make_meeting(tmp_path)
    fake_claude.messages.error = make_error()
    post(api, hub, m.id)
    got = get(m.id)
    assert got.status == "summary_failed" and got.error and got.error["code"] == code


def test_the_key_is_in_no_response_event_log_row_or_file(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_claude: FakeAnthropic,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    m = make_meeting(tmp_path)
    fake_claude.messages.error = anthropic.AuthenticationError(
        "bad " + KEY, response=httpx2.Response(401, request=REQ), body=None
    )
    r = api.post(URL.format(m.id))
    job_id = r.json()["job_id"]
    wait_ended(hub, job_id)
    fake_claude.messages.error = None
    _, _ = post(api, hub, m.id)
    seen = [
        r.text,
        api.get(f"/api/v1/jobs/{job_id}").text,
        json.dumps([(e.name, e.data) for e in hub.events], default=str),
        caplog.text,
        json.dumps(get(m.id).error, default=str),
        repr(get(m.id)),
    ]
    seen += [p.read_text(encoding="utf-8") for p in (tmp_path / "meeting").glob("*.*")]
    assert all(KEY not in s for s in seen)


def test_cancel_before_the_call_is_interrupted(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    runner: JobRunner,
    fake_claude: FakeAnthropic,
) -> None:
    m = make_meeting(tmp_path, status="done")
    storage.update_meeting(m.id, summary_markdown=OLD)
    from types import SimpleNamespace

    from tala.jobs import JobError
    from tala.pipeline_summary import make_summary_work

    ctx = SimpleNamespace(cancelled=True, update=lambda **_: None)  # what a shutdown looks like
    with pytest.raises(JobError) as e:
        make_summary_work(m.id)(ctx)  # type: ignore[arg-type]
    assert e.value.code == "SUMMARY_INTERRUPTED" and fake_claude.messages.calls == []


def test_cancel_during_the_call_still_saves_the_paid_result(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    runner: JobRunner,
    fake_claude: FakeAnthropic,
) -> None:
    m = make_meeting(tmp_path, status="done")
    storage.update_meeting(m.id, summary_markdown=OLD)
    real = fake_claude.messages.create

    def create(**kw: Any) -> Any:
        out = real(**kw)
        runner._stopping = True
        return out

    fake_claude.messages.create = create  # type: ignore[method-assign]
    _, ended = post(api, hub, m.id)
    assert ended == "job.done"
    got = get(m.id)
    assert got.status == "done" and got.error is None
    assert got.summary_markdown == SUMMARY_MD.strip()
    assert (tmp_path / "meeting" / "summary.md").exists()


def test_disk_full_while_saving_keeps_the_old_file(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_claude: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make_meeting(tmp_path, status="done")
    storage.update_meeting(m.id, summary_markdown=OLD)
    path = tmp_path / "meeting" / "summary.md"
    path.write_text("old file", encoding="utf-8")

    def full(src: Any, dst: Any) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(os, "replace", full)
    post(api, hub, m.id)
    got = get(m.id)
    assert got.error and got.error["code"] == "DISK_FULL" and got.summary_markdown == OLD
    assert isinstance(got.error["details"]["free_bytes"], int)
    assert path.read_text(encoding="utf-8") == "old file"
    assert not list((tmp_path / "meeting").glob("*.tmp"))


def test_shut_down_runner_leaves_the_row_untouched(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    runner: JobRunner,
    fake_claude: FakeAnthropic,
) -> None:
    m = make_meeting(tmp_path, status="summary_failed")
    storage.update_meeting(
        m.id, error={"code": "X", "message": "old", "at": STARTED, "details": {}}
    )
    runner.shutdown(wait=True)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"
    got = get(m.id)
    assert got.status == "summary_failed" and got.error and got.error["message"] == "old"
    assert updates(hub) == [] and fake_claude.messages.calls == []


@pytest.mark.parametrize("had_file", [True, False])
def test_failed_sqlite_update_puts_summary_md_back(
    tmp_path: Path,
    api: TestClient,
    hub: RecordingHub,
    fake_claude: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
    had_file: bool,
) -> None:
    m = make_meeting(tmp_path, status="done")
    path = tmp_path / "meeting" / "summary.md"
    if had_file:
        path.write_bytes(b"old file")
    real = storage.update_meeting

    def boom(meeting_id: str, **kw: Any) -> Any:
        if kw.get("status") == "done":
            raise RuntimeError("db locked")
        return real(meeting_id, **kw)

    monkeypatch.setattr(storage, "update_meeting", boom)
    _, ended = post(api, hub, m.id)
    assert ended == "job.failed"
    assert (path.read_bytes() == b"old file") if had_file else not path.exists()


@pytest.mark.parametrize("status", ["summary_failed", "done"])
def test_no_key_is_api_key_missing_on_failed_and_done(
    tmp_path: Path,
    api: TestClient,
    fake_claude: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
    status: storage.MeetingStatus,
) -> None:
    m = make_meeting(tmp_path, status=status)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "API_KEY_MISSING"
    assert get(m.id).status == status and fake_claude.messages.calls == []


def test_busy_beats_no_key(
    tmp_path: Path, api: TestClient, runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = make_meeting(tmp_path, status="writing_summary")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(runner, "active_job_for", lambda _id: object())
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "MEETING_BUSY"


def test_blank_segments_are_invalid_state(
    tmp_path: Path, api: TestClient, fake_claude: FakeAnthropic
) -> None:
    m = make_meeting(tmp_path, segs=False)
    storage.replace_segments(m.id, [storage.StoredSegment(1.0, 2.0, "me", "  ")])
    r = api.post(URL.format(m.id))
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert fake_claude.messages.calls == []
