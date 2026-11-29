"""Logging for the real process (`python -m tala`): a rotating UTF-8 file plus stderr.

Safety: a log line never carries a traceback. SDK exceptions chain the request headers (the API
key) in `__cause__`, so `SafeFormatter` writes only the exception type. Request lines come from
the catch-all middleware (path only, no query string); uvicorn's access log is off.
"""

import logging
from pathlib import Path
from typing import Any

from tala import config

FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
MAX_BYTES = 1_000_000
BACKUPS = 3


class SafeFormatter(logging.Formatter):
    def formatException(self, ei: Any) -> str:
        return f"[{ei[0].__name__}: traceback not logged]"

    def formatStack(self, stack_info: str) -> str:
        return ""


def log_file() -> Path:
    return config.data_dir() / "logs" / "tala.log"


def log_config() -> dict[str, Any]:
    """A `logging.config.dictConfig` dict, passed to uvicorn as `log_config`. Creates the folder."""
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
        },
    }
