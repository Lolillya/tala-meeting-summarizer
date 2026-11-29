"""QA probes for B7: auth, CORS, error handler, logging edge cases."""

import http.client
import logging
import socket
import threading
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn
from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException as StarletteHTTPException

from tala.api import routes_audio, routes_health
from tala.api.app import ROUTERS, create_app

TOKEN = "t" * 40
ORIGIN = "app://tala"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
FAKE_KEY = "sk-ant-api03-FAKEKEYFAKEKEY"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


def dep_boom() -> None:
    raise RuntimeError(f"bad key {FAKE_KEY}")


# The tests below add a stub audio route; the real one (B15) would answer first.
STUB_ROUTERS = [r for r in ROUTERS if r is not routes_audio.router]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)
    app: FastAPI = create_app(STUB_ROUTERS)

    @app.get("/api/v1/_plain")
    def plain() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/api/v1/meetings/m1/audio/me")
    def audio() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/api/v1/_body")
    def body(b: Body) -> dict[str, str]:
        return {"name": b.name}

    @app.get("/api/v1/_depboom", dependencies=[Depends(dep_boom)])
    def depboom() -> None: ...

    @app.get("/api/v1/_keyleak")
    def keyleak() -> None:
        try:
            raise ValueError(f"headers x-api-key: {FAKE_KEY}")
        except ValueError as e:
            raise RuntimeError("wrapped") from e

    @app.get("/api/v1/_stream")
    def stream() -> StreamingResponse:
        def gen() -> Iterator[bytes]:
            yield b"first"
            raise RuntimeError(f"mid-stream {FAKE_KEY}")

        return StreamingResponse(gen())

    @app.get("/api/v1/_http400")
    def http400() -> None:
        raise StarletteHTTPException(400, "x")

    @app.get("/api/v1/_http413")
    def http413() -> None:
        raise StarletteHTTPException(413, "x")

    return TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)


def code(r: Any) -> str:
    return str(r.json()["error"]["code"])


# ---- token edge cases ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "value", ["Bearer ", "Bearer", "Bearer  ", "Basic " + TOKEN, f"Bearer x{TOKEN}", TOKEN[:-1]]
)
def test_bad_authorization_values_are_401(client: TestClient, value: str) -> None:
    r = client.get("/api/v1/_plain", headers={"Authorization": value})
    assert r.status_code == 401 and code(r) == "UNAUTHORIZED"


@pytest.mark.parametrize("value", [f"bearer {TOKEN}", f"BEARER {TOKEN}", f"Bearer  {TOKEN}"])
def test_scheme_case_and_spaces_are_accepted(client: TestClient, value: str) -> None:
    assert client.get("/api/v1/_plain", headers={"Authorization": value}).status_code == 200


def test_two_authorization_headers_wrong_first_is_not_a_bypass(client: TestClient) -> None:
    r = client.get(
        "/api/v1/_plain",
        headers=[
            (b"Authorization", b"Bearer wrong"),
            (b"Authorization", AUTH["Authorization"].encode()),
        ],
    )
    assert r.status_code == 401


def test_audio_route_header_and_query_both_checked(client: TestClient) -> None:
    ok = client.get(
        f"/api/v1/meetings/m1/audio/me?token={TOKEN}", headers={"Authorization": "Bearer wrong"}
    )
    assert ok.status_code == 200  # a valid token in either place is enough
    both_bad = client.get(
        "/api/v1/meetings/m1/audio/me?token=a", headers={"Authorization": "Bearer b"}
    )
    assert both_bad.status_code == 401
    assert client.get("/api/v1/meetings/m1/audio/me?token=").status_code == 401
    assert client.get(f"/api/v1/meetings/m1/audio/me?token={TOKEN}x").status_code == 401
    assert client.get(f"/api/v1/meetings/m1/audio/me?token={TOKEN[:-1]}").status_code == 401


