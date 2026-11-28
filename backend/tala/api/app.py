"""App factory. To add routes (B8-B16): create `routes_x.py` with `router = APIRouter()` and
append it to ROUTERS below. Auth is default-deny in middleware: new routes need the Bearer token
with no extra code (only health is open; the audio route also takes `?token=`).

Middleware, outermost first: TrustedHost, CORS, catch-all, auth, router.
"""

from collections.abc import Sequence

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from tala import config
from tala.api import routes_health, routes_settings
from tala.api.errors import install_error_handlers
from tala.api.middleware import AuthMiddleware, CatchAllMiddleware

PREFIX = "/api/v1"
ROUTERS: tuple[APIRouter, ...] = (routes_health.router, routes_settings.router)
# "localhost" is for the dev uvicorn command; Electron uses 127.0.0.1.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]


def create_app(routers: Sequence[APIRouter] = ROUTERS) -> FastAPI:
    # Fail fast on a missing or unsafe token or origin.
    token = config.session_token()
    origin = config.allowed_origin()

    app = FastAPI(title="Tala", docs_url=None, redoc_url=None, openapi_url=None)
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
