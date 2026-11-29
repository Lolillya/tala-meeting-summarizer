"""Pure-ASGI middleware: the catch-all (log + 500) and default-deny auth.

Pure ASGI (not `@app.middleware("http")`) so errors raised after the response started, in
streaming bodies and background tasks, are caught too.
"""

import logging
import re
import secrets
import uuid
from urllib.parse import parse_qs

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tala.api.errors import error_response, internal_error, unauthorized

log = logging.getLogger(__name__)

HEALTH_PATH = "/api/v1/health"
_AUDIO_PATH = re.compile(r"^/api/v1/meetings/[^/]+/audio/(me|others)$")


class CatchAllMiddleware:
    """Logs "METHOD path -> status" and turns any exception into the contract's 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 0

        async def tracking_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as e:
            # Type and id only: SDK exceptions carry request headers (the API key) in __cause__.
            request_id = uuid.uuid4().hex[:12]
            log.error("unexpected %s in request %s", type(e).__name__, request_id)
            if not status:
                status = 500
                await internal_error(request_id)(scope, receive, send)
        # scope["path"] has no query string, so the token never reaches the log.
        log.info("%s %s -> %d", scope["method"], scope["path"], status)


class AuthMiddleware:
    """Default-deny. Only health is open; only the audio route also takes `?token=`."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.token = token.encode()

    def _ok(self, supplied: str | None) -> bool:
        return bool(supplied) and secrets.compare_digest((supplied or "").encode(), self.token)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":  # none exist; refuse rather than skip auth
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http" or self._allowed(scope):
            await self.app(scope, receive, send)
            return
        e = unauthorized()
        await error_response(e.code, e.message, e.status)(scope, receive, send)

    def _allowed(self, scope: Scope) -> bool:
        path: str = scope["path"]
        read = scope["method"] in ("GET", "HEAD")
        if read and path == HEALTH_PATH:
            return True
        scheme, _, value = Headers(scope=scope).get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and self._ok(value.strip()):
            return True
        if read and _AUDIO_PATH.fullmatch(path):
            query = parse_qs(scope["query_string"].decode("latin-1"))
            return self._ok(query.get("token", [""])[0])
        return False
