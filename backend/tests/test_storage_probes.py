"""QA probes for tala.storage (B3): edge cases, races, Windows names, privacy of deleted data."""

import json
import sqlite3
from pathlib import Path

import pytest

from tala import storage
from tala.storage import RawSegment
from tala.storage import StoredSegment as Seg
from tests.helpers import NOW, STARTED, ids, make, raw, run_threads

# ---------- safe_name: Windows edge cases ----------


@pytest.mark.parametrize(
    "title",
    ["con", "Com1.txt", "LPT3.log", "nul .txt", "con.", "con:", "c?on", "AuX  ", "Prn.tar.gz"],
)
def test_reserved_names_are_prefixed(title: str) -> None:
    assert storage.safe_name(title).startswith("_")


@pytest.mark.parametrize("title", [".", "..", "...", ". . .", " . ", "\t\n", "<>:", "?"])
def test_only_junk_becomes_default(title: str) -> None:
    assert storage.safe_name(title) == "Meeting"


@pytest.mark.parametrize("title", ["a. ", "a .", "a. . .", "end?. "])
def test_never_ends_with_dot_or_space(title: str) -> None:
    assert not storage.safe_name(title).endswith((".", " "))


def test_non_ascii_and_emoji_titles_survive(tmp_path: Path) -> None:
    for title in ("Réunion équipe", "会議メモ", "Бюджет Q4", "Planning 🎉🚀", "naïve café"):
        assert storage.safe_name(title) == title
        assert storage.new_meeting_folder(tmp_path, title, NOW).is_dir()


def test_emoji_cap_counts_characters_not_utf16_units() -> None:
    # 60 emoji = 120 UTF-16 units: still under NTFS's 255-unit name limit.
    assert storage.safe_name("🎉" * 100) == "🎉" * 60


def test_special_title_from_the_task_makes_a_folder(tmp_path: Path) -> None:
    folder = storage.new_meeting_folder(tmp_path, "Q3 / Q4: what? *all* the things", NOW)
    assert folder.is_dir() and folder.parent == tmp_path
    assert not set('/\\:?*"<>|') & set(folder.name)


def test_title_with_path_traversal_stays_inside_root(tmp_path: Path) -> None:
    (tmp_path / "root").mkdir()
    folder = storage.new_meeting_folder(tmp_path / "root", "../../evil", NOW)
    assert folder.parent == tmp_path / "root"
    assert folder.name == "2026-11-24 1000 -..-evil"  # slashes became "-": one segment, no escape


def test_reserved_name_respects_the_cap() -> None:
    name = storage.safe_name("CON." + "a" * 100)
    assert name.startswith("_CON.") and len(name) == storage.MAX_NAME_LEN


@pytest.mark.parametrize("title", ["COM\u00b9", "LPT\u00b2.txt", "com\u00b3"])
def test_superscript_reserved_names(title: str) -> None:
    assert storage.safe_name(title).startswith("_")


def test_long_root_terminates_with_a_folder_or_oserror(tmp_path: Path) -> None:
    """Near MAX_PATH the result depends on LongPathsEnabled; it must end, not loop."""
    root = tmp_path
    for _ in range(3):
        root = root / ("d" * 70)
    try:
        folder = storage.new_meeting_folder(root, "x" * 100, NOW)
    except OSError:
        return  # callers (B11) must turn this into a plain "can't create folder" message
    assert folder.is_dir()


# ---------- folders: races and bad roots ----------


def test_concurrent_same_title_same_minute_gets_unique_folders(tmp_path: Path) -> None:
    n = 8
    out: list[Path] = []

    def go() -> None:
        out.append(storage.new_meeting_folder(tmp_path, "Sync", NOW))

    assert run_threads([go] * n) == []
    assert {p.name for p in out} == {"2026-11-24 1000 Sync"} | {
        f"2026-11-24 1000 Sync ({i})" for i in range(2, n + 1)
    }


def test_existing_file_with_the_folder_name_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "2026-11-24 1000 Sync").write_text("not a folder")
    assert storage.new_meeting_folder(tmp_path, "Sync", NOW).name.endswith("Sync (2)")


