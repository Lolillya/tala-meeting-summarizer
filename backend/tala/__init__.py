"""Tala local backend."""

import os
from pathlib import Path


def _hugging_face_defaults() -> None:
    """No telemetry, no ambient token, and Hugging Face's own files under Tala's data folder.
    Runs before anything imports huggingface_hub; a value the user set wins. Creates nothing."""
    # Same place as config.data_dir(), which can't be imported here without loading pydantic.
    override = os.environ.get("TALA_DATA_DIR")
    data = (
        Path(override)
        if override
        else Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Tala"
    )
    for key, value in (
        ("HF_HUB_DISABLE_TELEMETRY", "1"),
        ("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1"),
        ("HF_XET_TELEMETRY_ENABLED", "0"),
        ("HF_HOME", str(data / "hf")),
    ):
        os.environ.setdefault(key, value)


_hugging_face_defaults()
