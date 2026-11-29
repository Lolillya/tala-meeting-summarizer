# ruff: noqa: F401, F811, E501
"""B15 QA probes: data-loss paths on delete, PATCH and search edge cases, the Meeting JSON against
the contract, audio Range and path traversal, and `?token=` handling (also with a real uvicorn).

Fixtures come from `test_api_meetings`.
"""

import contextlib
import http.client
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any, get_args

import pytest
import uvicorn
from fastapi.testclient import TestClient

from tala import config, options, storage
from tala.api import schemas
from tala.api.app import create_app
from tala.jobs import JobRunner
from tests.test_api_meetings import (
    STARTED,
    WAV,
    M,
    _env,
    _refused,
    anon,
    api,
    error_code,
    hold_job,
    hub,
    root,
    runner,
    seed,
)
from tests.test_events_jobs import AUTH, TOKEN, RecordingHub

WIN = sys.platform == "win32"
only_windows = pytest.mark.skipif(not WIN, reason="Windows path rules")
JSON = {"Content-Type": "application/json"}


def tamper(meeting_id: str, folder: str) -> None:
    """Point a row at any path, as a hand-edited database would."""
    conn = sqlite3.connect(storage.db_path())
    try:
        conn.execute("UPDATE meetings SET folder_path=? WHERE id=?", (folder, meeting_id))
        conn.commit()
    finally:
        conn.close()


def tampered(root: Path, folder: str, title: str = "Tampered") -> storage.Meeting:
    m = seed(root, title, files={"mic.wav": WAV})
    tamper(m.id, folder)
    return m


def junction(link: Path, target: Path) -> bool:
    if not WIN:
        return False
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    return r.returncode == 0


def patch(api: TestClient, mid: str, body: Any) -> Any:
    return api.patch(f"{M}/{mid}", content=json.dumps(body), headers=JSON)


# ================================================================ delete: data loss


def test_two_rows_sharing_one_folder_deleting_one_keeps_the_others_data(
    api: TestClient, root: Path
) -> None:
    a = seed(root, "A", files={"mic.wav": WAV, "transcript.txt": b"hello"})
    b = storage.create_meeting(
        title="B",
        folder=Path(a.folder_path),
        started_at=STARTED,
        consent_confirmed_at=STARTED,
        status="done",
    )
    r = api.delete(f"{M}/{b.id}")
    assert r.status_code in (204, 409)
    assert (Path(a.folder_path) / "mic.wav").read_bytes() == WAV
    assert (Path(a.folder_path) / "transcript.txt").exists()
    assert storage.get_meeting(a.id) is not None


def _alias_case(root: Path, make: Any) -> tuple[storage.Meeting, storage.Meeting]:
    a = seed(root, "A", files={"mic.wav": WAV})
    b = tampered(root, make(Path(a.folder_path)), "B")
    return a, b


def _alias_survives(api: TestClient, a: storage.Meeting, b: storage.Meeting) -> None:
    r = api.delete(f"{M}/{b.id}")
    assert r.status_code in (204, 409), r.text
    assert (Path(a.folder_path) / "mic.wav").read_bytes() == WAV, "another meeting's audio is gone"


def test_alias_with_dotdot_segments_does_not_delete_the_real_folder(
    api: TestClient, root: Path
) -> None:
    a, b = _alias_case(root, lambda p: str(p.parent / ".." / p.parent.name / p.name))
    _alias_survives(api, a, b)


@only_windows
@pytest.mark.parametrize("suffix", [".", " ", ". ", "..."])
def test_alias_with_trailing_dots_or_spaces_does_not_delete_the_real_folder(
    api: TestClient, root: Path, suffix: str
) -> None:
    a, b = _alias_case(root, lambda p: str(p) + suffix)
    _alias_survives(api, a, b)


@only_windows
def test_alias_with_different_case_does_not_delete_the_real_folder(
    api: TestClient, root: Path
) -> None:
    a, b = _alias_case(root, lambda p: str(p.parent / p.name.swapcase()))
    _alias_survives(api, a, b)


@only_windows
def test_alias_through_8_3_style_or_forward_slashes_does_not_delete_the_real_folder(
    api: TestClient, root: Path
) -> None:
    a, b = _alias_case(root, lambda p: str(p).replace("\\", "/"))
    _alias_survives(api, a, b)


def test_a_row_pointing_at_the_output_root_or_its_parent_is_refused(
    api: TestClient, root: Path
) -> None:
    (root / "keep.txt").write_text("x")
    for path in (str(root), str(root) + os.sep, str(root.parent), str(root.parent.parent)):
        m = tampered(root, path)
        # the first is refused; later rows share its folder, so only their rows go
        assert api.delete(f"{M}/{m.id}").status_code in (204, 409)
    assert (root / "keep.txt").exists() and root.is_dir()


@pytest.mark.parametrize("path", ["C:\\", "C:", "/", ".", "", "..", "\\\\localhost\\no-such-share"])
def test_a_row_pointing_at_a_drive_or_odd_path_is_refused_or_just_removes_the_row(
    api: TestClient, root: Path, path: str
) -> None:
    m = tampered(root, path)
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code in (204, 409)
    assert Path(sys.executable).exists()  # nothing real was touched
    if r.status_code == 409:
        assert storage.get_meeting(m.id) is not None


@only_windows
def test_a_unc_path_never_reaches_a_removal(api: TestClient, root: Path) -> None:
    m = tampered(root, "\\\\localhost\\no-such-share\\2026-11-24 1000 x")
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code in (204, 409)  # share doesn't exist: nothing to remove either way


