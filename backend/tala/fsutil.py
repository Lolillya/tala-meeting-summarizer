"""Small file helpers shared by modules."""

import os
import time
from collections.abc import Callable
from pathlib import Path

# Antivirus, indexers and OneDrive can hold a file open for a moment on Windows.
RETRIES = 5
RETRY_DELAY = 0.05  # seconds; tests set it to 0


def retry_on_permission_error[T](fn: Callable[[], T]) -> T:
    """Run `fn`, retrying a few times on PermissionError (a file held open by another program)."""
    for attempt in range(RETRIES):
        try:
            return fn()
        except PermissionError:
            if attempt == RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY)
    raise AssertionError("unreachable")


def write_text_atomic(path: Path, text: str) -> None:
    """UTF-8 with LF newlines: write a temp file next to `path`, then replace it."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)  # never write through a link someone planted here
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        retry_on_permission_error(lambda: os.replace(tmp, path))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write a temp file next to `path`, then replace it."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)  # never write through a link someone planted here
    try:
        tmp.write_bytes(data)
        retry_on_permission_error(lambda: os.replace(tmp, path))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
