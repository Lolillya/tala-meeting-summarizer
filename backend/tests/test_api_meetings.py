"""B15: the meetings routes. The database and meeting folders are seeded in tmp_path; jobs are
fake work held by an Event (no sleeps); the recorder is the real one, idle or faked with `current`.
"""

import logging
import os
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala import config, fsutil, storage
from tala.api import schemas
from tala.api.app import create_app
from tala.jobs import JobContext, JobRunner
from tala.recording import Current
from tests.test_events_jobs import AUTH, TOKEN, RecordingHub

STARTED = "2026-11-24T10:00:00Z"
WAV = bytes(range(256)) * 40  # 10,240 bytes with a known pattern
M = "/api/v1/meetings"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    monkeypatch.setattr(fsutil, "RETRY_DELAY", 0)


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


@pytest.fixture
def anon(api: TestClient) -> TestClient:
    """Same app, no Authorization header."""
    return TestClient(api.app, "http://127.0.0.1")


@pytest.fixture
def root() -> Path:
    r = config.default_output_folder()
    r.mkdir(parents=True)
    return r


def seed(
    root: Path,
    title: str = "Weekly sync",
    status: storage.MeetingStatus = "done",
    files: dict[str, bytes] | None = None,
    started_at: str = STARTED,
    **kw: Any,
) -> storage.Meeting:
    folder = storage.new_meeting_folder(root, title)
    for name, data in (files or {}).items():
        (folder / name).write_bytes(data)
    return storage.create_meeting(
        title=title,
        folder=folder,
        started_at=started_at,
        consent_confirmed_at=started_at,
        status=status,
        **kw,
    )


def error_code(resp: Any) -> str:
    return resp.json()["error"]["code"]


def hold_job(runner: JobRunner, meeting_id: str) -> Iterator[None]:
    """A running summary job for the meeting until the caller resumes the generator."""
    started, release = threading.Event(), threading.Event()

    def work(ctx: JobContext) -> storage.MeetingStatus:
        started.set()
        release.wait(10)
        return "done"

    runner.submit("summary", work, meeting_id=meeting_id)
    assert started.wait(10)
    yield
    release.set()


# ---------- list and search ----------


def test_list_is_newest_first_and_empty_when_none(api: TestClient, root: Path) -> None:
    assert api.get(M).json() == {"items": []}
    old = seed(root, "Old", started_at="2026-11-20T10:00:00Z")
    new = seed(root, "New", started_at="2026-11-25T10:00:00Z", attendees="Ana, Ben\nCy")
    items = api.get(M).json()["items"]
    assert [i["id"] for i in items] == [new.id, old.id]
    assert items[0] == {
        "id": new.id,
        "title": "New",
        "started_at": "2026-11-25T10:00:00Z",
        "duration_s": None,
        "attendee_count": 3,
        "status": "done",
        "has_summary": False,
    }


def test_list_status_filter_and_bad_status(api: TestClient, root: Path) -> None:
    a = seed(root, "A", status="transcript_ready")
    seed(root, "B", status="done")
    assert [i["id"] for i in api.get(M, params={"status": "transcript_ready"}).json()["items"]] == [
        a.id
    ]
    r = api.get(M, params={"status": "bogus"})
    assert r.status_code == 422
    assert error_code(r) == "VALIDATION_ERROR"
    assert "status" in r.json()["error"]["details"]["fields"]


def test_search_hits_each_field(api: TestClient, root: Path) -> None:
    seed(root, "Budget review", attendees="Priya Nair", notes="agenda zebra")
    s = seed(root, "Other")
    storage.update_meeting(s.id, summary_markdown="## Overview\nThe quokka plan was agreed.")
    t = seed(root, "Third")
    storage.upsert_track(t.id, "me", file="mic.wav")
    storage.replace_segments(t.id, [storage.StoredSegment(1, 2, "me", "pangolin migration")])

    def found(q: str) -> int:
        return len(api.get(M, params={"q": q}).json()["items"])

    assert found("budget") == 1  # title
    assert found("priya") == 1  # attendees
    assert found("zebra") == 1  # notes
    assert found("quokka") == 1  # summary
    assert found("pangolin") == 1  # transcript
    assert found("budg") == 1  # last word is a prefix
    assert found("priya nair") == 1  # every word must match
    assert found("priya quokka") == 0
    assert found("nothingmatches") == 0