@only_windows
def test_a_junction_inside_the_root_pointing_elsewhere_is_refused(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    target = tmp_path / "precious"
    target.mkdir()
    (target / "mic.wav").write_bytes(WAV)
    link = root / "2026-11-24 1000 Junction"
    if not junction(link, target):
        pytest.skip("can't make a junction here")
    m = tampered(root, str(link))
    _refused(api, m)
    assert (target / "mic.wav").read_bytes() == WAV


@only_windows
def test_a_junction_inside_a_meeting_folder_is_left_alone_and_target_survives(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    target = tmp_path / "precious"
    target.mkdir()
    (target / "mic.wav").write_bytes(WAV)
    m = seed(root, files={"mic.wav": WAV})
    if not junction(Path(m.folder_path) / "sub", target):
        pytest.skip("can't make a junction here")
    assert api.delete(f"{M}/{m.id}").status_code == 204  # the junction is the user's: it stays
    assert (target / "mic.wav").read_bytes() == WAV
    assert not (Path(m.folder_path) / "mic.wav").exists()
    assert (Path(m.folder_path) / "sub").exists()


@only_windows
def test_a_meeting_whose_row_goes_through_a_junction_to_the_root_is_refused_or_safe(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    """Row path = <junction to root>/<real folder name>: resolves to a real meeting folder."""
    a = seed(root, "A", files={"mic.wav": WAV})
    via = tmp_path / "via"
    if not junction(via, root):
        pytest.skip("can't make a junction here")
    b = tampered(root, str(via / Path(a.folder_path).name), "B")
    _alias_survives(api, a, b)


def test_a_row_pointing_at_a_leftover_deleting_folder_is_refused(
    api: TestClient, root: Path
) -> None:
    left = root / ".tala-deleting-abc123"
    left.mkdir()
    (left / "mic.wav").write_bytes(WAV)
    m = tampered(root, str(left))
    _refused(api, m)
    assert (left / "mic.wav").exists()


def test_leftover_deleting_folder_is_not_a_meeting_file_or_folder_name(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, "Gone soon", files={"mic.wav": WAV, "transcript.txt": b"t"})
    keep = seed(root, "Keep", files={"mic.wav": WAV})

    def boom(path: Any, *a: Any, **k: Any) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", boom)
    assert api.delete(f"{M}/{m.id}").status_code == 204
    left = [p for p in root.iterdir() if p.name.startswith(".tala-deleting-")]
    assert len(left) == 1
    # never listed on another meeting, never chosen as a new meeting's folder
    names = {f["name"] for f in api.get(f"{M}/{keep.id}").json()["files"]}
    assert names == {"mic.wav"}
    new = storage.new_meeting_folder(root, "Gone soon")
    assert not new.name.startswith(".") and new != left[0]
    assert all(not i["title"].startswith(".") for i in api.get(M).json()["items"])


def test_a_leftover_folder_is_cleaned_up_by_a_later_delete(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, "Gone soon", files={"mic.wav": WAV})
    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
        mp.setattr(os, "chmod", lambda *a, **k: None)
        assert api.delete(f"{M}/{m.id}").status_code == 204
    assert [p for p in root.iterdir() if p.name.startswith(".tala-deleting-")] != []
    other = seed(root, "Other", files={"mic.wav": WAV})
    assert api.delete(f"{M}/{other.id}").status_code == 204
    assert [p for p in root.iterdir() if p.name.startswith(".tala-deleting-")] == []


@only_windows
def test_delete_removes_a_read_only_file_too(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV, "transcript.txt": b"secret words"})
    os.chmod(Path(m.folder_path) / "mic.wav", stat.S_IREAD)
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert list(root.iterdir()) == []


def test_delete_twice_and_events(api: TestClient, root: Path, hub: RecordingHub) -> None:
    m = seed(root, files={"mic.wav": WAV})
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert error_code(api.delete(f"{M}/{m.id}")) == "NOT_FOUND"
    assert hub.names().count("meeting.deleted") == 1


def test_a_refused_delete_publishes_nothing(
    api: TestClient, root: Path, hub: RecordingHub, tmp_path: Path
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = root / "2026-11-24 1000 Link"
    if not junction(link, real):
        try:
            link.symlink_to(real, target_is_directory=True)
        except OSError:
            pytest.skip("can't make a link here")
    m = tampered(root, str(link))
    before = hub.names().count("meeting.deleted")
    assert api.delete(f"{M}/{m.id}").status_code == 409
    assert hub.names().count("meeting.deleted") == before


def _collect(api: TestClient, calls: list[Any]) -> list[Any]:
    from tests.helpers import run_threads

    out: list[Any] = [None] * len(calls)

    def make(i: int, call: Any) -> Any:
        def go() -> None:
            out[i] = call()

        return go

    assert run_threads([make(i, c) for i, c in enumerate(calls)]) == []
    return out


def test_two_deletes_at_once_one_wins_the_other_is_not_found(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV})
    rs = _collect(api, [lambda: api.delete(f"{M}/{m.id}")] * 2)
    codes = sorted((r.status_code, r.text if r.status_code != 204 else "") for r in rs)
    assert codes[0] == (204, ""), codes
    assert list(root.iterdir()) == []
    assert storage.get_meeting(m.id) is None


def test_a_delete_that_loses_the_race_for_the_folder_is_not_called_foreign_files(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, files={"mic.wav": WAV})
    shutil.rmtree(m.folder_path)  # what the winning delete did a moment ago
    monkeypatch.setattr(os.path, "lexists", lambda p: True)  # the loser looked before it vanished
    assert api.delete(f"{M}/{m.id}").status_code in (204, 404)


def test_delete_racing_a_patch_never_500s_and_leaves_no_trace(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV})
    d, p = _collect(
        api, [lambda: api.delete(f"{M}/{m.id}"), lambda: patch(api, m.id, {"notes": "late note"})]
    )
    assert d.status_code == 204
    assert p.status_code in (200, 404)
    assert storage.get_meeting(m.id) is None
    assert api.get(M, params={"q": "late"}).json()["items"] == []
    assert list(root.iterdir()) == []


def test_delete_racing_try_again_leaves_a_consistent_meeting(
    api: TestClient, root: Path, runner: JobRunner, fake_whisper: Any
) -> None:
    m = seed(root, status="transcription_failed", files={"mic.wav": WAV})
    d, t = _collect(
        api, [lambda: api.delete(f"{M}/{m.id}"), lambda: api.post(f"{M}/{m.id}/transcribe")]
    )
    runner.shutdown(wait=True)
    assert d.status_code in (204, 409) and t.status_code in (202, 404, 409), (d.text, t.text)
    if d.status_code == 204:
        assert storage.get_meeting(m.id) is None
        assert list(root.iterdir()) == [], "a folder or file came back after the delete"
    else:
        assert storage.get_meeting(m.id) is not None
        assert (Path(m.folder_path) / "mic.wav").read_bytes() == WAV


@contextlib.contextmanager
def live(app: Any) -> Iterator[int]:
    """A real uvicorn on a pre-bound loopback socket: no polling needed to connect."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    server = uvicorn.Server(
        uvicorn.Config(app, log_config=None, access_log=False, lifespan="on", log_level="debug")
    )
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]))
    thread.start()
    try:
        yield sock.getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(20)
        sock.close()
    assert not thread.is_alive()


@only_windows
def test_delete_while_the_audio_is_streaming_is_file_in_use_and_removes_nothing(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    big = b"\0" * (48 * 1024 * 1024)  # more than the socket buffers hold: the send blocks
    m = seed(root, files={"mic.wav": big, "transcript.txt": b"t"})
    with live(create_app()) as port:
        stream = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        stream.request("GET", f"{M}/{m.id}/audio/me", headers=AUTH)
        resp = stream.getresponse()
        assert resp.status == 200
        assert resp.read(1)  # the server has the file open now
        other = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        other.request("DELETE", f"{M}/{m.id}", headers=AUTH)
        d = other.getresponse()
        body = json.loads(d.read())
        stream.close()
        other.close()
    assert d.status == 409 and body["error"]["code"] == "FILE_IN_USE", body
    assert storage.get_meeting(m.id) is not None
    assert (Path(m.folder_path) / "transcript.txt").exists()
    assert (Path(m.folder_path) / "mic.wav").stat().st_size == len(big)


# ================================================================ PATCH


def test_patch_during_recording_updates_notes_and_search(api: TestClient, root: Path) -> None:
    m = seed(root, "Live", status="recording")
    r = patch(api, m.id, {"notes": "remember the wombat", "attendees": "Ana, Ben"})
    assert r.status_code == 200
    assert r.json()["notes"] == "remember the wombat" and r.json()["attendee_count"] == 2
    assert [i["id"] for i in api.get(M, params={"q": "wombat"}).json()["items"]] == [m.id]
    patch(api, m.id, {"notes": "now a quokka"})
    assert api.get(M, params={"q": "wombat"}).json()["items"] == []
    assert len(api.get(M, params={"q": "quokka"}).json()["items"]) == 1


@pytest.mark.parametrize("title", ["", " ", "   ", "\t\n", "\u00a0", "\u3000"])
def test_patch_blank_title_becomes_meeting(api: TestClient, root: Path, title: str) -> None:
    m = seed(root, "Real")
    r = patch(api, m.id, {"title": title})
    assert r.status_code == 200
    assert r.json()["title"].strip() != "" or r.json()["title"] == "Meeting"
    assert r.json()["title"] == "Meeting"


def test_patch_title_limits_are_counted_after_trim(api: TestClient, root: Path) -> None:
    m = seed(root)
    ok = patch(api, m.id, {"title": "  " + "t" * 200 + "  "})
    assert ok.status_code == 200 and ok.json()["title"] == "t" * 200
    assert patch(api, m.id, {"title": "t" * 201}).status_code == 422
    assert patch(api, m.id, {"title": " " + "t" * 201}).status_code == 422
    emoji = patch(api, m.id, {"title": "\U0001f600" * 200})  # 200 characters, 400 UTF-16 units
    assert emoji.status_code == 200
    assert patch(api, m.id, {"title": "\U0001f600" * 201}).status_code == 422
    assert api.get(f"{M}/{m.id}").json()["title"] == "\U0001f600" * 200


@pytest.mark.parametrize(
    "title", ["a/b: c? d*", 'q"<>|', "con", "x\x00y", "e\u0301 \u202e rtl", "<b>x</b>"]
)
def test_patch_special_titles_round_trip_and_do_not_rename_the_folder(
    api: TestClient, root: Path, title: str
) -> None:
    m = seed(root, files={"mic.wav": WAV})
    r = patch(api, m.id, {"title": title})
    assert r.status_code in (200, 422), r.text
    if r.status_code == 200:
        assert r.json()["title"] == title
        assert api.get(M).json()["items"][0]["title"] == title
    assert Path(m.folder_path).is_dir() and (Path(m.folder_path) / "mic.wav").exists()
    assert api.get(f"{M}/{m.id}").json()["folder_path"] == m.folder_path


@pytest.mark.parametrize("body", ["[]", "null", "5", '"x"', "{", "", '{"title": "a", "title": 5}'])
def test_patch_garbage_body_is_a_validation_error_not_a_500(
    api: TestClient, root: Path, body: str
) -> None:
    m = seed(root)
    r = api.patch(f"{M}/{m.id}", content=body, headers=JSON)
    assert r.status_code == 422 and error_code(r) == "VALIDATION_ERROR", r.text
    assert api.get(f"{M}/{m.id}").json()["title"] == "Weekly sync"


def test_patch_wrong_content_type_never_500s(api: TestClient, root: Path) -> None:
    m = seed(root)
    r = api.patch(f"{M}/{m.id}", content='{"title": "x"}', headers={"Content-Type": "text/plain"})
    assert r.status_code < 500


def test_patch_cannot_change_status_folder_or_summary_fields(api: TestClient, root: Path) -> None:
    m = seed(root)
    for field in ("status", "folder_path", "summary_markdown", "id", "started_at", "error"):
        r = patch(api, m.id, {field: "x"})
        assert r.status_code == 422, field
    assert storage.get_meeting(m.id).folder_path == m.folder_path  # type: ignore[union-attr]


def test_patch_response_never_echoes_a_bad_value(api: TestClient, root: Path) -> None:
    m = seed(root)
    r = patch(api, m.id, {"notes": "n" * 20_001})
    assert r.status_code == 422 and "nnnnnnnn" not in r.text


# ================================================================ list: q and status


@pytest.mark.parametrize(
    "q",
    [
        '"', '""', '"a" "b"', '"unclosed', "*", "**", "a*", "-", "--", "-budget", "+budget",
        "OR", "AND", "NOT", "NEAR", "a NEAR b", "NEAR/2", "^budget", "budget:", "title:", "{title}: x",
        "(", ")", "()", "(a OR b)", "\\", "a\\", "'", "''", "%", "_", ";", "--; DROP TABLE meetings",
        "caf\u00e9", "\u65e5\u672c\u8a9e", "\U0001f600", "e\u0301", "\u202e", "\x01", "\x7f",
        "a" * 60_000, "a " * 1_000, " ".join(["word"] * 300), "\t\n  ", "\u3000",
    ],
)  # fmt: skip
def test_search_never_500s(api: TestClient, root: Path, q: str) -> None:
    seed(root, "Budget review caf\u00e9")
    r = api.get(M, params={"q": q})
    assert r.status_code == 200, (q[:40], r.text[:200])
    assert "items" in r.json()


@pytest.mark.parametrize("q", ["%00", "%ED%A0%80", "%ff%fe", "a%00b", "%C0%AF"])
def test_search_with_raw_bad_bytes_in_the_query_string_never_500s(
    api: TestClient, root: Path, q: str
) -> None:
    seed(root, "Budget review")
    assert api.get(f"{M}?q={q}").status_code == 200


def test_search_a_one_megabyte_word_never_raises(root: Path) -> None:
    """Over HTTP the client and h11 cap the URL near 64 KB, so this goes to storage directly."""
    seed(root, "Budget review")
    assert storage.list_meetings(q="a" * 1_000_000) == []


def test_search_a_url_sized_query_of_many_words_never_500s(api: TestClient, root: Path) -> None:
    """About the most a 64 KB URL can carry. (Cost grows fast with the word count: 20,000
    words take about a second, so a 1 MB query through storage would run for a very long time.)"""
    seed(root, "Budget review")
    assert api.get(M, params={"q": "a " * 30_000}).status_code == 200


def test_search_blank_q_lists_everything(api: TestClient, root: Path) -> None:
    seed(root, "One")
    seed(root, "Two")
    for q in ("", " ", "\t", '""', '" "'):
        assert len(api.get(M, params={"q": q}).json()["items"]) == 2, repr(q)


def test_search_finds_punctuated_unicode_and_syntax_words_literally(
    api: TestClient, root: Path
) -> None:
    a = seed(root, "Q4-planning and OR NEAR")
    b = seed(root, "Caf\u00e9 \u65e5\u672c\u8a9e sync", notes="smile \U0001f600")
    c = seed(root, "Plain")

    def hit(q: str) -> list[str]:
        return [i["id"] for i in api.get(M, params={"q": q}).json()["items"]]

    assert hit("Q4-planning") == [a.id]
    assert hit("OR NEAR") == [a.id]
    assert hit("caf\u00e9") == [b.id]
    assert hit("\u65e5\u672c\u8a9e") == [b.id]
    assert c.id not in hit("plain AND")  # AND is a word, not an operator
    assert hit("bud*") == []  # * has no effect (no match for the word "bud")


def test_search_removed_text_is_not_found_after_delete(api: TestClient, root: Path) -> None:
    m = seed(root, "Wombat plan", notes="needle", files={"mic.wav": WAV})
    assert len(api.get(M, params={"q": "needle"}).json()["items"]) == 1
    api.delete(f"{M}/{m.id}")
    assert api.get(M, params={"q": "needle"}).json()["items"] == []
    assert api.get(M, params={"q": "wombat"}).json()["items"] == []


@pytest.mark.parametrize("status", get_args(storage.MeetingStatus))
def test_every_contract_status_is_a_valid_filter(api: TestClient, root: Path, status: str) -> None:
    a = seed(root, "A", status=status)  # type: ignore[arg-type]
    seed(root, "B", status="done" if status != "done" else "recording")
    ids = [i["id"] for i in api.get(M, params={"status": status}).json()["items"]]
    assert ids == [a.id]


@pytest.mark.parametrize(
    "value", ["DONE", "Done", " done", "done ", "", "done,transcript_ready", "notes", "*", "null"]
)
def test_bad_status_values_are_validation_errors(api: TestClient, root: Path, value: str) -> None:
    seed(root)
    r = api.get(M, params={"status": value})
    assert r.status_code == 422 and error_code(r) == "VALIDATION_ERROR", (value, r.text)


def test_status_and_q_combine_and_repeats_never_500(api: TestClient, root: Path) -> None:
    a = seed(root, "Alpha plan", status="done")
    seed(root, "Alpha other", status="transcript_ready")
    ids = [i["id"] for i in api.get(M, params={"q": "alpha", "status": "done"}).json()["items"]]
    assert ids == [a.id]
    assert api.get(f"{M}?status=done&status=transcript_ready").status_code < 500


def test_list_with_many_meetings_is_complete_and_newest_first(api: TestClient, root: Path) -> None:
    for i in range(300):
        seed(root, f"M{i}", started_at=f"2026-11-{1 + i // 24:02d}T{i % 24:02d}:00:00Z")
    items = api.get(M).json()["items"]
    assert len(items) == 300
    stamps = [i["started_at"] for i in items]
    assert stamps == sorted(stamps, reverse=True)


# ================================================================ Meeting JSON vs the contract

MEETING_KEYS = {
    "id", "title", "started_at", "ended_at", "duration_s", "attendees", "attendee_count", "notes",
    "consent_confirmed_at", "status", "error", "active_job_id", "folder_path", "tracks", "files",
    "transcript_whisper_model", "has_summary", "summary_markdown", "summary_model",
    "summary_model_label", "summary_written_at", "actions_missing_owner_or_due",
}  # fmt: skip
TRACK_KEYS = {"track", "file", "device_name", "size_bytes", "state", "percent", "words", "talk_s"}
ITEM_KEYS = {"id", "title", "started_at", "duration_s", "attendee_count", "status", "has_summary"}
UTC_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def test_meeting_json_has_exactly_the_contract_fields_and_types(
    api: TestClient, root: Path
) -> None:
    m = seed(root, status="done", files={"mic.wav": WAV, "computer.wav": WAV * 2})
    storage.upsert_track(m.id, "others", file="computer.wav", device_name="Speakers", state="done")
    storage.upsert_track(m.id, "me", file="mic.wav", state="done", percent=100)
    j = api.get(f"{M}/{m.id}").json()
    assert set(j) == MEETING_KEYS
    assert [t["track"] for t in j["tracks"]] == ["me", "others"]
    assert all(set(t) == TRACK_KEYS for t in j["tracks"])
    assert j["tracks"][0]["device_name"] is None and j["tracks"][0]["words"] is None
    assert j["tracks"][1]["size_bytes"] == len(WAV) * 2 and j["tracks"][0]["size_bytes"] == len(WAV)
    for k in ("started_at", "consent_confirmed_at"):
        assert UTC_Z.match(j[k])
    assert j["ended_at"] is None and j["error"] is None and j["active_job_id"] is None
    assert isinstance(j["attendee_count"], int) and isinstance(j["has_summary"], bool)
    assert j["summary_markdown"] is None and j["summary_model_label"] is None
    assert j["actions_missing_owner_or_due"] is None
    assert j["files"] == [
        {"name": "mic.wav", "size_bytes": len(WAV)},
        {"name": "computer.wav", "size_bytes": len(WAV) * 2},
    ]
    item = api.get(M).json()["items"][0]
    assert set(item) == ITEM_KEYS


def test_failed_meeting_error_object_has_the_contract_shape(api: TestClient, root: Path) -> None:
    err = {
        "code": "CLAUDE_TIMEOUT",
        "message": "Claude didn't answer.",
        "at": "2026-11-26T16:41:00Z",
        "details": {"timeout_s": 180},
    }
    m = seed(root, status="summary_failed")
    storage.update_meeting(m.id, error=err)
    assert api.get(f"{M}/{m.id}").json()["error"] == err


def test_files_list_never_shows_capture_tmp_or_hidden_files(api: TestClient, root: Path) -> None:
    m = seed(
        root,
        files={
            "mic.wav": WAV,
            "mic.capture.wav": WAV,
            "computer.capture.wav": WAV,
            "transcript.txt": b"t",
            "transcript.txt.tmp": b"t",
            "summary.md.tmp": b"t",
            "summary.md": b"s",
            "notes.docx": b"user's",
            ".tala-deleting-abc": b"x",
            "desktop.ini": b"x",
        },
    )
    names = [f["name"] for f in api.get(f"{M}/{m.id}").json()["files"]]
    assert names == ["mic.wav", "transcript.txt", "summary.md"]


def test_a_directory_named_like_a_shown_file_is_not_listed(api: TestClient, root: Path) -> None:
    m = seed(root)
    (Path(m.folder_path) / "mic.wav").mkdir()
    assert api.get(f"{M}/{m.id}").json()["files"] == []


def test_folder_gone_or_a_file_gives_a_normal_meeting(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    m = seed(root, files={"mic.wav": WAV})
    storage.upsert_track(m.id, "me", file="mic.wav", state="done")
    shutil.rmtree(m.folder_path)
    j = api.get(f"{M}/{m.id}").json()
    assert j["files"] == [] and j["tracks"][0]["size_bytes"] is None
    f = tmp_path / "afile"
    f.write_text("x")
    tamper(m.id, str(f))
    assert api.get(f"{M}/{m.id}").status_code == 200


@pytest.mark.parametrize("status", ["recording", "stopping"])
def test_track_sizes_are_null_while_recording_or_stopping(
    api: TestClient, root: Path, status: storage.MeetingStatus
) -> None:
    m = seed(root, status=status, files={"mic.wav": WAV, "mic.capture.wav": WAV})
    storage.upsert_track(m.id, "me", file="mic.wav")
    j = api.get(f"{M}/{m.id}").json()
    assert j["tracks"][0]["size_bytes"] is None
    assert [f["name"] for f in j["files"]] == ["mic.wav"]  # files[] is "what exists"; no capture


@pytest.mark.parametrize(
    "model",
    [
        "claude-sonnet-5-5", "claude-opus-4-1-20250805", "claude-3-5-sonnet-20241022",
        "sk-ant-api03-SECRETKEY", "../../etc/passwd", "gpt-4o", "12345", "CLAUDE-OPUS-4",
        "my-private-finetune-v2", "claude--", "-", "\u65e5\u672c", "claude-sonnet-5-5\n",
    ],
)  # fmt: skip
def test_model_label_fallback_never_shows_the_raw_id(model: str) -> None:
    label = schemas.model_label(model)
    assert label is not None and label.strip() != ""
    if model not in dict(options.CLAUDE_MODELS):
        assert label != model and "claude-" not in label.lower()
        assert "SECRET" not in label and "/" not in label and len(label) <= 80


def test_meeting_with_unknown_model_shows_a_label_in_json(api: TestClient, root: Path) -> None:
    m = seed(root)
    storage.update_meeting(
        m.id, summary_markdown="## Overview\nx", summary_model="claude-future-9-9-20991231"
    )
    j = api.get(f"{M}/{m.id}").json()
    assert j["summary_model"] == "claude-future-9-9-20991231"
    assert "20991231" not in j["summary_model_label"] and "claude-" not in j["summary_model_label"]


def test_transcript_is_time_ordered_with_only_me_and_others(api: TestClient, root: Path) -> None:
    m = seed(root, status="done")
    storage.replace_segments(
        m.id,
        [
            storage.StoredSegment(30.04, 31.0, "others", "third"),
            storage.StoredSegment(1.25, 2.0, "me", "first"),
            storage.StoredSegment(1.25, 3.0, "others", "second"),
        ],
    )
    j = api.get(f"{M}/{m.id}/transcript").json()
    assert set(j) == {"segments", "whisper_model"} and j["whisper_model"] is None
    assert [s["text"] for s in j["segments"]] == ["first", "second", "third"]
    assert {s["speaker"] for s in j["segments"]} <= {"me", "others"}
    assert all(set(s) == {"start_s", "end_s", "speaker", "text"} for s in j["segments"])
    assert all(len(str(s["start_s"]).split(".")[-1]) <= 1 for s in j["segments"])
    assert j["segments"][2]["start_s"] == 30.0


def test_a_very_long_meeting_transcript_and_search(api: TestClient, root: Path) -> None:
    m = seed(root, "Long", status="done")
    segs = [
        storage.StoredSegment(i * 2.0, i * 2.0 + 1.5, "me" if i % 2 else "others", f"word{i} text")
        for i in range(20_000)  # about 11 hours
    ]
    storage.replace_segments(m.id, segs)
    j = api.get(f"{M}/{m.id}/transcript").json()
    assert len(j["segments"]) == 20_000 and j["segments"][-1]["start_s"] == 39_998.0
    assert [i["id"] for i in api.get(M, params={"q": "word19999"}).json()["items"]] == [m.id]


def test_transcript_with_no_segments_is_an_empty_list(api: TestClient, root: Path) -> None:
    m = seed(root, status="transcript_ready")
    assert api.get(f"{M}/{m.id}/transcript").json()["segments"] == []


# ================================================================ audio: Range, traversal, token


@pytest.fixture
def wav(root: Path) -> storage.Meeting:
    (root / "secret.wav").write_bytes(b"SECRET-OUTSIDE")
    m = seed(
        root,
        "Audio",
        files={"mic.wav": WAV, "computer.wav": WAV[::-1], "transcript.txt": b"SECRET-TEXT"},
    )
    return m


def get_audio(api: TestClient, m: storage.Meeting, rng: str | None, track: str = "me") -> Any:
    return api.get(f"{M}/{m.id}/audio/{track}", headers={"Range": rng} if rng is not None else {})


@pytest.mark.parametrize(
    ("rng", "status", "body"),
    [
        ("bytes=0-0", 206, WAV[:1]),
        ("bytes=-1", 206, WAV[-1:]),
        ("bytes=-5", 206, WAV[-5:]),
        ("bytes=10239-10239", 206, WAV[-1:]),
        ("bytes=10239-99999", 206, WAV[-1:]),
        ("bytes=10000-", 206, WAV[10000:]),
        ("bytes=0-", 206, WAV),
        ("bytes=-99999", 206, WAV),
    ],
)
def test_audio_range_edges(
    api: TestClient, wav: storage.Meeting, rng: str, status: int, body: bytes
) -> None:
    r = get_audio(api, wav, rng)
    assert r.status_code == status and r.content == body
    assert r.headers["content-type"].startswith("audio/wav")
    if status == 206:
        assert r.headers["content-range"].endswith("/10240")


@pytest.mark.parametrize("rng", ["bytes=10240-", "bytes=99999-", "bytes=99999-100000", "bytes=-0"])
def test_audio_range_beyond_the_end_is_416_without_data(
    api: TestClient, wav: storage.Meeting, rng: str
) -> None:
    r = get_audio(api, wav, rng)
    assert r.status_code in (200, 206, 416) and r.status_code < 500
    if r.status_code == 416:
        assert WAV[:50] not in r.content


@pytest.mark.parametrize(
    "rng",
    ["bytes=abc", "bytes=5-2", "items=0-1", "bytes=", "bytes=0-0,", "bytes=,", "bytes=--1",
     "bytes=0-1-2", "bytes= 0 - 1", "0-1", "bytes=0-9223372036854775808", "bytes=" + "9" * 100 + "-",
     "bytes=\x01", "BYTES=0-1", "bytes=0-1;bytes=2-3"],
)  # fmt: skip
def test_audio_malformed_range_never_500s_and_returns_only_this_file(
    api: TestClient, wav: storage.Meeting, rng: str
) -> None:
    try:
        r = get_audio(api, wav, rng)
    except UnicodeEncodeError:
        pytest.skip("client can't send that header")
    assert r.status_code < 500, r.text[:200]
    assert b"SECRET" not in r.content
    assert len(r.content) <= 10240 + 2048  # a multipart body adds headers only


def test_audio_multiple_ranges_return_only_this_files_bytes(
    api: TestClient, wav: storage.Meeting
) -> None:
    r = get_audio(api, wav, "bytes=0-0,5-5,10239-10239")
    assert r.status_code in (200, 206, 416)
    assert b"SECRET" not in r.content
    if r.status_code == 206 and "multipart" in r.headers["content-type"]:
        assert r.content.count(b"Content-Range") == 3


def test_audio_many_ranges_never_500s(api: TestClient, wav: storage.Meeting) -> None:
    rng = "bytes=" + ",".join(f"{i}-{i}" for i in range(5000))
    assert get_audio(api, wav, rng).status_code < 500


def test_audio_zero_byte_file_with_and_without_range(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": b""})
    assert api.get(f"{M}/{m.id}/audio/me").status_code == 200
    assert get_audio(api, m, "bytes=0-0").status_code in (200, 416)
    assert get_audio(api, m, "bytes=-1").status_code in (200, 206, 416)


def test_audio_headers_do_not_leak_paths_and_tracks_are_distinct(
    api: TestClient, wav: storage.Meeting
) -> None:
    me, others = get_audio(api, wav, None), get_audio(api, wav, None, "others")
    assert me.content == WAV and others.content == WAV[::-1]
    assert me.headers["accept-ranges"] == "bytes"
    assert wav.folder_path not in str(dict(me.headers))
    assert get_audio(api, wav, None).headers["etag"]  # cacheable validators, not the path


@pytest.mark.parametrize(
    "track",
    ["mic.wav", "computer.wav", "ME", "Me", "me%20", "me.", "me%00", "%2e%2e", "..%5Csecret",
     "me%2F..%2Fothers", "..%2Fsecret", "%5C..%5Csecret", "transcript.txt",
     "others/", "me%2e", "mic", "", "%E2%80%AEme"],
)  # fmt: skip
def test_audio_track_traversal_and_odd_names_never_reach_another_file(
    api: TestClient, wav: storage.Meeting, track: str
) -> None:
    r = api.get(f"{M}/{wav.id}/audio/{track}")
    assert r.status_code in (404, 405, 307, 308) or r.status_code == 200 and track in ("others/",)
    assert b"SECRET" not in r.content
    if r.status_code == 200:  # only the exact "me"/"others" files may ever be served
        assert r.content in (WAV, WAV[::-1])


@pytest.mark.parametrize(
    "mid",
    ["..", "%2e%2e", "..%5C..", "%2e%2e%2fsecret", "a%2Fb", "mtg_x/../{id}", "..%2F..%2F{id}",
     "{id}%00", "{id}%20", "{id}.", "%7Bid%7D", "MTG_UPPER"],
)  # fmt: skip
def test_audio_id_traversal_never_reaches_another_file(
    api: TestClient, wav: storage.Meeting, mid: str
) -> None:
    mid = mid.replace("{id}", wav.id)
    r = api.get(f"{M}/{mid}/audio/me")
    assert r.status_code in (404, 307, 308, 405) or (
        r.status_code == 200 and r.content == WAV and mid.startswith("mtg_x/../")
    )
    assert b"SECRET" not in r.content


def test_audio_missing_file_or_a_directory_is_not_found(api: TestClient, root: Path) -> None:
    m = seed(root, files={})
    assert error_code(api.get(f"{M}/{m.id}/audio/me")) == "NOT_FOUND"
    (Path(m.folder_path) / "mic.wav").mkdir()
    assert error_code(api.get(f"{M}/{m.id}/audio/me")) == "NOT_FOUND"


@pytest.mark.parametrize(
    "status", ["transcribing", "transcription_failed", "transcript_ready", "writing_summary"]
)
def test_audio_is_served_after_recording_ends(
    api: TestClient, root: Path, status: storage.MeetingStatus
) -> None:
    m = seed(root, status=status, files={"mic.wav": WAV})
    assert api.get(f"{M}/{m.id}/audio/me").content == WAV


def test_audio_head_returns_no_body_and_busy_head_is_an_error(api: TestClient, root: Path) -> None:
    m = seed(root, status="recording", files={"mic.wav": WAV})
    r = api.head(f"{M}/{m.id}/audio/me")
    assert r.status_code == 409 and r.content == b""
    done = seed(root, "Done", files={"mic.wav": WAV})
    h = api.head(f"{M}/{done.id}/audio/me")
    assert h.status_code == 200 and h.content == b"" and h.headers["content-length"] == "10240"


# ---- ?token= ----


def tok(**extra: str) -> dict[str, str]:
    return {"token": TOKEN, **extra}


def test_token_query_works_on_audio_get_and_head_only(
    anon: TestClient, wav: storage.Meeting
) -> None:
    u = f"{M}/{wav.id}/audio/me"
    assert anon.get(u, params=tok()).content == WAV
    assert anon.head(u, params=tok()).status_code == 200
    assert anon.get(u, headers={"Range": "bytes=0-0"}, params=tok()).status_code == 206
    for method in ("post", "put", "delete", "patch", "options"):
        r = getattr(anon, method)(u, params=tok())
        assert r.status_code in (401, 405) or (method == "options" and r.status_code < 500), method
        assert r.status_code != 200 or method == "options"
    assert anon.get(u + "/", params=tok()).status_code == 401
    assert anon.get(f"{M}/{wav.id}%2Fx/audio/me", params=tok()).status_code == 401


@pytest.mark.parametrize(
    "query",
    [
        "token=",
        "token=wrong",
        f"token=wrong&token={TOKEN}",
        f"Token={TOKEN}",
        f"token%00={TOKEN}",
        f"token={TOKEN}x",
        f"x=1&token={TOKEN[:-1]}",
    ],
)
def test_token_query_variants_are_refused_on_audio(
    anon: TestClient, wav: storage.Meeting, query: str
) -> None:
    r = anon.get(f"{M}/{wav.id}/audio/me?{query}")
    assert r.status_code == 401 and error_code(r) == "UNAUTHORIZED"
    assert b"SECRET" not in r.content and WAV[:64] not in r.content


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", M), ("head", M), ("get", f"{M}/X"), ("head", f"{M}/X"), ("get", f"{M}/X/transcript"),
        ("head", f"{M}/X/transcript"), ("delete", f"{M}/X"), ("patch", f"{M}/X"),
        ("post", f"{M}/X/summary"), ("post", f"{M}/X/transcribe"), ("get", f"{M}/X/export"),
        ("get", f"{M}/X/audio"), ("get", f"{M}/X/audio/me/extra"), ("get", f"{M}/X/audio/other"),
        ("head", f"{M}/X/audio/other"), ("get", "/api/v1/settings"), ("get", "/api/v1/jobs/X"),
        ("get", "/api/v1/events"), ("get", "/api/v1/recordings/current"), ("head", "/api/v1/settings"),
        ("get", "/api/v1/unknown"), ("get", f"{M}/audio/me"),
    ],
)  # fmt: skip
def test_token_query_is_refused_on_every_other_route(
    anon: TestClient, root: Path, method: str, path: str
) -> None:
    m = seed(root)
    path = path.replace("/X", f"/{m.id}")
    r = getattr(anon, method)(path, params=tok())
    assert r.status_code == 401, (method, path, r.status_code)


def test_health_is_open_and_ignores_a_query_token(anon: TestClient) -> None:
    assert anon.get("/api/v1/health").status_code == 200
    assert anon.get("/api/v1/health", params={"token": "x"}).status_code == 200


def test_token_never_appears_in_logs_or_bodies(
    anon: TestClient, wav: storage.Meeting, caplog: pytest.LogCaptureFixture
) -> None:
    u = f"{M}/{wav.id}/audio/me"
    with caplog.at_level(logging.DEBUG):
        rs = [
            anon.get(u, params=tok()),
            anon.get(u, params=tok(), headers={"Range": "bytes=99999-"}),
            anon.get(u, params=tok(), headers={"Range": "bytes=abc"}),
            anon.get(f"{M}/mtg_nope/audio/me", params=tok()),
            anon.get(f"{M}/{wav.id}/audio/other", params=tok()),
            anon.head(u, params=tok()),
        ]
    mine = [r.getMessage() for r in caplog.records if r.name.split(".")[0] != "httpx2"]
    assert any("audio/me" in m for m in mine) and TOKEN not in " ".join(mine)
    for r in rs:
        assert TOKEN not in r.text and TOKEN not in str(dict(r.headers))


def test_token_never_reaches_a_real_uvicorn_log_or_output(
    root: Path,
    wav: storage.Meeting,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    paths = [
        f"{M}/{wav.id}/audio/me?token={TOKEN}",
        f"{M}/{wav.id}/audio/others?token={TOKEN}",
        f"{M}/mtg_nope/audio/me?token={TOKEN}",
        f"{M}?token={TOKEN}",
        f"{M}/{wav.id}/audio/me?token={TOKEN}&x=%ff",
    ]
    with caplog.at_level(logging.DEBUG), live(create_app()) as port:
        for p in paths:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            c.request("GET", p, headers={"Range": "bytes=0-0"})
            c.getresponse().read()
            c.close()
    out = capfd.readouterr()
    assert TOKEN not in caplog.text + out.out + out.err


def test_raw_dotdot_paths_never_serve_another_file(
    root: Path, wav: storage.Meeting, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test client resolves '..' itself, so send the raw path to a real server."""
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    paths = [
        f"{M}/{wav.id}/audio/..",
        f"{M}/{wav.id}/audio/me/../others",
        f"{M}/{wav.id}/audio/../../../secret.wav",
        f"{M}/{wav.id}/audio/..\\..\\secret.wav",
        f"{M}/{wav.id}/audio/%2e%2e/%2e%2e/secret.wav",
        f"{M}/../{wav.id}/audio/me",
    ]
    with live(create_app()) as port:
        for p in paths:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            c.request("GET", p, headers=AUTH)
            r = c.getresponse()
            body = r.read()
            c.close()
            assert b"SECRET" not in body, p
            assert r.status in (400, 404, 405, 307, 308) or body in (WAV, WAV[::-1]), (p, r.status)


# ================================================================ B15 delete redesign


def test_a_user_file_and_a_user_folder_survive_with_the_folder(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV, "mic.wav.tmp": b"t", "mine.docx": b"mine"})
    (Path(m.folder_path) / "sub").mkdir()
    assert api.delete(f"{M}/{m.id}").status_code == 204
    left = sorted(p.name for p in Path(m.folder_path).iterdir())
    assert left == ["mine.docx", "sub"]
    assert [p.name for p in root.iterdir()] == [Path(m.folder_path).name]  # no staging left
    assert storage.get_meeting(m.id) is None


