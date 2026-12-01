"""Fast, in-process checks of the e2e server's temp-folder guard (no subprocess)."""

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from tests.e2e_server import RefusedToStart, temp_data_dir


@pytest.fixture
def temp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    t = tmp_path / "Temp"
    t.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(t))
    return t


def _use(monkeypatch: pytest.MonkeyPatch, path: Path | str) -> None:
    monkeypatch.setenv("TALA_DATA_DIR", str(path))


def test_folder_under_temp_is_accepted(temp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, temp / "x")
    assert temp_data_dir() == (temp / "x").resolve()


def test_temp_folder_itself_is_refused(temp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, temp)
    with pytest.raises(RefusedToStart):
        temp_data_dir()


def test_sibling_with_the_same_prefix_is_refused(
    temp: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, tmp_path / "Temp2" / "x")
    with pytest.raises(RefusedToStart):
        temp_data_dir()


def test_dotdot_escape_is_refused(
    temp: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, temp / ".." / "elsewhere")
    with pytest.raises(RefusedToStart):
        temp_data_dir()


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows thing")
def test_junction_pointing_outside_is_refused(
    temp: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    link = temp / "link"
    made = subprocess.run(  # noqa: S603
        ["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True
    )
    if made.returncode != 0:
        pytest.skip("can't create a junction here")
    _use(monkeypatch, link / "x")
    with pytest.raises(RefusedToStart):
        temp_data_dir()


def test_missing_variable_is_refused(temp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TALA_DATA_DIR")
    with pytest.raises(RefusedToStart):
        temp_data_dir()
