"""The lists behind `GET /settings/options` and the one value check for settings.

Used by PATCH /settings and by `config.load_settings` (a bad stored value falls back to its
default). Sizes are approximate. Adding a model or language here is not a contract change.
"""

import unicodedata
from typing import Any

# (name, approximate size in MB). "small" is the recommended default.
WHISPER_MODELS: tuple[tuple[str, int], ...] = (
    ("tiny", 75),
    ("base", 145),
    ("small", 484),
    ("medium", 1530),
    ("large-v3", 3090),
    ("large-v3-turbo", 1620),
)
RECOMMENDED_WHISPER_MODEL = "small"
CLAUDE_MODELS: tuple[tuple[str, str], ...] = (("claude-sonnet-5-5", "Claude Sonnet 5.5"),)
LANGUAGES: tuple[tuple[str | None, str], ...] = (
    (None, "Detect automatically"),
    ("en", "English"),
    ("tl", "Tagalog"),
)
NAME_MAX = 60


_INVALID = "This value isn't valid."


def check(field: str, value: Any) -> Any:
    """Return the cleaned value for a settings field, or raise ValueError.

    Messages are fixed plain strings: they reach the user and never echo the value.
    """
    if field == "language":
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
    if not isinstance(value, str):
        raise ValueError(_INVALID)
    # A lone surrogate can't be written as UTF-8, so it would break every later response.
    if any(unicodedata.category(c) == "Cs" for c in value):
        raise ValueError("This contains a character Tala can't save.")
    value = value.strip()
    allowed: dict[str, Any] = {
        "whisper_model": [n for n, _ in WHISPER_MODELS],
        "language": [c for c, _ in LANGUAGES],
        "claude_model": [i for i, _ in CLAUDE_MODELS],
    }
    if field in allowed and value not in allowed[field]:
        raise ValueError(_INVALID)
    if field == "your_name":
        if not 1 <= len(value) <= NAME_MAX:
            raise ValueError(f"Use 1 to {NAME_MAX} characters.")
        cats = [unicodedata.category(c) for c in value]
        # Cf stays allowed: emoji joiners and right-to-left marks are part of real names.
        if any(c in ("Cc", "Zl", "Zp") for c in cats):
            raise ValueError("Use a name on one line, without control characters.")
        if not any(c[0] not in "CZ" for c in cats):
            raise ValueError("Use letters, not just spaces or symbols.")
    if field == "output_folder" and not value:
        raise ValueError("Choose a folder.")
    if field not in {"your_name", "output_folder", *allowed}:
        raise ValueError(_INVALID)
    return value