def test_token_in_path_or_encoded_does_not_authorize(client: TestClient) -> None:
    for path in (f"/api/v1/_plain/{TOKEN}", f"/api/v1/_plain;token={TOKEN}", "/api/v1/%5Fplain"):
        assert client.get(path, follow_redirects=False).status_code in (401, 404, 307)
    # a percent-encoded token in the query decodes to the real one on the audio route
    assert client.get(f"/api/v1/meetings/m1/audio/me?token=%74{TOKEN[1:]}").status_code == 200


def test_trailing_slash_never_skips_auth(client: TestClient) -> None:
    for path in ("/api/v1/_plain/", "/api/v1/_body/", f"/api/v1/_plain/?token={TOKEN}"):
        assert client.get(path, follow_redirects=False).status_code != 200
    assert client.get("/api/v1/_plain/", follow_redirects=True).status_code == 401


def test_health_variants(client: TestClient) -> None:
    assert client.head("/api/v1/health").status_code in (200, 405)
    assert client.get("/health", headers=AUTH).status_code == 404
    r = client.get("/api/v1/health", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 200  # health ignores a bad token by design
    assert set(r.json()) == {"status", "version", "api_version"}


def test_unauthenticated_unknown_route_is_401(client: TestClient) -> None:
    r = client.get("/api/v1/nope")
    assert r.status_code == 401 and code(r) == "UNAUTHORIZED"
    assert client.get("/api/v1/nope", headers=AUTH).status_code == 404


@pytest.mark.parametrize("kwargs", [{"json": {"bad": 1}}, {"json": {}}])
def test_unauthenticated_post_is_401_never_422(client: TestClient, kwargs: dict[str, Any]) -> None:
    r = client.post("/api/v1/_body", **kwargs)
    assert r.status_code == 401, r.text
    assert "fields" not in r.text


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00bad"])
def test_unauthenticated_malformed_body_is_401(client: TestClient, content: bytes) -> None:
    r = client.post("/api/v1/_body", content=content, headers={"Content-Type": "application/json"})
    assert r.status_code == 401


# ---- validation / bodies -------------------------------------------------------------------


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00bad", b"", b"[]"])
def test_bad_bodies_are_validation_errors(client: TestClient, content: bytes) -> None:
    r = client.post(
        "/api/v1/_body", content=content, headers={**AUTH, "Content-Type": "application/json"}
    )
    assert r.status_code == 422 and code(r) == "VALIDATION_ERROR"
    assert set(r.json()["error"]["details"]) == {"fields"}
    assert "not json" not in r.text


def test_invalid_utf8_in_json_string_is_bad_request(client: TestClient) -> None:
    r = client.post(
        "/api/v1/_body",
        content=b'{"name": "' + bytes([0xFF]) + b'"}',
        headers={**AUTH, "Content-Type": "application/json"},
    )
    assert r.status_code == 400 and code(r) == "BAD_REQUEST"


def test_wrong_content_type_is_validation_error(client: TestClient) -> None:
    r = client.post("/api/v1/_body", headers={**AUTH, "Content-Type": "text/plain"}, content=b"x")
    assert r.status_code == 422 and code(r) == "VALIDATION_ERROR"


# ---- error handler -------------------------------------------------------------------------


def test_dependency_exception_is_internal_error_and_clean(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get("/api/v1/_depboom", headers=AUTH)
    assert r.status_code == 500 and code(r) == "INTERNAL_ERROR"
    assert FAKE_KEY not in r.text and FAKE_KEY not in caplog.text


def test_exception_chain_with_key_never_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = client.get("/api/v1/_keyleak", headers=AUTH)
    assert r.status_code == 500
    assert "FAKEKEY" not in r.text and "FAKEKEY" not in caplog.text
    assert "Traceback" not in caplog.text


def test_exception_in_stream_after_headers_leaks_nothing(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        try:
            text = client.get("/api/v1/_stream", headers=AUTH).text
        except Exception as e:  # connection aborted mid-body is acceptable
            text = str(e)
    assert FAKE_KEY not in text
    assert "FAKEKEY" not in caplog.text


def test_http_400_is_not_internal_error(client: TestClient) -> None:
    assert code(client.get("/api/v1/_http400", headers=AUTH)) == "BAD_REQUEST"


def test_http_413_is_not_internal_error(client: TestClient) -> None:
    r = client.get("/api/v1/_http413", headers=AUTH)
    assert r.status_code == 413 and code(r) == "BAD_REQUEST"


def test_http_exception_keeps_error_shape(client: TestClient) -> None:
    r = client.get("/api/v1/_http400", headers=AUTH)
    assert r.status_code == 400
    assert set(r.json()["error"]) == {"code", "message", "details"}


def test_every_error_is_json_with_one_shape(client: TestClient) -> None:
    for r in (
        client.get("/api/v1/_plain"),
        client.get("/api/v1/missing", headers=AUTH),
        client.post("/api/v1/health", headers=AUTH),
        client.get("/api/v1/_depboom", headers=AUTH),
        client.post("/api/v1/_body", headers=AUTH, json={}),
    ):
        assert r.headers["content-type"].startswith("application/json")
        assert set(r.json()) == {"error"}


def test_docs_and_openapi_are_off(client: TestClient) -> None:
    for p in ("/docs", "/redoc", "/openapi.json", "/api/v1/openapi.json"):
        assert client.get(p, headers=AUTH).status_code == 404


# ---- logging -------------------------------------------------------------------------------


def test_logs_never_contain_token_or_headers(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        client.get("/api/v1/_plain", headers=AUTH)
        client.get(f"/api/v1/meetings/m1/audio/me?token={TOKEN}&x=1")
        client.get("/api/v1/_plain", headers={"Authorization": "Bearer wrongtoken123"})
    ours = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("tala"))
    assert TOKEN not in ours and "wrongtoken123" not in ours and "Bearer" not in ours
    assert "GET /api/v1/_plain -> 200" in ours
    assert "GET /api/v1/_plain -> 401" in ours


# ---- CORS ----------------------------------------------------------------------------------


def pre(client: TestClient, **h: str) -> Any:
    base = {"Origin": ORIGIN, "Access-Control-Request-Method": "GET"}
    return client.options("/api/v1/_plain", headers={**base, **h})


@pytest.mark.parametrize(
    "origin", ["APP://TALA", "app://tala/", "app://tala:1", "http://app://tala"]
)
def test_cors_origin_must_match_exactly(client: TestClient, origin: str) -> None:
    r = client.get("/api/v1/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in r.headers
    assert "access-control-allow-origin" not in pre(client, Origin=origin).headers


def test_cors_preflight_rejects_other_method_and_header(client: TestClient) -> None:
    assert pre(client, **{"Access-Control-Request-Method": "PUT"}).status_code == 400
    assert pre(client, **{"Access-Control-Request-Headers": "X-Evil"}).status_code == 400
    ok = pre(client, **{"Access-Control-Request-Headers": "authorization, content-type"})
    assert ok.status_code == 200


def test_cors_no_credentials_vary_origin_and_no_wildcard(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"Origin": ORIGIN})
    assert r.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-credentials" not in r.headers
    assert "origin" in r.headers.get("vary", "").lower()
    p = pre(client)
    assert "access-control-allow-credentials" not in p.headers
    assert p.headers["access-control-allow-origin"] != "*"
    assert "origin" in p.headers.get("vary", "").lower()


def test_vary_origin_even_for_disallowed_origin(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"Origin": "http://evil.example"})
    assert "origin" in r.headers.get("vary", "").lower()


def test_cors_headers_on_401_and_404(client: TestClient) -> None:
    for path in ("/api/v1/_plain", "/api/v1/missing"):
        r = client.get(path, headers={"Origin": ORIGIN})
        assert r.headers["access-control-allow-origin"] == ORIGIN


def test_cors_does_not_replace_the_token(client: TestClient) -> None:
    assert client.get("/api/v1/_plain", headers={"Origin": ORIGIN}).status_code == 401


# ---- Host header (DNS rebinding) -----------------------------------------------------------


def test_foreign_host_header_is_rejected(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"Host": "evil.example"})
    assert r.status_code == 400


# ---- default-deny route inventory ----------------------------------------------------------


def test_every_route_but_health_is_401_without_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)
    dummy = APIRouter()
    dummy.add_api_route("/things", lambda: {}, methods=["GET"])
    dummy.add_api_route("/things/{id}", lambda id: {}, methods=["GET", "PATCH", "DELETE"])
    dummy.add_api_route("/meetings/{id}/audio/me", lambda id: {}, methods=["GET"])
    dummy.add_api_route("/meetings/{id}/audio/me/x", lambda id: {}, methods=["GET"])
    for routers in ((routes_health.router, dummy), ROUTERS):
        app = create_app(routers)
        c = TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False)
        for route in app.routes:
            if not isinstance(route, APIRoute):
                continue
            path = route.path.replace("{id}", "abc")
            for method in route.methods or ():
                r = c.request(method, path)
                if (method, path) == ("GET", "/api/v1/health"):
                    assert r.status_code == 200
                else:
                    assert r.status_code == 401, (method, path)
    assert c.get("/api/v1/things/abc?token=" + TOKEN).status_code == 401