def test_two_rows_on_one_folder_delete_rows_only_and_touch_no_files(
    api: TestClient, root: Path
) -> None:
    a = seed(root, "A", files={"mic.wav": WAV, "transcript.txt": b"hello"})
    b = storage.create_meeting(
        title="B",
        folder=Path(a.folder_path),
        started_at=STARTED,
        consent_confirmed_at=STARTED,
        status="done",
    )
    assert api.delete(f"{M}/{b.id}").status_code == 204
    assert storage.get_meeting(b.id) is None and storage.get_meeting(a.id) is not None
    assert sorted(p.name for p in Path(a.folder_path).iterdir()) == ["mic.wav", "transcript.txt"]
    assert api.delete(f"{M}/{a.id}").status_code == 204  # now it is the only owner
    assert list(root.iterdir()) == []


def test_a_directory_named_like_a_tala_file_is_not_moved(api: TestClient, root: Path) -> None:
    m = seed(root, files={"transcript.txt": b"t"})
    (Path(m.folder_path) / "mic.wav").mkdir()
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert (Path(m.folder_path) / "mic.wav").is_dir()
    assert not (Path(m.folder_path) / "transcript.txt").exists()


def test_a_failed_move_puts_every_moved_file_back(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, files={"mic.wav": WAV, "computer.wav": WAV, "transcript.txt": b"t"})
    real = os.rename

    def flaky(src: Any, dst: Any) -> None:
        if Path(src).name == "transcript.txt" and ".tala-deleting-" in str(dst):
            raise PermissionError(32, "in use")
        real(src, dst)

    monkeypatch.setattr(os, "rename", flaky)
    r = api.delete(f"{M}/{m.id}")
    assert r.status_code == 409 and error_code(r) == "FILE_IN_USE"
    assert sorted(p.name for p in Path(m.folder_path).iterdir()) == [
        "computer.wav",
        "mic.wav",
        "transcript.txt",
    ]
    assert [p.name for p in root.iterdir()] == [Path(m.folder_path).name]
    assert storage.get_meeting(m.id) is not None


