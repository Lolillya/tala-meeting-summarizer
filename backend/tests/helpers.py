"""Shared helpers for the storage tests."""

import datetime as dt
import sqlite3
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from tala import storage

NOW = dt.datetime(2026, 11, 24, 10, 0)
STARTED = "2026-11-24T10:00:00Z"


def make(title: str = "Weekly sync", **kw: object) -> storage.Meeting:
    kw.setdefault("folder", Path("C:/x"))
    kw.setdefault("started_at", STARTED)
    kw.setdefault("consent_confirmed_at", STARTED)
    return storage.create_meeting(title=title, **kw)  # type: ignore[arg-type]


def ids(q: str | None = None, status: str | None = None) -> list[str]:
    return [m.id for m in storage.list_meetings(q=q, status=status)]


def raw(sql: str, *args: object) -> list[tuple]:
    conn = sqlite3.connect(storage.db_path())
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def run_threads(targets: Sequence[Callable[[], object]]) -> list[BaseException]:
    """Run each target in its own thread, all released together. Returns the errors they raised."""
    barrier = threading.Barrier(len(targets), timeout=10)
    errors: list[BaseException] = []

    def go(target: Callable[[], object]) -> None:
        try:
            barrier.wait()
            target()
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=go, args=(t,)) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads), "a thread is stuck"
    return errors
