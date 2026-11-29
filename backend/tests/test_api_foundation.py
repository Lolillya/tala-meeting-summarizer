import logging
from importlib.metadata import version
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from tala import config
from tala.api import routes_audio
from tala.api.app import ROUTERS, create_app
from tala.api.errors import ApiError

TOKEN = "t" * 40
ORIGIN = "app://tala"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


# The tests below add a stub audio route; the real one (B15) would answer first.
STUB_ROUTERS = [r for r in ROUTERS if r is not routes_audio.router]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)
    app = create_app(STUB_ROUTERS)

    @app.get("/api/v1/_plain")
    def plain() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/v1/meetings/m1/audio/me")
    def audio() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/api/v1/_body")
    def body(b: Body) -> dict[str, str]:
        return {"name": b.name}

    @app.get("/api/v1/_boom")
    def boom() -> None:
        raise RuntimeError("secret-detail sk-ant-LEAK")

    @app.get("/api/v1/_busy")
    def busy() -> None:
        raise ApiError("MEETING_BUSY", "Wait for it to finish.", 409, {"x": 1})

    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)


def assert_error(r: Any, status: int, code: str) -> dict[str, Any]:
    assert r.status_code == status
    err: dict[str, Any] = r.json()["error"]
    assert set(err) == {"code", "message", "details"}
    assert err["code"] == code
    return err


def test_health_needs_no_token(client: TestClient) -> None:
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": version("tala"), "api_version": "1.0"}


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}]
)
def test_missing_or_wrong_token_is_401(client: TestClient, headers: dict[str, str]) -> None:
    assert_error(client.get("/api/v1/_plain", headers=headers), 401, "UNAUTHORIZED")


def test_non_ascii_token_is_401_not_500(client: TestClient) -> None:
    r = client.get("/api/v1/_plain", headers=[(b"Authorization", b"Bearer caf\xc3\xa9")])
    assert_error(r, 401, "UNAUTHORIZED")


def test_valid_token_passes(client: TestClient) -> None:
    assert client.get("/api/v1/_plain", headers=AUTH).status_code == 200


def test_query_token_refused_on_normal_routes(client: TestClient) -> None:
    assert_error(client.get(f"/api/v1/_plain?token={TOKEN}"), 401, "UNAUTHORIZED")


def test_query_token_accepted_on_audio_route_only(client: TestClient) -> None:
    assert client.get(f"/api/v1/meetings/m1/audio/me?token={TOKEN}").status_code == 200
    assert client.get("/api/v1/meetings/m1/audio/me", headers=AUTH).status_code == 200
    assert_error(client.get("/api/v1/meetings/m1/audio/me?token=wrong"), 401, "UNAUTHORIZED")
    assert_error(client.get("/api/v1/meetings/m1/audio/me"), 401, "UNAUTHORIZED")


def test_validation_error_has_fields_and_no_echo(client: TestClient) -> None:
    r = client.post("/api/v1/_body", headers=AUTH, json={"name": ["private"], "extra": "private"})
    err = assert_error(r, 422, "VALIDATION_ERROR")
    assert set(err["details"]["fields"]) == {"name", "extra"}
    assert "private" not in r.text
    r = client.post("/api/v1/_body", headers=AUTH, json={})
    err = assert_error(r, 422, "VALIDATION_ERROR")
    assert err["details"]["fields"] == {"name": "This is required."}


def test_api_error_uses_the_shape(client: TestClient) -> None:
    err = assert_error(client.get("/api/v1/_busy", headers=AUTH), 409, "MEETING_BUSY")
    assert err["details"] == {"x": 1}


def test_unknown_route_and_wrong_method(client: TestClient) -> None:
    assert_error(client.get("/api/v1/missing", headers=AUTH), 404, "NOT_FOUND")
    r = client.post("/api/v1/health", headers=AUTH)
    assert_error(r, 405, "METHOD_NOT_ALLOWED")
    assert "GET" in r.headers["allow"]


def test_unexpected_error_is_internal_and_leaks_nothing(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get("/api/v1/_boom", headers=AUTH)
    err = assert_error(r, 500, "INTERNAL_ERROR")
    assert err["details"]["request_id"] in caplog.text
    for text in (r.text, caplog.text):
        assert "secret-detail" not in text
        assert "LEAK" not in text
        assert "Traceback" not in text
    assert "RuntimeError" in caplog.text
    assert all(rec.exc_info is None for rec in caplog.records)


def test_query_string_never_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        client.get("/api/v1/meetings/m1/audio/me?token=supersecretvalue")
        client.get(f"/api/v1/meetings/m1/audio/me?token={TOKEN}")
    # The test client (httpx) logs its own URL; only Tala's loggers matter here.
    ours = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("tala"))
    assert "/api/v1/meetings/m1/audio/me" in ours
    assert "supersecretvalue" not in ours
    assert TOKEN not in ours
    assert "token=" not in ours


def preflight(client: TestClient, origin: str) -> Any:
    return client.options(
        "/api/v1/_plain",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )


def test_cors_allows_only_the_configured_origin(client: TestClient) -> None:
    assert preflight(client, ORIGIN).headers["access-control-allow-origin"] == ORIGIN
    for bad in ("http://evil.example", "null"):
        assert "access-control-allow-origin" not in preflight(client, bad).headers
    r = client.get("/api/v1/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_header_on_errors_too(client: TestClient) -> None:
    r = client.get("/api/v1/_boom", headers={**AUTH, "Origin": ORIGIN})
    assert r.status_code == 500
    assert r.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("TALA_SESSION_TOKEN", None),
        ("TALA_SESSION_TOKEN", "short"),
        ("TALA_ALLOWED_ORIGIN", None),
        ("TALA_ALLOWED_ORIGIN", "*"),
        ("TALA_ALLOWED_ORIGIN", "null"),
    ],
)
def test_create_app_fails_fast(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str | None
) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(config.ConfigError):
        create_app()
