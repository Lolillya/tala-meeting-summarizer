# ruff: noqa: F401, F811
"""Q1: the app and docs/api-contract.md agree (contract section 7.4).

The endpoint tables in section 4 (and `GET /events` in section 5) are parsed from the contract
itself, so a route added, removed or renamed on one side fails here. Checks:
- every contract method + path exists in the app, and the app has no route the contract lacks;
- every status code the contract writes for a route is declared in the app's OpenAPI;
- each route answers its documented success code for valid fake input (fakes only: no jobs run,
  no network);
- every route except GET /health refuses a request without the token.
Fixtures come from `test_api_meetings`. Path parameter names differ (`{id}` vs `{meeting_id}`),
so both sides are compared with every `{...}` turned into `{}`.
"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from tala import fsutil, storage
from tala.api.app import PREFIX, ROUTERS, create_app
from tala.jobs import JobRunner
from tests.fakes.claude import FakeAnthropic
from tests.test_api_meetings import (
    WAV,
    _env,
    anon,
    api,
    hub,
    root,
    runner,
    seed,
)
from tests.test_events_jobs import RecordingHub
from tests.test_models import FakeDownload
from tests.test_recording import _release_devices, registry

CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "api-contract.md"
ROW = re.compile(r"^\|\s*(GET|POST|PATCH|PUT|DELETE)\s*\|\s*`([^`]+)`\s*\|(.*)\|\s*$")
CODE = re.compile(r"`(\d{3})\b")
# Not exercised live here: GET /events is an endless stream and POST /shutdown ends the process.
# Their behaviour is covered by test_events_jobs.py and test_main.py; here they are only declared.
DECLARED_ONLY = {"GET /events", "POST /shutdown"}
# The one route the contract does not list: a hidden HEAD twin of the audio GET (include_in_schema
# is False), so a player can probe the file. It is behind the same auth. Any other extra fails.
HEAD_TWINS = {"HEAD /api/v1/meetings/{}/audio/{}"}
BODY = "## Overview\nThe team agreed to ship offline recording.\n"
SEGS = [
    storage.StoredSegment(1, 2, "me", "Hello there"),
    storage.StoredSegment(3, 4, "others", "Hi, let's start"),
]


def norm(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path)


def parse_contract() -> dict[str, list[str]]:
    """{"GET /health": ["200"], ...}: the status codes written in each Response cell."""
    text = CONTRACT.read_text(encoding="utf-8")
    start, end = text.index("## 4. Endpoints"), text.index("## 5. Live events")
    found: dict[str, list[str]] = {}
    for line in text[start:end].splitlines():
        m = ROW.match(line)
        if m:
            method, path, rest = m.groups()
            cell = rest.rsplit("|", 1)[-1]
            found[f"{method} {norm(path)}"] = CODE.findall(cell)
    assert "GET /events" not in found, "GET /events is documented in section 5, not 4"
    assert re.search(r"`GET /events`", text[end:]), "contract section 5 lost `GET /events`"
    found["GET /events"] = ["200"]
    return found


CONTRACT_ROUTES = parse_contract()


def app_routes() -> set[str]:
    """Every route object in the app's routers. Walking the routers (not only the OpenAPI)
    also catches a route hidden with include_in_schema=False."""
    out: set[str] = set()
    for router in ROUTERS:
        for r in router.routes:
            assert isinstance(r, APIRoute), f"unexpected route type {r!r}"
            out |= {f"{m} {norm(PREFIX + r.path)}" for m in r.methods or ()}
    return out


def contract_keys() -> set[str]:
    return {k.replace(" ", f" {PREFIX}", 1) for k in CONTRACT_ROUTES}


@pytest.fixture(scope="module")
def openapi() -> dict[str, Any]:
    import os

    os.environ["TALA_SESSION_TOKEN"] = "c" * 40
    os.environ["TALA_ALLOWED_ORIGIN"] = "app://tala"
    try:
        return create_app().openapi()
    finally:
        os.environ.pop("TALA_SESSION_TOKEN")
        os.environ.pop("TALA_ALLOWED_ORIGIN")


# ---------- the contract parses sensibly ----------


def test_the_parser_found_the_whole_contract() -> None:
    assert len(CONTRACT_ROUTES) >= 26, sorted(CONTRACT_ROUTES)  # v1.1 documents 26
    for key, codes in CONTRACT_ROUTES.items():
        assert any(c.startswith("2") for c in codes), f"{key}: no success code parsed"


# ---------- paths and methods, both directions ----------


def test_every_contract_route_exists_in_the_app() -> None:
    missing = sorted(contract_keys() - app_routes())
    assert not missing, f"in the contract but not in the app: {missing}"


def test_the_app_has_no_route_the_contract_lacks() -> None:
    extra = sorted(app_routes() - contract_keys() - HEAD_TWINS)
    assert not extra, f"in the app but not in the contract (health and shutdown included): {extra}"


def test_the_openapi_schema_lists_the_same_routes(openapi: dict[str, Any]) -> None:
    listed = {
        f"{m.upper()} {norm(p)}"
        for p, item in openapi["paths"].items()
        for m in item
        if m in ("get", "post", "patch", "put", "delete")
    }
    assert listed == app_routes() - HEAD_TWINS == contract_keys()


def test_the_dumped_schema_in_docs_is_current(openapi: dict[str, Any]) -> None:
    import json

    dumped = json.loads((CONTRACT.parent / "openapi.json").read_text(encoding="utf-8"))
    assert dumped["paths"].keys() == openapi["paths"].keys(), "run: python -m tala.openapi"
    for p, item in openapi["paths"].items():
        assert item.keys() == dumped["paths"][p].keys(), p


# ---------- status codes ----------


@pytest.mark.parametrize("key", sorted(CONTRACT_ROUTES))
def test_every_documented_status_code_is_declared(key: str, openapi: dict[str, Any]) -> None:
    method, path = key.split(" ", 1)
    declared = next(
        item[method.lower()]["responses"]
        for p, item in openapi["paths"].items()
        if norm(p) == f"{PREFIX}{path}" and method.lower() in item
    )
    # 401 is added by the auth middleware, not by a route, so it is never in the schema.
    missing = [c for c in CONTRACT_ROUTES[key] if c not in declared and c != "401"]
    assert not missing, (
        f"{key}: the contract says {CONTRACT_ROUTES[key]}, declared {sorted(declared)}"
    )


# ---------- every route answers its success code ----------


def seeded(root: Path, status: storage.MeetingStatus, *, summary: bool = False) -> storage.Meeting:
    m = seed(root, "Weekly sync", status=status, files={"mic.wav": WAV, "computer.wav": WAV[::-1]})
    for track, name in (("me", "mic.wav"), ("others", "computer.wav")):
        storage.upsert_track(m.id, track, file=name, device_name="dev")
    storage.replace_segments(m.id, SEGS)
    if summary:
        fsutil.write_text_atomic(Path(m.folder_path) / "summary.md", "# Weekly sync\n\n" + BODY)
        storage.update_meeting(m.id, summary_markdown=BODY, summary_model="claude-sonnet-5-5")
    return m


class Ctx:
    def __init__(self, api: TestClient, root: Path, hub: RecordingHub) -> None:
        self.api, self.root, self.hub = api, root, hub

    def url(self, path: str) -> str:
        return f"{PREFIX}{path}"

    def start_recording(self) -> Any:
        return self.api.post(
            self.url("/recordings"),
            json={"title": "Budget check-in", "consent_confirmed": True},
        )


def _soundcheck_then_stop(c: Ctx) -> Any:
    r = c.api.post(c.url("/soundcheck"))
    assert r.status_code == 200, r.text
    return r


def _stop_recording(c: Ctx) -> Any:
    assert c.start_recording().status_code == 201
    r = c.api.post(c.url("/recordings/current/stop"))
    c.hub.wait_for("recording.stopped")  # the stop thread has closed and converted the files
    return r


def _get_job(c: Ctx) -> Any:
    m = seeded(c.root, "transcript_ready")
    job = c.api.post(c.url(f"/meetings/{m.id}/summary")).json()["job_id"]
    return c.api.get(c.url(f"/jobs/{job}"))


def _with(status: storage.MeetingStatus, call: Callable[[Ctx, storage.Meeting], Any], **kw: Any):
    return lambda c: call(c, seeded(c.root, status, **kw))


LIVE: dict[str, Callable[[Ctx], Any]] = {
    "GET /health": lambda c: c.api.get(c.url("/health")),
    "GET /status": lambda c: c.api.get(c.url("/status")),
    "GET /settings": lambda c: c.api.get(c.url("/settings")),
    "PATCH /settings": lambda c: c.api.patch(c.url("/settings"), json={"your_name": "Maria"}),
    "GET /settings/options": lambda c: c.api.get(c.url("/settings/options")),
    "POST /models/whisper/{}/download": lambda c: c.api.post(
        c.url("/models/whisper/tiny/download")
    ),
    "GET /devices": lambda c: c.api.get(c.url("/devices")),
    "POST /soundcheck": _soundcheck_then_stop,
    "DELETE /soundcheck": lambda c: c.api.delete(c.url("/soundcheck")),
    "POST /recordings": lambda c: c.start_recording(),
    "GET /recordings/current": lambda c: (
        c.start_recording(),
        c.api.get(c.url("/recordings/current")),
    )[1],
    "POST /recordings/current/stop": _stop_recording,
    "GET /meetings": lambda c: c.api.get(c.url("/meetings"), params={"q": "weekly"}),
    "GET /meetings/{}": _with("done", lambda c, m: c.api.get(c.url(f"/meetings/{m.id}"))),
    "PATCH /meetings/{}": _with(
        "done", lambda c, m: c.api.patch(c.url(f"/meetings/{m.id}"), json={"title": "New title"})
    ),
    "DELETE /meetings/{}": _with("done", lambda c, m: c.api.delete(c.url(f"/meetings/{m.id}"))),
    "GET /meetings/{}/transcript": _with(
        "transcript_ready", lambda c, m: c.api.get(c.url(f"/meetings/{m.id}/transcript"))
    ),
    "GET /meetings/{}/audio/{}": _with(
        "done", lambda c, m: c.api.get(c.url(f"/meetings/{m.id}/audio/me"))
    ),
    "POST /meetings/{}/transcribe": _with(
        "transcription_failed", lambda c, m: c.api.post(c.url(f"/meetings/{m.id}/transcribe"))
    ),
    "POST /meetings/{}/summary": _with(
        "transcript_ready", lambda c, m: c.api.post(c.url(f"/meetings/{m.id}/summary"))
    ),
    "GET /meetings/{}/export": _with(
        "done",
        lambda c, m: c.api.get(c.url(f"/meetings/{m.id}/export"), params={"format": "md"}),
        summary=True,
    ),
    "POST /meetings/{}/export/save": _with(
        "done", lambda c, m: c.api.post(c.url(f"/meetings/{m.id}/export/save")), summary=True
    ),
    "GET /jobs": lambda c: c.api.get(c.url("/jobs")),
    "GET /jobs/{}": _get_job,
}


def test_every_route_is_checked_live_or_declared_only() -> None:
    assert set(LIVE) | DECLARED_ONLY == set(CONTRACT_ROUTES)
    assert not set(LIVE) & DECLARED_ONLY


@pytest.fixture
def quiet_jobs(runner: JobRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    """Jobs are accepted and finish at once without doing the work (that is tested elsewhere)."""
    real = runner.submit
    monkeypatch.setattr(
        runner, "submit", lambda kind, work, **kw: real(kind, lambda ctx: "transcript_ready", **kw)
    )


@pytest.mark.parametrize("key", sorted(LIVE))
def test_route_answers_its_documented_success_code(
    key: str,
    api: TestClient,
    root: Path,
    hub: RecordingHub,
    quiet_jobs: None,
    fake_audio: Any,
    registry: dict[str, str],
    fake_claude: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("faster_whisper.utils.download_model", FakeDownload())  # no real lookup
    first_success = next(c for c in CONTRACT_ROUTES[key] if c.startswith("2"))
    resp = LIVE[key](Ctx(api, root, hub))
    assert resp.status_code == int(first_success), f"{key}: {resp.status_code} {resp.text[:300]}"
    if resp.status_code == 204:
        assert resp.content == b""
    elif resp.headers["content-type"].startswith("application/json"):
        resp.json()  # a success body that is not JSON would break the client


def test_recordings_current_is_200_null_when_idle(api: TestClient) -> None:
    r = api.get(f"{PREFIX}/recordings/current")
    assert (r.status_code, r.json()) == (
        200,
        None,
    )  # contract: "200 null when nothing is recording"


def test_ready_model_download_is_200_null_job(
    api: TestClient, quiet_jobs: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeDownload()
    monkeypatch.setattr("faster_whisper.utils.download_model", fake)
    snap = fake.folder("tiny") / "snapshots" / "rev"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"w")
    r = api.post(f"{PREFIX}/models/whisper/tiny/download")
    assert (r.status_code, r.json()) == (200, {"job_id": None})  # the contract's second code


def test_audio_range_request_is_206(api: TestClient, root: Path) -> None:
    m = seeded(root, "done")
    r = api.get(f"{PREFIX}/meetings/{m.id}/audio/me", headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and len(r.content) == 10  # contract: "200 or 206"


# ---------- auth ----------


@pytest.mark.parametrize("key", sorted(CONTRACT_ROUTES))
def test_only_health_works_without_the_token(key: str, anon: TestClient) -> None:
    method, path = key.split(" ", 1)
    url = PREFIX + path.replace("{}", "x").replace("/audio/x", "/audio/me")
    r = anon.request(method, url)
    if key == "GET /health":
        assert r.status_code == 200
    else:
        assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED", key
