"""Meetings (contract section 4): list, get, edit details, delete, transcript.
The audio route has its own router (`routes_audio`), because only it takes `?token=`.
POST .../transcribe and .../summary live in `routes_transcribe` and `routes_summary`.
"""

import logging
import os
import re
import stat
import uuid
from pathlib import Path

from fastapi import APIRouter, Request, Response

from tala import config, storage
from tala.api import schemas
from tala.api.errors import ApiError, not_found
from tala.api.locks import meeting_lock
from tala.fsutil import retry_on_permission_error
from tala.storage import MeetingStatus

log = logging.getLogger(__name__)
router = APIRouter()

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
_STAGE_PREFIX = ".tala-deleting-"
_FOLDER_NAME = re.compile(r"\d{4}-\d{2}-\d{2} \d{4} ")  # new_meeting_folder's "<date time> <title>"
_TRANSCRIPT_STATES = ("transcript_ready", "writing_summary", "summary_failed", "done")


def busy() -> ApiError:
    return ApiError(
        "MEETING_BUSY",
        "Tala is still working on this meeting. Wait for it to finish, then try again.",
        409,
    )


def load(meeting_id: str) -> storage.Meeting:
    meeting = storage.get_meeting(meeting_id)
    if meeting is None:
        raise not_found("that meeting")
    return meeting


def recording_now(request: Request, meeting: storage.Meeting) -> bool:
    live = request.app.state.recorder.current()
    return meeting.status == "recording" or (live is not None and live.meeting_id == meeting.id)


def _plain_file(st: os.stat_result) -> bool:
    """A regular file that is not a link or other reparse point."""
    return stat.S_ISREG(st.st_mode) and not getattr(st, "st_reparse_tag", 0)


def folder_files(folder: str) -> dict[str, int]:
    """The shown files that exist in the folder right now (regular files only), with sizes."""
    found: dict[str, int] = {}
    for name in SHOWN_FILES:
        try:
            st = os.lstat(Path(folder) / name)
        except OSError:
            continue
        if _plain_file(st):
            found[name] = st.st_size
    return found


def build(request: Request, meeting: storage.Meeting) -> schemas.Meeting:
    job = request.app.state.jobs.active_job_for(meeting.id)
    return schemas.meeting_view(
        meeting,
        storage.get_tracks(meeting.id),
        folder_files(meeting.folder_path),
        job.id if job else None,
    )


@router.get("/meetings")
def list_meetings(q: str | None = None, status: MeetingStatus | None = None) -> schemas.MeetingList:
    """`q`: each word must match, the last as a prefix; search syntax in it has no effect."""
    rows = storage.list_meetings(q=q, status=status)
    return schemas.MeetingList(items=[schemas.list_item(r) for r in rows])


@router.get("/meetings/{meeting_id}", responses={404: {"description": "NOT_FOUND"}})
def get_meeting(meeting_id: str, request: Request) -> schemas.Meeting:
    return build(request, load(meeting_id))


@router.patch("/meetings/{meeting_id}", responses={404: {"description": "NOT_FOUND"}})
def edit_meeting(meeting_id: str, body: schemas.MeetingPatch, request: Request) -> schemas.Meeting:
    """Allowed in every status (live notes while recording). The folder is never renamed."""
    load(meeting_id)
    changes = body.model_dump(exclude_unset=True)
    meeting = (
        storage.update_meeting(meeting_id, **changes)
        if changes
        else storage.get_meeting(meeting_id)
    )
    if meeting is None:  # deleted meanwhile
        raise not_found("that meeting")
    if changes:
        request.app.state.hub.publish(
            "meeting.updated", {"meeting_id": meeting_id, "status": meeting.status}
        )
    return build(request, meeting)


@router.get(
    "/meetings/{meeting_id}/transcript",
    responses={404: {"description": "NOT_FOUND"}, 409: {"description": "INVALID_STATE"}},
)
def get_transcript(meeting_id: str) -> schemas.Transcript:
    meeting = load(meeting_id)
    if meeting.status not in _TRANSCRIPT_STATES:
        raise ApiError(
            "INVALID_STATE",
            "The transcript isn't ready yet.",
            409,
            {"status": meeting.status},
        )
    return schemas.transcript_view(
        storage.get_segments(meeting_id), meeting.transcript_whisper_model
    )


# ---------- delete ----------


def _in_use() -> ApiError:
    return ApiError(
        "FILE_IN_USE",
        "Another program is using a file from this meeting, so Tala couldn't delete it. "
        "Close the program or stop the audio, then try again. Nothing was removed.",
        409,
    )


