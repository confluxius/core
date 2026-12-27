"""The HTTP server (uvicorn) that runs inside the platform's event loop."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Iterator
from pathlib import Path

import uvicorn
from starlette.types import ASGIApp

from confluxius.web.connections import PatientProtocol, Seats, listen

log = logging.getLogger(__name__)


class WebStartFailed(Exception):
    """The server could not start, e.g. because the port is in use."""


class _Server(uvicorn.Server):
    def capture_signals(self) -> contextlib.AbstractContextManager[None]:
        # uvicorn would replace the SIGINT/SIGTERM handlers of the platform and re-raise
        # the signal at the end; the platform stops the server itself.
        return contextlib.nullcontext()


class WebServer:
    def __init__(
        self,
        asgi_app: ASGIApp,
        *,
        host: str,
        port: int,
        graceful_seconds: float = 1.0,
        tls: tuple[Path, Path] | None = None,
    ) -> None:
        self._host = host
        self._port = port
        config = uvicorn.Config(
            asgi_app,
            host=host,
            port=port,
            lifespan="off",
            ws="none",
            http=PatientProtocol,
            log_config=None,
            access_log=False,
            server_header=False,
            timeout_graceful_shutdown=graceful_seconds,  # type: ignore[arg-type]
            ssl_certfile=None if tls is None else str(tls[0]),
            ssl_keyfile=None if tls is None else str(tls[1]),
        )
        # uvicorn logs the OS error text of a failed bind (and exception text elsewhere); our own
        # line in run() covers that. Config() resets the logger state, so silence them afterwards.
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            logging.getLogger(name).setLevel(logging.CRITICAL + 1)
        self._server = _Server(config)
        self.seats = Seats()

    @property
    def started(self) -> bool:
        return self._server.started

    @property
    def port(self) -> int | None:
        """The bound port once the server has started (differs from the request for port 0)."""
        if not self._server.started:
            return None
        for sock in self._iter_sockets():
            return sock.getsockname()[1]
        return None

    def _iter_sockets(self) -> Iterator:
        for server in getattr(self._server, "servers", ()):
            yield from server.sockets or ()

    async def run(self) -> None:
        """Serve until request_exit() is called; raises WebStartFailed if it cannot listen."""
        try:
            sockets = await listen(self._host, self._port, self.seats)
        except OSError:
            log.error("web server cannot listen on %s:%d", self._host, self._port)
            raise WebStartFailed from None
        try:
            await self._server.serve(sockets=sockets)
        finally:
            for sock in sockets:  # uvicorn closes them itself unless it was cancelled
                sock.close()

    def request_exit(self) -> None:
        """Ask the server to close its connections and sockets and return from run()."""
        self._server.should_exit = True
