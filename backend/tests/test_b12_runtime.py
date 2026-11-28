"""B12: the backend must start without dev-only packages, and Hugging Face privacy defaults must be
set by `import tala` (checked in a fresh interpreter, because both happen at import time)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
HF_KEYS = (
    "HF_HUB_DISABLE_TELEMETRY",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN",
    "HF_XET_TELEMETRY_ENABLED",
    "HF_HOME",
)


def _run(code: str, **env: str) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if k not in HF_KEYS}
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env={**base, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_app_imports_without_the_dev_only_httpx() -> None:
    r = _run(
        "import sys; sys.modules['httpx'] = None; import tala.api.app",
        TALA_SESSION_TOKEN="placeholder-token",
        TALA_ALLOWED_ORIGIN="app://tala",
    )
    assert r.returncode == 0, r.stderr[-800:]


def test_import_sets_the_hugging_face_defaults(tmp_path: Path) -> None:
    r = _run(
        f"import json, os, tala; print(json.dumps({{k: os.environ.get(k) for k in {HF_KEYS!r}}}))",
        TALA_DATA_DIR=str(tmp_path),
    )
    assert r.returncode == 0, r.stderr[-800:]
    assert json.loads(r.stdout) == {
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
        "HF_XET_TELEMETRY_ENABLED": "0",
        "HF_HOME": str(tmp_path / "hf"),
    }
    assert not (tmp_path / "hf").exists()  # import creates nothing


@pytest.mark.parametrize("key", HF_KEYS)
def test_a_value_the_user_already_set_is_kept(key: str, tmp_path: Path) -> None:
    r = _run(
        f"import os, tala; print(os.environ[{key!r}])",
        TALA_DATA_DIR=str(tmp_path),
        **{key: "user-value"},
    )
    assert r.returncode == 0 and r.stdout.strip() == "user-value", r.stderr[-800:]
