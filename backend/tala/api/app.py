"""App factory. To add routes (B8-B16): create `routes_x.py` with `router = APIRouter()` and
append it to ROUTERS below. Auth is default-deny in middleware: new routes need the Bearer token
with no extra code (only health is open; the audio route also takes `?token=`).

Middleware, outermost first: TrustedHost, CORS, catch-all, auth, router.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from tala import config, devices, recovery
from tala.api import (
    routes_audio,
    routes_devices,
    routes_events,
    routes_export,
    routes_health,
    routes_jobs,
    routes_meetings,
    routes_models,
    routes_recording,
    routes_settings,
    routes_shutdown,
    routes_summary,
    routes_transcribe,
)
from tala.api.errors import ErrorResponse, install_error_handlers
from tala.api.middleware import AuthMiddleware, CatchAllMiddleware
from tala.events import EventHub
from tala.jobs import JobRunner
from tala.pipeline_transcribe import make_transcribe_work, on_transcribe_failed
from tala.recording import Recorder

log = logging.getLogger(__name__)
PREFIX = "/api/v1"
ROUTERS: tuple[APIRouter, ...] = (
    routes_health.router,
    routes_settings.router,
    routes_events.router,
    routes_jobs.router,
    routes_devices.router,
    routes_recording.router,
    routes_models.router,
    routes_meetings.router,
    routes_export.router,
    routes_audio.router,
    routes_transcribe.router,
    routes_summary.router,
    routes_shutdown.router,
)
# "localhost" is for the dev uvicorn command; Electron uses 127.0.0.1.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
# One deadline for the whole shutdown. Electron kills the backend after 30 s: 22 s here plus
# uvicorn's 3 s graceful wait (__main__) leaves a margin.
SHUTDOWN_BUDGET_S = 22.0
SHUTDOWN_TIMEOUT_S = 5.0  # cap for the workers
RECORDER_SHUTDOWN_TIMEOUT_S = 20.0


def close_streams_and_stop(
    runner: JobRunner, hub: EventHub, timeout: float = SHUTDOWN_TIMEOUT_S
) -> None:
    """End every open /events stream, then stop the job workers (waiting up to `timeout`).
    Part of `shutdown_all`. Uvicorn waits for open connections before it runs the lifespan
    shutdown, so an open stream would hang it."""
    try:
        hub.close()
    finally:
        runner.shutdown(wait=True, timeout=timeout)


def shutdown_all(
    recorder: Recorder,
    runner: JobRunner,
    hub: EventHub,
    recorder_timeout: float = RECORDER_SHUTDOWN_TIMEOUT_S,
    runner_timeout: float = SHUTDOWN_TIMEOUT_S,
    budget: float = SHUTDOWN_BUDGET_S,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """The one shutdown order: save a recording in progress, end the /events streams, stop the
    job workers. The lifespan uses it, and B18's POST /shutdown calls it before telling uvicorn
    to exit. Safe to call twice. A sound check is stopped first so the mic is released.
    Everything shares one `budget`: the recorder gets at most `recorder_timeout` of it, the
    workers whatever is left (at most `runner_timeout`)."""
    deadline = clock() + budget
    try:
        try:
            # Outside the budget: it waits on devices._audio_lock, normally held only briefly.
            devices.stop_soundcheck("request")
        finally:
            recorder.shutdown(max(0.0, min(recorder_timeout, deadline - clock())))
    finally:
        left = max(0.0, deadline - clock())
        close_streams_and_stop(runner, hub, min(runner_timeout, left))


def _recover_at_startup() -> None:
    """B17. Never let a recovery problem stop Tala from starting."""
    try:
        recovery.recover()
    except Exception as e:  # noqa: BLE001
        log.error("start-up recovery failed: %s", type(e).__name__)


# Declared once so FastAPI doesn't add its own 422 (HTTPValidationError): ours is ErrorResponse.
_COMMON_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "UNAUTHORIZED"},
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR (details.fields)"},
    500: {"model": ErrorResponse, "description": "INTERNAL_ERROR"},
}


def create_app(
    routers: Sequence[APIRouter] = ROUTERS,
    *,
    hub: EventHub | None = None,
    runner: JobRunner | None = None,
    recorder: Recorder | None = None,
) -> FastAPI:
    # Each app owns its hub, runner and recorder (app.state.*): no globals.
    # Fail fast on a missing or unsafe token or origin.
    token = config.session_token()
    origin = config.allowed_origin()

    hub = hub or EventHub()
    runner = runner or JobRunner(hub)
    recorder = recorder or Recorder(
        hub.publish,
        runner,
        transcribe_work_factory=make_transcribe_work,
        transcribe_on_failed=on_transcribe_failed,
    )

    @asynccontextmanager
    async def lifespan(a: FastAPI) -> AsyncIterator[None]:
        try:
            await asyncio.to_thread(_recover_at_startup)  # before any route serves or job runs
            yield
        finally:
            t = a.state.shutdown_thread
            if t is None:
                shutdown_all(recorder, runner, hub)
            else:  # begin_shutdown is mid-save: wait, or uvicorn's exit kills its daemon threads
                await asyncio.to_thread(t.join, SHUTDOWN_BUDGET_S)

    app = FastAPI(title="Tala", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.hub = hub
    app.state.jobs = runner
    app.state.recorder = recorder
    app.state.shutdown_thread = None  # set by routes_shutdown.begin_shutdown
    app.state.exit_server = None  # set by __main__: tells uvicorn to exit
    install_error_handlers(app)
    for router in routers:
        # /health is open and takes no input: it can only fail with a 500.
        errors: dict[int | str, dict[str, Any]] = (
            {500: _COMMON_ERRORS[500]} if router is routes_health.router else _COMMON_ERRORS
        )
        app.include_router(router, prefix=PREFIX, responses=errors)

    # add_middleware puts each one outside the previous, so add innermost first.
    app.add_middleware(AuthMiddleware, token=token)
    app.add_middleware(CatchAllMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Content-Disposition"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
    return app
