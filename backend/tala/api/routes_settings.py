from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator

from tala import config, options, status, transcription
from tala.api.errors import ApiError
from tala.audio_files import is_disk_full

router = APIRouter()


class Settings(BaseModel):
    your_name: str
    whisper_model: str
    language: str | None
    claude_model: str
    output_folder: str
    api_key_set: bool


class SettingsPatch(BaseModel):
    """Any subset of Settings. Unknown fields, and the read-only api_key_set, are refused."""

    model_config = ConfigDict(extra="forbid")
    # Optional but never null, except language: keeps the generated schema honest.
    your_name: str = Field(default=None)  # type: ignore[assignment]
    whisper_model: str = Field(default=None)  # type: ignore[assignment]
    language: str | None = None
    claude_model: str = Field(default=None)  # type: ignore[assignment]
    output_folder: str = Field(default=None)  # type: ignore[assignment]

    @field_validator("*", mode="before")
    @classmethod
    def _check(cls, value: Any, info: Any) -> Any:
        # null is only allowed for language (detect automatically).
        return options.check(info.field_name, value)


class WhisperModelOption(BaseModel):
    name: str
    size_mb: int
    recommended: bool
    ready: bool


class ClaudeModelOption(BaseModel):
    id: str
    label: str


class LanguageOption(BaseModel):
    code: str | None
    label: str


class SettingsOptions(BaseModel):
    whisper_models: list[WhisperModelOption]
    claude_models: list[ClaudeModelOption]
    languages: list[LanguageOption]


class Status(BaseModel):
    api_key_set: bool
    whisper_model: str
    whisper_model_ready: bool
    recording: bool
    soundcheck: bool


def _view(s: config.Settings) -> Settings:
    return Settings(
        your_name=s.your_name,
        whisper_model=s.whisper_model,
        language=s.language,
        claude_model=s.claude_model,
        output_folder=str(config.effective_output_folder(s)),
        api_key_set=config.api_key_set(),
    )


@router.get("/settings")
def get_settings() -> Settings:
    return _view(config.load_settings())


@router.patch("/settings")
def patch_settings(body: SettingsPatch) -> Settings:
    changes = body.model_dump(exclude_unset=True)
    if "output_folder" in changes:
        try:
            config.output_root(config.Settings(output_folder=changes["output_folder"]))
        except config.OutputFolderError as e:
            raise ApiError(
                "VALIDATION_ERROR",
                "Some details in this request aren't valid. Check them and try again.",
                422,
                {"fields": {"output_folder": e.message}},
            ) from e
    try:
        return _view(config.update_settings(changes))
    except PermissionError as e:
        # No settings-specific code in contract v1.0; FILE_IN_USE is the closest.
        raise ApiError(
            "FILE_IN_USE",
            "Another program is using Tala's settings file, so Tala couldn't save your "
            "changes. Nothing changed. Try again in a moment.",
            409,
        ) from e
    except OSError as e:
        if is_disk_full(e):
            raise ApiError(
                "DISK_FULL",
                "Tala couldn't save your settings. Check that this PC has free space, "
                "then try again.",
                507,
            ) from e
        raise ApiError(
            "FILE_IN_USE",
            "Tala couldn't save your settings. Nothing changed. Try again in a moment.",
            409,
        ) from e


@router.get("/settings/options")
def get_options() -> SettingsOptions:
    return SettingsOptions(
        whisper_models=[
            WhisperModelOption(
                name=n,
                size_mb=mb,
                recommended=n == options.RECOMMENDED_WHISPER_MODEL,
                ready=transcription.model_ready(n),
            )
            for n, mb in options.WHISPER_MODELS
        ],
        claude_models=[ClaudeModelOption(id=i, label=lb) for i, lb in options.CLAUDE_MODELS],
        languages=[LanguageOption(code=c, label=lb) for c, lb in options.LANGUAGES],
    )


@router.get("/status")
def get_status() -> Status:
    s = config.load_settings()
    return Status(
        api_key_set=config.api_key_set(),
        whisper_model=s.whisper_model,
        whisper_model_ready=transcription.model_ready(s.whisper_model),
        recording=status.recording_active(),
        soundcheck=status.soundcheck_active(),
    )
