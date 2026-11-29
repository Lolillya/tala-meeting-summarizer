# ruff: noqa: F401, F811
"""Phase 3 gate R1 fixes: error schema, log hygiene, key text, Anthropic URL, small guards."""

import json
import logging
import logging.config
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tala import config, devices, logsetup, openapi, storage, summary
from tala.api import routes_audio
from tala.api.app import create_app
from tests.fakes.claude import FakeAnthropic
from tests.test_api_meetings import WAV, M, _env, api, hub, root, runner, seed, wav_meeting
from tests.test_events_jobs import RecordingHub


def _schema(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setenv("TALA_SESSION_TOKEN", "x" * 32)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")
    schema: dict[str, Any] = create_app().openapi()
    return schema


def test_every_error_response_is_error_response(monkeypatch: pytest.MonkeyPatch) -> None:
    schema = _schema(monkeypatch)
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert "ValidationError" not in schema["components"]["schemas"]
    assert "HTTPValidationError" not in json.dumps(schema)
    seen = 0
    for path, ops in schema["paths"].items():
        for method, op in ops.items():
            for code, resp in op["responses"].items():
                if code[0] in "45":
                    ref = resp["content"]["application/json"]["schema"]["$ref"]
                    assert ref.endswith("/ErrorResponse"), (method, path, code)
                    seen += 1
    assert seen > 50


def test_committed_dump_matches_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    dump = Path(__file__).parents[2] / "docs" / "openapi.json"
    assert json.loads(dump.read_text(encoding="utf-8")) == json.loads(
        json.dumps(_schema(monkeypatch))
    )


def test_anthropic_debug_log_never_reaches_tala_log(
    monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    import anthropic._utils._logs as sdk_logs

    names = ("anthropic", "httpx", "httpx2")
    saved = {n: logging.getLogger(n).level for n in names}
    try:
        monkeypatch.setenv("ANTHROPIC_LOG", "debug")
        sdk_logs.setup_logging()  # what the SDK does at import
        logging.config.dictConfig(logsetup.log_config())
        for n in ("anthropic._base_client", "httpx2", "httpx"):
            logging.getLogger(n).debug("request body: SECRET TRANSCRIPT")
        for h in logging.getLogger().handlers:
            h.flush()
        text = logsetup.log_file().read_text(encoding="utf-8")
        assert "SECRET TRANSCRIPT" not in text
    finally:
        for n, level in saved.items():
            logging.getLogger(n).setLevel(level)


def test_invalid_key_message_points_at_the_environment() -> None:
    import anthropic
    import httpx2

    resp = httpx2.Response(401, request=httpx2.Request("POST", "https://x.invalid"))
    err = summary._map_error(anthropic.AuthenticationError("bad", response=resp, body=None))
    assert err.code == "API_KEY_INVALID"
    assert "ANTHROPIC_API_KEY" in err.message and "restart Tala" in err.message
    assert "Settings" not in err.message


def test_prompt_keeps_due_dates_as_said() -> None:
    assert "Write due dates exactly as they were said" in summary.SYSTEM_PROMPT
    assert "Not stated" in summary.SYSTEM_PROMPT


def test_base_url_is_fixed_even_when_the_env_says_otherwise(
    monkeypatch: pytest.MonkeyPatch, fake_claude: FakeAnthropic
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://evil.invalid")
    seen: dict[str, object] = {}

    def make(*_a: object, **kw: object) -> FakeAnthropic:
        seen.update(kw)
        return fake_claude

    monkeypatch.setattr("anthropic.Anthropic", make)
    summary.generate_summary(
        "Me: hi", your_name="Ana", model="claude-sonnet-5-5", title="t", date="d"
    )
    assert seen["base_url"] == "https://api.anthropic.com"


def test_soundcheck_pyaudio_failure_is_no_audio_device(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise OSError("PortAudio init failed")

    monkeypatch.setattr(devices, "new_pyaudio", boom)
    r = api.post("/api/v1/soundcheck")
    assert r.status_code == 409 and r.json()["error"]["code"] == "NO_AUDIO_DEVICE"
    assert not devices.soundcheck_active()


def test_websocket_is_refused(api: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect), api.websocket_connect("/api/v1/health"):
        pass


def test_origin_with_a_wildcard_host_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", "x" * 32)
    for bad in ("https://*.evil.com", "https://*", "http://a*b"):
        monkeypatch.setenv("TALA_ALLOWED_ORIGIN", bad)
        with pytest.raises(config.ConfigError):
            config.allowed_origin()


def test_audio_is_served_only_from_a_tala_folder(
    api: TestClient, wav_meeting: storage.Meeting, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert api.get(f"{M}/{wav_meeting.id}/audio/me").status_code == 200
    monkeypatch.setattr(routes_audio, "is_tala_folder", lambda _f: False)
    r = api.get(f"{M}/{wav_meeting.id}/audio/me")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_unwritable_output_folder_logs_name_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / "Secret Meeting Title"
    folder.mkdir()

    def boom(*_a: object, **_k: object) -> None:
        raise OSError(13, "denied", str(folder))

    monkeypatch.setattr("tempfile.TemporaryFile", boom)
    with caplog.at_level(logging.DEBUG), pytest.raises(config.OutputFolderError):
        config.validate_output_folder(folder)
    assert str(tmp_path) not in caplog.text and "Secret Meeting Title" in caplog.text