@pytest.mark.parametrize(
    "q", ['"', "budget AND", "bud*", "budget OR zzz", "NEAR(", "title:budget", "'"]
)
def test_search_syntax_is_plain_words(api: TestClient, root: Path, q: str) -> None:
    seed(root, "Budget review")
    assert api.get(M, params={"q": q}).status_code == 200  # never a 500


def test_edit_updates_search(api: TestClient, root: Path) -> None:
    m = seed(root, "Budget review")
    assert api.get(M, params={"q": "roadmap"}).json()["items"] == []
    assert api.patch(f"{M}/{m.id}", json={"notes": "roadmap talk"}).status_code == 200
    assert [i["id"] for i in api.get(M, params={"q": "roadmap"}).json()["items"]] == [m.id]
    api.patch(f"{M}/{m.id}", json={"title": "Hiring"})
    assert api.get(M, params={"q": "budget"}).json()["items"] == []
    assert len(api.get(M, params={"q": "hiring"}).json()["items"]) == 1


# ---------- get ----------


def test_get_meeting_full_shape(api: TestClient, root: Path, runner: JobRunner) -> None:
    m = seed(
        root,
        "Weekly sync",
        files={"mic.wav": WAV, "computer.wav": WAV[:100], "transcript.txt": b"Me: hi\n"},
        attendees="Ana, Ben",
        notes="n",
    )
    storage.upsert_track(m.id, "me", file="mic.wav", device_name="Mic", state="done", words=10)
    storage.upsert_track(m.id, "others", file="computer.wav", state="failed", percent=41)
    storage.update_meeting(
        m.id,
        status="summary_failed",
        error={
            "code": "CLAUDE_TIMEOUT",
            "message": "m",
            "at": STARTED,
            "details": {"timeout_s": 180},
        },
        transcript_whisper_model="small",
        summary_markdown="## Overview\nOld.",
        summary_model="claude-sonnet-5-5",
        summary_written_at=STARTED,
        actions_missing_owner_or_due=2,
        duration_s=2530,
    )
    storage.upsert_track(m.id, "me", talk_s=1112.6)
    body = api.get(f"{M}/{m.id}").json()
    assert body["status"] == "summary_failed"
    assert body["has_summary"] is True  # a failed Regenerate keeps the old summary
    assert body["summary_model_label"] == "Claude Sonnet 5.5"
    assert body["summary_markdown"] == "## Overview\nOld."
    assert body["transcript_whisper_model"] == "small"
    assert body["actions_missing_owner_or_due"] == 2
    assert body["error"]["details"] == {"timeout_s": 180}
    assert body["attendee_count"] == 2
    assert body["active_job_id"] is None
    assert body["folder_path"] == m.folder_path
    assert body["tracks"] == [
        {
            "track": "me",
            "file": "mic.wav",
            "device_name": "Mic",
            "size_bytes": len(WAV),
            "state": "done",
            "percent": 0,
            "words": 10,
            "talk_s": 1113,
        },
        {
            "track": "others",
            "file": "computer.wav",
            "device_name": None,
            "size_bytes": 100,
            "state": "failed",
            "percent": 41,
            "words": None,
            "talk_s": None,
        },
    ]
    assert body["files"] == [
        {"name": "mic.wav", "size_bytes": len(WAV)},
        {"name": "computer.wav", "size_bytes": 100},
        {"name": "transcript.txt", "size_bytes": 7},
    ]  # absent files are simply absent


def test_get_meeting_while_recording_has_no_track_sizes(api: TestClient, root: Path) -> None:
    m = seed(root, status="recording", files={"mic.wav": b"x"})
    storage.upsert_track(m.id, "me", file="mic.wav")
    assert api.get(f"{M}/{m.id}").json()["tracks"][0]["size_bytes"] is None


