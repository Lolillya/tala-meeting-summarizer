"""Whisper model download (B12): the one "ensure model" step shared by the download route and the
transcription job (B13).

Models live in `transcription.models_dir()` as a Hugging Face cache layout, the same place
`transcription.model_ready` and `load_whisper` look (`cache_dir` / `download_root`). A download is
single-flight per model: one lock per name, so a transcription that needs a model that is being
downloaded waits for it and then finds it ready.
"""

import errno
import logging
import shutil
import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import faster_whisper.utils
import httpx2
import huggingface_hub.errors

from tala import transcription
from tala.audio_files import is_disk_full
from tala.jobs import JobContext, JobError
from tala.options import WHISPER_MODELS

log = logging.getLogger(__name__)

POLL_S = 0.5  # seconds between progress checks; tests shorten it
MB = 1024 * 1024
NO_INTERNET_MESSAGE = (
    "Tala couldn't reach the model download. Check your internet connection, then try again."
)
DISK_FULL_MESSAGE = (
    "This PC doesn't have enough free space for the {name} model. Free up space, then try again."
)
FAILED_MESSAGE = "Tala couldn't download the Whisper model. Check your connection and try again."
CANCELLED_MESSAGE = "Tala closed before the download finished. Try again."

_NETWORK_ERRNOS = frozenset(
    {
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.ECONNABORTED,
        errno.ENETUNREACH,
        errno.ENETDOWN,
        errno.EHOSTUNREACH,
        errno.ETIMEDOUT,
        # Windows socket errors: network down, unreachable, reset, aborted, timed out, refused
        10050,
        10051,
        10053,
        10054,
        10060,
        10061,
        10064,
        10065,
    }
)
_NETWORK_TYPES = (
    httpx2.TransportError,
    huggingface_hub.errors.LocalEntryNotFoundError,  # hub's "can't connect and nothing cached"
    huggingface_hub.errors.OfflineModeIsEnabled,
    socket.gaierror,
    ConnectionError,
    TimeoutError,
)

_locks: dict[str, threading.Lock] = {}
# Per model: how many download attempts ended and how the last one ended (None = success), so a
# job that waited out a failed attempt reports that failure instead of downloading again.
_attempts: dict[str, tuple[int, JobError | None]] = {}
_locks_guard = threading.Lock()
# Held across "look for a running job + submit" so two POSTs give one job.
submit_lock = threading.Lock()


