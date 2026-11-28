"""B2 QA probes: Windows paths, locks, concurrency, privacy."""

import json
import logging
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tala import config, fsutil
from tala.config import ConfigError, OutputFolderError, Settings

WIN = pytest.mark.skipif(os.name != "nt", reason="Windows path rules")


def _write_raw(data: bytes) -> None:
    config.settings_path().parent.mkdir(parents=True, exist_ok=True)
    config.settings_path().write_bytes(data)


def _data_files() -> list[str]:
    return [p.name for p in config.data_dir().iterdir()]


# ---- data dir ----------------------------------------------------------------------------------


def test_empty_tala_data_dir_falls_back_to_localappdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TALA_DATA_DIR", "")
    assert config.data_dir() == tmp_path / "localappdata" / "Tala"


def test_localappdata_unset_uses_home_appdata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("TALA_DATA_DIR")
    monkeypatch.delenv("LOCALAPPDATA")
    assert config.data_dir() == tmp_path / "home" / "AppData" / "Local" / "Tala"


# ---- load --------------------------------------------------------------------------------------


def test_load_never_rewrites_the_file() -> None:
    _write_raw(b"{not json")
    config.load_settings()
    assert config.settings_path().read_bytes() == b"{not json"
    old = json.dumps({"your_name": 5, "api_key": "sk-x", "legacy": 1}).encode()
    _write_raw(old)
    config.load_settings()
    assert config.settings_path().read_bytes() == old


@pytest.mark.parametrize("data", [b"\xff\xfe\x00bad", b"\x00" * 64, b"{" * 10_000])
def test_binary_garbage_falls_back_to_defaults(data: bytes) -> None:
    _write_raw(data)
    assert config.load_settings() == Settings()


def test_huge_garbage_file_falls_back_to_defaults() -> None:
    _write_raw(b"x" * (8 * 1024 * 1024))
    assert config.load_settings() == Settings()


def test_settings_json_is_a_directory_falls_back_to_defaults() -> None:
    config.settings_path().mkdir(parents=True)
    assert config.load_settings() == Settings()


def test_null_and_wrong_types_keep_the_other_fields() -> None:
    _write_raw(
        json.dumps(
            {
                "your_name": None,
                "language": None,
                "whisper_model": ["x"],
                "claude_model": "claude-sonnet-5-5",
            }
        ).encode()
    )
    assert config.load_settings() == Settings()


def test_bom_prefixed_settings_file_is_read() -> None:
    _write_raw(b"\xef\xbb\xbf" + json.dumps({"your_name": "Maria"}).encode())
    assert config.load_settings().your_name == "Maria"


def test_empty_language_string_means_auto_detect() -> None:
    _write_raw(json.dumps({"language": ""}).encode())
    assert config.load_settings().language is None


# ---- save --------------------------------------------------------------------------------------


def test_non_ascii_values_roundtrip() -> None:
    s = Settings(your_name="María 日本語 O'Brien")
    config.save_settings(s)
    assert config.load_settings() == s


def test_save_creates_missing_data_dir_and_leaves_no_temp_files() -> None:
    assert not config.data_dir().exists()
    config.save_settings(Settings())
    assert _data_files() == ["settings.json"]


def test_failed_write_cleans_up_temp_file(monkeypatch: pytest.MonkeyPatch) -> None:
    config.save_settings(Settings(your_name="Old"))

    def full(*_a: object, **_kw: object) -> None:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(config.json, "dump", full)
        with pytest.raises(OSError):
            config.save_settings(Settings(your_name="New"))
    assert _data_files() == ["settings.json"]
    assert config.load_settings().your_name == "Old"


def test_settings_json_as_directory_fails_save_and_cleans_up() -> None:
    config.settings_path().mkdir(parents=True)
    with pytest.raises(OSError):
        config.save_settings(Settings())
    assert _data_files() == ["settings.json"]


