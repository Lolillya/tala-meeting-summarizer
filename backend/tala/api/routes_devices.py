from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from tala import devices
from tala.api.errors import ApiError

router = APIRouter()


class SourceState(BaseModel):
    state: Literal["ok", "not_found", "blocked"]
    name: str | None


class DevicesOut(BaseModel):
    microphone: SourceState
    computer_audio: SourceState


class SoundCheckOut(BaseModel):
    devices: DevicesOut
    expires_at: str
    timeout_s: int


class ErrorBody(BaseModel):
    code: Literal["ALREADY_RECORDING", "MICROPHONE_BLOCKED", "NO_AUDIO_DEVICE"]
    message: str
    details: dict[str, Any]


class ErrorOut(BaseModel):
    error: ErrorBody


def _out(d: devices.Devices) -> DevicesOut:
    return DevicesOut(
        microphone=SourceState(state=d.microphone.state, name=d.microphone.name),
        computer_audio=SourceState(state=d.computer_audio.state, name=d.computer_audio.name),
    )


@router.get("/devices")
def get_devices() -> DevicesOut:
    return _out(devices.probe_devices())


@router.post(
    "/soundcheck",
    responses={
        409: {
            "model": ErrorOut,
            "description": "ALREADY_RECORDING, or MICROPHONE_BLOCKED / NO_AUDIO_DEVICE with "
            "details.devices when no device opens.",
        }
    },
)
def start_soundcheck(request: Request) -> SoundCheckOut:
    try:
        sc = devices.start_soundcheck(request.app.state.hub.publish)
    except devices.RecordingActive:
        raise ApiError(
            "ALREADY_RECORDING",
            "Tala is recording, so the sound check is off. Stop the recording to check again.",
            409,
        ) from None
    except devices.NoAudioDevice as e:
        # Nothing opened: details.devices tells the Record screen which source is the problem.
        blocked = e.devices.microphone.state == "blocked"
        raise ApiError(
            "MICROPHONE_BLOCKED" if blocked else "NO_AUDIO_DEVICE",
            "Windows is blocking your microphone. Turn on microphone access for desktop apps "
            "in Windows settings, then try again."
            if blocked
            else "Tala couldn't find a microphone or computer audio. Check your sound settings.",
            409,
            {"devices": _out(e.devices).model_dump()},
        ) from None
    return SoundCheckOut(
        devices=_out(sc.devices), expires_at=sc.expires_at(), timeout_s=int(sc.timeout_s)
    )


@router.delete("/soundcheck", status_code=204)
def stop_soundcheck() -> Response:
    devices.stop_soundcheck("request")
    return Response(status_code=204)
