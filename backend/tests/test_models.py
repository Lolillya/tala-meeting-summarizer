"""B12: Whisper model download job. `faster_whisper.utils.download_model` is always patched
(a fake that writes a Hugging Face style cache folder); no real download, no sleeps. Threads are
gated with Events."""

import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from tala import models, transcription
from tala.api.app import create_app
from tala.jobs import JobContext, JobRunner
from tests.test_events_jobs import AUTH, TOKEN, RecordingHub

WAIT = 10.0
MB = models.MB
URL = "/api/v1/models/whisper/{}/download"


class FakeDownload:
    """Stands in for `download_model`. Writes `chunks` partial bytes, optionally pauses, then
    `model.bin`. Set `error` to fail after the partial write."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.pause_after_partial = False
        self.partial_mb = 0
        self.at_partial = threading.Event()
        self.go = threading.Event()
        self.error: BaseException | None = None
        self.hold_open = False  # keep the partial file open while paused (Windows locks it)
        self.partials_at_start: list[str] = []

    def folder(self, name: str) -> Path:
        return transcription.models_dir() / f"models--Systran--faster-whisper-{name}"

    def __call__(self, size_or_id: str, **kw: Any) -> str:
        snap = self.folder(size_or_id) / "snapshots" / "rev"
        if kw.get("local_files_only"):
            if (snap / "model.bin").is_file():
                return str(snap)
            raise FileNotFoundError("not cached")
        self.calls.append({"name": size_or_id, **kw})
        blobs = snap.parent.parent / "blobs"
        self.partials_at_start = [p.name for p in blobs.glob("*.incomplete")]
        snap.mkdir(parents=True, exist_ok=True)
        blobs.mkdir(exist_ok=True)
        (self.folder(size_or_id).parent / ".locks" / self.folder(size_or_id).name).mkdir(
            parents=True
        )
        f = (blobs / "x.incomplete").open("wb")
        f.truncate(self.partial_mb * MB)  # sparse: reports the size without writing it
        if not self.hold_open:
            f.close()
        try:
            if self.pause_after_partial:
                self.at_partial.set()
                assert self.go.wait(WAIT)
            if self.error:
                raise self.error
            (snap / "model.bin").write_bytes(b"w")
            return str(snap)
        finally:
            f.close()


@pytest.fixture
def token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TALA_SESSION_TOKEN", TOKEN)
    monkeypatch.setenv("TALA_ALLOWED_ORIGIN", "app://tala")


@pytest.fixture
def fake_dl(monkeypatch: pytest.MonkeyPatch) -> FakeDownload:
    fake = FakeDownload()
    monkeypatch.setattr("faster_whisper.utils.download_model", fake)
    monkeypatch.setattr(models, "POLL_S", 0.005)
    return fake


@pytest.fixture
def env(
    token_env: None, fake_dl: FakeDownload
) -> Iterator[tuple[TestClient, RecordingHub, JobRunner]]:
    hub = RecordingHub()
    runner = JobRunner(hub)
    app = create_app(hub=hub, runner=runner)
    with TestClient(app, base_url="http://127.0.0.1", headers=AUTH) as client:
        yield client, hub, runner


def test_unknown_model_is_not_found(env: tuple[TestClient, RecordingHub, JobRunner]) -> None:
    r = env[0].post(URL.format("nope"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_ready_model_returns_200_without_a_job(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    snap = fake_dl.folder("tiny") / "snapshots" / "rev"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"w")
    r = env[0].post(URL.format("tiny"))
    assert r.status_code == 200 and r.json() == {"job_id": None}
    assert fake_dl.calls == [] and env[2].list_active() == []


def test_download_reports_rising_progress_and_finishes(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    fake_dl.pause_after_partial, fake_dl.partial_mb = True, 37  # about 49% of tiny (75 MB)
    assert not transcription.model_ready("tiny")
    r = client.post(URL.format("tiny"))
    assert r.status_code == 202
    job_id = r.json()["job_id"]
    assert fake_dl.at_partial.wait(WAIT)
    with hub.cond:
        assert hub.cond.wait_for(
            lambda: any(
                e.name == "job.progress" and e.data["id"] == job_id and e.data["percent"] == 49
                for e in hub.events
            ),
            WAIT,
        )
    fake_dl.go.set()
    done = hub.wait_for("job.done")[0].data
    assert done["kind"] == "model_download" and done["status"] is None
    pcts = [e.data["percent"] for e in hub.events if e.name == "job.progress"]
    assert pcts == sorted(pcts) and pcts[-1] <= 99 and 49 in pcts
    assert all(
        e.data["stage"] in (None, "downloading_model")
        for e in hub.events
        if e.name == "job.progress"
    )
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["state"] == "done" and job["percent"] == 100 and job["whisper_model"] == "tiny"
    assert transcription.model_ready("tiny")
    (call,) = fake_dl.calls
    assert call["cache_dir"] == str(transcription.models_dir()) and not call["local_files_only"]


def test_second_request_while_downloading_returns_the_same_job(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    fake_dl.pause_after_partial = True
    a = client.post(URL.format("tiny")).json()["job_id"]
    assert fake_dl.at_partial.wait(WAIT)
    r = client.post(URL.format("tiny"))
    assert r.status_code == 202 and r.json()["job_id"] == a
    other = client.post(URL.format("base")).json()["job_id"]  # a different model is its own job
    assert other != a
    fake_dl.go.set()
    hub.wait_for("job.done", 2)
    assert sorted(c["name"] for c in fake_dl.calls) == ["base", "tiny"]


def test_no_internet_removes_partial_files(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    fake_dl.partial_mb = 5
    fake_dl.error = httpx2.ConnectError("boom")
    other = fake_dl.folder("base")
    other.mkdir(parents=True)
    (other / "keep.txt").write_text("x")
    job_id = client.post(URL.format("tiny")).json()["job_id"]
    ev = hub.wait_for("job.failed")[0].data
    assert ev["error"]["code"] == "NO_INTERNET"
    assert "internet" in ev["error"]["message"]
    assert not fake_dl.folder("tiny").exists()
    assert not (fake_dl.folder("tiny").parent / ".locks" / fake_dl.folder("tiny").name).exists()
    assert (other / "keep.txt").exists()
    assert client.get(f"/api/v1/jobs/{job_id}").json()["state"] == "failed"


def test_other_failure_is_model_download_failed(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    fake_dl.error = ValueError("secret detail")
    client.post(URL.format("tiny"))
    err = hub.wait_for("job.failed")[0].data["error"]
    assert err["code"] == "MODEL_DOWNLOAD_FAILED" and err["details"] == {"whisper_model": "tiny"}
    assert "secret detail" not in err["message"]
    assert not fake_dl.folder("tiny").exists()


def test_failed_retry_keeps_finished_files_and_removes_only_unfinished(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    folder = fake_dl.folder("tiny")
    (folder / "blobs").mkdir(parents=True)
    (folder / "blobs" / "config.json").write_text("{}")  # left by an earlier attempt
    (folder / "snapshots" / "rev").mkdir(parents=True, exist_ok=True)
    fake_dl.error = ConnectionError("down")
    # the fake does snap.mkdir(parents=True) without exist_ok, so give it a clean snapshot dir
    (folder / "snapshots" / "rev").rmdir()
    client.post(URL.format("tiny"))
    hub.wait_for("job.failed")
    assert (folder / "blobs" / "config.json").exists()
    assert not list(folder.rglob("*.incomplete"))


@pytest.mark.parametrize(
    "exc, expected",
    [
        (socket.gaierror(11001, "no such host"), True),
        (OSError(10060, "timed out"), True),
        (httpx2.ReadTimeout("slow"), True),
        (ConnectionResetError(), True),
        (ValueError("x"), False),
        (OSError(28, "No space left on device"), False),
    ],
)
def test_network_error_classification(exc: BaseException, expected: bool) -> None:
    assert models.is_network_error(exc) is expected


def test_network_error_found_in_cause_chain() -> None:
    try:
        try:
            raise socket.gaierror(11001, "no such host")
        except OSError as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as outer:
        assert models.is_network_error(outer)


def test_ensure_model_is_single_flight_with_the_route(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)

    def work(ctx: JobContext) -> None:
        models.ensure_model("tiny", ctx)  # what B13's transcribe job does

    runner.submit("transcribe", work)
    fake_dl.go.set()
    hub.wait_for("job.done", 2)
    assert len(fake_dl.calls) == 1


def test_ensure_model_when_ready_does_nothing(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    _, hub, runner = env
    snap = fake_dl.folder("tiny") / "snapshots" / "rev"
    snap.mkdir(parents=True)
    (snap / "model.bin").write_bytes(b"w")
    runner.submit("transcribe", lambda ctx: models.ensure_model("tiny", ctx))
    hub.wait_for("job.done")
    assert fake_dl.calls == []
    assert not any(
        e.data.get("stage") == "downloading_model" for e in hub.events if e.name == "job.progress"
    )


def test_ensure_model_reports_the_downloading_stage_in_a_transcribe_job(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    _, hub, runner = env
    runner.submit("transcribe", lambda ctx: models.ensure_model("base", ctx))
    hub.wait_for("job.done")
    stages = [e.data["stage"] for e in hub.events if e.name == "job.progress"]
    assert "downloading_model" in stages and transcription.model_ready("base")


def test_shutdown_cancels_the_download_and_removes_partial_files(
    env: tuple[TestClient, RecordingHub, JobRunner], fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    runner.shutdown(wait=True, timeout=WAIT)
    err = hub.wait_for("job.failed")[0].data["error"]
    assert err["code"] == "MODEL_DOWNLOAD_FAILED"
    assert not fake_dl.folder("tiny").exists()
    fake_dl.go.set()  # let the abandoned download thread end


def test_download_route_needs_the_token(token_env: None, fake_dl: FakeDownload) -> None:
    client = TestClient(create_app(), base_url="http://127.0.0.1")
    assert client.post(URL.format("tiny")).status_code == 401
    assert fake_dl.calls == []