def test_get_meeting_reports_active_job(api: TestClient, root: Path, runner: JobRunner) -> None:
    m = seed(root, status="writing_summary")
    held = hold_job(runner, m.id)
    next(held)
    try:
        job = runner.active_job_for(m.id)
        assert job is not None
        assert api.get(f"{M}/{m.id}").json()["active_job_id"] == job.id
    finally:
        next(held, None)


@pytest.mark.parametrize(
    ("method", "suffix"),
    [("get", ""), ("patch", ""), ("delete", ""), ("get", "/transcript"), ("get", "/audio/me")],
)
def test_unknown_id_is_not_found(api: TestClient, method: str, suffix: str) -> None:
    r = api.request(method, f"{M}/mtg_nope{suffix}", json={} if method == "patch" else None)
    assert r.status_code == 404
    assert error_code(r) == "NOT_FOUND"


# ---------- model label ----------


@pytest.mark.parametrize(
    ("model", "label"),
    [
        (None, None),
        ("", None),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        ("claude-opus-4-1-20250805", "Claude"),
        ("claude-3-5-sonnet-20241022", "Claude"),
        ("weird_id!!", "Claude"),
    ],
)
def test_model_label_is_readable_never_the_raw_id(model: str | None, label: str | None) -> None:
    assert schemas.model_label(model) == label


# ---------- edit ----------


def test_patch_edits_any_status_keeps_folder_and_summary(
    api: TestClient, hub: RecordingHub, root: Path
) -> None:
    m = seed(root, status="recording")  # live notes while recording
    storage.update_meeting(m.id, summary_markdown="## Overview\nKeep.")
    r = api.patch(f"{M}/{m.id}", json={"title": "  New title ", "notes": "live notes"})
    assert r.status_code == 200
    assert r.json()["title"] == "New title"
    assert r.json()["notes"] == "live notes"
    assert r.json()["summary_markdown"] == "## Overview\nKeep."
    assert r.json()["folder_path"] == m.folder_path
    assert Path(m.folder_path).is_dir()
    event = hub.wait_for("meeting.updated")[-1]
    assert event.data == {"meeting_id": m.id, "status": "recording"}


def test_patch_empty_title_becomes_meeting(api: TestClient, root: Path) -> None:
    m = seed(root)
    assert api.patch(f"{M}/{m.id}", json={"title": "   "}).json()["title"] == "Meeting"


def test_patch_accepts_the_limits_exactly(api: TestClient, root: Path) -> None:
    m = seed(root)
    r = api.patch(
        f"{M}/{m.id}",
        json={"title": "t" * 200, "attendees": "a" * 2000, "notes": "n" * 20000},
    )
    assert r.status_code == 200


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", "t" * 201),
        ("attendees", "a" * 2001),
        ("notes", "n" * 20001),
        ("title", "bad \ud800 char"),
        ("notes", "bad \udfff char"),
        ("attendees", None),
        ("title", 5),
    ],
)
def test_patch_rejects_bad_fields_and_changes_nothing(
    api: TestClient, hub: RecordingHub, root: Path, field: str, value: Any
) -> None:
    m = seed(root, "Keep me")
    before = len(hub.names())
    r = api.patch(
        f"{M}/{m.id}", content=_json({field: value}), headers={"Content-Type": "application/json"}
    )
    assert r.status_code == 422
    assert error_code(r) == "VALIDATION_ERROR"
    assert field in r.json()["error"]["details"]["fields"]
    assert "\ud800" not in r.text
    assert storage.get_meeting(m.id) == m
    assert len(hub.names()) == before


def _json(data: dict[str, Any]) -> bytes:
    import json

    return json.dumps(data).encode("ascii")  # ensure_ascii keeps lone surrogates as \udXXX


