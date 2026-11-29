import re
import sqlite3
from pathlib import Path

import pytest

from tala import storage
from tala.storage import StoredSegment as Seg
from tests.helpers import NOW, make, run_threads

# ---- safe_name / folders ----


def test_safe_name_illegal_characters() -> None:
    assert storage.safe_name('a/b\\c|d<e>f:g"h?i*j\x01k') == "a-b-c-defghijk"


@pytest.mark.parametrize("name", ["CON", "con", "Prn", "AUX", "NUL", "COM1", "lpt9", "CON.txt"])
def test_safe_name_reserved(name: str) -> None:
    assert storage.safe_name(name) == f"_{name}"


def test_safe_name_not_reserved() -> None:
    assert storage.safe_name("CONSENT") == "CONSENT"
    assert storage.safe_name("COM10") == "COM10"


def test_safe_name_trailing_dots_and_spaces() -> None:
    assert storage.safe_name("Plan v2. . ") == "Plan v2"
    assert storage.safe_name("  hi  ") == "hi"
    assert storage.safe_name("x" * 59 + " tail") == "x" * 59  # cap leaves a trailing space


def test_safe_name_cap_and_empty() -> None:
    assert len(storage.safe_name("a" * 100)) == 60
    for empty in ("", "   ", "...", "?*"):
        assert storage.safe_name(empty) == "Meeting"


def test_new_meeting_folder_duplicate(tmp_path: Path) -> None:
    a = storage.new_meeting_folder(tmp_path, "Sync", NOW)
    b = storage.new_meeting_folder(tmp_path, "Sync", NOW)
    c = storage.new_meeting_folder(tmp_path, "Sync", NOW)
    assert a.name == "2026-11-24 1000 Sync"
    assert b.name == "2026-11-24 1000 Sync (2)"
    assert c.name == "2026-11-24 1000 Sync (3)"
    assert a.is_dir() and b.is_dir()


# ---- database ----


def test_fts5_available() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")


def test_schema_wal_and_version() -> None:
    make()
    conn = sqlite3.connect(storage.db_path())
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA user_version").fetchone()[0] == storage.SCHEMA_VERSION


def test_newer_schema_refused() -> None:
    path = storage.db_path()
    path.parent.mkdir(parents=True)
    sqlite3.connect(path).execute("PRAGMA user_version=99").connection.close()
    with pytest.raises(RuntimeError, match="newer Tala"):
        make()


def test_create_get_update_roundtrip() -> None:
    m = make("  ", attendees="Maria, Ken\nPriya", notes="n")
    assert m.title == "Meeting" and m.status == "recording" and m.attendee_count == 3
    assert not m.has_summary and m.error is None
    err = {"code": "CLAUDE_TIMEOUT", "message": "m", "at": "t", "details": {"timeout_s": 180}}
    u = storage.update_meeting(m.id, status="summary_failed", error=err, duration_s=60)
    assert u is not None and u.error == err and u.duration_s == 60
    cleared = storage.update_meeting(m.id, error=None)
    assert cleared is not None and cleared.error is None
    assert storage.update_meeting("mtg_nope", title="x") is None
    with pytest.raises(ValueError):
        storage.update_meeting(m.id, seq=5)
    with pytest.raises(ValueError, match="status"):
        storage.update_meeting(m.id, status="bogus")
    with pytest.raises(ValueError, match="status"):
        make(status="bogus")  # type: ignore[arg-type]


def test_meeting_id_is_mtg_plus_uuid4_hex() -> None:
    m = make()
    assert re.fullmatch(r"mtg_[0-9a-f]{32}", m.id)
    assert m.id[4 + 12] == "4"  # uuid4 version nibble (uuid4().hex = 32 hex chars)


def test_list_rows_carry_only_list_fields() -> None:
    m = make(attendees="A, B", notes="long notes")
    storage.update_meeting(m.id, summary_markdown="## Overview", duration_s=90)
    (row,) = storage.list_meetings()
    assert row == storage.MeetingListRow(m.id, m.title, m.started_at, 90, 2, "recording", True)
    assert not hasattr(row, "notes") and not hasattr(row, "summary_markdown")
    storage.update_meeting(m.id, summary_markdown="")
    assert storage.list_meetings()[0].has_summary is False


def test_utc_now_iso_format() -> None:
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", storage.utc_now_iso())


def test_list_newest_first_and_status_filter() -> None:
    old = make("old", started_at="2026-11-01T10:00:00Z")
    new = make("new", started_at="2026-11-24T10:00:00Z", status="done")
    assert [m.id for m in storage.list_meetings()] == [new.id, old.id]
    assert [m.id for m in storage.list_meetings(status="done")] == [new.id]


