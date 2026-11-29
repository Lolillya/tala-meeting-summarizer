"""SQLite storage, meeting folders and search (contract v1.0 section 3, architecture section 3).

Threading: every call opens its own short-lived connection and closes it, so worker threads (B9
jobs) and FastAPI's threadpool never share a connection (no `check_same_thread` games). WAL lets
readers run during a write; `timeout=30` is SQLite's busy timeout; writes start with
`BEGIN IMMEDIATE`, so two writers queue instead of deadlocking on a read-to-write upgrade.
Every connection checks the schema version (`_ensure`) and creates or upgrades it, so callers need
no init step.
"""

import contextlib
import datetime as dt
import json
import re
import sqlite3
import threading
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypedDict, cast, get_args

from tala import config

DB_NAME = "tala.db"
BUSY_TIMEOUT_S = 30
DEFAULT_TITLE = "Meeting"
MAX_NAME_LEN = 60
MAX_FOLDER_TRIES = 1000
# Windows can't create files or folders with these names (with or without an extension).
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{c}" for c in "123456789¹²³"),
    *(f"LPT{c}" for c in "123456789¹²³"),
}

MeetingStatus = Literal[
    "recording",
    "stopping",
    "transcribing",
    "transcription_failed",
    "transcript_ready",
    "writing_summary",
    "summary_failed",
    "done",
]
Speaker = Literal["me", "others"]
TrackState = Literal["pending", "running", "done", "failed", "silent"]
_STATUSES = get_args(MeetingStatus)
_TRACK_STATES = get_args(TrackState)


class MeetingError(TypedDict):
    code: str
    message: str
    at: str
    details: dict[str, Any]


V1_SQL = """
CREATE TABLE meetings (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    attendees TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    duration_s INTEGER,
    consent_confirmed_at TEXT NOT NULL,
    status TEXT NOT NULL,
    error_json TEXT,
    folder_path TEXT NOT NULL,
    transcript_whisper_model TEXT,
    summary_markdown TEXT,
    summary_model TEXT,
    summary_written_at TEXT,
    actions_missing_owner_or_due INTEGER
);
CREATE INDEX meetings_started ON meetings (started_at DESC);
CREATE TABLE tracks (
    meeting_id TEXT NOT NULL REFERENCES meetings (id) ON DELETE CASCADE,
    track TEXT NOT NULL CHECK (track IN ('me', 'others')),
    file TEXT NOT NULL,
    device_name TEXT,
    state TEXT NOT NULL DEFAULT 'pending',
    percent INTEGER NOT NULL DEFAULT 0,
    words INTEGER,
    talk_s REAL,
    whisper_model TEXT,
    language TEXT,
    PRIMARY KEY (meeting_id, track)
);
-- Whisper's raw output per track (before echo removal), so Try again can skip a done track.
CREATE TABLE track_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT NOT NULL REFERENCES meetings (id) ON DELETE CASCADE,
    track TEXT NOT NULL CHECK (track IN ('me', 'others')),
    start_s REAL NOT NULL,
    end_s REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX track_segments_track ON track_segments (meeting_id, track, start_s);
CREATE TABLE segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT NOT NULL REFERENCES meetings (id) ON DELETE CASCADE,
    track TEXT NOT NULL CHECK (track IN ('me', 'others')),
    start_s REAL NOT NULL,
    end_s REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX segments_meeting ON segments (meeting_id, start_s);
-- rowid = meetings.seq, which never changes (unlike an implicit rowid, it survives VACUUM).
CREATE VIRTUAL TABLE meetings_fts USING fts5 (
    title, attendees, notes, summary, transcript, tokenize = 'unicode61 remove_diacritics 2'
);
"""
# Index n upgrades user_version n to n+1. The schema is unreleased, so V1 is still edited in place.
_MIGRATIONS = [V1_SQL]
SCHEMA_VERSION = len(_MIGRATIONS)

# Columns update_meeting may set. `error` (a dict or None) is stored as error_json. started_at,
# consent_confirmed_at and folder_path are set once at create (the folder is never renamed).
_UPDATABLE = {
    "title", "attendees", "notes", "ended_at", "duration_s", "status", "error",
    "transcript_whisper_model", "summary_markdown", "summary_model", "summary_written_at",
    "actions_missing_owner_or_due",
}  # fmt: skip
_FTS_COLUMNS = {"title", "attendees", "notes", "summary_markdown"}
_TIMESTAMP_COLUMNS = ("ended_at", "summary_written_at")
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

