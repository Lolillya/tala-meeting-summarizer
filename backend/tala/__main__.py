"""`python -m tala --port <n>`: the backend Electron starts (contract section 1, Shutdown).

Always binds 127.0.0.1 (there is no --host). Reads TALA_SESSION_TOKEN and TALA_ALLOWED_ORIGIN.
Prints one machine-readable line on stdout, `TALA_PORT=<n>`, before it serves. Quits on
POST /shutdown, or when stdin closes (Electron died): Electron must give the child a piped
stdin. Development without Electron (--no-access-log: the access log would write `?token=`):
`uvicorn tala.api.app:create_app --factory --host 127.0.0.1 --no-access-log`.
"""

import argparse
import logging
import logging.config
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
GRACEFUL_S = 3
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
        uvicorn.Config(
            app,
            host=HOST,
            access_log=False,
            log_config=log_config,
            lifespan="on",
            timeout_graceful_shutdown=GRACEFUL_S,  # counted in app.SHUTDOWN_BUDGET_S's margin
        )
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
    if sys.stdout is None:  # a windowed build: print(TALA_PORT=...) would crash
        if sys.stderr is not None:
            print(
                "Tala can't start: there is no standard output to report the port on.",
                file=sys.stderr,
            )
        return 3
    sock = socket.socket()
    if sys.platform == "win32":  # else another process could bind the same port (SO_REUSEADDR)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # type: ignore[attr-defined]
    try:
        sock.bind((HOST, port))
        sock.listen(128)
    except OSError as e:
        sock.close()
        print(f"Tala can't start: port {port} is not available ({e.strerror}).", file=sys.stderr)
        return 3
    try:
        cfg = logsetup.log_config()
        if cfg:
            logging.config.dictConfig(
                cfg
            )  # before create_app: nothing hits the last-resort handler
        logsetup.install_excepthooks()
        app = create_app()
    except (OSError, ValueError):  # dictConfig turns an unopenable log file into ValueError
        sock.close()
        print("Tala can't start: it can't write to its data folder.", file=sys.stderr)
        return 3
    if sys.stdin is None:
        log.warning("There is no standard input: Tala won't notice if Electron closes.")
    server = build_server(app, None)  # logging is already set up above
    print(f"TALA_PORT={sock.getsockname()[1]}", flush=True)
    watch_stdin(sys.stdin, lambda: begin_shutdown(app))
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
