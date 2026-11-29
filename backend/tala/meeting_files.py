"""Which files and folders in the output folder are Tala's own, and how to remove them safely.
Shared by the meeting routes (delete) and start-up recovery, so neither imports the other."""

import logging
import os
import re
import stat
from pathlib import Path

from tala import config

log = logging.getLogger(__name__)

# Files Tala lists in a meeting's Files section, in this order.
SHOWN_FILES = (
    "mic.wav",
    "computer.wav",
    "transcript.txt",
    "summary.md",
    "summary.docx",
    "summary.txt",
)
# Everything Tala writes into a meeting folder, with the temp names of its atomic writes.
# Delete removes only these; anything else in the folder is the user's and stays.
_BASE = (*SHOWN_FILES, "mic.capture.wav", "computer.capture.wav")
OURS = (*_BASE, *(n + ".tmp" for n in _BASE))
STAGE_PREFIX = ".tala-deleting-"
_FOLDER_NAME = re.compile(r"\d{4}-\d{2}-\d{2} \d{4} ")  # new_meeting_folder's "<date time> <title>"


def _plain_file(st: os.stat_result) -> bool:
    """A regular file that is not a link or other reparse point."""
    return stat.S_ISREG(st.st_mode) and not getattr(st, "st_reparse_tag", 0)


def _identity(path: str | Path) -> tuple[int, int] | str | None:
    """Who a folder is, whatever path names it: (device, inode), or the resolved path when the
    file system gives no inode. None when it doesn't exist."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    if st.st_ino == 0:
        return os.path.normcase(os.path.realpath(path))
    return (st.st_dev, st.st_ino)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def is_tala_folder(folder: Path) -> bool:
    """True for a plain folder Tala made: not a link, directly under an output folder (current
    or past), and named like Tala's folders. The path comes from the database, so it is never
    trusted."""
    try:
        roots = {_identity(r) for r in config.allowed_roots(config.load_settings())}
        return (
            not _is_link(folder)
            and folder.is_dir()
            and _identity(folder.parent) in roots - {None}
            and _FOLDER_NAME.match(folder.name) is not None
        )
    except (OSError, ValueError):
        return False


def rmdir(path: Path) -> None:
    try:
        os.rmdir(path)
    except OSError:
        pass


def _unlink(p: Path) -> None:
    """Delete one file, also a read-only one. Failures are logged by type only."""
    try:
        try:
            p.unlink()
        except PermissionError:
            os.chmod(p, stat.S_IWRITE)
            p.unlink()
    except OSError as e:
        log.warning("couldn't remove a file of Tala's own: %s", type(e).__name__)


def sweep_staging(parent: Path) -> None:
    """Finish earlier deletes that left a staging folder: only Tala-named plain files go."""
    try:
        for left in [p for p in parent.iterdir() if p.name.startswith(STAGE_PREFIX)]:
            if _is_link(left) or not left.is_dir():
                continue
            for p in left.iterdir():
                if p.name in OURS and _plain_file(os.lstat(p)):
                    _unlink(p)
            rmdir(left)  # only when empty
    except OSError:
        return