_init_lock = threading.Lock()


def utc_now_iso() -> str:
    """Now in the one stored format: UTC, whole seconds, "Z"."""
    return dt.datetime.now(dt.UTC).strftime(_TIMESTAMP_FORMAT)


def _check_timestamp(name: str, value: object) -> None:
    ok = isinstance(value, str) and _TIMESTAMP_RE.fullmatch(value) is not None
    if ok:
        try:
            dt.datetime.strptime(cast(str, value), _TIMESTAMP_FORMAT)  # noqa: DTZ007
        except ValueError:
            ok = False
    if not ok:
        raise ValueError(f"{name} must look like 2026-11-24T10:00:00Z (UTC, whole seconds).")


def _check_text(name: str, value: object) -> None:
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"{name} has a character that can't be saved.") from None


def _check_status(status: object) -> None:
    if status not in _STATUSES:
        raise ValueError(f"status must be one of: {', '.join(_STATUSES)}.")


def _count_attendees(attendees: str) -> int:
    """Names in `attendees`, split on commas and new lines (contract MeetingListItem)."""
    return len([n for n in re.split(r"[,\n]", attendees) if n.strip()])


@dataclass(frozen=True)
class Meeting:
    id: str
    title: str
    attendees: str
    notes: str
    started_at: str
    ended_at: str | None
    duration_s: int | None
    consent_confirmed_at: str
    status: MeetingStatus
    error: MeetingError | None
    folder_path: str
    transcript_whisper_model: str | None
    summary_markdown: str | None
    summary_model: str | None
    summary_written_at: str | None
    actions_missing_owner_or_due: int | None

    @property
    def has_summary(self) -> bool:
        return bool(self.summary_markdown)

    @property
    def attendee_count(self) -> int:
        return _count_attendees(self.attendees)


@dataclass(frozen=True)
class MeetingListRow:
    """What a list needs (contract MeetingListItem), without the summary or notes bodies."""

    id: str
    title: str
    started_at: str
    duration_s: int | None
    attendee_count: int
    status: MeetingStatus
    has_summary: bool


@dataclass(frozen=True)
class TrackRow:
    track: Speaker
    file: str
    device_name: str | None
    state: TrackState
    percent: int
    words: int | None
    talk_s: float | None
    whisper_model: str | None  # set by save_track_segments
    language: str | None


@dataclass(frozen=True)
class StoredSegment:
    start_s: float
    end_s: float
    speaker: str  # "me" or "others"
    text: str


@dataclass(frozen=True)
class RawSegment:
    """One Whisper segment of one track, before echo removal."""

    start_s: float
    end_s: float
    text: str


# ---------- names and folders (prototype safe_name / new_meeting_folder) ----------


def safe_name(text: str, fallback: str = DEFAULT_TITLE) -> str:
    text = re.sub(r"[/\\|]", "-", text)
    text = re.sub(r'[<>:"?*\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]', "", text)
    # Windows drops trailing dots and spaces, so strip them (after the cap too).
    text = text.strip(" .")[:MAX_NAME_LEN].strip(" .") or fallback
    if text.split(".")[0].rstrip().upper() in _RESERVED:
        text = f"_{text}"[:MAX_NAME_LEN].strip(" .")
    return text


def new_meeting_folder(root: Path, title: str, now: dt.datetime | None = None) -> Path:
    """Create `<root>/<YYYY-MM-DD HHMM> <safe title>`, adding " (2)", " (3)"... if it exists.

    `root` must already exist (no parents are created): FileNotFoundError if it is gone, and
    OSError if it is a file or the folder can't be made.
    """
    if root.exists() and not root.is_dir():
        raise NotADirectoryError(f"{root} is a file, not a folder.")
    stamp = (now or dt.datetime.now()).strftime("%Y-%m-%d %H%M")
    base = root / f"{stamp} {safe_name(title)}"
    folder = base
    for n in range(2, MAX_FOLDER_TRIES + 2):
        try:
            folder.mkdir()  # exist_ok=False makes the "taken" check atomic
            return folder
        except FileExistsError:
            if not (folder.exists() or folder.is_symlink()):
                raise  # not "name taken": a parent of root is a file
            folder = base.with_name(f"{base.name} ({n})")
    raise FileExistsError(f"No free folder name near {base} after {MAX_FOLDER_TRIES} tries.")