def test_patch_unknown_field_and_empty_body(api: TestClient, root: Path, hub: RecordingHub) -> None:
    m = seed(root)
    r = api.patch(f"{M}/{m.id}", json={"status": "done"})
    assert r.status_code == 422
    assert "status" in r.json()["error"]["details"]["fields"]
    assert api.patch(f"{M}/{m.id}", json={}).status_code == 200
    assert "meeting.updated" not in hub.names()  # nothing changed, nothing announced


# ---------- transcript ----------


def test_transcript_segments_and_model(api: TestClient, root: Path) -> None:
    m = seed(root, status="transcript_ready")
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.update_meeting(m.id, transcript_whisper_model="small")
    storage.replace_segments(
        m.id,
        [
            storage.StoredSegment(41.24, 44.76, "me", "Ana, can you own the Q4 report?"),
            storage.StoredSegment(10.0, 12.0, "others", "Hello."),
        ],
    )
    assert api.get(f"{M}/{m.id}/transcript").json() == {
        "segments": [
            {"start_s": 10.0, "end_s": 12.0, "speaker": "others", "text": "Hello."},
            {
                "start_s": 41.2,
                "end_s": 44.8,
                "speaker": "me",
                "text": "Ana, can you own the Q4 report?",
            },
        ],
        "whisper_model": "small",
    }


@pytest.mark.parametrize(
    "status", ["recording", "stopping", "transcribing", "transcription_failed"]
)
def test_transcript_not_ready(api: TestClient, root: Path, status: storage.MeetingStatus) -> None:
    m = seed(root, status=status)
    r = api.get(f"{M}/{m.id}/transcript")
    assert r.status_code == 409
    assert error_code(r) == "INVALID_STATE"
    assert r.json()["error"]["details"] == {"status": status}


# ---------- delete ----------


def test_delete_removes_folder_rows_and_search_entry(
    api: TestClient, hub: RecordingHub, root: Path
) -> None:
    m = seed(root, "Budget review", files={"mic.wav": WAV, "summary.md": b"# s"}, notes="quokka")
    keep = seed(root, "Other")
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.replace_segments(m.id, [storage.StoredSegment(1, 2, "me", "pangolin")])
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code == 204
    assert r.content == b""
    assert not Path(m.folder_path).exists()
    assert [p.name for p in root.iterdir()] == [Path(keep.folder_path).name]  # no temp folder left
    assert storage.get_meeting(m.id) is None
    assert storage.get_tracks(m.id) == []
    assert storage.get_segments(m.id) == []
    assert api.get(M, params={"q": "quokka"}).json()["items"] == []
    assert api.get(M, params={"q": "pangolin"}).json()["items"] == []
    assert api.get(M, params={"q": "budget"}).json()["items"] == []
    assert hub.wait_for("meeting.deleted")[-1].data == {"meeting_id": m.id}
    assert api.delete(f"{M}/{m.id}").status_code == 404


def test_delete_with_folder_already_gone_removes_rows(api: TestClient, root: Path) -> None:
    m = seed(root)
    Path(m.folder_path).rmdir()
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert storage.get_meeting(m.id) is None


def test_delete_during_a_running_job_is_refused_and_removes_nothing(
    api: TestClient, hub: RecordingHub, root: Path, runner: JobRunner
) -> None:
    m = seed(root, status="writing_summary", files={"mic.wav": WAV})
    held = hold_job(runner, m.id)
    next(held)
    try:
        r = api.delete(f"{M}/{m.id}")
        assert r.status_code == 409
        assert error_code(r) == "MEETING_BUSY"
        assert (Path(m.folder_path) / "mic.wav").read_bytes() == WAV
        assert storage.get_meeting(m.id) is not None
        assert "meeting.deleted" not in hub.names()
    finally:
        next(held, None)


@pytest.mark.parametrize("status", ["recording", "stopping", "transcribing", "writing_summary"])
def test_delete_refused_while_the_recorder_has_it(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch, status: storage.MeetingStatus
) -> None:
    m = seed(root, status=status, files={"mic.capture.wav": WAV})
    live = Current(m.id, "stopping", STARTED, 5, ["me"], [])
    monkeypatch.setattr(api.app.state.recorder, "current", lambda: live)  # type: ignore[attr-defined]
    assert error_code(api.delete(f"{M}/{m.id}")) == "MEETING_BUSY"
    assert (Path(m.folder_path) / "mic.capture.wav").exists()


