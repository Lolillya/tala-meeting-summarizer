# ruff: noqa: F811
"""B12 QA probes for the Whisper model download. Same rules as test_models.py: the download is
always a fake, no real network, no sleeps (Events and the hub's wait_for)."""

import errno
import logging
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import faster_whisper.utils
import httpx2
import huggingface_hub.errors as hf_errors
import pytest
from fastapi.testclient import TestClient

from tala import models, options, transcription
from tala.jobs import JobRunner
from tests.test_events_jobs import RecordingHub
from tests.test_models import (  # noqa: F401  (fixtures are used by name)
    URL,
    WAIT,
    FakeDownload,
    env,
    fake_dl,
    token_env,
)

Env = tuple[TestClient, RecordingHub, JobRunner]
FAKE_TOKEN = "hf_FAKEtoken1234567890secret"


def _hf(cls: type[hf_errors.HfHubHTTPError], msg: str) -> hf_errors.HfHubHTTPError:
    req = httpx2.Request("GET", "https://huggingface.co/x")
    return cls(msg, response=httpx2.Response(401, request=req))


def _make_ready(fake: FakeDownload, name: str) -> Path:
    snap = fake.folder(name) / "snapshots" / "rev"
    snap.mkdir(parents=True, exist_ok=True)
    (snap / "model.bin").write_bytes(b"w")
    return snap


def _failed(hub: RecordingHub, count: int = 1) -> dict[str, Any]:
    return hub.wait_for("job.failed", count)[count - 1].data


def _junction(link: Path, target: Path) -> bool:
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    return r.returncode == 0


# ------------------------------------------------------------------ names


@pytest.mark.parametrize(
    "name",
    ["Tiny", "TINY", "tiny.en", "large", "large-v2", "small.EN", "tiny%20", "%2e%2e", "..",
     "tıny", "tiny​", "..%5Cx", "tiny%00", "x" * 5000, "é"],
)  # fmt: skip
def test_names_outside_the_list_are_404_and_start_nothing(
    env: Env, fake_dl: FakeDownload, name: str
) -> None:
    r = env[0].post(URL.format(name))
    assert r.status_code == 404
    assert fake_dl.calls == [] and env[2].list_active() == []


@pytest.mark.parametrize("name", ["../x", "..\\x", "tiny/", "a/b"])
def test_path_tricks_never_reach_the_downloader(env: Env, fake_dl: FakeDownload, name: str) -> None:
    assert env[0].post(URL.format(name)).status_code in (404, 405)
    assert fake_dl.calls == []


def test_every_listed_model_resolves_to_the_folder_the_hub_uses() -> None:
    """Cleanup deletes exactly models._cache_folder, so it must match the hub's cache name."""
    for name, _ in options.WHISPER_MODELS:
        repo = faster_whisper.utils._MODELS.get(name)
        assert repo, f"{name} is missing from faster_whisper's table"
        assert models._cache_folder(name).name == "models--" + repo.replace("/", "--")
        assert models._cache_folder(name).parent == transcription.models_dir()


def test_cache_folder_falls_back_to_systran_when_the_table_lacks_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(faster_whisper.utils, "_MODELS", {})
    assert models._cache_folder("tiny").name == "models--Systran--faster-whisper-tiny"


# ---------------------------------------------------------------- route


def test_wrong_token_and_wrong_method(env: Env, fake_dl: FakeDownload) -> None:
    client = env[0]
    bad = {"Authorization": "Bearer nope"}
    assert client.post(URL.format("tiny"), headers=bad).status_code == 401
    assert client.get(URL.format("tiny")).status_code == 405
    assert fake_dl.calls == []


def test_queued_job_is_deduplicated_too(env: Env, fake_dl: FakeDownload) -> None:
    """One worker per kind: a second model waits as `queued`; asking again gives the same job."""
    client, hub, runner = env
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    b1 = client.post(URL.format("base")).json()["job_id"]
    job = runner.get(b1)
    assert job is not None and job.state == "queued"
    r = client.post(URL.format("base"))
    assert r.status_code == 202 and r.json()["job_id"] == b1
    fake_dl.go.set()
    hub.wait_for("job.done", 2)