# ---------- connections ----------


def db_path() -> Path:
    return config.data_dir() / DB_NAME


def _version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _too_new(version: int) -> RuntimeError:
    return RuntimeError(f"tala.db is from a newer Tala (schema {version}).")


def _ensure(conn: sqlite3.Connection) -> None:
    """Bring this connection's database file up to date. Runs for every connection, so a tala.db
    deleted while the app runs is simply created again."""
    version = _version(conn)  # fast path: no write lock, so readers never wait on a writer
    if version > SCHEMA_VERSION:
        raise _too_new(version)
    if version == SCHEMA_VERSION:
        return
    with _init_lock:
        if version == 0:
            conn.execute("PRAGMA journal_mode=WAL")  # persistent, so set once per file
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = _version(conn)  # another thread or process may have migrated meanwhile
            if version > SCHEMA_VERSION:
                raise _too_new(version)
            for n in range(version, SCHEMA_VERSION):
                for stmt in _MIGRATIONS[n].split(";\n"):
                    if stmt.strip():
                        conn.execute(stmt)
                conn.execute(f"PRAGMA user_version={n + 1}")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        _ensure(conn)
        conn.execute("PRAGMA foreign_keys=ON")  # per connection
        conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL
        conn.execute("PRAGMA secure_delete=ON")  # deleted meetings are zeroed, not just unlinked
    except BaseException:
        conn.close()
        raise
    return conn


