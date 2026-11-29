"""`python -m tala --port <n>`: the backend Electron starts (contract section 1, Shutdown).

Always binds 127.0.0.1 (there is no --host). Reads TALA_SESSION_TOKEN and TALA_ALLOWED_ORIGIN.
Prints one machine-readable line on stdout, `TALA_PORT=<n>`, before it serves. Quits on
POST /shutdown, or when stdin closes (Electron died): Electron must give the child a piped
stdin. Development without Electron: `uvicorn tala.api.app:create_app --factory --host 127.0.0.1`.
"""

import argparse
import logging
import socket
import sys
import threading
from collections.abc import Callable, Sequence
from typing import IO

import uvicorn
from fastapi import FastAPI

from tala import config, logsetup
from tala.api.app import create_app
from tala.api.routes_shutdown import begin_shutdown

HOST = "127.0.0.1"
log = logging.getLogger(__name__)


def watch_stdin(stream: IO[str] | IO[bytes] | None, on_eof: Callable[[], object]) -> None:
    """Call `on_eof` when `stream` reaches end of file, from a daemon thread. A missing stdin
    (windowed build) is not watched."""
    if stream is None:
        return

    def run() -> None:
        try:
            while stream.read(1):
                pass
        except (OSError, ValueError):
            pass  # a closed handle counts as the end
        log.info("stdin closed: shutting down")
        on_eof()

    threading.Thread(target=run, name="tala-stdin", daemon=True).start()


def build_server(app: FastAPI, log_config: dict[str, object] | None) -> uvicorn.Server:
    server = uvicorn.Server(
        uvicorn.Config(app, host=HOST, access_log=False, log_config=log_config, lifespan="on")
    )
    app.state.exit_server = lambda: setattr(server, "should_exit", True)
    return server


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tala", description="Tala local backend.")
    parser.add_argument("--port", type=int, default=0, help="port on 127.0.0.1; 0 picks a free one")
    port = parser.parse_args(argv).port
    if not 0 <= port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    try:
        config.session_token()
        config.allowed_origin()
    except config.ConfigError as e:
        print(f"Tala can't start: {e}", file=sys.stderr)
        return 2
    sock = socket.socket()
    try:
        sock.bind((HOST, port))
        sock.listen(128)
    except OSError as e:
        sock.close()
        print(f"Tala can't start: port {port} is not available ({e.strerror}).", file=sys.stderr)
        return 3
    app = create_app()
    server = build_server(app, logsetup.log_config())
    print(f"TALA_PORT={sock.getsockname()[1]}", flush=True)
    watch_stdin(sys.stdin, lambda: begin_shutdown(app))
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
