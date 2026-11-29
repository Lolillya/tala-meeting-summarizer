"""Export (contract section 4): GET /meetings/{id}/export and POST /meetings/{id}/export/save.
PDF is made by Electron, so there is no `pdf` format here."""

import logging
import os
import shutil
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from tala import export, storage
from tala.api.errors import ApiError, ErrorResponse
from tala.api.locks import meeting_lock
from tala.api.routes_meetings import (
    _TRANSCRIPT_STATES,
    _verified,
    busy,
    load,
    recording_now,
)
from tala.audio_files import is_disk_full
from tala.fsutil import retry_on_permission_error, write_bytes_atomic

log = logging.getLogger(__name__)
router = APIRouter()

ExportFormat = Literal["md", "docx", "txt"]


class SavedFile(BaseModel):
    name: str
    size_bytes: int


class SavedExport(BaseModel):
    folder_path: str
    files: list[SavedFile]


def _no_summary(meeting: storage.Meeting) -> ApiError:
    return ApiError(
        "INVALID_STATE",
        "This meeting has no summary yet. Press Generate summary first.",
        409,
        {"status": meeting.status},
    )


def _no_transcript(meeting: storage.Meeting) -> ApiError:
    return ApiError(
        "INVALID_STATE",
        "This meeting has no transcript yet.",
        409,
        {"status": meeting.status},
    )


def _read_summary_md(meeting: storage.Meeting) -> str | None:
    """summary.md from the meeting's own folder; None (rebuild from the DB) if the stored
    path isn't one of Tala's folders, so a tampered path can't serve another file."""
    folder = Path(meeting.folder_path)
    try:
        _verified(folder, meeting)
        return (folder / "summary.md").read_bytes().decode("utf-8")
    except (ApiError, OSError, ValueError):
        return None


@router.get(
    "/meetings/{meeting_id}/export",
    response_class=Response,
    responses={
        200: {
            "description": "The file, as an attachment",
            "content": {mt: {} for mt in export.MEDIA_TYPES.values()},
        },
        404: {"model": ErrorResponse, "description": "NOT_FOUND"},
        409: {
            "model": ErrorResponse,
            "description": "INVALID_STATE (no summary, or no transcript for txt)",
        },
    },
)
def export_meeting(meeting_id: str, format: ExportFormat) -> Response:
    """md and docx need a summary. txt is the summary then the transcript, or the transcript
    alone when there is no summary yet."""
    meeting = load(meeting_id)
    if format != "txt" and not meeting.has_summary:
        raise _no_summary(meeting)
    data: bytes
    if format == "md":
        data = export.build_md(meeting, _read_summary_md(meeting)).encode("utf-8")
    elif format == "docx":
        data = export.build_docx(meeting)
    else:
        segments = storage.get_segments(meeting_id)
        if not meeting.has_summary and (
            meeting.status not in _TRANSCRIPT_STATES or not any(s.text.strip() for s in segments)
        ):
            raise _no_transcript(meeting)
        data = export.build_txt(meeting, segments).encode("utf-8")
    return Response(
        data,
        media_type=export.MEDIA_TYPES[format],
        headers={
            "Content-Disposition": export.content_disposition(
                export.download_name(meeting, format)
            ),
            "Cache-Control": "no-store",
        },
    )


def _free_bytes(folder: Path) -> int:
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return 0


def _replace_pair(folder: Path, docx_bytes: bytes, txt: str) -> None:
    """Both files or neither. Both temp files are written first; then the docx is replaced and
    the txt. If the txt can't be replaced, the old docx is put back."""
    docx_path, txt_path = folder / "summary.docx", folder / "summary.txt"
    tmp_docx, tmp_txt = (folder / f"{p.name}.tmp" for p in (docx_path, txt_path))
    try:
        for t in (tmp_docx, tmp_txt):
            t.unlink(missing_ok=True)  # don't write through a planted link
        tmp_docx.write_bytes(docx_bytes)
        tmp_txt.write_text(txt, encoding="utf-8", newline="\n")
        old = docx_path.read_bytes() if docx_path.exists() else None
        retry_on_permission_error(lambda: os.replace(tmp_docx, docx_path))
        try:
            retry_on_permission_error(lambda: os.replace(tmp_txt, txt_path))
        except OSError:
            try:
                if old is None:
                    docx_path.unlink(missing_ok=True)
                else:
                    write_bytes_atomic(docx_path, old)
            except OSError as e2:
                log.error("restoring summary.docx failed: %s", type(e2).__name__)
                raise ApiError(
                    "INTERNAL_ERROR",
                    "Tala couldn't finish saving the export. Your summary is safe.",
                    500,
                ) from None
            raise
    finally:
        tmp_docx.unlink(missing_ok=True)
        tmp_txt.unlink(missing_ok=True)


def _build(meeting: storage.Meeting) -> tuple[bytes, str]:
    return export.build_docx(meeting), export.build_txt(meeting, storage.get_segments(meeting.id))


@router.post(
    "/meetings/{meeting_id}/export/save",
    responses={
        404: {"model": ErrorResponse, "description": "NOT_FOUND"},
        409: {
            "model": ErrorResponse,
            "description": "MEETING_BUSY, INVALID_STATE (no summary) or FILE_IN_USE",
        },
        507: {"model": ErrorResponse, "description": "DISK_FULL"},
    },
)
def save_export(meeting_id: str, request: Request) -> SavedExport:
    """Write summary.docx and summary.txt next to summary.md, replacing older copies."""
    meeting = load(meeting_id)
    if not meeting.has_summary:
        raise _no_summary(meeting)
    built = _build(meeting)  # slow part, before the lock
    with meeting_lock:  # a delete or a new summary job can't start while we write
        fresh = load(meeting_id)
        if recording_now(request, fresh) or request.app.state.jobs.active_job_for(meeting_id):
            raise busy()
        if not fresh.has_summary:
            raise _no_summary(fresh)
        folder = Path(fresh.folder_path)
        _verified(folder, fresh)
        docx_bytes, txt = built if fresh == meeting else _build(fresh)
        try:
            _replace_pair(folder, docx_bytes, txt)
        except OSError as e:
            if is_disk_full(e):
                raise ApiError(
                    "DISK_FULL",
                    "This PC ran out of space, so Tala couldn't save the export. "
                    "Free up space, then try again.",
                    507,
                    {"free_bytes": _free_bytes(folder)},
                ) from None
            log.error("saving the export failed: %s", type(e).__name__)
            if isinstance(e, PermissionError):
                raise ApiError(
                    "FILE_IN_USE",
                    "Another program is using summary.docx or summary.txt, so Tala couldn't "
                    "save them. Close it, then try again. Nothing changed.",
                    409,
                ) from None
            raise ApiError(
                "INTERNAL_ERROR", "Tala couldn't save the export. Your summary is safe.", 500
            ) from None
        sizes = {n: (folder / n).stat().st_size for n in ("summary.docx", "summary.txt")}
    request.app.state.hub.publish(
        "meeting.updated", {"meeting_id": meeting_id, "status": fresh.status}
    )
    return SavedExport(
        folder_path=str(folder), files=[SavedFile(name=n, size_bytes=s) for n, s in sizes.items()]
    )