def can_write(timeout_s: float) -> bool:
    """True when the database's write lock is free (or frees within `timeout_s`). Takes it and
    gives it back at once. Doesn't touch the global busy timeout."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=timeout_s, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


@contextlib.contextmanager
def _read() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def _write() -> Iterator[sqlite3.Connection]:
    with _read() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            # SQLite may already have rolled back (disk full): don't let that hide the real error.
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


# ---------- search index ----------


def _reindex(conn: sqlite3.Connection, seq: int) -> None:
    row = conn.execute(
        "SELECT id, title, attendees, notes, summary_markdown FROM meetings WHERE seq=?", (seq,)
    ).fetchone()
    conn.execute("DELETE FROM meetings_fts WHERE rowid=?", (seq,))
    if row is None:
        return
    transcript = " ".join(
        r[0]
        for r in conn.execute(
            "SELECT text FROM segments WHERE meeting_id=? ORDER BY start_s, id", (row["id"],)
        )
    )
    conn.execute(
        "INSERT INTO meetings_fts (rowid, title, attendees, notes, summary, transcript) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            seq,
            row["title"],
            row["attendees"],
            row["notes"],
            row["summary_markdown"] or "",
            transcript,
        ),
    )


_QUERY_WORDS = 32
_QUERY_CHARS = 500


def _match_query(q: str) -> str | None:
    """Plain words: each must match, the last as a prefix. FTS syntax in `q` has no effect."""
    q = q.encode("utf-8", "ignore").decode("utf-8").replace("\x00", "")  # no lone surrogates, NUL
    words = [w.replace('"', '""') for w in q[:_QUERY_CHARS].split() if w.strip('"')][:_QUERY_WORDS]
    if not words:
        return None
    return " ".join(f'"{w}"' for w in words) + "*"


# ---------- meetings ----------


def _meeting(row: sqlite3.Row) -> Meeting:
    d = dict(row)
    d.pop("seq")
    raw = d.pop("error_json")
    return Meeting(error=cast(MeetingError, json.loads(raw)) if raw else None, **d)


def create_meeting(
    *,
    title: str,
    folder: Path,
    started_at: str,
    consent_confirmed_at: str,
    status: MeetingStatus = "recording",
    attendees: str = "",
    notes: str = "",
) -> Meeting:
    """Raises ValueError for a bad status, timestamp or unsaveable character."""
    _check_status(status)
    _check_timestamp("started_at", started_at)
    _check_timestamp("consent_confirmed_at", consent_confirmed_at)
    for name, value in (("title", title), ("attendees", attendees), ("notes", notes)):
        _check_text(name, value)
    meeting_id = f"mtg_{uuid.uuid4().hex}"
    with _write() as conn:
        cur = conn.execute(
            "INSERT INTO meetings (id, title, attendees, notes, started_at, consent_confirmed_at,"
            " status, folder_path) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                meeting_id,
                title.strip() or DEFAULT_TITLE,
                attendees,
                notes,
                started_at,
                consent_confirmed_at,
                status,
                str(folder),
            ),
        )
        _reindex(conn, cur.lastrowid or 0)
    meeting = get_meeting(meeting_id)
    assert meeting is not None
    return meeting


def get_meeting(meeting_id: str) -> Meeting | None:
    with _read() as conn:
        row = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    return _meeting(row) if row else None


def list_meetings(q: str | None = None, status: str | None = None) -> list[MeetingListRow]:
    """Newest first. `q` searches title, attendees, notes, summary and transcript."""
    sql = (
        "SELECT id, title, attendees, started_at, duration_s, status,"
        " COALESCE(summary_markdown, '') != '' AS has_summary FROM meetings WHERE 1=1"
    )
    args: list[str] = []
    if q and (match := _match_query(q)):
        sql += " AND seq IN (SELECT rowid FROM meetings_fts WHERE meetings_fts MATCH ?)"
        args.append(match)
    if status:
        sql += " AND status=?"
        args.append(status)
    with _read() as conn:
        rows = conn.execute(sql + " ORDER BY started_at DESC, seq DESC", args).fetchall()
    return [
        MeetingListRow(
            r["id"],
            r["title"],
            r["started_at"],
            r["duration_s"],
            _count_attendees(r["attendees"]),
            r["status"],
            bool(r["has_summary"]),
        )
        for r in rows
    ]


def folder_paths(exclude_id: str | None = None) -> list[str]:
    """Every stored `folder_path`, except one meeting's (B15's delete check)."""
    with _read() as conn:
        rows = conn.execute("SELECT folder_path FROM meetings WHERE id IS NOT ?", (exclude_id,))
        return [r[0] for r in rows]


def update_meeting(meeting_id: str, **changes: Any) -> Meeting | None:
    """Set the named columns (see `_UPDATABLE`); `error=None` clears it. None if no such meeting.

    Raises ValueError for an unknown or fixed column, a bad status or timestamp, or an
    unsaveable character.
    """
    unknown = set(changes) - _UPDATABLE
    if unknown:
        raise ValueError(f"Can't update: {', '.join(sorted(unknown))}")
    if "status" in changes:
        _check_status(changes["status"])
    for name in _TIMESTAMP_COLUMNS:
        if changes.get(name) is not None:
            _check_timestamp(name, changes[name])
    for name, value in changes.items():
        _check_text(name, value)
    if "title" in changes:
        changes["title"] = str(changes["title"]).strip() or DEFAULT_TITLE
    reindex = bool(_FTS_COLUMNS & changes.keys())
    if "error" in changes:
        err = changes.pop("error")
        changes["error_json"] = json.dumps(err) if err is not None else None
    if changes:
        with _write() as conn:
            cols = ", ".join(f"{c}=?" for c in changes)
            cur = conn.execute(
                f"UPDATE meetings SET {cols} WHERE id=?",  # noqa: S608 (column names are whitelisted)
                [*changes.values(), meeting_id],
            )
            if cur.rowcount and reindex:
                seq = conn.execute("SELECT seq FROM meetings WHERE id=?", (meeting_id,)).fetchone()[
                    0
                ]
                _reindex(conn, seq)
    return get_meeting(meeting_id)


def delete_meeting(meeting_id: str) -> bool:
    """Remove the meeting's rows (tracks and segments cascade) and search entry. Files: B15.

    Deleted text is overwritten in tala.db (secure_delete), the search index is merged, and the
    WAL is emptied, so none of it stays readable in the database files.
    """
    with _write() as conn:
        row = conn.execute("SELECT seq FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM meetings_fts WHERE rowid=?", (row["seq"],))
        conn.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
        conn.execute("INSERT INTO meetings_fts(meetings_fts) VALUES('optimize')")
    with _read() as conn:
        conn.execute("PRAGMA busy_timeout=2000")  # best effort: a busy reader can keep some WAL
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return True


# ---------- tracks and transcript ----------


def upsert_track(meeting_id: str, track: str, **fields: Any) -> None:
    """Insert the track (`file` required the first time) or update the given fields.

    KeyError if the meeting doesn't exist, or the track doesn't and `file` isn't given.
    """
    allowed = {"file", "device_name", "state", "percent", "words", "talk_s"}
    if set(fields) - allowed:
        raise ValueError(f"Can't update: {', '.join(sorted(set(fields) - allowed))}")
    if "state" in fields and fields["state"] not in _TRACK_STATES:
        raise ValueError(f"state must be one of: {', '.join(_TRACK_STATES)}.")
    for name, value in fields.items():
        _check_text(name, value)
    with _write() as conn:
        if conn.execute("SELECT 1 FROM meetings WHERE id=?", (meeting_id,)).fetchone() is None:
            raise KeyError(meeting_id)
        exists = conn.execute(
            "SELECT 1 FROM tracks WHERE meeting_id=? AND track=?", (meeting_id, track)
        ).fetchone()
        if exists is None:
            if "file" not in fields:
                raise KeyError(f"{meeting_id}/{track}: a new track needs `file`")
            conn.execute(
                "INSERT INTO tracks (meeting_id, track, file) VALUES (?, ?, ?)",
                (meeting_id, track, fields["file"]),
            )
        if fields:
            cols = ", ".join(f"{c}=?" for c in fields)
            conn.execute(
                f"UPDATE tracks SET {cols} WHERE meeting_id=? AND track=?",  # noqa: S608
                [*fields.values(), meeting_id, track],
            )


def get_tracks(meeting_id: str) -> list[TrackRow]:
    """`me` first, then `others`."""
    with _read() as conn:
        rows = conn.execute(
            "SELECT track, file, device_name, state, percent, words, talk_s, whisper_model,"
            " language FROM tracks WHERE meeting_id=? ORDER BY track = 'others', track",
            (meeting_id,),
        ).fetchall()
    return [TrackRow(**dict(r)) for r in rows]


def save_track_segments(
    meeting_id: str,
    track: str,
    segments: Iterable[RawSegment],
    whisper_model: str,
    language: str | None,
) -> None:
    """Keep one track's raw Whisper segments (replacing earlier ones) with the model and language
    that made them. KeyError if the track row doesn't exist."""
    _check_text("whisper_model", whisper_model)
    _check_text("language", language)
    with _write() as conn:
        if (
            conn.execute(
                "SELECT 1 FROM tracks WHERE meeting_id=? AND track=?", (meeting_id, track)
            ).fetchone()
            is None
        ):
            raise KeyError(f"{meeting_id}/{track}")
        rows = []
        for s in segments:
            _check_text("text", s.text)
            rows.append((meeting_id, track, s.start_s, s.end_s, s.text))
        conn.execute(
            "DELETE FROM track_segments WHERE meeting_id=? AND track=?", (meeting_id, track)
        )
        conn.executemany(
            "INSERT INTO track_segments (meeting_id, track, start_s, end_s, text)"
            " VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "UPDATE tracks SET whisper_model=?, language=? WHERE meeting_id=? AND track=?",
            (whisper_model, language, meeting_id, track),
        )


