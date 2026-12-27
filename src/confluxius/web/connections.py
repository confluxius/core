"""Limits for connections, before there is a request (security review of 27.12.2026, N-1).

Everything the routes and the middleware refuse needs a whole request head. A client that opens
connections and never finishes one would hold them for good, until the process has no file left
to open: then the devices, the database and the log fail as well, not only the status API.

`CountingSocket` counts the connections where they are accepted, so that those still in the TLS
handshake count too: at most `MAX_CONNECTIONS`, and `MAX_PER_CLIENT` of one client. One more is
closed at once. `PatientProtocol` closes a connection whose request head is not complete after
`HEAD_SECONDS`, or whose body brings nothing for `BODY_SECONDS`. An answer may take as long as it
wants (the event stream)."""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
import weakref
from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

from uvicorn.protocols.http.h11_impl import H11Protocol

from confluxius.web.limits import client_key

log = logging.getLogger(__name__)

#: Far below the 1024 files a service may open, and plenty for the browsers of a home.
MAX_CONNECTIONS = 256
MAX_PER_CLIENT = 64
HEAD_SECONDS = 10.0
BODY_SECONDS = 30.0
_LOG_SECONDS = 600.0  # one line for all refusals of this time


class Seats:
    """How many connections are open, in all and by client."""

    def __init__(
        self,
        total: int = MAX_CONNECTIONS,
        per_client: int = MAX_PER_CLIENT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.total = total
        self.per_client = per_client
        self._clock = clock
        self._taken: Counter[str] = Counter()
        self._logged: float | None = None

    def __len__(self) -> int:
        return self._taken.total()

    def take(self, key: str) -> bool:
        if len(self) >= self.total or self._taken[key] >= self.per_client:
            self._note()
            return False
        self._taken[key] += 1
        return True

    def leave(self, key: str) -> None:
        self._taken[key] -= 1
        if self._taken[key] <= 0:
            del self._taken[key]

    def _note(self) -> None:
        now = self._clock()
        if self._logged is None or now - self._logged >= _LOG_SECONDS:
            self._logged = now
            log.warning("web_too_many_connections: %d are open, more are refused", len(self))


class _Connection(socket.socket):
    """An accepted connection that gives its seat back when it is closed."""

    _leave: Callable[[], object] | None = None

    def hold(self, seats: Seats, key: str) -> None:
        # a finalizer runs once only, and also for a socket that is dropped without a close
        self._leave = weakref.finalize(self, seats.leave, key)

    def close(self) -> None:
        super().close()
        if self._leave is not None:
            self._leave()


class CountingSocket(socket.socket):
    """A listening socket that accepts only as many connections as there are seats."""

    seats: Seats

    @classmethod
    def of(cls, bound: Any, seats: Seats) -> CountingSocket:
        """The same bound socket (its descriptor is duplicated) with the limit."""
        found = cls(bound.family, bound.type, bound.proto, fileno=os.dup(bound.fileno()))
        found.setblocking(False)
        found.seats = seats
        return found

    def accept(self) -> tuple[socket.socket, Any]:
        accepted, address = super().accept()
        key = client_key(str(address[0]))
        if not self.seats.take(key):
            accepted.close()
            raise ConnectionAbortedError  # asyncio goes on with the next one
        connection = _Connection(
            accepted.family, accepted.type, accepted.proto, fileno=accepted.detach()
        )
        connection.hold(self.seats, key)
        return connection, address


async def listen(host: str, port: int, seats: Seats) -> list[socket.socket]:
    """Sockets bound as asyncio binds them (every address of a name), with the limit. They do not
    listen yet. `OSError` if an address cannot be had."""
    loop = asyncio.get_running_loop()
    server = await loop.create_server(asyncio.Protocol, host, port, start_serving=False)
    try:
        bound: Iterable[Any] = server.sockets
        return [CountingSocket.of(sock, seats) for sock in bound]
    finally:
        server.close()


class PatientProtocol(H11Protocol):
    """The HTTP/1.1 protocol of uvicorn with a time limit for what the client still has to send."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._timer: asyncio.TimerHandle | None = None
        self._in_head = False
        self._before_request = self.conn.their_state  # the state it has again before each request

    def connection_made(self, transport: asyncio.Transport) -> None:  # type: ignore[override]
        super().connection_made(transport)
        self._watch()

    def data_received(self, data: bytes) -> None:
        super().data_received(data)
        self._watch()

    def on_response_complete(self) -> None:
        super().on_response_complete()
        self._watch()

    def connection_lost(self, exc: Exception | None) -> None:
        self._stop_timer()
        super().connection_lost(exc)

    def _watch(self) -> None:
        """Start, keep or stop the time limit, by what the client is sending."""
        if self.conn.their_state is self._before_request:
            if self._timer is None or not self._in_head:  # single bytes do not prolong a head
                self._start_timer(HEAD_SECONDS, in_head=True)
        elif self.cycle is not None and self.cycle.more_body:
            self._start_timer(BODY_SECONDS, in_head=False)
        else:
            self._stop_timer()

    def _start_timer(self, seconds: float, *, in_head: bool) -> None:
        self._stop_timer()
        self._in_head = in_head
        self._timer = self.loop.call_later(seconds, self._too_slow)

    def _stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _too_slow(self) -> None:
        self._timer = None
        if self.transport.is_closing():
            return
        if self.flow.read_paused:  # it is the platform that does not read, not the client
            self._watch()
            return
        self.transport.close()