def test_concurrent_posts_give_one_job(env: Env, fake_dl: FakeDownload) -> None:
    client, hub, _ = env
    fake_dl.pause_after_partial = True
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda _: client.post(URL.format("tiny")).json()["job_id"], range(8)))
    assert len(set(ids)) == 1
    fake_dl.go.set()
    hub.wait_for("job.done")
    assert len(fake_dl.calls) == 1


def test_after_a_failure_the_next_post_starts_a_new_job(env: Env, fake_dl: FakeDownload) -> None:
    client, hub, _ = env
    fake_dl.error = httpx2.ConnectError("down")
    a = client.post(URL.format("tiny")).json()["job_id"]
    hub.wait_for("job.failed")
    fake_dl.error = None
    r = client.post(URL.format("tiny"))
    assert r.status_code == 202 and r.json()["job_id"] != a
    hub.wait_for("job.done")
    assert transcription.model_ready("tiny")


def test_ready_flag_flips_in_options_and_status(env: Env) -> None:
    client, hub, _ = env
    default = client.get("/api/v1/status").json()["whisper_model"]
    assert client.get("/api/v1/status").json()["whisper_model_ready"] is False
    client.post(URL.format(default))
    hub.wait_for("job.done")
    assert client.get("/api/v1/status").json()["whisper_model_ready"] is True
    listed = client.get("/api/v1/settings/options").json()["whisper_models"]
    ready = {m["name"]: m["ready"] for m in listed}
    assert ready[default] is True
    assert not any(v for k, v in ready.items() if k != default)


def test_stale_incomplete_file_does_not_stop_a_ready_model_being_ready(
    env: Env, fake_dl: FakeDownload
) -> None:
    snap = _make_ready(fake_dl, "tiny")
    stale = snap.parent.parent / "blobs" / "old.incomplete"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x")
    r = env[0].post(URL.format("tiny"))
    assert r.status_code == 200 and r.json() == {"job_id": None}
    assert stale.exists()  # no download started, so nothing was cleaned


# ------------------------------------------------------------- progress


