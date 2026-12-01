import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tala import config, status, transcription
from tala.api.app import create_app
from tala.config import Settings

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
KEY = "sk-ant-SECRET-VALUE-123"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    monkeypatch.setattr(transcription, "model_ready", lambda name: name == "small")
    return TestClient(create_app(), base_url="http://127.0.0.1", headers=AUTH)


def fields(r: Any) -> dict[str, str]:
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    return r.json()["error"]["details"]["fields"]


def test_get_first_run_has_absolute_default_folder(client: TestClient) -> None:
    body = client.get("/api/v1/settings").json()
    assert body == {
        "your_name": "Me",
        "whisper_model": "small",
        "language": None,
        "claude_model": "claude-sonnet-5-5",
        "output_folder": str(config.default_output_folder()),
        "api_key_set": False,
    }
    assert Path(body["output_folder"]).is_absolute()


def test_requires_token(client: TestClient) -> None:
    bad = {"Authorization": "Bearer no"}
    for method, path in [
        ("get", "/settings"),
        ("patch", "/settings"),
        ("get", "/status"),
        ("get", "/settings/options"),
    ]:
        assert getattr(client, method)("/api/v1" + path, headers=bad).status_code == 401


def test_patch_persists_across_app_instances(client: TestClient, tmp_path: Path) -> None:
    folder = tmp_path / "out"
    folder.mkdir()
    r = client.patch(
        "/api/v1/settings",
        json={
            "your_name": "  Maria  ",
            "whisper_model": "base",
            "language": "tl",
            "output_folder": str(folder),
        },
    )
    assert r.status_code == 200
    assert r.json()["your_name"] == "Maria"
    again = TestClient(create_app(), base_url="http://127.0.0.1", headers=AUTH)
    assert again.get("/api/v1/settings").json() == r.json()
    assert config.load_settings().language == "tl"


def test_patch_language_null_resets(client: TestClient) -> None:
    client.patch("/api/v1/settings", json={"language": "en"})
    r = client.patch("/api/v1/settings", json={"language": None})
    assert r.status_code == 200 and r.json()["language"] is None


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"whisper_model": "huge"}, "whisper_model"),
        ({"claude_model": "gpt"}, "claude_model"),
        ({"language": "xx"}, "language"),
        ({"your_name": "   "}, "your_name"),
        ({"your_name": "x" * 61}, "your_name"),
        ({"your_name": None}, "your_name"),
        ({"your_name": 5}, "your_name"),
        ({"api_key_set": True}, "api_key_set"),
        ({"theme": "dark"}, "theme"),
    ],
)
def test_patch_rejects_bad_values(client: TestClient, body: dict[str, Any], field: str) -> None:
    assert field in fields(client.patch("/api/v1/settings", json=body))
    assert config.load_settings() == Settings()


def test_patch_name_boundaries(client: TestClient) -> None:
    assert client.patch("/api/v1/settings", json={"your_name": "x" * 60}).status_code == 200
    assert client.patch("/api/v1/settings", json={"your_name": " a "}).json()["your_name"] == "a"


@pytest.mark.parametrize(
    "folder",
    ["relative", "", "Z:/nope/missing", r"\\host\share\x", "//host/share/x", r"\\?\C:\x", "C:foo"],
)
def test_patch_bad_folder(client: TestClient, folder: str) -> None:
    assert "output_folder" in fields(
        client.patch("/api/v1/settings", json={"output_folder": folder})
    )
    assert config.load_settings().output_folder == ""


def test_patch_unwritable_folder(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deny(p: Path) -> None:
        raise config.OutputFolderError(p, "Tala can't save to this folder. Pick another one.")

    monkeypatch.setattr(config, "validate_output_folder", deny)
    f = fields(client.patch("/api/v1/settings", json={"output_folder": str(tmp_path)}))
    assert f == {"output_folder": "Tala can't save to this folder. Pick another one."}


def test_patch_locked_file_is_plain_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(_c: Any) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(config, "update_settings", locked)
    r = client.patch("/api/v1/settings", json={"your_name": "A"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "FILE_IN_USE"


def test_patch_never_overwrites_unreadable_file(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    config.save_settings(Settings(your_name="Keep"))
    before = config.settings_path().read_text(encoding="utf-8")
    real = Path.read_text

    def deny(self: Path, *a: Any, **k: Any) -> str:
        if self.name == "settings.json":
            raise PermissionError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", deny)
    monkeypatch.setattr("tala.fsutil.RETRY_DELAY", 0)
    r = client.patch("/api/v1/settings", json={"your_name": "New"})
    assert r.status_code == 409
    monkeypatch.setattr(Path, "read_text", real)
    assert config.settings_path().read_text(encoding="utf-8") == before


def test_invalid_stored_values_fall_back_per_field() -> None:
    config.settings_path().parent.mkdir(parents=True)
    config.settings_path().write_text(
        json.dumps(
            {
                "your_name": "x" * 99,
                "whisper_model": "huge",
                "language": "xx",
                "claude_model": "old",
                "output_folder": " C:\\keep ",
            }
        ),
        encoding="utf-8",
    )
    assert config.load_settings() == Settings(output_folder="C:\\keep")


def test_api_key_follows_env_and_never_leaks(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.get("/api/v1/settings").json()["api_key_set"] is False
    assert client.get("/api/v1/status").json()["api_key_set"] is False
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    bodies = [
        client.get("/api/v1/settings"),
        client.patch("/api/v1/settings", json={"your_name": "A"}),
        client.patch("/api/v1/settings", json={"api_key_set": KEY}),
        client.get("/api/v1/settings/options"),
        client.get("/api/v1/status"),
    ]
    assert all(KEY not in b.text for b in bodies)
    assert bodies[0].json()["api_key_set"] is True
    assert bodies[4].json()["api_key_set"] is True
    assert KEY not in config.settings_path().read_text(encoding="utf-8")


def test_options(client: TestClient) -> None:
    body = client.get("/api/v1/settings/options").json()
    models = {m["name"]: m for m in body["whisper_models"]}
    assert list(models) == ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"]
    assert [n for n, m in models.items() if m["ready"]] == ["small"]
    assert [n for n, m in models.items() if m["recommended"]] == ["small"]
    assert body["claude_models"] == [{"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5"}]
    assert body["languages"][0] == {"code": None, "label": "Detect automatically"}


def test_status_defaults_and_seam(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/api/v1/status").json() == {
        "api_key_set": False,
        "whisper_model": "small",
        "whisper_model_ready": True,
        "recording": False,
        "soundcheck": False,
    }
    client.patch("/api/v1/settings", json={"whisper_model": "tiny"})
    monkeypatch.setattr(status, "recording_active", lambda: True)
    s = client.get("/api/v1/status").json()
    assert s["whisper_model"] == "tiny" and s["whisper_model_ready"] is False
    assert s["recording"] is True


def test_settings_file_stays_in_data_dir(client: TestClient) -> None:
    client.patch("/api/v1/settings", json={"your_name": "A"})
    assert str(config.settings_path()).startswith(os.environ["TALA_DATA_DIR"])


def test_changing_the_output_folder_keeps_the_old_one_private(
    client: TestClient, tmp_path: Path
) -> None:
    old = config.effective_output_folder(config.load_settings())
    folder = tmp_path / "out"
    folder.mkdir()
    r = client.patch("/api/v1/settings", json={"output_folder": str(folder)})
    assert r.status_code == 200 and "past_output_folders" not in r.json()
    assert config.load_settings().past_output_folders == (str(old),)
    assert "past_output_folders" not in client.get("/api/v1/settings").json()
