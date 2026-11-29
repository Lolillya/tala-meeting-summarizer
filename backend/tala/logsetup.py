"""Logging for the real process (`python -m tala`): a rotating UTF-8 file plus stderr.

Safety: a log line never carries a traceback. SDK exceptions chain the request headers (the API
key) in `__cause__`, so `SafeFormatter` writes only the exception type. Request lines come from
the catch-all middleware (path only, no query string); uvicorn's access log is off.
"""

import logging
import sys
import threading
from pathlib import Path
from typing import Any

from tala import config

FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
MAX_BYTES = 1_000_000
BACKUPS = 3


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Formatter caches the text in record.exc_text: another handler's formatter may have put
        # a real traceback there. Never write it, and leave the record as we found it.
        cached = record.exc_text
        record.exc_text = None
        try:
            return super().format(record)
        finally:
            record.exc_text = cached

    def formatException(self, ei: Any) -> str:
        return f"[{getattr(ei[0], '__name__', 'Exception')}: traceback not logged]"

    def formatStack(self, stack_info: str) -> str:
        return ""


def install_excepthooks() -> None:
    """Unhandled exceptions are logged as their type only (an SDK exception's `__cause__` can
    carry the API key header)."""
    log = logging.getLogger("tala")

    def on_thread(a: threading.ExceptHookArgs) -> None:
        if a.exc_type is SystemExit:  # the default hook ignores it too
            return
        log.error(
            "unhandled %s in thread %s",
            getattr(a.exc_type, "__name__", "Exception"),
            getattr(a.thread, "name", "?"),
        )

    sys.excepthook = lambda t, _v, _tb: log.error("unhandled %s", t.__name__)
    threading.excepthook = on_thread
    sys.unraisablehook = lambda u: log.error(
        "unraisable %s", getattr(u.exc_type, "__name__", "Exception")
    )


def log_file() -> Path:
    return config.data_dir() / "logs" / "tala.log"


def log_config() -> dict[str, Any]:
    """A `logging.config.dictConfig` dict, passed to uvicorn as `log_config`. Creates the folder."""
    import anthropic  # noqa: F401, PLC0415  # its import reads ANTHROPIC_LOG: pin the levels after

    path = log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"safe": {"()": f"{__name__}.SafeFormatter", "format": FORMAT}},
        "handlers": {
            "file": {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(path),
                "maxBytes": MAX_BYTES,
                "backupCount": BACKUPS,
                "encoding": "utf-8",
                "formatter": "safe",
            },
            "stderr": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stderr",
                "formatter": "safe",
            },
        },
        "root": {"level": "INFO", "handlers": ["file", "stderr"]},
        # uvicorn's loggers have no handlers of their own: they propagate to the root above.
        "loggers": {
            "uvicorn": {"level": "INFO"},
            "uvicorn.error": {"level": "INFO"},
            "uvicorn.access": {"level": "WARNING"},
            # At DEBUG these log the request body, which is the transcript.
            "anthropic": {"level": "WARNING"},
            "httpx": {"level": "WARNING"},
            "httpx2": {"level": "WARNING"},
        },
    }
