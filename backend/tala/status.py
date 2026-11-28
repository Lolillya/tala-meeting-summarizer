"""What is running right now, for `GET /status`.

Seam for B11: it replaces `recording_active` (for now it reads the devices claim flag).
The sound check state lives in `tala.devices`.
"""

from tala import devices


def recording_active() -> bool:
    return devices.recording_claimed()


def soundcheck_active() -> bool:
    return devices.soundcheck_active()