def test_save_survives_a_momentary_sharing_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    real = os.replace
    calls = {"n": 0}

    def flaky(src: object, dst: object) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(13, "sharing violation")
        real(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", flaky)
    config.save_settings(Settings(your_name="New"))
    assert config.load_settings().your_name == "New"


def test_load_survives_a_momentary_sharing_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    config.save_settings(Settings(your_name="Maria"))
    real = Path.read_text
    calls = {"n": 0}

    def flaky(self: Path, *a: object, **kw: object) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise PermissionError(13, "sharing violation")
        return real(self, *a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", flaky)
    assert config.load_settings().your_name == "Maria"


# ---- privacy -----------------------------------------------------------------------------------


def test_corrupt_file_warning_does_not_leak_contents(caplog: pytest.LogCaptureFixture) -> None:
    _write_raw(b'{"api_key": "sk-ant-SECRET-123" broken')
    with caplog.at_level(logging.DEBUG):
        config.load_settings()
    assert "SECRET" not in caplog.text
    assert "unreadable" in caplog.text


def test_key_in_old_file_is_dropped_on_next_save(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    _write_raw(json.dumps({"api_key": "sk-ant-SECRET-123", "your_name": "Ana"}).encode())
    s = config.load_settings()
    assert "SECRET" not in repr(s) and "sk-test" not in repr(s)
    config.save_settings(s)
    text = config.settings_path().read_text(encoding="utf-8")
    assert "SECRET" not in text and "api_key" not in text and "sk-test" not in text


def test_config_error_never_contains_env_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    with pytest.raises(ConfigError) as e:
        config.session_token()
    assert "sk-test" not in str(e.value)


def test_whitespace_token_is_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", "   ")
    with pytest.raises(ConfigError):
        config.session_token()


# ---- output folder -----------------------------------------------------------------------------


@WIN
@pytest.mark.parametrize("p", ["C:foo", "\\foo", "foo\\bar", "."])
def test_non_absolute_windows_paths_are_rejected(p: str) -> None:
    with pytest.raises(OutputFolderError):
        config.validate_output_folder(Path(p))


@WIN
@pytest.mark.parametrize("p", ["C:\\CON", "C:\\NUL\\x", "C:\\Tala-no-dir-?*", "C:\\a|b"])
def test_reserved_or_illegal_windows_paths_are_rejected_not_crash(p: str) -> None:
    with pytest.raises(OutputFolderError):
        config.validate_output_folder(Path(p))


@WIN
def test_unmapped_drive_root_is_rejected_cleanly() -> None:
    free = next(c for c in "ZYXWVUTSRQPONMLKJIHGFED" if not Path(f"{c}:\\").exists())
    with pytest.raises(OutputFolderError):
        config.validate_output_folder(Path(f"{free}:\\"))


def test_validate_really_writes_and_leaves_nothing_behind(tmp_path: Path) -> None:
    config.validate_output_folder(tmp_path)
    assert list(tmp_path.iterdir()) == []


@WIN
def test_folder_denying_file_creation_is_rejected(tmp_path: Path) -> None:
    # A real ACL deny, so this proves validate writes instead of trusting os.access.
    d = tmp_path / "locked"
    d.mkdir()
    name = os.environ.get("USERNAME", "")
    if not name:
        pytest.skip("USERNAME not set")
    domain = os.environ.get("USERDOMAIN", "")
    user = f"{domain}\\{name}" if domain else name  # domain-joined PCs: deny the right account
    r = subprocess.run(["icacls", str(d), "/deny", f"{user}:(WD,AD)"], capture_output=True)
    if r.returncode != 0:
        pytest.skip("icacls deny not available")
    try:
        with pytest.raises(OutputFolderError) as e:
            config.validate_output_folder(d)
        assert "can't save" in e.value.message
    finally:
        subprocess.run(["icacls", str(d), "/remove:d", user], capture_output=True)


def test_symlinked_folder_is_accepted(tmp_path: Path) -> None:
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks need privileges")
    assert config.output_root(Settings(output_folder=str(link))) == link


def test_non_ascii_home_creates_default_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "José 日本 (OneDrive)"
    home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    root = config.output_root(Settings())
    assert root == home / "Documents" / "Meeting Notes" and root.is_dir()


def test_chosen_folder_is_never_created(tmp_path: Path) -> None:
    with pytest.raises(OutputFolderError):
        config.output_root(Settings(output_folder=str(tmp_path / "usb" / "Meetings")))
    assert not (tmp_path / "usb").exists()


def test_default_folder_that_cannot_be_created_is_output_folder_error(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "Documents").write_text("i am a file")
    with pytest.raises(OutputFolderError):
        config.output_root(Settings())


def test_blank_output_folder_means_default() -> None:
    assert config.effective_output_folder(Settings(output_folder="  ")) == (
        config.default_output_folder()
    )


# ---- retries, update, origin, normalising ------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fsutil, "RETRY_DELAY", 0)


def test_save_retries_a_sharing_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    real = os.replace
    calls = {"n": 0}

    def flaky(src: str, dst: Path) -> None:
        calls["n"] += 1
        if calls["n"] < 5:
            raise PermissionError(13, "sharing violation")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    config.save_settings(Settings(your_name="New"))
    assert config.load_settings().your_name == "New"


def test_save_gives_up_after_five_tries_and_cleans_up(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def locked(*_a: object) -> None:
        calls["n"] += 1
        raise PermissionError(13, "locked")

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(PermissionError):
        config.save_settings(Settings())
    assert calls["n"] == 5
    assert not config.data_dir().exists() or _data_files() == []


def test_load_retries_a_sharing_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    config.save_settings(Settings(your_name="Maria"))
    real = Path.read_text
    calls = {"n": 0}

    def flaky(self: Path, *a: Any, **kw: Any) -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(13, "sharing violation")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", flaky)
    assert config.load_settings().your_name == "Maria"


def test_update_applies_changes_and_keeps_the_rest() -> None:
    config.save_settings(Settings(your_name="Ana"))
    result = config.update_settings({"whisper_model": "base"})
    assert result == Settings(your_name="Ana", whisper_model="base")
    assert config.load_settings() == result


def test_concurrent_updates_do_not_lose_changes() -> None:
    values = {
        "your_name": [f"name-{i}" for i in range(15)],
        "whisper_model": ["tiny", "base", "small", "medium", "tiny"] * 3,
        "language": ["en", "tl"] * 7 + ["tl"],
        "output_folder": [f"C:/out-{i}" for i in range(15)],
    }
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda n: [config.update_settings({n: v}) for v in values[n]], values))
    final = config.load_settings()
    assert all(getattr(final, n) == v[-1] for n, v in values.items())


def test_update_refuses_to_overwrite_an_unreadable_file() -> None:
    config.settings_path().mkdir(parents=True)  # reading a directory raises OSError
    with pytest.raises(OSError):
        config.update_settings({"your_name": "X"})
    assert config.settings_path().is_dir()


def test_update_replaces_corrupt_json_with_a_valid_file() -> None:
    _write_raw(b"{not json")
    assert config.update_settings({"your_name": "X"}).your_name == "X"
    assert config.load_settings().your_name == "X"


def test_update_with_no_file_starts_from_defaults() -> None:
    assert config.update_settings({"your_name": "X"}) == Settings(your_name="X")


def test_deeply_nested_json_falls_back_to_defaults() -> None:
    _write_raw(b"[" * 100000)
    assert config.load_settings() == Settings()


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "null",
        "NULL",
        "app://tala/x",
        "a://b,c://d",
        "a://b c://d",
        "tala",
        "app://",
        "http://h?x",
    ],
)
def test_bad_origins_are_rejected(monkeypatch: pytest.MonkeyPatch, origin: str) -> None:
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", origin)
    with pytest.raises(ConfigError):
        config.allowed_origin()


@pytest.mark.parametrize("origin", ["app://tala", "http://localhost:5173", "http://127.0.0.1:5173"])
def test_good_origins_are_accepted(monkeypatch: pytest.MonkeyPatch, origin: str) -> None:
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", f" {origin} ")
    assert config.allowed_origin() == origin


def test_short_token_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", "t" * 31)
    with pytest.raises(ConfigError):
        config.session_token()


def test_blank_origin_is_not_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "  ")
    with pytest.raises(ConfigError):
        config.allowed_origin()


def test_blank_output_folder_in_file_loads_as_default() -> None:
    _write_raw(json.dumps({"output_folder": "   "}).encode())
    assert config.load_settings().output_folder == ""