def test_case_insensitive_clash_gets_a_suffix(tmp_path: Path) -> None:
    (tmp_path / "2026-11-24 1000 sync").mkdir()
    assert storage.new_meeting_folder(tmp_path, "SYNC", NOW).name.endswith("(2)")


def _count_mkdirs(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    real, calls = Path.mkdir, []

    def counting(self: Path, *a: object, **kw: object) -> None:
        calls.append(self)
        if len(calls) > 2000:
            raise RuntimeError("infinite loop")
        real(self, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "mkdir", counting)
    return calls


def test_root_that_is_a_file_raises_without_looping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "Meeting Notes"
    root.write_text("a file, not a folder")
    calls = _count_mkdirs(monkeypatch)
    with pytest.raises(NotADirectoryError):
        storage.new_meeting_folder(root, "Sync", NOW)
    assert calls == []


def test_parent_that_is_a_file_raises_without_looping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "docs").write_text("a file")
    calls = _count_mkdirs(monkeypatch)
    with pytest.raises(OSError):  # noqa: PT011
        storage.new_meeting_folder(tmp_path / "docs" / "Meeting Notes", "Sync", NOW)
    assert len(calls) < 10


def test_folder_search_gives_up_after_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(storage, "MAX_FOLDER_TRIES", 3)
    for _ in range(3):
        storage.new_meeting_folder(tmp_path, "Sync", NOW)
    with pytest.raises(FileExistsError, match="No free folder"):
        storage.new_meeting_folder(tmp_path, "Sync", NOW)


# ---------- database location and settings ----------