def test_delete_refused_for_a_recording_row(api: TestClient, root: Path) -> None:
    m = seed(root, status="recording", files={"mic.capture.wav": WAV})
    assert error_code(api.delete(f"{M}/{m.id}")) == "MEETING_BUSY"
    assert storage.get_meeting(m.id) is not None


@pytest.mark.parametrize("status", ["stopping", "transcribing", "writing_summary"])
def test_delete_allowed_for_a_stale_row(
    api: TestClient, root: Path, status: storage.MeetingStatus
) -> None:
    """No live recording and no active job: a leftover of a crash, not busy."""
    m = seed(root, status=status, files={"mic.capture.wav": WAV})
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert not Path(m.folder_path).exists()


def test_locked_file_gives_file_in_use_and_removes_nothing(
    api: TestClient, hub: RecordingHub, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, files={"mic.wav": WAV}, notes="quokka")

    def locked(src: object, dst: object) -> None:
        raise PermissionError(32, "The process cannot access the file")

    monkeypatch.setattr(os, "rename", locked)
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code == 409
    assert error_code(r) == "FILE_IN_USE"
    assert "Nothing was removed" in r.json()["error"]["message"]
    assert (Path(m.folder_path) / "mic.wav").read_bytes() == WAV
    assert storage.get_meeting(m.id) is not None
    assert len(api.get(M, params={"q": "quokka"}).json()["items"]) == 1
    assert "meeting.deleted" not in hub.names()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locks files that are open")
def test_a_file_really_open_in_another_program(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV, "summary.md": b"# s"})
    with open(Path(m.folder_path) / "mic.wav", "rb"):  # like a player or an antivirus scan
        r = api.delete(f"{M}/{m.id}")
        assert r.status_code == 409
        assert error_code(r) == "FILE_IN_USE"
    assert (Path(m.folder_path) / "summary.md").exists()
    assert storage.get_meeting(m.id) is not None
    assert api.delete(f"{M}/{m.id}").status_code == 204  # fine once the file is closed
    assert not Path(m.folder_path).exists()


def test_a_database_failure_puts_the_folder_back(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, files={"mic.wav": WAV})

    def boom(_id: str) -> bool:
        raise RuntimeError("disk I/O error")

    monkeypatch.setattr(storage, "delete_meeting", boom)
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code == 500
    assert error_code(r) == "INTERNAL_ERROR"
    assert (Path(m.folder_path) / "mic.wav").read_bytes() == WAV
    assert [p.name for p in root.iterdir()] == [Path(m.folder_path).name]


def test_a_failed_cleanup_after_the_rows_are_gone_still_succeeds(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    m = seed(root, files={"mic.wav": WAV})

    def locked(self: object, *a: object, **k: object) -> None:
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(Path, "unlink", locked)
    monkeypatch.setattr(os, "chmod", lambda *a, **k: None)
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert storage.get_meeting(m.id) is None
    assert any(p.name.startswith(".tala-deleting-") for p in root.iterdir())


def _refused(api: TestClient, m: storage.Meeting) -> None:
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code == 409
    assert error_code(r) == "INVALID_STATE"
    assert storage.get_meeting(m.id) is not None


def test_delete_keeps_files_tala_did_not_make(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV, "my-notes.docx": b"mine"})
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert (Path(m.folder_path) / "my-notes.docx").read_bytes() == b"mine"
    assert not (Path(m.folder_path) / "mic.wav").exists()
    assert storage.get_meeting(m.id) is None


def test_delete_keeps_a_subfolder(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV})
    (Path(m.folder_path) / "sub").mkdir()
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert (Path(m.folder_path) / "sub").is_dir()
    assert not (Path(m.folder_path) / "mic.wav").exists()


