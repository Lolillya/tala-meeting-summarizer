"""Config, paths and the settings file (contract v1.0, section 3 Settings).

Settings live in `<data dir>/settings.json`. The Claude API key is never stored, logged or
returned: `api_key_set()` only says whether the environment variable is set.
"""

import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from tala import options
from tala.fsutil import retry_on_permission_error as _retry

log = logging.getLogger(__name__)

SETTINGS_FILE = "settings.json"
MIN_TOKEN_LENGTH = 32  # contract: 32 random bytes
# One lock for read-modify-write, so two PATCHes can't lose each other's changes.
_lock = threading.RLock()
_ORIGIN = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s/,?#@*]+")
_DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")


def _is_drive_path(value: str) -> bool:
    return _DRIVE_PATH.match(value) is not None


class ConfigError(RuntimeError):
    """A required environment variable is missing."""


class OutputFolderError(Exception):
    """The output folder is missing or can't be written to (OUTPUT_FOLDER_UNAVAILABLE)."""

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(message)
        self.path = path
        self.message = message


@dataclass(frozen=True)
class Settings:
    # Your name, used only in the summary prompt (the transcript keeps Me and Others).
    your_name: str = "Me"
    # Whisper model: tiny, base, small, medium, large-v3, large-v3-turbo.
    # Bigger = more accurate but slower. "small" is a good start on a laptop CPU.
    whisper_model: str = "small"
    # Spoken language code, e.g. "en" or "tl". None = detect automatically.
    language: str | None = None
    # Claude model used to write the summary.
    claude_model: str = "claude-sonnet-5-5"
    # Where meeting folders are saved. Empty means the default (see default_output_folder).
    output_folder: str = ""
    # Earlier output folders, kept so old meetings can still be deleted. Internal: never in the API.
    past_output_folders: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "past_output_folders": list(self.past_output_folders)}


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is not set. Tala's app starts the backend with it.")
    return value


def session_token() -> str:
    token = _env("TALA_SESSION_TOKEN")
    if len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError(
            f"TALA_SESSION_TOKEN is too short (needs {MIN_TOKEN_LENGTH}+ characters)."
        )
    return token


def allowed_origin() -> str:
    """One exact origin (scheme://host[:port]). No wildcard, no "null", no lists."""
    origin = _env("TALA_ALLOWED_ORIGIN")
    if origin.lower() == "null" or not _ORIGIN.fullmatch(origin):
        raise ConfigError("TALA_ALLOWED_ORIGIN must be one origin, like app://tala.")
    return origin


def api_key_set() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def data_dir() -> Path:
    override = os.environ.get("TALA_DATA_DIR")
    if override:
        return Path(override)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Tala"


def default_output_folder() -> Path:
    return Path.home() / "Documents" / "Meeting Notes"


def settings_path() -> Path:
    return data_dir() / SETTINGS_FILE


def _load(strict: bool) -> Settings:
    defaults = Settings()
    path = settings_path()
    try:
        raw = json.loads(_retry(lambda: path.read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        return defaults
    except (ValueError, RecursionError):
        log.warning("settings.json is unreadable; using defaults", exc_info=True)
        return defaults
    except OSError:
        if strict:
            raise  # never overwrite a file Tala couldn't read
        log.warning("settings.json is unreadable; using defaults", exc_info=True)
        return defaults
    if not isinstance(raw, dict):
        log.warning("settings.json is not an object; using defaults")
        return defaults
    values: dict[str, Any] = {}
    for f in fields(Settings):
        if f.name == "past_output_folders":
            past = raw.get(f.name)
            values[f.name] = (
                tuple(
                    p for p in past if isinstance(p, str) and _is_drive_path(p) and chr(0) not in p
                )
                if isinstance(past, list)
                else ()
            )
            continue
        try:
            values[f.name] = options.check(f.name, raw.get(f.name, getattr(defaults, f.name)))
        except ValueError:
            values[f.name] = getattr(defaults, f.name)
        # An old UNC value falls back to the default folder.
        if f.name == "output_folder" and not _is_drive_path(values[f.name]):
            values[f.name] = defaults.output_folder
    return Settings(**values)


def load_settings() -> Settings:
    """Defaults, overlaid with the saved file. A missing or unreadable file never crashes."""
    with _lock:
        return _load(strict=False)


def save_settings(settings: Settings) -> None:
    """Write atomically (temp file in the same folder, then replace): a crash keeps the old file."""
    with _lock:
        path = settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(settings.to_dict(), f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _retry(lambda: os.replace(tmp, path))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def update_settings(changes: Mapping[str, Any]) -> Settings:
    """Load, apply `changes`, save, all under one lock. Raises if the file can't be read."""
    with _lock:
        current = _load(strict=True)
        updated = replace(current, **changes)
        old, new = effective_output_folder(current), effective_output_folder(updated)
        if os.path.normcase(old) != os.path.normcase(new):
            seen = {os.path.normcase(p) for p in current.past_output_folders}
            if os.path.normcase(old) not in seen:
                updated = replace(
                    updated, past_output_folders=(*current.past_output_folders, str(old))
                )
        save_settings(updated)
        return updated


def effective_output_folder(settings: Settings) -> Path:
    folder = settings.output_folder.strip()
    return Path(folder) if folder else default_output_folder()


def allowed_roots(settings: Settings) -> list[Path]:
    """Folders a meeting folder may live directly under: the current output folder and past ones."""
    return [effective_output_folder(settings), *map(Path, settings.past_output_folders)]


def validate_output_folder(path: Path) -> None:
    """Raise OutputFolderError unless `path` is a drive-letter, existing, writable folder."""
    # Before any filesystem call: is_dir() on \\host\share makes Windows sign in to that host
    # (NTLM leak). UNC, \\?\ and \\.\ paths and "C:foo" never match.
    if not _is_drive_path(str(path)):
        raise OutputFolderError(
            path, "Tala needs a full folder path, like C:\\Users\\you\\Documents."
        )
    if not path.is_dir():
        raise OutputFolderError(path, "Tala can't find this folder. Pick another one.")
    try:
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError as e:
        log.warning("output folder %s is not writable: %s", path.name, type(e).__name__)
        raise OutputFolderError(path, "Tala can't save to this folder. Pick another one.") from e


def output_root(settings: Settings) -> Path:
    """The folder new meetings go in. Only the default is created; a chosen folder must exist."""
    root = effective_output_folder(settings)
    if root == default_output_folder():
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning("can't create %s: %s", root.name, type(e).__name__)
            raise OutputFolderError(root, "Tala can't create its Meeting Notes folder.") from e
    validate_output_folder(root)
    return root