def test_database_in_path_with_spaces_and_non_ascii(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TALA_DATA_DIR", str(tmp_path / "Tala données 会議 ☕ dir"))
    m = make("Café ☕")
    assert storage.db_path().is_file()
    assert [x.id for x in storage.list_meetings(q="cafe")] == [m.id]


def test_connection_pragmas() -> None:
    make()
    with storage._read() as c:
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert c.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert c.execute("PRAGMA busy_timeout").fetchone()[0] == storage.BUSY_TIMEOUT_S * 1000


def test_first_use_from_many_threads_creates_one_schema() -> None:
    n = 8
    assert run_threads([lambda i=i: make(f"t{i}") for i in range(n)]) == []
    assert len(storage.list_meetings()) == n


def test_reader_is_not_blocked_by_a_writer_and_writer_fails_fast_when_locked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = make()
    monkeypatch.setattr(storage, "BUSY_TIMEOUT_S", 0.2)
    holder = sqlite3.connect(storage.db_path(), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        assert ids() == [m.id]  # WAL: readers go on
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            storage.update_meeting(m.id, notes="blocked")
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert storage.update_meeting(m.id, notes="ok") is not None  # lock released: recovers


def test_heavy_concurrent_writers_and_readers() -> None:
    m = make()
    segs = [Seg(i, i + 1, "me" if i % 2 else "others", f"word{i} common") for i in range(200)]

    def writer(i: int) -> None:
        for j in range(5):
            storage.replace_segments(m.id, segs)
            storage.upsert_track(m.id, "me", file="mic.wav", percent=j)
            storage.update_meeting(m.id, summary_markdown=f"s{i}{j}")

    def reader() -> None:
        for _ in range(20):
            storage.list_meetings(q="common")
            storage.get_segments(m.id)

    targets = [lambda i=i: writer(i) for i in range(4)] + [reader] * 4
    assert run_threads(targets) == []
    assert len(storage.get_segments(m.id)) == 200
    assert ids("common") == [m.id]


def test_database_deleted_while_running_recovers() -> None:
    make()
    for suffix in ("", "-wal", "-shm"):
        Path(str(storage.db_path()) + suffix).unlink(missing_ok=True)
    assert storage.list_meetings() == []
    assert make("again").title == "again"


# ---------- search ----------


def test_search_diacritics_both_ways() -> None:
    m = make("Café résumé")
    assert ids("cafe") == [m.id] and ids("RESUME") == [m.id]
    assert ids("café") == [m.id] and ids("résumé") == [m.id]


def test_search_non_latin_case_and_prefix() -> None:
    m = make("Бюджет на квартал")
    assert ids("бюджет") == [m.id] and ids("БЮДЖ") == [m.id]


def test_search_cjk_word_start() -> None:
    m = make("会議メモ")
    assert ids("会議") == [m.id]


def test_search_cjk_inside_a_run_is_a_known_limit() -> None:
    # Decision: keep unicode61. It treats a run of CJK characters as one token, so only the start
    # of a run matches; a word in the middle is not found.
    m = make("项目会议纪要")
    assert ids("项目") == [m.id]
    assert ids("会议") == []


@pytest.mark.parametrize(
    ("text", "q"),
    [
        ("We don't know", "don't"),
        ("We don\u2019t know", "don't"),  # typographic apostrophe in the text
        ("A follow-up call", "follow-up"),
        ("A follow up call", "follow-up"),
        ("Release 2.4 notes", "2.4"),
        ("Ping maria@example.com", "maria@example.com"),
        ('She said "ship it" twice', '"ship it"'),
        ("Plan, then ship", "plan,"),
        ("O'Brien & Sons", "o'brien"),
    ],
)
def test_search_punctuation_in_text_and_query(text: str, q: str) -> None:
    m = make("x", notes=text)
    make("other")
    assert ids(q) == [m.id]


@pytest.mark.parametrize(
    "q",
    ['"', '""', "'", "*", "**", "?", "-", "--", "()", "a AND", "OR b", "NOT", "NEAR(a b)", "a:b",
     "title:x", "^x", "x*y", "\\", "%", "_", "\u200b", ";--", "'; DROP TABLE meetings;--"],
)  # fmt: skip
def test_search_hostile_queries_never_raise_and_keep_the_data(q: str) -> None:
    m = make("Roadmap")
    storage.list_meetings(q=q)
    assert storage.get_meeting(m.id) is not None


@pytest.mark.parametrize("q", ["\x00", "a\x00b", "\ud83c\udf89", "road\ud800map"])
def test_search_q_with_nul_or_surrogate_does_not_raise(q: str) -> None:
    m = make("Roadmap")
    storage.list_meetings(q=q)
    assert ids("road\x00map") == [m.id]  # NUL is dropped, so the rest still searches


def test_search_star_only_matches_nothing_not_everything() -> None:
    make("Roadmap")
    # documents current behaviour: punctuation-only q is a filter that matches nothing
    assert ids("*") == []


def test_search_very_long_queries() -> None:
    m = make("Roadmap")
    assert ids("roadmap " * 3) == [m.id]
    assert ids(" ".join(["alpha"] * 5000)) == []  # many terms
    assert ids("a" * 1_000_000) == []  # one huge word


def test_search_combined_with_status_filter() -> None:
    a = make("Plan alpha", status="done")
    make("Plan beta", status="recording")
    assert ids("plan", status="done") == [a.id]
    assert ids("plan", status="failed") == []
    assert ids(status="x' OR '1'='1") == []


def test_search_after_summary_cleared_and_title_blanked() -> None:
    m = make("Alpha")
    storage.update_meeting(m.id, summary_markdown="Marmalade")
    assert ids("marmalade") == [m.id]
    storage.update_meeting(m.id, summary_markdown=None)
    assert ids("marmalade") == []
    storage.update_meeting(m.id, title="   ")
    assert ids("meeting") == [m.id] and ids("alpha") == []


def test_deleted_meeting_seq_is_not_reused_by_search_index() -> None:
    old = make("Oldword")
    storage.delete_meeting(old.id)
    new = make("Newword")
    assert ids("oldword") == [] and ids("newword") == [new.id]


def test_search_transcript_with_many_segments_in_time_order() -> None:
    m = make()
    storage.replace_segments(
        m.id, [Seg(float(i), i + 0.5, "me", f"token{i}") for i in range(20000)]
    )
    assert ids("token19999") == [m.id] and ids("token1999") == [m.id]
    assert len(storage.get_segments(m.id)) == 20000


def test_segments_with_equal_start_keep_insertion_order() -> None:
    m = make()
    storage.replace_segments(m.id, [Seg(1, 2, "me", "first"), Seg(1, 2, "others", "second")])
    assert [s.text for s in storage.get_segments(m.id)] == ["first", "second"]


def test_segment_text_with_unicode_roundtrips() -> None:
    m = make()
    text = "caf\u00e9 \U0001f389 \u4f1a\u8b70 line\nbreak"
    storage.replace_segments(m.id, [Seg(0, 1, "me", text)])
    assert storage.get_segments(m.id)[0].text == text


# ---------- index consistency ----------


def _fts_in_sync() -> None:
    assert (
        raw("SELECT count(*) FROM meetings_fts")[0][0] == raw("SELECT count(*) FROM meetings")[0][0]
    )
    assert raw("SELECT rowid FROM meetings_fts ORDER BY 1") == raw(
        "SELECT seq FROM meetings ORDER BY 1"
    )
    raw("INSERT INTO meetings_fts(meetings_fts) VALUES('integrity-check')")  # raises if corrupt


def test_fts_stays_in_sync_through_a_mixed_workload() -> None:
    a, b, c = make("A one"), make("B two"), make("C three")
    storage.replace_segments(a.id, [Seg(0, 1, "me", "apple")])
    storage.update_meeting(b.id, notes="banana", summary_markdown="cherry")
    storage.replace_segments(a.id, [Seg(0, 1, "me", "avocado")])
    storage.delete_meeting(c.id)
    d = make("D four")
    storage.update_meeting(d.id, title="D five")
    _fts_in_sync()
    assert ids("apple") == [] and ids("avocado") == [a.id] and ids("cherry") == [b.id]


def test_failed_replace_segments_keeps_old_transcript_and_index() -> None:
    m = make()
    storage.replace_segments(m.id, [Seg(0, 1, "me", "keepme")])
    with pytest.raises(sqlite3.IntegrityError):
        storage.replace_segments(m.id, [Seg(0, 1, "me", "newtext"), Seg(1, 2, "bogus", "bad")])
    assert [s.text for s in storage.get_segments(m.id)] == ["keepme"]
    assert ids("keepme") == [m.id] and ids("newtext") == []
    _fts_in_sync()


def test_replace_segments_generator_failing_midway_rolls_back() -> None:
    m = make()
    storage.replace_segments(m.id, [Seg(0, 1, "me", "keepme")])

    def boom():  # noqa: ANN202
        yield Seg(0, 1, "me", "partial")
        raise MemoryError("whisper out of memory")

    with pytest.raises(MemoryError):
        storage.replace_segments(m.id, boom())
    assert [s.text for s in storage.get_segments(m.id)] == ["keepme"]
    assert ids("partial") == []


def test_failed_update_leaves_row_and_index_unchanged() -> None:
    m = make("Original")
    with pytest.raises(ValueError, match="status"):
        storage.update_meeting(m.id, notes="changed", status=None)
    got = storage.get_meeting(m.id)
    assert got is not None and got.notes == "" and got.status == "recording"
    assert ids("changed") == []
    _fts_in_sync()


def test_failed_create_leaves_no_row_or_index_entry() -> None:
    with pytest.raises(ValueError, match="started_at"):
        storage.create_meeting(
            title="x",
            folder=Path("C:/x"),
            started_at=None,  # type: ignore[arg-type]
            consent_confirmed_at=STARTED,
        )
    assert storage.list_meetings() == []
    _fts_in_sync()


def test_update_empty_changes_and_unknown_meeting() -> None:
    m = make()
    assert storage.update_meeting(m.id) == m
    assert storage.update_meeting("mtg_000000000000", notes="x") is None
    assert raw("SELECT count(*) FROM meetings_fts")[0][0] == 1


# ---------- delete and cascade ----------


def test_delete_cascades_to_tracks_and_segments_only_for_that_meeting() -> None:
    a, b = make("A"), make("B")
    for m in (a, b):
        storage.upsert_track(m.id, "me", file="mic.wav")
        storage.upsert_track(m.id, "others", file="computer.wav")
        storage.replace_segments(m.id, [Seg(0, 1, "me", "x"), Seg(1, 2, "others", "y")])
    assert storage.delete_meeting(a.id) is True
    assert raw("SELECT count(*) FROM tracks WHERE meeting_id=?", a.id)[0][0] == 0
    assert raw("SELECT count(*) FROM segments WHERE meeting_id=?", a.id)[0][0] == 0
    assert raw("SELECT count(*) FROM tracks WHERE meeting_id=?", b.id)[0][0] == 2
    assert raw("SELECT count(*) FROM segments WHERE meeting_id=?", b.id)[0][0] == 2
    _fts_in_sync()


@pytest.mark.parametrize("bad_id", ["", "mtg_nope", "' OR 1=1 --", "mtg_\u4f1a"])
def test_delete_and_get_unknown_id(bad_id: str) -> None:
    keep = make()
    assert storage.delete_meeting(bad_id) is False
    assert storage.get_meeting(bad_id) is None
    assert storage.get_tracks(bad_id) == [] and storage.get_segments(bad_id) == []
    assert ids() == [keep.id]


def test_orphan_rows_are_refused() -> None:
    with pytest.raises(KeyError):
        storage.upsert_track("mtg_nope", "me", file="mic.wav")
    assert raw("SELECT count(*) FROM tracks")[0][0] == 0
    with pytest.raises(sqlite3.IntegrityError), storage._write() as conn:  # FK is on too
        conn.execute("INSERT INTO tracks (meeting_id, track, file) VALUES ('nope', 'me', 'x')")


def test_new_track_without_file_is_a_key_error_and_known_track_needs_none() -> None:
    m = make()
    with pytest.raises(KeyError):
        storage.upsert_track(m.id, "me", state="running")
    assert storage.get_tracks(m.id) == []
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.upsert_track(m.id, "me", state="running")
    with pytest.raises(ValueError, match="state"):
        storage.upsert_track(m.id, "me", state="bogus")


def test_track_upsert_keeps_file_and_updates_fields() -> None:
    m = make()
    storage.upsert_track(m.id, "me", file="mic.wav", device_name="USB mic")
    storage.upsert_track(m.id, "me", state="failed", percent=40)
    storage.upsert_track(m.id, "me")  # no-op
    (t,) = storage.get_tracks(m.id)
    assert (t.file, t.device_name, t.state, t.percent) == ("mic.wav", "USB mic", "failed", 40)
    with pytest.raises(ValueError):
        storage.upsert_track(m.id, "me", bogus="x")


# ---------- error JSON, strings and timestamps ----------


def test_error_json_roundtrip_with_non_ascii_and_nesting() -> None:
    m = make()
    err = {
        "code": "WHISPER_OUT_OF_MEMORY",
        "message": "Tala ran out of memory (café \U0001f389 \u4f1a\u8b70).",
        "at": "2026-11-28T07:01:02Z",
        "details": {"track": "others", "percent": 61, "nested": [1, 2.5, None, True, "ü"]},
    }
    storage.update_meeting(m.id, status="transcription_failed", error=err)
    got = storage.get_meeting(m.id)
    assert got is not None and got.error == err
    assert json.loads(raw("SELECT error_json FROM meetings")[0][0]) == err


def test_error_that_is_not_json_is_refused_before_any_write() -> None:
    m = make()
    with pytest.raises(TypeError):
        storage.update_meeting(m.id, notes="changed", error={"details": {"p": Path("x")}})
    got = storage.get_meeting(m.id)
    assert got is not None and got.notes == "" and got.error is None


def test_title_attendees_and_notes_roundtrip_exactly() -> None:
    notes = "line1\r\nline2\t\u00e9 \U0001f389 ' \" ; --"
    m = make("Q3 / Q4: what? *all*", attendees="Zoë, \u4f1a\u8b70\nÓscar", notes=notes)
    got = storage.get_meeting(m.id)
    assert got is not None
    assert (
        got.title == "Q3 / Q4: what? *all*"
    )  # the title keeps its characters; only the folder is cleaned
    assert got.notes == notes and got.attendee_count == 3


def test_folder_path_roundtrips_with_non_ascii() -> None:
    folder = Path("C:/Users/Zoë/Documents/Meeting Notes/2026-11-24 1000 会議 \U0001f389")
    m = make(folder=folder)
    assert Path(m.folder_path) == folder


@pytest.mark.parametrize("column", ["folder_path", "consent_confirmed_at", "started_at"])
def test_fixed_columns_cannot_be_updated(column: str) -> None:
    m = make()
    with pytest.raises(ValueError, match=column):
        storage.update_meeting(m.id, **{column: "C:/y"})
    assert storage.get_meeting(m.id) == m


def test_consent_is_required_and_must_be_a_timestamp() -> None:
    with pytest.raises(TypeError):
        storage.create_meeting(title="x", folder=Path("C:/x"), started_at=STARTED)  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="consent_confirmed_at"):
        make(consent_confirmed_at=None)
    assert storage.list_meetings() == []
    assert raw("SELECT count(*) FROM meetings WHERE consent_confirmed_at IS NULL")[0][0] == 0


@pytest.mark.parametrize("field", ["title", "attendees", "notes"])
def test_lone_surrogate_in_text_is_a_value_error(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        make(**{field: "bad \ud800 text"})
    m = make()
    with pytest.raises(ValueError, match=field):
        storage.update_meeting(m.id, **{field: "bad \ud800 text"})
    with pytest.raises(ValueError, match="text"):
        storage.replace_segments(m.id, [Seg(0, 1, "me", "bad \ud800")])
    assert storage.list_meetings() and len(storage.list_meetings()) == 1


def test_started_at_is_stored_verbatim_and_z_times_sort_chronologically() -> None:
    a = make("a", started_at="2026-11-24T09:59:59Z")
    b = make("b", started_at="2026-11-24T10:00:00Z")
    c = make("c", started_at="2026-12-01T00:00:00Z")
    assert ids() == [c.id, b.id, a.id]
    assert storage.get_meeting(a.id).started_at == "2026-11-24T09:59:59Z"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "bad",
    ["2026-11-24T10:00:00.500Z", "2026-11-24T10:00:00+00:00", "2026-11-24 10:00:00Z",
     "2026-11-24T10:00:00", "2026-13-24T10:00:00Z", "2026-11-24T25:00:00Z", "", None, 5],
)  # fmt: skip
def test_timestamps_must_be_whole_second_utc(bad: object) -> None:
    with pytest.raises(ValueError, match="started_at"):
        make(started_at=bad)
    m = make()
    for name in ("ended_at", "summary_written_at"):
        if bad is not None:
            with pytest.raises(ValueError, match=name):
                storage.update_meeting(m.id, **{name: bad})
    assert len(storage.list_meetings()) == 1


def test_clearing_optional_timestamps_is_allowed() -> None:
    m = make()
    storage.update_meeting(m.id, ended_at=storage.utc_now_iso(), summary_written_at=STARTED)
    got = storage.update_meeting(m.id, ended_at=None, summary_written_at=None)
    assert got is not None and got.ended_at is None and got.summary_written_at is None


def test_utc_now_iso_is_accepted_by_validation() -> None:
    m = make(started_at=storage.utc_now_iso(), consent_confirmed_at=storage.utc_now_iso())
    assert m.started_at.endswith("Z")


# ---------- B3 review fixes ----------


def _db_bytes() -> bytes:
    """tala.db plus its WAL, as raw bytes."""
    out = b""
    for suffix in ("", "-wal"):
        p = Path(f"{storage.db_path()}{suffix}")
        out += p.read_bytes() if p.exists() else b""
    return out


def test_deleted_meeting_leaves_no_readable_bytes_in_the_database_files() -> None:
    word = "zyxquuxmarker"
    m = make(f"{word} title", notes=f"{word} notes")
    storage.upsert_track(m.id, "me", file="mic.wav")
    segs = [Seg(float(i), i + 0.5, "me", f"{word} line {i}") for i in range(300)]
    storage.replace_segments(m.id, segs)
    storage.save_track_segments(
        m.id, "me", [RawSegment(0, 1, f"{word} raw")], whisper_model="small", language="en"
    )
    storage.update_meeting(m.id, summary_markdown=f"## Overview\n{word} summary")
    assert word.encode() in _db_bytes()  # sanity: the word really was in the files
    assert storage.delete_meeting(m.id) is True
    assert _db_bytes().lower().count(word.encode()) == 0


def test_write_error_is_not_hidden_by_a_failing_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If SQLite already rolled back (disk full), the caller must see the original error."""

    class Boom(sqlite3.OperationalError):
        pass

    real_connect = sqlite3.connect

    class Conn(sqlite3.Connection):
        def execute(self, sql: str, *a: object) -> sqlite3.Cursor:  # type: ignore[override]
            if sql.startswith("UPDATE meetings"):
                self.execute("ROLLBACK")  # what SQLite does itself on "database or disk is full"
                raise Boom("database or disk is full")
            if sql == "ROLLBACK" and not self.in_transaction:
                raise sqlite3.OperationalError("cannot rollback - no transaction is active")
            return super().execute(sql, *a)  # type: ignore[arg-type]

    monkeypatch.setattr(
        storage.sqlite3, "connect", lambda *a, **kw: real_connect(*a, factory=Conn, **kw)
    )
    m = make()
    with pytest.raises(Boom, match="disk is full"):
        storage.update_meeting(m.id, notes="x")


def test_track_segments_roundtrip_replace_and_cascade() -> None:
    a, b = make("A"), make("B")
    for m in (a, b):
        storage.upsert_track(m.id, "me", file="mic.wav")
        storage.upsert_track(m.id, "others", file="computer.wav")
    storage.save_track_segments(
        a.id, "me", [RawSegment(5, 6, "later"), RawSegment(1, 2, "first")], "small", "en"
    )
    storage.save_track_segments(a.id, "others", [RawSegment(0, 1, "other side")], "base", None)
    storage.save_track_segments(b.id, "me", [RawSegment(0, 1, "bee")], "small", "fr")
    assert [s.text for s in storage.get_track_segments(a.id, "me")] == ["first", "later"]
    assert storage.get_track_segments(a.id, "others") == [RawSegment(0, 1, "other side")]
    me, others = storage.get_tracks(a.id)
    assert (me.whisper_model, me.language) == ("small", "en")
    assert (others.whisper_model, others.language) == ("base", None)
    storage.save_track_segments(a.id, "me", [RawSegment(0, 1, "redo")], "base", "en")  # replaces
    assert [s.text for s in storage.get_track_segments(a.id, "me")] == ["redo"]
    assert storage.get_tracks(a.id)[0].whisper_model == "base"
    storage.delete_meeting(a.id)
    assert raw("SELECT meeting_id FROM track_segments") == [(b.id,)]
    assert storage.get_track_segments(a.id, "me") == []


def test_save_track_segments_needs_an_existing_track_and_rolls_back() -> None:
    m = make()
    with pytest.raises(KeyError):
        storage.save_track_segments(m.id, "me", [RawSegment(0, 1, "x")], "small", "en")
    with pytest.raises(KeyError):
        storage.save_track_segments("mtg_nope", "me", [], "small", "en")
    storage.upsert_track(m.id, "me", file="mic.wav")
    storage.save_track_segments(m.id, "me", [RawSegment(0, 1, "keep")], "small", "en")

    def boom():  # noqa: ANN202
        yield RawSegment(0, 1, "partial")
        raise MemoryError("out of memory")

    with pytest.raises(MemoryError):
        storage.save_track_segments(m.id, "me", boom(), "base", "de")
    assert [s.text for s in storage.get_track_segments(m.id, "me")] == ["keep"]
    assert storage.get_tracks(m.id)[0].whisper_model == "small"


def test_fts_is_reindexed_only_for_searchable_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    m = make()
    calls: list[int] = []
    real = storage._reindex
    monkeypatch.setattr(storage, "_reindex", lambda conn, seq: (calls.append(seq), real(conn, seq)))
    storage.update_meeting(m.id, status="transcribing", duration_s=5, ended_at=STARTED)
    assert calls == []
    for col in ("title", "attendees", "notes", "summary_markdown"):
        storage.update_meeting(m.id, **{col: "changed"})
    assert len(calls) == 4


def test_status_literals_match_the_contract() -> None:
    assert set(storage._STATUSES) == {
        "recording", "stopping", "transcribing", "transcription_failed",
        "transcript_ready", "writing_summary", "summary_failed", "done",
    }  # fmt: skip


def test_schema_has_the_renamed_column_and_new_table() -> None:
    make()
    cols = {r[1] for r in raw("PRAGMA table_info(meetings)")}
    assert "transcript_whisper_model" in cols and "whisper_model" not in cols
    assert {r[1] for r in raw("PRAGMA table_info(tracks)")} >= {"whisper_model", "language"}
    assert raw("SELECT count(*) FROM track_segments") == [(0,)]


def test_a_missing_root_is_not_created(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        storage.new_meeting_folder(tmp_path / "gone" / "Meeting Notes", "Sync", NOW)
    assert not (tmp_path / "gone").exists()