def _lock_for(name: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


def known(name: str) -> bool:
    return any(name == n for n, _ in WHISPER_MODELS)


def _size_bytes(name: str) -> int:
    return next(mb for n, mb in WHISPER_MODELS if n == name) * MB


def _cache_folder(name: str) -> Path:
    repo = faster_whisper.utils._MODELS.get(name) or f"Systran/faster-whisper-{name}"
    return transcription.models_dir() / ("models--" + repo.replace("/", "--"))


def _folder_bytes(folder: Path) -> int:
    total = 0
    for p in folder.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:  # a file moved by the hub mid-scan
            continue
    return total


def _chain(exc: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        yield cur
        cur = cur.__cause__ or cur.__context__


def is_network_error(exc: BaseException) -> bool:
    """True when `exc` or anything in its cause chain is a connect, DNS or timeout failure."""
    return any(
        isinstance(e, _NETWORK_TYPES) or (isinstance(e, OSError) and e.errno in _NETWORK_ERRNOS)
        for e in _chain(exc)
    )


def _is_disk_full(exc: BaseException) -> bool:
    return any(isinstance(e, OSError) and is_disk_full(e) for e in _chain(exc))


def _disk_full_error(name: str, free: int) -> JobError:
    return JobError(
        "MODEL_DOWNLOAD_FAILED",
        DISK_FULL_MESSAGE.format(name=name),
        {"whisper_model": name, "free_bytes": free, "required_bytes": _size_bytes(name)},
    )


def _remove_partials(folder: Path) -> None:
    # Not recursive: the hub keeps unfinished files in blobs/, and a junction can't lead us out.
    for p in (folder / "blobs").glob("*.incomplete"):
        p.unlink(missing_ok=True)


def _cleanup(name: str, folder: Path, existed: bool) -> None:
    """Remove only what this download created: the whole folder if it wasn't there before,
    otherwise just the unfinished files. Never touches another model's folder."""
    try:
        if not existed:
            shutil.rmtree(folder, ignore_errors=True)
            shutil.rmtree(folder.parent / ".locks" / folder.name, ignore_errors=True)
        else:
            _remove_partials(folder)
    except OSError as e:
        log.warning("cleanup of the %s model download failed: %s", name, type(e).__name__)


def _download(name: str, ctx: JobContext, cancel_code: str) -> None:
    folder = _cache_folder(name)
    existed = folder.exists()
    total = _size_bytes(name)
    transcription.models_dir().mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(transcription.models_dir()).free
    if free < total:
        raise _disk_full_error(name, free)
    try:  # leftovers of an earlier attempt; a Windows lock may keep one, then the hub resumes it
        _remove_partials(folder)
    except OSError as e:
        log.warning(
            "could not remove old partial files of the %s model: %s", name, type(e).__name__
        )
    errors: list[BaseException] = []
    finished = threading.Event()

    def run() -> None:
        try:
            faster_whisper.utils.download_model(
                name, cache_dir=str(transcription.models_dir()), local_files_only=False
            )
        except BaseException as e:  # noqa: BLE001 - handed to the job thread below
            errors.append(e)
        finally:
            finished.set()

    threading.Thread(target=run, name=f"tala-model-{name}", daemon=True).start()
    last = 0
    while not finished.wait(POLL_S):
        if ctx.cancelled:
            # A thread can't be killed: it is a daemon and ends with the process.
            _cleanup(name, folder, existed)
            raise JobError(cancel_code, CANCELLED_MESSAGE, {"whisper_model": name})
        pct = min(99, _folder_bytes(folder) * 100 // max(total, 1)) if folder.exists() else 0
        if pct != last:
            last = pct
            ctx.update(percent=pct)
    if errors:
        err = errors[0]
        log.error("model download %s failed: %s", name, type(err).__name__)
        _cleanup(name, folder, existed)
        if _is_disk_full(err):
            raise _disk_full_error(name, shutil.disk_usage(transcription.models_dir()).free)
        if is_network_error(err):
            raise JobError("NO_INTERNET", NO_INTERNET_MESSAGE) from None
        raise JobError("MODEL_DOWNLOAD_FAILED", FAILED_MESSAGE, {"whisper_model": name}) from None
    if not transcription.model_ready(name):  # finished, but the weights aren't there
        _cleanup(name, folder, existed)
        raise JobError("MODEL_DOWNLOAD_FAILED", FAILED_MESSAGE, {"whisper_model": name})


def ensure_model(name: str, ctx: JobContext, cancel_code: str = "MODEL_DOWNLOAD_FAILED") -> None:
    """Make sure model `name` is on disk. Returns at once if it is; otherwise downloads it,
    reporting stage `downloading_model` with a percent (also while waiting for another job's
    download). Raises `JobError` NO_INTERNET or MODEL_DOWNLOAD_FAILED (partial files removed), or
    `cancel_code` if the job was cancelled. Safe to call from several jobs: the second caller waits
    for the first, then finds the model ready or reports the failure it just waited out."""
    if transcription.model_ready(name):
        return
    with _locks_guard:
        seen = _attempts.get(name, (0, None))[0]
    ctx.update(stage="downloading_model", percent=0, message=f"Downloading the {name} model")
    with _lock_for(name):
        if transcription.model_ready(name):
            return
        if ctx.cancelled:
            raise JobError(cancel_code, CANCELLED_MESSAGE, {"whisper_model": name})
        with _locks_guard:
            count, last = _attempts.get(name, (0, None))
        if count > seen and last is not None:
            raise JobError(last.code, last.message, dict(last.details))
        failure: JobError | None = None
        try:
            _download(name, ctx, cancel_code)
        except JobError as e:
            failure = e
            raise
        finally:
            if not ctx.cancelled:  # a shutdown is not the model's fault
                with _locks_guard:
                    _attempts[name] = (count + 1, failure)