def test_query_token_only_on_the_audio_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)
    dummy = APIRouter()
    dummy.add_api_route("/meetings/{id}/audio/me/x", lambda id: {}, methods=["GET"])
    dummy.add_api_route("/meetings/{id}/audio/me", lambda id: {}, methods=["GET", "POST"])
    c = TestClient(create_app([dummy]), base_url="http://127.0.0.1")
    assert c.get(f"/api/v1/meetings/a/audio/me?token={TOKEN}").status_code == 200
    assert c.get(f"/api/v1/meetings/a/audio/me/x?token={TOKEN}").status_code == 401
    assert c.post(f"/api/v1/meetings/a/audio/me?token={TOKEN}").status_code == 401


def test_foreign_host_with_token_is_rejected_and_localhost_allowed(client: TestClient) -> None:
    assert client.get("/api/v1/_plain", headers={**AUTH, "Host": "evil.example"}).status_code == 400
    assert client.get("/api/v1/health", headers={"Host": "localhost:8000"}).status_code == 200


def test_405_keeps_allow_header(client: TestClient) -> None:
    r = client.delete("/api/v1/_plain", headers=AUTH)
    assert code(r) == "METHOD_NOT_ALLOWED" and "GET" in r.headers["allow"]


def test_cors_exposes_content_disposition(client: TestClient) -> None:
    r = client.get("/api/v1/health", headers={"Origin": ORIGIN})
    assert "content-disposition" in r.headers["access-control-expose-headers"].lower()


# ---- real uvicorn: a mid-stream exception must not reach any log ----------------------------


def test_uvicorn_midstream_exception_logs_no_key(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", ORIGIN)
    app = create_app()

    @app.get("/api/v1/_leak")
    def leak() -> StreamingResponse:
        def gen() -> Iterator[bytes]:
            yield b"first"
            try:
                raise ValueError(f"headers x-api-key: {FAKE_KEY}")
            except ValueError as e:
                raise RuntimeError("wrapped") from e

        return StreamingResponse(gen())

    # The bound, listening socket queues our request until the server accepts: no polling needed.
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, log_config=None, access_log=False, lifespan="off", log_level="debug")
    )
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]))
    with caplog.at_level(logging.DEBUG):
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/v1/_leak", headers=AUTH)
            try:
                conn.getresponse().read()
            except (http.client.HTTPException, OSError):
                pass  # the truncated stream is expected
            conn.close()
        finally:
            server.should_exit = True
            thread.join(10)
            sock.close()
    assert not thread.is_alive()
    captured = capfd.readouterr()
    everything = caplog.text + captured.out + captured.err
    assert "unexpected RuntimeError" in caplog.text
    assert "FAKEKEY" not in everything and "x-api-key" not in everything
    assert "Traceback" not in everything