def get_track_segments(meeting_id: str, track: str) -> list[RawSegment]:
    """In time order."""
    with _read() as conn:
        rows = conn.execute(
            "SELECT start_s, end_s, text FROM track_segments WHERE meeting_id=? AND track=?"
            " ORDER BY start_s, id",
            (meeting_id, track),
        ).fetchall()
    return [RawSegment(r["start_s"], r["end_s"], r["text"]) for r in rows]


def replace_segments(meeting_id: str, segments: Iterable[StoredSegment]) -> None:
    """Save the merged transcript (replacing any earlier one) and refresh the search entry."""
    with _write() as conn:
        row = conn.execute("SELECT seq FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if row is None:
            raise KeyError(meeting_id)
        rows = []
        for s in segments:
            _check_text("text", s.text)
            rows.append((meeting_id, s.speaker, s.start_s, s.end_s, s.text))
        conn.execute("DELETE FROM segments WHERE meeting_id=?", (meeting_id,))
        conn.executemany(
            "INSERT INTO segments (meeting_id, track, start_s, end_s, text) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        _reindex(conn, row["seq"])


def get_segments(meeting_id: str) -> list[StoredSegment]:
    """In time order."""
    with _read() as conn:
        rows = conn.execute(
            "SELECT start_s, end_s, track, text FROM segments WHERE meeting_id=?"
            " ORDER BY start_s, id",
            (meeting_id,),
        ).fetchall()
    return [StoredSegment(r["start_s"], r["end_s"], r["track"], r["text"]) for r in rows]
