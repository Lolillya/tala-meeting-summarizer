import json
import os
from pathlib import Path

import pytest

from tala import config
from tala.config import ConfigError, OutputFolderError, Settings


def test_defaults_on_first_run() -> None:
    s = config.load_settings()
    assert s == Settings()
    assert s.to_dict() == {
        "your_name": "Me",
        "whisper_model": "small",
        "language": None,
        "claude_model": "claude-sonnet-5-5",
        "output_folder": "",
        "past_output_folders": [],
    }
    assert not config.settings_path().exists()


def test_data_dir_follows_env_then_localappdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert config.data_dir() == tmp_path / "data"
    monkeypatch.delenv("TALA_DATA_DIR")
    assert config.data_dir() == tmp_path / "localappdata" / "Tala"


def test_save_then_load_roundtrip() -> None:
    s = Settings(your_name="Maria", language="tl", whisper_model="base")
    config.save_settings(s)
    assert config.load_settings() == s


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '"x"', ""])
def test_corrupt_file_falls_back_to_defaults(content: str) -> None:
    config.settings_path().parent.mkdir(parents=True)
    config.settings_path().write_text(content, encoding="utf-8")
    assert config.load_settings() == Settings()


def test_bad_field_types_and_unknown_keys_are_ignored() -> None:
    config.settings_path().parent.mkdir(parents=True)
    config.settings_path().write_text(
        json.dumps({"your_name": 5, "whisper_model": "base", "language": 3, "old": True}),
        encoding="utf-8",
    )
    assert config.load_settings() == Settings(whisper_model="base")


def test_interrupted_write_keeps_old_file(monkeypatch: pytest.MonkeyPatch) -> None:
    config.save_settings(Settings(your_name="Old"))

    def boom(*_a: object, **_kw: object) -> None:
        raise OSError("power cut")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        config.save_settings(Settings(your_name="New"))
    assert config.load_settings().your_name == "Old"
    assert [p.name for p in config.data_dir().iterdir()] == ["settings.json"]


def test_default_output_folder_is_created_on_first_use(tmp_path: Path) -> None:
    root = config.output_root(Settings())
    assert root == tmp_path / "home" / "Documents" / "Meeting Notes"
    assert root.is_dir()


def test_output_folder_missing_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(OutputFolderError) as e:
        config.validate_output_folder(tmp_path / "nope")
    assert e.value.path == tmp_path / "nope"
    with pytest.raises(OutputFolderError):
        config.output_root(Settings(output_folder=str(tmp_path / "nope")))


def test_output_folder_relative_is_rejected() -> None:
    with pytest.raises(OutputFolderError):
        config.validate_output_folder(Path("relative"))


NOT_DRIVE_PATHS = [
    r"\\host\share\x",
    "//host/share/x",
    r"\\?\C:\x",
    r"\\.\C:\x",
    r"\\.\pipe\x",
    "relative",
    "C:foo",
    "C:relative",
]


@pytest.mark.parametrize("bad", NOT_DRIVE_PATHS)
def test_output_folder_not_drive_path_never_touches_filesystem(
    bad: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def touched(*_a: object, **_kw: object) -> None:
        raise AssertionError("filesystem call before the drive-letter check")

    for name in ("is_dir", "stat", "exists"):
        monkeypatch.setattr(Path, name, touched)
    monkeypatch.setattr(os, "stat", touched)
    with pytest.raises(OutputFolderError) as e:
        config.validate_output_folder(Path(bad))
    assert e.value.message == "Tala needs a full folder path, like C:\\Users\\you\\Documents."


def test_output_folder_drive_paths_pass_the_shape_check() -> None:
    assert config._is_drive_path("C:\\")
    assert config._is_drive_path("D:/x")


def test_stored_unc_output_folder_falls_back_to_default() -> None:
    config.save_settings(
        Settings(output_folder=r"\\host\share\x", past_output_folders=(r"\\h\s", "D:\\old"))
    )
    s = config.load_settings()
    assert s.output_folder == ""
    assert s.past_output_folders == ("D:\\old",)


def test_output_folder_is_a_file_is_rejected(tmp_path: Path) -> None:
    f = tmp_path / "file.txt"
    f.write_text("x")
    with pytest.raises(OutputFolderError):
        config.validate_output_folder(f)


def test_output_folder_not_writable_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def denied(*_a: object, **_kw: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(config.tempfile, "TemporaryFile", denied)
    with pytest.raises(OutputFolderError) as e:
        config.validate_output_folder(tmp_path)
    assert "can't save" in e.value.message


def test_valid_output_folder_is_used(tmp_path: Path) -> None:
    assert config.output_root(Settings(output_folder=str(tmp_path))) == tmp_path


def test_api_key_set_follows_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert config.api_key_set() is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    assert config.api_key_set() is True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    assert config.api_key_set() is False


def test_key_never_stored_or_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    config.save_settings(Settings())
    config.load_settings()
    assert "sk-test" not in config.settings_path().read_text(encoding="utf-8")
    assert "sk-test" not in caplog.text
    assert "api_key" not in Settings().to_dict()


def test_session_token_and_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TALA_SESSION_TOKEN", raising=False)
    monkeypatch.delenv("TALA_ALLOWED_ORIGIN", raising=False)
    with pytest.raises(ConfigError):
        config.session_token()
    with pytest.raises(ConfigError):
        config.allowed_origin()
    tok = "t" * 32
    monkeypatch.setenv("TALA_SESSION_TOKEN", tok)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    assert config.session_token() == tok
    assert config.allowed_origin() == "app://tala"


def test_changing_the_output_folder_remembers_the_old_one_once(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    config.update_settings({"output_folder": str(a)})
    assert config.load_settings().past_output_folders == (str(config.default_output_folder()),)
    config.update_settings({"output_folder": str(b)})
    config.update_settings({"output_folder": str(a)})
    config.update_settings({"output_folder": str(b)})
    past = config.load_settings().past_output_folders
    assert past == (str(config.default_output_folder()), str(a), str(b))
    config.update_settings({"your_name": "Ana"})  # no folder change: nothing added
    assert config.load_settings().past_output_folders == past
    assert set(map(str, config.allowed_roots(config.load_settings()))) == {*past}


def test_garbage_past_folders_are_ignored() -> None:
    config.settings_path().parent.mkdir(parents=True)
    config.settings_path().write_text(json.dumps({"past_output_folders": [1, "", "C:/x"]}))
    assert config.load_settings().past_output_folders == ("C:/x",)
    config.settings_path().write_text(json.dumps({"past_output_folders": "oops"}))
    assert config.load_settings().past_output_folders == ()