def test_delete_refuses_a_path_outside_the_output_folder(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere" / "2026-11-24 1000 Sneaky"
    other.mkdir(parents=True)
    (other / "mic.wav").write_bytes(WAV)
    m = storage.create_meeting(
        title="x", folder=other, started_at=STARTED, consent_confirmed_at=STARTED, status="done"
    )
    _refused(api, m)
    assert (other / "mic.wav").exists()


def test_delete_refuses_the_output_root_itself_and_odd_names(api: TestClient, root: Path) -> None:
    (root / "mic.wav").write_bytes(WAV)  # a tampered row that points at the root
    m = storage.create_meeting(
        title="x", folder=root, started_at=STARTED, consent_confirmed_at=STARTED, status="done"
    )
    _refused(api, m)
    odd = root / "Not a Tala folder"
    odd.mkdir()
    m2 = storage.create_meeting(
        title="y", folder=odd, started_at=STARTED, consent_confirmed_at=STARTED, status="done"
    )
    _refused(api, m2)
    assert (root / "mic.wav").exists()


def test_delete_refuses_a_link(api: TestClient, root: Path, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "mic.wav").write_bytes(WAV)
    link = root / "2026-11-24 1000 Link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need privileges on this PC")
    m = storage.create_meeting(
        title="x", folder=link, started_at=STARTED, consent_confirmed_at=STARTED, status="done"
    )
    _refused(api, m)
    assert (real / "mic.wav").exists()