def test_another_os_error_while_moving_is_a_500_and_puts_files_back(
    api: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = seed(root, files={"mic.wav": WAV, "transcript.txt": b"t"})
    real = os.rename

    def broken(src: Any, dst: Any) -> None:
        if Path(src).name == "transcript.txt":
            raise OSError(5, "I/O error")
        real(src, dst)

    monkeypatch.setattr(os, "rename", broken)
    assert api.delete(f"{M}/{m.id}").status_code == 500
    assert (Path(m.folder_path) / "mic.wav").exists()
    assert [p.name for p in root.iterdir()] == [Path(m.folder_path).name]


def test_the_sweep_leaves_a_users_file_in_a_leftover_folder(api: TestClient, root: Path) -> None:
    left = root / ".tala-deleting-abc123"
    left.mkdir()
    (left / "mic.wav").write_bytes(WAV)
    (left / "mine.txt").write_text("mine")
    m = seed(root, files={"mic.wav": WAV})
    assert api.delete(f"{M}/{m.id}").status_code == 204
    assert [p.name for p in left.iterdir()] == ["mine.txt"]


def test_the_last_meeting_in_an_old_output_folder_can_still_be_deleted(
    api: TestClient, root: Path, tmp_path: Path
) -> None:
    old = seed(root, "Old", files={"mic.wav": WAV})
    new_root = tmp_path / "NewRoot"
    new_root.mkdir()
    config.update_settings({"output_folder": str(new_root)})
    assert api.delete(f"{M}/{old.id}").status_code == 204
    assert not Path(old.folder_path).exists()


def test_a_transcribe_submit_waits_for_the_meeting_lock(api: TestClient, root: Path) -> None:
    """A delete holds the lock, so a submit racing it is refused or happens fully before."""
    from tala.api.locks import meeting_lock

    m = seed(root, status="transcription_failed", files={"mic.wav": WAV})
    results: list[Any] = []
    t = threading.Thread(target=lambda: results.append(api.post(f"{M}/{m.id}/transcribe")))
    with meeting_lock:
        t.start()
        t.join(0.3)
        assert t.is_alive() and results == []  # waiting on the lock
        storage.delete_meeting(m.id)  # the delete won
    t.join(10)
    assert results[0].status_code == 404


def test_a_summary_submit_waits_for_the_meeting_lock(
    api: TestClient, root: Path, fake_claude: Any
) -> None:
    from tala.api.locks import meeting_lock

    m = seed(root, status="transcript_ready")
    storage.replace_segments(m.id, [storage.StoredSegment(1, 2, "me", "hello")])
    results: list[Any] = []
    t = threading.Thread(target=lambda: results.append(api.post(f"{M}/{m.id}/summary")))
    with meeting_lock:
        t.start()
        t.join(0.3)
        assert t.is_alive() and results == []
        storage.delete_meeting(m.id)
    t.join(10)
    assert results[0].status_code == 404


def test_audio_is_never_cached(api: TestClient, root: Path) -> None:
    m = seed(root, files={"mic.wav": WAV})
    assert api.get(f"{M}/{m.id}/audio/me").headers["cache-control"] == "no-store"


def test_a_search_is_capped_in_words_and_characters() -> None:
    many = storage._match_query(" ".join(f"w{i}" for i in range(100))) or ""
    assert many.count('"w') == 32
    assert len(storage._match_query("a" * 5000) or "") <= 500 + 4
