"""Meetings (contract section 4): list, get, edit details, delete, transcript.
The audio route has its own router (`routes_audio`), because only it takes `?token=`.
POST .../transcribe and .../summary live in `routes_transcribe` and `routes_summary`.
"""

import logging
import os
import re
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Request, Response

from tala import config, storage
from tala.api import schemas
from tala.api.errors import ApiError, not_found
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
# Everything Tala ever writes into a meeting folder (delete refuses a folder with anything else).
_OURS = {*SHOWN_FILES, "mic.capture.wav", "computer.capture.wav"}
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


def folder_files(folder: str) -> dict[str, int]:
    """The shown files that exist in the folder right now, with sizes."""
    found: dict[str, int] = {}
    for name in SHOWN_FILES:
        try:
            found[name] = (Path(folder) / name).stat().st_size
        except OSError:
            continue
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


def _folder_to_delete(meeting: storage.Meeting) -> Path | None:
    """The meeting's folder, or None if it is already gone. The path comes from the database, so
    refuse anything that isn't a plain folder Tala made: directly under an output folder, named
    like Tala's folders, and holding only Tala's files."""
    folder = Path(meeting.folder_path)
    if not os.path.lexists(folder):
        return None
    roots = {Path(p).parent for p in storage.folder_paths(meeting.id)}
    roots.add(config.effective_output_folder(config.load_settings()))
    try:
        links = folder.is_symlink() or os.path.isjunction(folder)
        under_root = folder.resolve(strict=True).parent in {
            r.resolve() for r in roots if r.exists()
        }
        ok = (
            not links
            and under_root
            and _FOLDER_NAME.match(folder.name) is not None
            and all(
                p.name in _OURS and p.is_file() and not p.is_symlink() for p in folder.iterdir()
            )
        )
    except OSError:
        ok = False
    if not ok:
        log.warning("refusing to delete a folder that isn't one of Tala's")
        raise ApiError(
            "INVALID_STATE",
            "Tala won't delete this meeting's folder because it holds files Tala didn't make. "
            "Nothing was removed.",
            409,
            {"status": meeting.status},
        )
    return folder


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
    Order: rename the folder to a temp name (fails when Windows holds a file, and then nothing
    was touched), delete the rows and search entry, then remove the renamed folder."""
    meeting = load(meeting_id)
    if recording_now(request, meeting) or request.app.state.jobs.active_job_for(meeting_id):
        raise busy()
    folder = _folder_to_delete(meeting)
    parked: Path | None = None
    if folder is not None:
        temp = folder.with_name(f".tala-deleting-{uuid.uuid4().hex[:12]}")
        parked = temp
        try:
            retry_on_permission_error(lambda: os.rename(folder, temp))
        except FileNotFoundError:
            parked = None  # vanished since the check
        except OSError:
            raise _in_use() from None
    try:
        storage.delete_meeting(meeting_id)
    except BaseException:
        if folder is not None and parked is not None:
            try:
                os.rename(parked, folder)
            except OSError:
                log.error("couldn't put a meeting folder back after a failed delete")
        raise
    if parked is not None:
        leftover = parked
        try:
            retry_on_permission_error(lambda: shutil.rmtree(leftover))
        except OSError as e:
            # The meeting is gone from Tala; a leftover hidden-name folder is harmless.
            log.warning("couldn't remove %s: %s", leftover.name, type(e).__name__)
    request.app.state.hub.publish("meeting.deleted", {"meeting_id": meeting_id})
    return Response(status_code=204)