def test_old_meetings_can_be_deleted_after_the_output_folder_changes(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    old = seed(root, "Old", files={"mic.wav": WAV})
    new_root = tmp_path / "NewRoot"
    new_root.mkdir()
    config.update_settings({"output_folder": str(new_root)})
    assert api.delete(f"{M}/{old.id}").status_code == 204
    assert not Path(old.folder_path).exists()


# ---------- audio ----------


@pytest.fixture
def wav_meeting(root: Path) -> storage.Meeting:
    m = seed(root, status="transcript_ready", files={"mic.wav": WAV, "computer.wav": WAV[::-1]})
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.upsert_track(m.id, "others", file="computer.wav")
    return m


def test_audio_whole_file(api: TestClient, wav_meeting: storage.Meeting) -> None:
    r = api.get(f"{M}/{wav_meeting.id}/audio/me")
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/wav"
    assert r.headers["accept-ranges"] == "bytes"
    assert r.content == WAV
    assert api.get(f"{M}/{wav_meeting.id}/audio/others").content == WAV[::-1]


def test_audio_range_returns_206_with_the_right_bytes(
    api: TestClient, wav_meeting: storage.Meeting
) -> None:
    r = api.get(f"{M}/{wav_meeting.id}/audio/me", headers={"Range": "bytes=100-199"})
    assert r.status_code == 206
    assert r.content == WAV[100:200]
    assert r.headers["content-range"] == f"bytes 100-199/{len(WAV)}"
    tail = api.get(f"{M}/{wav_meeting.id}/audio/me", headers={"Range": "bytes=10000-"})
    assert tail.status_code == 206
    assert tail.content == WAV[10000:]
    last = api.get(f"{M}/{wav_meeting.id}/audio/me", headers={"Range": "bytes=-16"})
    assert last.content == WAV[-16:]


def test_audio_head(api: TestClient, wav_meeting: storage.Meeting) -> None:
    r = api.head(f"{M}/{wav_meeting.id}/audio/me")
    assert r.status_code == 200
    assert r.headers["content-length"] == str(len(WAV))


def test_audio_bad_range_is_starlettes_plain_reply(
    api: TestClient, wav_meeting: storage.Meeting
) -> None:
    """Not the contract error shape: Starlette answers inside FileResponse (a player ignores it)."""
    r = api.get(f"{M}/{wav_meeting.id}/audio/me", headers={"Range": "bytes=999999-"})
    assert r.status_code == 416
    assert r.headers["content-range"] == f"bytes */{len(WAV)}"
    assert api.get(
        f"{M}/{wav_meeting.id}/audio/me", headers={"Range": "bytes=abc"}
    ).status_code in (200, 400)


def test_audio_accepts_the_token_in_the_query_and_never_logs_it(
    anon: TestClient, wav_meeting: storage.Meeting, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    r = anon.get(f"{M}/{wav_meeting.id}/audio/me", params={"token": TOKEN})
    assert r.status_code == 200
    assert r.content == WAV
    r = anon.get(
        f"{M}/{wav_meeting.id}/audio/others",
        params={"token": TOKEN},
        headers={"Range": "bytes=0-9"},
    )
    assert r.status_code == 206
    assert anon.head(f"{M}/{wav_meeting.id}/audio/me", params={"token": TOKEN}).status_code == 200
    # The test client's own httpx2 logger prints its URL; only the backend's loggers count.
    server = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("tala"))
    assert "/audio/me -> 200" in server
    assert TOKEN not in server
    assert "token" not in server


def test_audio_without_or_with_a_wrong_token_is_refused(
    anon: TestClient, wav_meeting: storage.Meeting
) -> None:
    url = f"{M}/{wav_meeting.id}/audio/me"
    assert anon.get(url).status_code == 401
    assert anon.get(url, params={"token": "wrong"}).status_code == 401
    assert anon.get(url, params={"token": ""}).status_code == 401
    assert anon.post(url, params={"token": TOKEN}).status_code == 401  # reading only


@pytest.mark.parametrize(
    "path",
    ["", "/transcript", "/transcribe", "/summary", "/export", "/audio/other"],
)
def test_token_in_the_query_is_refused_on_every_other_meetings_route(
    anon: TestClient, wav_meeting: storage.Meeting, path: str
) -> None:
    assert anon.get(f"{M}/{wav_meeting.id}{path}", params={"token": TOKEN}).status_code == 401
    assert anon.get(M, params={"token": TOKEN}).status_code == 401
    assert anon.delete(f"{M}/{wav_meeting.id}", params={"token": TOKEN}).status_code == 401
    assert storage.get_meeting(wav_meeting.id) is not None


def test_audio_not_found_cases(api: TestClient, root: Path) -> None:
    only_mic = seed(root, "No computer audio", files={"mic.wav": WAV})
    r = api.get(f"{M}/{only_mic.id}/audio/others")
    assert r.status_code == 404
    assert error_code(r) == "NOT_FOUND"
    assert api.get(f"{M}/{only_mic.id}/audio/mic").status_code == 404  # not a track key
    (Path(only_mic.folder_path) / "mic.wav").unlink()  # file gone
    assert error_code(api.get(f"{M}/{only_mic.id}/audio/me")) == "NOT_FOUND"


def test_audio_unavailable_while_recording_or_stopping(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = seed(root, "Rec", status="recording", files={"mic.wav": WAV})
    assert api.get(f"{M}/{rec.id}/audio/me").status_code == 409
    assert error_code(api.get(f"{M}/{rec.id}/audio/me")) == "MEETING_BUSY"
    stopping = seed(root, "Stop", status="stopping", files={"mic.wav": WAV})
    live = Current(stopping.id, "stopping", STARTED, 5, ["me"], [])
    monkeypatch.setattr(api.app.state.recorder, "current", lambda: live)  # type: ignore[attr-defined]
    assert error_code(api.get(f"{M}/{stopping.id}/audio/me")) == "MEETING_BUSY"


def test_audio_never_reads_a_path_from_the_database(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV})
    storage.upsert_track(m.id, "me", file="..\\..\\secret.txt")  # a tampered row
    assert api.get(f"{M}/{m.id}/audio/me").content == WAV  # the fixed file name is used


def test_meetings_routes_need_the_bearer_token(anon: TestClient, root: Path) -> None:
    m = seed(root)
    for method, path in [
        ("get", M),
        ("get", f"{M}/{m.id}"),
        ("patch", f"{M}/{m.id}"),
        ("delete", f"{M}/{m.id}"),
        ("get", f"{M}/{m.id}/transcript"),
    ]:
        assert anon.request(method, path).status_code == 401
    assert storage.get_meeting(m.id) is not None
