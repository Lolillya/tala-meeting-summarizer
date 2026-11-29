"""JSON shapes for the meetings routes (contract section 3), mapped from `tala.storage` objects.

Computed at request time and passed in: `files`, track `size_bytes`, `active_job_id`. The label
for the Claude model never shows the raw ID.
"""

import re
import unicodedata
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from tala import options, storage
from tala.storage import MeetingStatus, TrackState

TITLE_MAX = 200
ATTENDEES_MAX = 2_000
NOTES_MAX = 20_000
_LIMITS = {"title": TITLE_MAX, "attendees": ATTENDEES_MAX, "notes": NOTES_MAX}


class MeetingError(BaseModel):
    code: str
    message: str
    at: str
    details: dict[str, Any]


class TrackInfo(BaseModel):
    track: str
    file: str
    device_name: str | None
    size_bytes: int | None
    state: TrackState
    percent: int
    words: int | None
    talk_s: int | None


class FileInfo(BaseModel):
    name: str
    size_bytes: int


class MeetingListItem(BaseModel):
    id: str
    title: str
    started_at: str
    duration_s: int | None
    attendee_count: int
    status: MeetingStatus
    has_summary: bool


class MeetingList(BaseModel):
    items: list[MeetingListItem]


class Meeting(BaseModel):
    id: str
    title: str
    started_at: str
    ended_at: str | None
    duration_s: int | None
    attendees: str
    attendee_count: int
    notes: str
    consent_confirmed_at: str
    status: MeetingStatus
    error: MeetingError | None
    active_job_id: str | None
    folder_path: str
    tracks: list[TrackInfo]
    files: list[FileInfo]
    transcript_whisper_model: str | None
    has_summary: bool
    summary_markdown: str | None
    summary_model: str | None
    summary_model_label: str | None
    summary_written_at: str | None
    actions_missing_owner_or_due: int | None


class TranscriptSegment(BaseModel):
    start_s: float
    end_s: float
    speaker: str
    text: str


class Transcript(BaseModel):
    segments: list[TranscriptSegment]
    whisper_model: str | None


class MeetingPatch(BaseModel):
    """Any subset of title, attendees and notes. Unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")
    # Optional but never null: keeps the generated schema honest.
    title: str = Field(default=None)  # type: ignore[assignment]
    attendees: str = Field(default=None)  # type: ignore[assignment]
    notes: str = Field(default=None)  # type: ignore[assignment]

    @field_validator("*", mode="before")
    @classmethod
    def _check(cls, value: Any, info: Any) -> Any:
        # Fixed plain reasons: they reach the user and never echo the value.
        if not isinstance(value, str):
            raise ValueError("This value isn't valid.")
        if any(unicodedata.category(c) == "Cs" for c in value):
            raise ValueError("This contains a character Tala can't save.")
        field: str = info.field_name
        if field == "title":
            value = value.strip()
        if len(value) > _LIMITS[field]:
            raise ValueError(f"Use up to {_LIMITS[field]:,} characters.")
        return value


def model_label(model_id: str | None) -> str | None:
    """ "Claude Sonnet 5.5" for a listed model. An unlisted ID is made readable
    ("claude-opus-4-1-20250805" -> "Claude Opus 4.1"); the raw ID is never returned."""
    if not model_id:
        return None
    for known, label in options.CLAUDE_MODELS:
        if known == model_id:
            return label
    parts = re.sub(r"-\d{8}$", "", model_id.lower()).split("-")
    words = [p.capitalize() for p in parts if re.fullmatch(r"[a-z]+", p)]
    version = ".".join(p for p in parts if re.fullmatch(r"\d{1,2}", p))
    return " ".join([*(words or ["Claude"]), *([version] if version else [])])


def list_item(row: storage.MeetingListRow) -> MeetingListItem:
    return MeetingListItem(**vars(row))


def meeting_view(
    m: storage.Meeting,
    tracks: list[storage.TrackRow],
    files: dict[str, int],
    active_job_id: str | None,
) -> Meeting:
    """`files` maps each file that exists in the folder to its size."""
    saving = m.status in ("recording", "stopping")  # sizes aren't final yet
    return Meeting(
        **{k: v for k, v in vars(m).items() if k != "error"},
        error=MeetingError(**m.error) if m.error else None,
        attendee_count=m.attendee_count,
        active_job_id=active_job_id,
        tracks=[
            TrackInfo(
                track=t.track,
                file=t.file,
                device_name=t.device_name,
                size_bytes=None if saving else files.get(t.file),
                state=t.state,
                percent=t.percent,
                words=t.words,
                talk_s=None if t.talk_s is None else round(t.talk_s),
            )
            for t in tracks
        ],
        files=[FileInfo(name=n, size_bytes=s) for n, s in files.items()],
        has_summary=m.has_summary,
        summary_model_label=model_label(m.summary_model),
    )


def transcript_view(segments: list[storage.StoredSegment], model: str | None) -> Transcript:
    return Transcript(
        segments=[
            TranscriptSegment(
                start_s=round(s.start_s, 1), end_s=round(s.end_s, 1), speaker=s.speaker, text=s.text
            )
            for s in segments
        ],
        whisper_model=model,
    )