def _not_ours(meeting: storage.Meeting) -> ApiError:
    log.warning("refusing to delete a folder that isn't one of Tala's (meeting %s)", meeting.id)
    return ApiError(
        "INVALID_STATE",
        "Tala can't confirm this folder is its own, so it removed nothing.",
        409,
        {"status": meeting.status},
    )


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
    trusted. (B17 start-up recovery uses this too.)"""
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


def _verified(folder: Path, meeting: storage.Meeting) -> None:
    """Refuse unless `folder` passes `is_tala_folder`."""
    if not is_tala_folder(folder):
        raise _not_ours(meeting)


def _rmdir(path: Path) -> None:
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
        log.warning("couldn't remove a staged file: %s", type(e).__name__)


def _purge(staged: Path) -> None:
    try:
        for p in staged.iterdir():
            _unlink(p)
    except OSError as e:
        log.warning("couldn't list a staged folder: %s", type(e).__name__)
    _rmdir(staged)


def sweep_staging(parent: Path) -> None:
    """Finish earlier deletes that left a staging folder: only Tala-named plain files go."""
    try:
        for left in [p for p in parent.iterdir() if p.name.startswith(_STAGE_PREFIX)]:
            if _is_link(left) or not left.is_dir():
                continue
            for p in left.iterdir():
                if p.name in OURS and _plain_file(os.lstat(p)):
                    _unlink(p)
            _rmdir(left)  # only when empty
    except OSError:
        return


def _stage(folder: Path, staged: Path) -> list[str]:
    """Move each of Tala's regular files out of `folder` into `staged`. On any failure, move
    them back and raise: nothing is removed."""
    moved: list[str] = []
    try:
        for name in OURS:
            src = folder / name
            try:
                if not _plain_file(os.lstat(src)):
                    continue
                retry_on_permission_error(lambda s=src, n=name: os.rename(s, staged / n))
            except FileNotFoundError:
                continue
            moved.append(name)
    except OSError as e:
        _restore(folder, staged, moved)
        if isinstance(e, PermissionError):
            raise _in_use() from None
        raise
    return moved


def _restore(folder: Path, staged: Path, moved: list[str]) -> None:
    for name in reversed(moved):
        try:
            os.rename(staged / name, folder / name)
        except OSError:
            log.error("couldn't put a meeting file back after a failed delete")
    _rmdir(staged)


def _delete_with_files(folder: Path, meeting_id: str) -> None:
    sweep_staging(folder.parent)
    staged = folder.parent / f"{_STAGE_PREFIX}{uuid.uuid4().hex[:12]}"
    staged.mkdir()
    moved = _stage(folder, staged)
    try:
        storage.delete_meeting(meeting_id)
    except BaseException:
        _restore(folder, staged, moved)
        raise
    _purge(staged)
    _rmdir(folder)  # succeeds only when nothing of the user's is left in it


@router.delete(
    "/meetings/{meeting_id}",
    status_code=204,
    responses={
        404: {"description": "NOT_FOUND"},
        409: {"description": "MEETING_BUSY, FILE_IN_USE or INVALID_STATE (folder not Tala's)"},
    },
)
def delete_meeting(meeting_id: str, request: Request) -> Response:
    """Busy means: recording now (live, or a `recording` row) or a queued or running job. A
    stopping, transcribing or writing_summary row with neither is stale and can be deleted.

    Only Tala's own files are removed; files the user added stay, and so does the folder. Order:
    move Tala's files into a hidden staging folder (fails when Windows holds one, and then
    nothing changed), delete the rows and search entry, then delete the staged files. A folder
    another row also points at is left alone: only this meeting's rows go."""
    with meeting_lock:  # one delete at a time, and no transcribe or summary submit in between
        meeting = load(meeting_id)
        if recording_now(request, meeting) or request.app.state.jobs.active_job_for(meeting_id):
            raise busy()
        folder = Path(meeting.folder_path)
        me = _identity(folder)
        if me is None:  # the folder is already gone
            storage.delete_meeting(meeting_id)
        elif any(_identity(p) == me for p in storage.folder_paths(meeting_id)):
            log.warning("meeting %s shares its folder with another: rows only", meeting_id)
            storage.delete_meeting(meeting_id)
        else:
            _verified(folder, meeting)
            _delete_with_files(folder, meeting_id)
    request.app.state.hub.publish("meeting.deleted", {"meeting_id": meeting_id})
    return Response(status_code=204)
