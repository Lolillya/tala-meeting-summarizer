"""Recording routes (contract section 4). All the work is in `tala.recording.Recorder`."""

import unicodedata
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, field_validator

from tala.api.errors import ApiError
from tala.recording import Recorder, RecordingError

router = APIRouter()

LIMITS = {"title": 200, "attendees": 2000, "notes": 20000}


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown fields are a VALIDATION_ERROR

    title: str = ""
    attendees: str = ""
    notes: str = ""
    # Anything but the JSON value true is refused with CONSENT_REQUIRED (not a 422), so the
    # type is left open here and checked by the recorder.
    consent_confirmed: Any = None

    @field_validator("title", "attendees", "notes")
    @classmethod
    def _check(cls, value: str, info: Any) -> str:
        if any(unicodedata.category(c) == "Cs" for c in value):
            raise ValueError("This contains a character Tala can't save.")
        limit = LIMITS[info.field_name]
        if len(value) > limit:
            raise ValueError(f"Use {limit:,} characters or fewer.")
        return value


class Warning_(BaseModel):
    code: Literal["NO_COMPUTER_AUDIO", "NO_MICROPHONE", "MIC_SILENT"]
    message: str


class StartedOut(BaseModel):
    meeting_id: str
    started_at: str
    consent_confirmed_at: str
    tracks: list[Literal["me", "others"]]
    warnings: list[Warning_]


class CurrentOut(BaseModel):
    meeting_id: str
    state: Literal["recording", "stopping"]
    started_at: str
    elapsed_s: int
    tracks: list[Literal["me", "others"]]
    warnings: list[Warning_]


class StoppedOut(BaseModel):
    meeting_id: str
    duration_s: int


class RecordingErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any]


class RecordingErrorOut(BaseModel):
    error: RecordingErrorBody


def _recorder(request: Request) -> Recorder:
    recorder: Recorder = request.app.state.recorder
    return recorder


def _api_error(e: RecordingError) -> ApiError:
    return ApiError(e.code, e.message, e.status, e.details)


@router.post(
    "/recordings",
    status_code=201,
    responses={
        400: {"model": RecordingErrorOut, "description": "CONSENT_REQUIRED"},
        409: {
            "model": RecordingErrorOut,
            "description": "ALREADY_RECORDING; MICROPHONE_BLOCKED or NO_AUDIO_DEVICE "
            "(details.devices says which source failed); OUTPUT_FOLDER_UNAVAILABLE "
            "(details.path).",
        },
        507: {
            "model": RecordingErrorOut,
            "description": "DISK_FULL (details.free_bytes, details.required_bytes).",
        },
    },
)
def start_recording(body: StartRequest, request: Request) -> StartedOut:
    try:
        started = _recorder(request).start(
            title=body.title,
            attendees=body.attendees,
            notes=body.notes,
            consent_confirmed=body.consent_confirmed,
        )
    except RecordingError as e:
        raise _api_error(e) from None
    return StartedOut(
        meeting_id=started.meeting_id,
        started_at=started.started_at,
        consent_confirmed_at=started.consent_confirmed_at,
        tracks=started.tracks,
        warnings=[Warning_(**w) for w in started.warnings],  # type: ignore[arg-type]
    )


@router.get("/recordings/current")
def current_recording(request: Request) -> CurrentOut | None:
    """`200 null` when nothing is recording."""
    cur = _recorder(request).current()
    if cur is None:
        return None
    return CurrentOut(
        meeting_id=cur.meeting_id,
        state=cur.state,
        started_at=cur.started_at,
        elapsed_s=cur.elapsed_s,
        tracks=cur.tracks,
        warnings=[Warning_(**w) for w in cur.warnings],  # type: ignore[arg-type]
    )


@router.post(
    "/recordings/current/stop",
    status_code=202,
    responses={409: {"model": RecordingErrorOut, "description": "NOT_RECORDING"}},
)
def stop_recording(request: Request) -> StoppedOut:
    """Returns at once. The meeting is `stopping`, then `transcribing` (events say when)."""
    try:
        stopped = _recorder(request).stop("user")
    except RecordingError as e:
        raise _api_error(e) from None
    return StoppedOut(meeting_id=stopped.meeting_id, duration_s=stopped.duration_s)
