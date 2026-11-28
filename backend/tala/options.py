"""The lists behind `GET /settings/options` and the one value check for settings.

Used by PATCH /settings and by `config.load_settings` (a bad stored value falls back to its
default). Sizes are approximate. Adding a model or language here is not a contract change.
"""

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


def check(field: str, value: Any) -> Any:
    """Return the cleaned value for a settings field, or raise ValueError."""
    if field == "language":
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
    if not isinstance(value, str):
        raise ValueError(field)
    value = value.strip()
    allowed: dict[str, Any] = {
        "whisper_model": [n for n, _ in WHISPER_MODELS],
        "language": [c for c, _ in LANGUAGES],
        "claude_model": [i for i, _ in CLAUDE_MODELS],
    }
    if field in allowed and value not in allowed[field]:
        raise ValueError(field)
    if field == "your_name" and not 1 <= len(value) <= NAME_MAX:
        raise ValueError(field)
    if field not in {"your_name", "output_folder", *allowed}:
        raise ValueError(field)
    return value
