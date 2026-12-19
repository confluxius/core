"""Name resolution in one daemon thread.

`loop.getaddrinfo` runs in the default executor, and `asyncio.run()` waits for that executor on
exit, so a hanging DNS server would hold up the shutdown. This thread is a daemon and is never
waited for."""

from __future__ import annotations

import asyncio
import ipaddress
import queue
import socket
import threading
from collections.abc import Awaitable, Sequence

from confluxius.core.clock import Clock, within

MAX_ADDRESSES = 4

_Request = tuple[str, int, asyncio.AbstractEventLoop, "asyncio.Future[tuple[str, ...]]"]


class ResolveFailed(OSError):
    """The name did not resolve (carries no text)."""


def is_ip_literal(host: str) -> bool:
    """Whether `host` is a numeric address that needs no lookup. A literal with a zone (`%`)
    goes through the resolver like a name."""
    if "%" in host:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _deliver(future: asyncio.Future[tuple[str, ...]], addresses: tuple[str, ...]) -> None:
    if future.done():  # cancelled or timed out in the meantime
        return
    if addresses:
        future.set_result(addresses)
    else:
        future.set_exception(ResolveFailed())


def _lookup(host: str, port: int) -> tuple[str, ...]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    # gaierror, UnicodeError, ...: only "failed" matters
    except Exception:  # noqa: BLE001
        return ()
    found: list[str] = []
    for info in infos:
        address = info[4][0]
        if isinstance(address, str) and address not in found:
            found.append(address)
        if len(found) == MAX_ADDRESSES:
            break
    return tuple(found)


def _serve(requests: queue.SimpleQueue[_Request | None]) -> None:
    while True:
        request = requests.get()
        if request is None:
            return
        host, port, loop, future = request
        del request
        if future.done():  # cancelled while it waited: do not ask the name server
            continue
        addresses = _lookup(host, port)
        try:
            loop.call_soon_threadsafe(_deliver, future, addresses)
        except RuntimeError:  # the loop is closed; nobody waits for the answer
            pass
        del loop, future


class _Lookup:
    """One lookup in flight: the future the thread answers and the futures of all waiting callers."""

    def __init__(self, shared: asyncio.Future[tuple[str, ...]]) -> None:
        self.shared = shared
        self.callers: set[asyncio.Future[tuple[str, ...]]] = set()


class Resolver:
    """Concurrent callers asking for the same name share one lookup. Every caller waits on its own
    future, so a caller that gives up never cancels the lookup for the others."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._requests: queue.SimpleQueue[_Request | None] | None = None
        self._inflight: dict[tuple[asyncio.AbstractEventLoop, str, int], _Lookup] = {}

    async def resolve(self, clock: Clock, host: str, port: int, timeout: float) -> tuple[str, ...]:
        """All numeric addresses of `host` (at most four, in the order of getaddrinfo, without
        duplicates). Raises ResolveFailed, or TimeoutError after `timeout`."""
        if is_ip_literal(host):
            return (host,)
        loop = asyncio.get_running_loop()
        key = (loop, host, port)
        lookup = self._inflight.get(key)
        if lookup is None:
            lookup = _Lookup(loop.create_future())
            self._inflight[key] = lookup
            lookup.shared.add_done_callback(lambda _f, k=key, lk=lookup: self._finish(k, lk))
            if self._thread is None or self._requests is None:
                self._requests = queue.SimpleQueue()
                self._thread = threading.Thread(
                    target=_serve,
                    args=(self._requests,),
                    name="confluxius-resolver",
                    daemon=True,
                )
                self._thread.start()
            self._requests.put((host, port, loop, lookup.shared))
        caller: asyncio.Future[tuple[str, ...]] = loop.create_future()
        lookup.callers.add(caller)
        caller.add_done_callback(lambda f, k=key, lk=lookup: self._caller_done(k, lk, f))
        return await within(clock, caller, timeout)

    def _finish(self, key: tuple[asyncio.AbstractEventLoop, str, int], lookup: _Lookup) -> None:
        if self._inflight.get(key) is lookup:
            del self._inflight[key]
        shared = lookup.shared
        if shared.cancelled():
            return
        error = shared.exception()
        for caller in tuple(lookup.callers):
            if caller.done():
                continue
            if error is not None:
                caller.set_exception(error)
            else:
                caller.set_result(shared.result())

    def _caller_done(
        self,
        key: tuple[asyncio.AbstractEventLoop, str, int],
        lookup: _Lookup,
        caller: asyncio.Future[tuple[str, ...]],
    ) -> None:
        lookup.callers.discard(caller)
        if lookup.callers or lookup.shared.done():
            return
        # the last caller gave up: nobody needs the answer, the thread skips the request
        if self._inflight.get(key) is lookup:
            del self._inflight[key]
        lookup.shared.cancel()

    def close(self) -> None:
        """Tell the thread to end; does not wait for it (it may sit in a lookup)."""
        requests, self._requests, self._thread = self._requests, None, None
        if requests is not None:
            requests.put(None)


class FixedAddresses:
    """A resolver that answers with addresses checked before (by `netguard`): the connection
    tries each in turn, and never one that was not checked."""

    def __init__(self, addresses: Sequence[str]) -> None:
        self._addresses = tuple(addresses)

    def resolve(self, *_question: object) -> Awaitable[tuple[str, ...]]:
        """The addresses, whatever is asked (clock, host, port, timeout): nothing to look up."""
        return asyncio.sleep(0, self._addresses)