def test_progress_is_clamped_to_99_while_running_when_the_folder_outgrows_the_size(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    fake_dl.pause_after_partial, fake_dl.partial_mb = True, 400  # tiny is 75 MB
    job_id = client.post(URL.format("tiny")).json()["job_id"]
    assert fake_dl.at_partial.wait(WAIT)
    with hub.cond:
        assert hub.cond.wait_for(
            lambda: any(
                e.name == "job.progress" and e.data["id"] == job_id and e.data["percent"] == 99
                for e in hub.events
            ),
            WAIT,
        )
    fake_dl.go.set()
    hub.wait_for("job.done")
    running = [
        e.data["percent"]
        for e in hub.events
        if e.name == "job.progress" and e.data["state"] == "running"
    ]
    assert max(running) == 99
    assert client.get(f"/api/v1/jobs/{job_id}").json()["percent"] == 100


def test_zero_size_does_not_crash(
    env: Env, fake_dl: FakeDownload, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(models, "WHISPER_MODELS", (("tiny", 0),))
    fake_dl.pause_after_partial, fake_dl.partial_mb = True, 5
    env[0].post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    with env[1].cond:  # a poll (every 5 ms) runs while the download is held; the bug fails here
        env[1].cond.wait_for(lambda: "job.failed" in [e.name for e in env[1].events], 1.0)
    fake_dl.go.set()
    env[1].wait_for("job.done")


# -------------------------------------------------------------- cleanup


def test_failed_download_of_small_leaves_small_en_alone(
    env: Env, fake_dl: FakeDownload, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name that is a prefix of another must not touch the other's folder or .locks entry."""
    monkeypatch.setattr(models, "WHISPER_MODELS", (*options.WHISPER_MODELS, ("small.en", 10)))
    client, hub, _ = env
    sibling = fake_dl.folder("small.en")
    (sibling / "blobs").mkdir(parents=True)
    (sibling / "blobs" / "keep.bin").write_bytes(b"k")
    lock = sibling.parent / ".locks" / sibling.name
    lock.mkdir(parents=True)
    fake_dl.partial_mb, fake_dl.error = 2, ValueError("x")
    client.post(URL.format("small"))
    hub.wait_for("job.failed")
    assert (sibling / "blobs" / "keep.bin").exists() and lock.exists()
    assert not fake_dl.folder("small").exists()


def test_cleanup_of_an_existing_folder_never_follows_a_junction_out(
    env: Env, fake_dl: FakeDownload, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep")
    (outside / "other.incomplete").write_text("keep too")
    folder = fake_dl.folder("tiny")
    folder.mkdir(parents=True)
    if not _junction(folder / "link", outside):
        pytest.skip("cannot create a junction here")
    fake_dl.error = ConnectionError("down")
    env[0].post(URL.format("tiny"))
    env[1].wait_for("job.failed")
    assert (outside / "precious.txt").read_text() == "keep"
    assert (outside / "other.incomplete").read_text() == "keep too"


def test_cleanup_of_a_new_folder_never_follows_a_junction_out(
    env: Env, fake_dl: FakeDownload, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep")
    made: list[bool] = []

    def download(name: str, **kw: Any) -> str:
        if kw.get("local_files_only"):
            raise FileNotFoundError
        folder = fake_dl.folder(name)
        folder.mkdir(parents=True)
        made.append(_junction(folder / "link", outside))
        raise ConnectionError("down")

    monkeypatch.setattr("faster_whisper.utils.download_model", download)
    env[0].post(URL.format("tiny"))
    env[1].wait_for("job.failed")
    if not made or not made[0]:
        pytest.skip("cannot create a junction here")
    assert (outside / "precious.txt").read_text() == "keep"
    assert not fake_dl.folder("tiny").exists()


def test_late_write_after_cancel_does_not_resurrect_the_model(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    runner.shutdown(wait=True, timeout=WAIT)
    hub.wait_for("job.failed")
    fake_dl.go.set()
    for t in [t for t in threading.enumerate() if t.name == "tala-model-tiny"]:
        t.join(WAIT)
    assert not transcription.model_ready("tiny")
    assert not fake_dl.folder("tiny").exists()


def test_cancel_with_an_existing_folder_keeps_finished_files(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    folder = fake_dl.folder("tiny")
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")  # finished by an earlier attempt
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    runner.shutdown(wait=True, timeout=WAIT)
    hub.wait_for("job.failed")
    fake_dl.go.set()
    assert (folder / "config.json").exists()
    assert not list(folder.rglob("*.incomplete"))


def test_finished_without_weights_is_a_failure_and_cleans_up(
    env: Env, fake_dl: FakeDownload, monkeypatch: pytest.MonkeyPatch
) -> None:
    def empty(name: str, **kw: Any) -> str:
        if kw.get("local_files_only"):
            raise FileNotFoundError
        (fake_dl.folder(name) / "snapshots" / "rev").mkdir(parents=True)
        return "x"

    monkeypatch.setattr("faster_whisper.utils.download_model", empty)
    env[0].post(URL.format("tiny"))
    assert _failed(env[1])["error"]["code"] == "MODEL_DOWNLOAD_FAILED"
    assert not fake_dl.folder("tiny").exists()


# --------------------------------------------------- error classification


@pytest.mark.parametrize(
    "exc",
    [
        hf_errors.LocalEntryNotFoundError("offline"),
        hf_errors.OfflineModeIsEnabled("offline"),
        httpx2.ConnectTimeout("t"),
        TimeoutError(),
        OSError(errno.EHOSTUNREACH, "no route"),
    ],
)
def test_offline_errors_report_no_internet(
    env: Env, fake_dl: FakeDownload, exc: BaseException
) -> None:
    fake_dl.error = exc
    env[0].post(URL.format("tiny"))
    err = _failed(env[1])["error"]
    assert err["code"] == "NO_INTERNET" and err["details"] == {}


@pytest.mark.parametrize(
    "exc", [httpx2.ConnectError("x"), httpx2.ReadTimeout("x"), httpx2.RemoteProtocolError("x")]
)
def test_httpx2_transport_errors_report_no_internet(
    env: Env, fake_dl: FakeDownload, exc: BaseException
) -> None:
    fake_dl.error = exc
    env[0].post(URL.format("tiny"))
    assert _failed(env[1])["error"]["code"] == "NO_INTERNET"


@pytest.mark.parametrize(
    "exc",
    [
        _hf(hf_errors.HfHubHTTPError, "401 unauthorized"),
        _hf(hf_errors.RepositoryNotFoundError, "404"),
        _hf(hf_errors.GatedRepoError, "gated"),
        PermissionError(13, "denied"),
    ],
)
def test_hub_http_and_disk_errors_are_model_download_failed(
    env: Env, fake_dl: FakeDownload, exc: BaseException
) -> None:
    """Contract: model_download has only NO_INTERNET and MODEL_DOWNLOAD_FAILED (no DISK_FULL)."""
    fake_dl.error = exc
    env[0].post(URL.format("tiny"))
    err = _failed(env[1])["error"]
    assert err["code"] == "MODEL_DOWNLOAD_FAILED" and err["details"] == {"whisper_model": "tiny"}
    assert not fake_dl.folder("tiny").exists()


def test_exception_text_with_a_token_never_leaks(
    env: Env, fake_dl: FakeDownload, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client, hub, _ = env
    fake_dl.error = _hf(hf_errors.HfHubHTTPError, f"401 Authorization: Bearer {FAKE_TOKEN}")
    job_id = client.post(URL.format("tiny")).json()["job_id"]
    hub.wait_for("job.failed")
    seen = [
        client.get(f"/api/v1/jobs/{job_id}").text,
        caplog.text,
        repr([(e.name, e.data) for e in hub.events]),
    ]
    assert all(FAKE_TOKEN not in s for s in seen)
    assert not [e for e in hub.events if e.name == "job.done"]


def test_disk_full_in_the_cause_chain_gives_a_plain_message_with_sizes(
    env: Env, fake_dl: FakeDownload
) -> None:
    try:
        raise RuntimeError("wrapped") from OSError(errno.ENOSPC, "No space left on device")
    except RuntimeError as e:
        fake_dl.error = e
    env[0].post(URL.format("tiny"))
    err = _failed(env[1])["error"]
    assert err["code"] == "MODEL_DOWNLOAD_FAILED"
    assert err["message"] == models.DISK_FULL_MESSAGE.format(name="tiny")
    assert set(err["details"]) == {"whisper_model", "free_bytes", "required_bytes"}
    assert err["details"]["required_bytes"] == 75 * models.MB
    assert not fake_dl.folder("tiny").exists()


def test_winerror_112_counts_as_disk_full(env: Env, fake_dl: FakeDownload) -> None:
    exc = OSError(0, "disk full")
    exc.winerror = 112  # type: ignore[attr-defined]
    fake_dl.error = exc
    env[0].post(URL.format("tiny"))
    err = _failed(env[1])["error"]
    assert "free space" in err["message"] and "free_bytes" in err["details"]


def test_not_enough_free_space_fails_before_downloading(
    env: Env, fake_dl: FakeDownload, monkeypatch: pytest.MonkeyPatch
) -> None:
    usage = type("U", (), {"free": 10 * models.MB})()
    monkeypatch.setattr(models.shutil, "disk_usage", lambda _p: usage)
    env[0].post(URL.format("tiny"))
    err = _failed(env[1])["error"]
    assert err["details"] == {
        "whisper_model": "tiny",
        "free_bytes": 10 * models.MB,
        "required_bytes": 75 * models.MB,
    }
    assert "free space" in err["message"] and fake_dl.calls == []


def test_job_done_status_is_null(env: Env) -> None:
    env[0].post(URL.format("tiny"))
    assert env[1].wait_for("job.done")[0].data["status"] is None


# ------------------------------------------------------------ ensure_model


def _wait_for_waiter_progress(hub: RecordingHub, job_id: str) -> None:
    with hub.cond:
        assert hub.cond.wait_for(
            lambda: any(
                e.name == "job.progress"
                and e.data["id"] == job_id
                and e.data["stage"] == "downloading_model"
                for e in hub.events
            ),
            WAIT,
        )


def test_waiter_reports_the_failure_it_waited_out_without_downloading_again(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    fake_dl.pause_after_partial, fake_dl.error = True, httpx2.ConnectError("down")
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    waiter = runner.submit("transcribe", lambda ctx: models.ensure_model("tiny", ctx))
    _wait_for_waiter_progress(hub, waiter.id)  # shown while it waits for the lock
    fake_dl.go.set()
    events = hub.wait_for("job.failed", 2)
    assert {e.data["error"]["code"] for e in events} == {"NO_INTERNET"}
    assert len(fake_dl.calls) == 1


def test_a_later_request_downloads_again_after_a_failure(env: Env, fake_dl: FakeDownload) -> None:
    client, hub, runner = env
    fake_dl.error = httpx2.ConnectError("down")
    client.post(URL.format("tiny"))
    hub.wait_for("job.failed")
    fake_dl.error = None  # only a failure that happened while waiting is reused
    runner.submit("transcribe", lambda ctx: models.ensure_model("tiny", ctx))
    hub.wait_for("job.done")
    assert len(fake_dl.calls) == 2


def test_a_cancelled_waiter_stops_at_the_lock_with_the_callers_code(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    waiter = runner.submit(
        "transcribe", lambda ctx: models.ensure_model("tiny", ctx, "TRANSCRIPTION_INTERRUPTED")
    )
    _wait_for_waiter_progress(hub, waiter.id)
    runner.shutdown(wait=True, timeout=WAIT)
    fake_dl.go.set()
    codes = {e.data["job_id"]: e.data["error"]["code"] for e in hub.wait_for("job.failed", 2)}
    assert codes[waiter.id] == "TRANSCRIPTION_INTERRUPTED"
    assert len(fake_dl.calls) == 1


def test_next_attempt_removes_a_stale_partial_while_its_own_file_is_held_open(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, _ = env
    blobs = fake_dl.folder("tiny") / "blobs"
    blobs.mkdir(parents=True)
    stale = blobs / "old.incomplete"
    stale.write_bytes(b"x")
    (blobs / "config.json").write_text("{}")
    fake_dl.hold_open = fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    assert fake_dl.partials_at_start == [] and not stale.exists()
    fake_dl.go.set()
    hub.wait_for("job.done")
    assert (blobs / "config.json").exists()


def test_ensure_model_returns_if_another_job_finished_it_while_waiting(
    env: Env, fake_dl: FakeDownload
) -> None:
    client, hub, runner = env
    fake_dl.pause_after_partial = True
    client.post(URL.format("tiny"))
    assert fake_dl.at_partial.wait(WAIT)
    runner.submit("transcribe", lambda ctx: models.ensure_model("tiny", ctx))
    fake_dl.go.set()
    hub.wait_for("job.done", 2)
    assert len(fake_dl.calls) == 1


def test_ensure_model_downloads_again_when_the_weights_were_deleted(
    env: Env, fake_dl: FakeDownload
) -> None:
    snap = _make_ready(fake_dl, "tiny")
    (snap / "model.bin").unlink()
    snap.rmdir()  # the fake recreates the snapshot dir itself
    env[2].submit("transcribe", lambda ctx: models.ensure_model("tiny", ctx))
    env[1].wait_for("job.done")
    assert len(fake_dl.calls) == 1 and transcription.model_ready("tiny")


def test_a_failed_model_does_not_touch_a_finished_one(env: Env, fake_dl: FakeDownload) -> None:
    client, hub, _ = env
    fake_dl.partial_mb = 1
    client.post(URL.format("tiny"))
    hub.wait_for("job.done")
    fake_dl.error = ValueError("x")
    client.post(URL.format("base"))
    hub.wait_for("job.failed")
    assert transcription.model_ready("tiny") and not fake_dl.folder("base").exists()
