"""What is running right now, for `GET /status`.

`recording_active` is true from a recording start until its files are saved (the devices claim,
held by tala.recording.Recorder for the whole recording and stop).
The sound check state lives in `tala.devices`.
"""

from tala import devices


def recording_active() -> bool:
    return devices.recording_claimed()


def soundcheck_active() -> bool:
    return devices.soundcheck_active()
