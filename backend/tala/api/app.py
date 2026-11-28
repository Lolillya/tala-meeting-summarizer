"""App factory. To add routes (B8-B16): create `routes_x.py` with `router = APIRouter()` and
append it to ROUTERS below. Auth is default-deny in middleware: new routes need the Bearer token
with no extra code (only health is open; the audio route also takes `?token=`).

Middleware, outermost first: TrustedHost, CORS, catch-all, auth, router.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from tala import config
from tala.api import routes_devices, routes_events, routes_health, routes_jobs, routes_settings
from tala.api.errors import install_error_handlers
from tala.api.middleware import AuthMiddleware, CatchAllMiddleware
from tala.events import EventHub
from tala.jobs import JobRunner

PREFIX = "/api/v1"
ROUTERS: tuple[APIRouter, ...] = (
    routes_health.router,
    routes_settings.router,
    routes_events.router,
    routes_jobs.router,
    routes_devices.router,
)
# "localhost" is for the dev uvicorn command; Electron uses 127.0.0.1.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SHUTDOWN_TIMEOUT_S = 5.0


def close_streams_and_stop(
    runner: JobRunner, hub: EventHub, timeout: float = SHUTDOWN_TIMEOUT_S
) -> None:
    """End every open /events stream, then stop the job workers (waiting up to `timeout`).
    POST /shutdown calls this before telling uvicorn to exit: uvicorn waits for open
    connections before it runs the lifespan shutdown, so an open stream would hang it."""
    try:
        hub.close()
    finally:
        runner.shutdown(wait=True, timeout=timeout)


def create_app(
    routers: Sequence[APIRouter] = ROUTERS,
    *,
    hub: EventHub | None = None,
    runner: JobRunner | None = None,
) -> FastAPI:
    # Each app owns its hub and runner (app.state.hub, app.state.jobs): no globals.
    # Fail fast on a missing or unsafe token or origin.
    token = config.session_token()
    origin = config.allowed_origin()

    hub = hub or EventHub()
    runner = runner or JobRunner(hub)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            close_streams_and_stop(runner, hub, SHUTDOWN_TIMEOUT_S)

    app = FastAPI(title="Tala", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.hub = hub
    app.state.jobs = runner
    install_error_handlers(app)
    for router in routers:
        app.include_router(router, prefix=PREFIX)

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