def test_tracks_and_segments_order() -> None:
    m = make()
    storage.upsert_track(m.id, "others", file="computer.wav", device_name="Speakers")
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.upsert_track(m.id, "me", state="done", percent=100, words=5, talk_s=1.5)
    t = storage.get_tracks(m.id)
    assert [x.track for x in t] == ["me", "others"]
    assert t[0].state == "done" and t[0].file == "mic.wav" and t[0].talk_s == 1.5
    storage.replace_segments(m.id, [Seg(5, 6, "others", "b"), Seg(1, 2, "me", "a")])
    assert [s.text for s in storage.get_segments(m.id)] == ["a", "b"]
    storage.replace_segments(m.id, [Seg(1, 2, "me", "only")])
    assert [s.text for s in storage.get_segments(m.id)] == ["only"]
    with pytest.raises(KeyError):
        storage.replace_segments("mtg_nope", [])


# ---- search ----


def test_search_each_of_five_fields() -> None:
    m = make("Budgetreview", attendees="Zanzibar", notes="Quokka")
    storage.update_meeting(m.id, summary_markdown="## Overview\nMarmalade shipped")
    storage.replace_segments(m.id, [Seg(0, 1, "me", "We discussed pelicans")])
    other = make("Unrelated")
    for word in ("budgetreview", "zanzibar", "quokka", "marmalade", "pelicans"):
        assert [x.id for x in storage.list_meetings(q=word)] == [m.id], word
    assert other.id not in [x.id for x in storage.list_meetings(q="pelicans")]


def test_search_all_words_prefix_and_syntax_is_inert() -> None:
    m = make("Roadmap planning")
    make("Roadmap other")
    assert [x.id for x in storage.list_meetings(q="roadmap plan")] == [
        m.id
    ]  # last word is a prefix
    assert [x.id for x in storage.list_meetings(q="roadmap  ")] != []
    for q in ('"', "a OR b", "title:x", "(", "*", "NEAR(", "-x", "it's"):
        storage.list_meetings(q=q)  # never raises
    assert len(storage.list_meetings(q="   ")) == 2  # blank q = no filter


def test_search_follows_edits() -> None:
    m = make("Alpha")
    storage.update_meeting(m.id, title="Bravo")
    assert storage.list_meetings(q="alpha") == []
    assert [x.id for x in storage.list_meetings(q="bravo")] == [m.id]
    storage.replace_segments(m.id, [Seg(0, 1, "me", "hello")])
    storage.replace_segments(m.id, [Seg(0, 1, "me", "goodbye")])
    assert storage.list_meetings(q="hello") == []
    assert len(storage.list_meetings(q="goodbye")) == 1


def test_delete_removes_rows_and_search_entry() -> None:
    m = make("Gone soon")
    keep = make("Stays")
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.replace_segments(m.id, [Seg(0, 1, "me", "zebra")])
    assert storage.delete_meeting(m.id) is True
    assert storage.delete_meeting(m.id) is False
    assert storage.get_meeting(m.id) is None
    assert storage.get_tracks(m.id) == [] and storage.get_segments(m.id) == []
    assert storage.list_meetings(q="zebra") == [] and storage.list_meetings(q="gone") == []
    assert [x.id for x in storage.list_meetings()] == [keep.id]
    conn = sqlite3.connect(storage.db_path())
    assert conn.execute("SELECT count(*) FROM meetings_fts").fetchone()[0] == 1


def test_rollback_on_error() -> None:
    m = make()
    with pytest.raises(sqlite3.IntegrityError):
        storage.upsert_track(m.id, "bogus", file="x")
    storage.upsert_track(m.id, "me", file="mic.wav")
    assert len(storage.get_tracks(m.id)) == 1


# ---- threads ----


def test_concurrent_writers_from_threads() -> None:
    m = make()

    def work(i: int) -> None:
        for j in range(10):
            storage.update_meeting(m.id, notes=f"{i}-{j}")
            storage.list_meetings(q="weekly")
            make(f"t{i}-{j}")

    assert run_threads([lambda i=i: work(i) for i in range(4)]) == []
    assert len(storage.list_meetings()) == 41


def test_safe_name_strips_delete_and_bidi_controls() -> None:
    assert storage.safe_name("a\x7fb") == "ab"
    assert storage.safe_name("invoice‮gpj.exe‏⁦") == "invoicegpj.exe"
