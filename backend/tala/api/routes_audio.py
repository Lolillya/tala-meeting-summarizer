"""GET /meetings/{id}/audio/{track}: the one route that also accepts `?token=` (an <audio>
element can't send headers). `AuthMiddleware` matches this exact path shape, so keep it.

Range requests are served by Starlette's FileResponse (206). A bad Range header gets Starlette's
plain 400 or 416 reply, not the contract error shape (the player never shows it).
"""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from tala.api.errors import ApiError, ErrorResponse, not_found
from tala.api.routes_meetings import load, recording_now
from tala.meeting_files import is_tala_folder

router = APIRouter()
TRACK_FILES = {"me": "mic.wav", "others": "computer.wav"}


@router.head("/meetings/{meeting_id}/audio/{track}", include_in_schema=False)
@router.get(
    "/meetings/{meeting_id}/audio/{track}",
    response_class=FileResponse,
    responses={
        200: {"content": {"audio/wav": {}}, "description": "The whole file"},
        206: {"content": {"audio/wav": {}}, "description": "The bytes asked for in Range"},
        404: {"model": ErrorResponse, "description": "NOT_FOUND"},
        409: {"model": ErrorResponse, "description": "MEETING_BUSY while recording or stopping"},
    },
)
def get_audio(meeting_id: str, track: str, request: Request) -> FileResponse:
    meeting = load(meeting_id)
    name = TRACK_FILES.get(track)
    if name is None:
        raise not_found("that audio")
    # recording_now covers `recording` and the live `stopping` session; a stale row is judged by
    # whether the file exists.
    if recording_now(request, meeting):
        raise ApiError(
            "MEETING_BUSY", "The audio isn't ready until Tala has saved the recording.", 409
        )
    folder = Path(meeting.folder_path)
    # The path comes from the database: serve only from a folder Tala made.
    path = folder / name  # a fixed name: the stored path is never joined to input
    if not is_tala_folder(folder) or not path.is_file():
        raise not_found("that audio")
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-store"})
