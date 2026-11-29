"""POST /shutdown (contract section 4). The work is `begin_shutdown`; `__main__` also calls it
when stdin closes."""

import logging
import threading

from fastapi import APIRouter, FastAPI, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)
router = APIRouter()
_lock = threading.Lock()


class ShutdownOut(BaseModel):
    stopping_recording: bool


def begin_shutdown(app: FastAPI) -> bool:
    """Run the shutdown on its own thread (never the request thread). False if already started.
    `app.state.exit_server`, set by `__main__`, then tells uvicorn to exit; the dev factory
    command has none, so there the workers stop and the process stays up until Ctrl+C."""
    from tala.api.app import shutdown_all  # app imports this module

    with _lock:
        if app.state.shutdown_thread is not None:
            return False

        def run() -> None:
            try:
                shutdown_all(app.state.recorder, app.state.jobs, app.state.hub)
            except Exception as e:  # noqa: BLE001  still exit: Electron is waiting
                log.error("shutdown step failed: %s", type(e).__name__)
            finally:
                if app.state.exit_server:
                    app.state.exit_server()

        app.state.shutdown_thread = threading.Thread(target=run, name="tala-shutdown", daemon=True)
        app.state.shutdown_thread.start()
        return True


@router.post("/shutdown", status_code=202)
def shutdown(request: Request) -> ShutdownOut:
    recording = request.app.state.recorder.current() is not None
    begin_shutdown(request.app)
    return ShutdownOut(stopping_recording=recording)
