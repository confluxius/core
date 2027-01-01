"""Communication session: one transaction at a time on a transport, with request limits,
pauses between telegrams and devices, and cleanup of late answers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, MutableMapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import NoReturn, Protocol, TypeVar

from confluxius.core.clock import Clock, within
from confluxius.core.request_queue import Grant, RequestQueue
from confluxius.core.transport import PeerClosed, Transport
from confluxius.plugin_api import CommunicationError, Credentials, Priority

T = TypeVar("T")

FAILURE_CODES = frozenset({"response_timeout", "frame_error", "device_not_found", "connect_failed"})
CALL_MARGIN = 1.0  # seconds a transport call may exceed its own deadline before it counts as hung
DISCARD_ALLOWANCE = 4.0  # a flush that waits for a quiet line may need a few rounds
_BLOCKABLE = (Priority.SCHEDULED, Priority.MAINTENANCE)


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionLimits:
    response_timeout: float
    frame_gap: float
    max_requests: int
    contiguous_max_requests: int
    max_frame_bytes: int = 256

    def max_seconds(
        self, requests: int, seconds_per_byte: float, response_timeout: float | None = None
    ) -> float:
        """Longest a transaction of `requests` telegrams may take: per telegram two frame
        gaps, the response timeout and the wire time of a full request and a full response.
        `response_timeout` counts if it is longer than the one of the resource."""
        timeout = max(self.response_timeout, response_timeout or 0.0)
        per_request = 2 * self.frame_gap + timeout + 2 * self.max_frame_bytes * seconds_per_byte
        return requests * per_request


@dataclass(frozen=True, slots=True, kw_only=True)
class DeviceTiming:
    response_timeout: float | None = None
    min_pause: float = 0.0
    # True: a longer response timeout also lengthens the longest transaction. Not for devices
    # on a shared bus: one that hangs must not hold it longer than the resource allows.
    extends_transaction: bool = False

    def transaction_timeout(self) -> float | None:
        """The response timeout the longest transaction is computed with, besides the
        resource's own."""
        return self.response_timeout if self.extends_transaction else None


_TIMED_OUT = object()


async def _attempt(call: Awaitable[T]) -> T | object:
    """Await a transport call; its own TimeoutError becomes a marker, so that a TimeoutError of
    `within` can only mean that the call hung."""
    try:
        return await call
    except TimeoutError:
        return _TIMED_OUT


class HealthHook(Protocol):
    def record(self, device: str, success: bool) -> None: ...

    def blocked_for(self, device: str) -> float: ...


class _Slot:
    """What belongs to one connection of the resource: its transport, whether it may hold stale
    bytes, when it was last used and the memo of the plugins."""

    __slots__ = ("dirty", "last_activity", "memo", "transport")

    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.dirty = False
        self.last_activity: float | None = None
        self.memo: dict[str, object] = {}


class Exchange:
    """The `Link` of one transaction; valid only inside `Session.transaction()`."""

    def __init__(
        self,
        session: Session,
        address: str,
        timing: DeviceTiming,
        limit: int,
        started: float,
        grant: Grant,
        epoch: int,
    ) -> None:
        self._session = session
        self._slot = session._slots[grant.slot]
        self._epoch = epoch
        self._address = address
        self._timing = timing
        self._limit = limit
        self._started = started
        self._grant = grant
        self._requests = 0
        self._ended = False
        self._expired = False  # the duration limit passed: no further telegram, slot released
        self._in_flight = 0  # transport calls of this exchange that have not returned
        self._released = False

    @property
    def address(self) -> str:
        return self._address

    @property
    def peer(self) -> str:
        return self._session._peer

    @property
    def credentials(self) -> Credentials | None:
        return self._session._credentials

    @property
    def memo(self) -> MutableMapping[str, object]:
        return self._slot.memo

    def reset(self) -> None:
        """The state of the connection is undetermined: the next send flushes it first."""
        self._slot.dirty = True

    @property
    def sent(self) -> bool:
        return self._requests > 0

    def end(self) -> None:
        self._ended = True

    def expire(self) -> None:
        """The duration limit passed. The plugin may still hold the context, but it cannot send
        or receive any more, and the slot goes to the next one as soon as no transport call of
        this exchange is running (a second call on the same transport must never start)."""
        if self._ended or self._expired:
            return
        self._expired = True
        if self.sent:
            self._slot.dirty = True  # the rest of a frame or its answer may still come
        self.release_if_idle()

    def release_if_idle(self) -> None:
        if self._expired and self._in_flight == 0 and not self._released:
            self._released = True
            session = self._session
            session._last_end[self._address] = session._clock.monotonic()
            session._queue.release(self._grant)

    def _check_usable(self) -> None:
        if self._epoch != self._session._epoch:
            raise CommunicationError("resource_unavailable")
        if self._expired:
            raise CommunicationError("transaction_limit")
        if self._ended or self._session._closed:
            raise CommunicationError("closed")

    def _response_timeout(self) -> float:
        return self._timing.response_timeout or self._session._limits.response_timeout

    def _flush_bound(self) -> float:
        return self._response_timeout() + DISCARD_ALLOWANCE

    async def send(self, data: bytes) -> None:
        session = self._session
        self._check_usable()
        limits = session._limits
        slot = self._slot
        elapsed = session._clock.monotonic() - self._started
        if self._requests >= self._limit or elapsed > limits.max_seconds(
            self._limit, slot.transport.byte_seconds, self._timing.transaction_timeout()
        ):
            raise CommunicationError("transaction_limit")
        if slot.last_activity is not None:
            wait = slot.last_activity + limits.frame_gap - session._clock.monotonic()
            if wait > 0:
                await session._clock.sleep(wait)
                self._check_usable()
        # after the frame gap, so that bytes arriving during it are flushed too
        if slot.dirty:
            await session._call(self, slot.transport.discard_input, self._flush_bound())
            slot.dirty = False
        elif self._requests == 0:
            # the first telegram of every transaction: whatever sits in the buffer is not an
            # answer to it (a late answer, even from the same unit); drop it without waiting
            await session._call(self, slot.transport.drain_input, self._flush_bound())
        self._requests += 1  # from here on the wire may carry (part of) a frame
        try:
            await session._call(
                self,
                lambda: slot.transport.write(data),
                self._response_timeout()
                + len(data) * slot.transport.byte_seconds
                + slot.transport.connect_seconds
                + CALL_MARGIN,
            )
        finally:
            slot.last_activity = session._clock.monotonic()

    async def receive(self, size: int) -> bytes:
        session = self._session
        slot = self._slot
        self._check_usable()
        timeout = self._response_timeout() + size * slot.transport.byte_seconds
        try:
            return await session._call(
                self,
                lambda: slot.transport.read(size, timeout),
                timeout + CALL_MARGIN,
                read=True,
            )
        finally:
            slot.last_activity = session._clock.monotonic()

    async def receive_some(self) -> bytes:
        session = self._session
        slot = self._slot
        self._check_usable()
        timeout = self._response_timeout()

        async def first_bytes() -> bytes:
            data = await slot.transport.read_some(timeout)
            if not data:
                raise TimeoutError
            return data

        try:
            return await session._call(self, first_bytes, timeout + CALL_MARGIN, read=True)
        finally:
            slot.last_activity = session._clock.monotonic()


class Session:
    def __init__(
        self,
        clock: Clock,
        transport: Transport | Sequence[Transport],
        queue: RequestQueue,
        limits: SessionLimits,
        *,
        peer: str = "",
        credentials: Credentials | None = None,
        health: HealthHook | None = None,
        on_io_error: Callable[[str], None] | None = None,
        available: Callable[[], bool] | None = None,
    ) -> None:
        self._clock = clock
        transports = list(transport) if isinstance(transport, Sequence) else [transport]
        self._slots = [_Slot(item) for item in transports]
        self._queue = queue
        self._limits = limits
        self._peer = peer
        self._credentials = credentials
        self._epoch = 0  # grows with every failure of the resource: older exchanges are void
        self._health = health
        self._on_io_error = on_io_error
        self._available = available
        self._closed = False
        self._last_end: dict[str, float] = {}
        self._transactions = 0
        self._active = 0
        self._idle = asyncio.Event()
        self._idle.set()

    @property
    def transactions(self) -> int:
        return self._transactions

    @property
    def active(self) -> int:
        return self._active

    def close(self) -> None:
        self._closed = True

    def clear_memo(self) -> None:
        for slot in self._slots:
            slot.memo.clear()

    async def wait_idle(self) -> None:
        await self._idle.wait()

    def _refuse_transaction(
        self, address: str, priority: Priority, respect_health: bool = False
    ) -> None:
        """Raise the CommunicationError that keeps a transaction from starting."""
        if self._closed:
            raise CommunicationError("closed")
        if self._available is not None and not self._available():
            raise CommunicationError("resource_unavailable")
        if self._health is not None and (priority in _BLOCKABLE or respect_health):
            blocked = self._health.blocked_for(address)
            if blocked > 0:
                raise CommunicationError("device_blocked", retry_in=round(blocked, 1))

    def _pause_left(self, address: str, timing: DeviceTiming) -> float:
        """Seconds left of the pause the device needs after its last transaction."""
        last_end = self._last_end.get(address)
        if last_end is None:
            return 0.0
        return max(0.0, last_end + timing.min_pause - self._clock.monotonic())

    async def _acquire_rested(
        self,
        address: str,
        priority: Priority,
        respect_health: bool,
        timing: DeviceTiming,
        max_wait: float,
    ) -> Grant:
        """A slot for a device whose pause is over. The pause passes without a slot: the bus
        belongs to the other devices meanwhile. `max_wait` limits the time in the queue only."""
        self._refuse_transaction(address, priority, respect_health)
        while True:
            pause = self._pause_left(address, timing)
            if pause > 0:
                await self._clock.sleep(pause)
                self._refuse_transaction(address, priority, respect_health)
            queued = self._clock.monotonic()
            grant = await self._queue.acquire(address, priority, max_wait)
            if self._pause_left(address, timing) <= 0:
                return grant
            # another transaction of the device has ended while this one was in the queue
            self._queue.release(grant)
            max_wait = max(0.0, max_wait - (self._clock.monotonic() - queued))

    def _end_transaction(
        self,
        address: str,
        grant: Grant,
        exchange: Exchange | None,
        timer: asyncio.Future[None] | None,
        completed: bool,
        outcome: bool | None,
    ) -> None:
        if timer is not None:
            timer.cancel()
        if exchange is not None:
            exchange.end()
            if exchange.sent and not completed:
                # the rest of a frame or the real answer may still come
                exchange._slot.dirty = True
        self._last_end[address] = self._clock.monotonic()
        self._queue.release(grant)
        self._transactions += 1
        self._active -= 1
        if self._active == 0:
            self._idle.set()
        if outcome is not None and self._health is not None:
            self._health.record(address, outcome)

    @asynccontextmanager
    async def transaction(
        self,
        address: str,
        priority: Priority,
        *,
        contiguous: bool = False,
        respect_health: bool = False,
        timing: DeviceTiming = DeviceTiming(),
        max_wait: float = 30.0,
        record_health: bool = True,
    ) -> AsyncIterator[Exchange]:
        """One transaction at `address`. `record_health=False`: its outcome counts toward no
        device's health (a setup test that borrows the session of a running device)."""
        epoch = self._epoch
        grant = await self._acquire_rested(address, priority, respect_health, timing, max_wait)
        self._active += 1  # no await between the grant and this line
        self._idle.clear()
        exchange: Exchange | None = None
        outcome: bool | None = None
        completed = False
        timer: asyncio.Future[None] | None = None
        try:
            if self._closed:
                raise CommunicationError("closed")
            limit = (
                self._limits.contiguous_max_requests if contiguous else self._limits.max_requests
            )
            exchange = self._exchange(address, timing, limit, grant, epoch)
            timer = asyncio.ensure_future(self._expire_after(exchange, limit))
            try:
                yield exchange
            except CommunicationError as error:
                if error.code in FAILURE_CODES:
                    outcome = False
                raise
            outcome = True
            completed = True
        finally:
            if not record_health:
                outcome = None
            try:
                if exchange is not None:
                    await self._finish(exchange)
            finally:
                self._end_transaction(address, grant, exchange, timer, completed, outcome)

    def _exchange(
        self, address: str, timing: DeviceTiming, limit: int, grant: Grant, epoch: int
    ) -> Exchange:
        """The link of one transaction, for a session with links of its own to replace."""
        return Exchange(self, address, timing, limit, self._clock.monotonic(), grant, epoch)

    async def _finish(self, exchange: Exchange) -> None:
        """What a link has to end before the slot goes to the next one: nothing on a line."""

    def _longest(self, exchange: Exchange, limit: int) -> float:
        """The longest duration of this transaction in seconds."""
        seconds_per_byte = exchange._slot.transport.byte_seconds
        return self._limits.max_seconds(
            limit, seconds_per_byte, exchange._timing.transaction_timeout()
        )

    async def _expire_after(self, exchange: Exchange, limit: int) -> None:
        """Enforce the longest duration of a transaction by time, not only at its next send."""
        await self._clock.sleep(self._longest(exchange, limit))
        exchange.expire()

    async def _call(
        self,
        exchange: Exchange,
        make: Callable[[], Awaitable[T]],
        bound: float,
        *,
        read: bool = False,
    ) -> T:
        """Run one transport call, at most `bound` seconds; map its failures to communication
        errors.

        A call that has not returned by `bound` hangs in the transport (a stuck driver): that is
        a failure of the resource, never a device's response timeout. Otherwise TimeoutError
        is a subclass of OSError and is caught first; only a read timeout is a response
        timeout, elsewhere it is a failure of the resource like any OSError."""
        if exchange._epoch != self._epoch:
            raise CommunicationError("resource_unavailable")
        if exchange._expired:
            raise CommunicationError("transaction_limit")
        exchange._in_flight += 1  # no await between this check and the increment
        try:
            return await self._call_bounded(exchange, make, bound, read=read)
        finally:
            exchange._in_flight -= 1
            exchange.release_if_idle()

    async def _call_bounded(
        self, exchange: Exchange, make: Callable[[], Awaitable[T]], bound: float, *, read: bool
    ) -> T:
        error_name: str
        timed_out = False
        try:
            outcome = await within(self._clock, _attempt(make()), bound)
        except PeerClosed:
            error_name = ""  # not an I/O failure: the peer ended a connection made on demand
        except TimeoutError:
            error_name = "TimeoutError"  # the bound ran out
        except OSError as error:
            error_name = type(error).__name__
        else:
            if outcome is not _TIMED_OUT:
                return outcome
            timed_out = True
            error_name = "TimeoutError"
        # raised outside the except blocks, so no exception text hangs on as context
        if self._closed:
            raise CommunicationError("closed")
        if exchange._epoch != self._epoch:  # another connection failed meanwhile: all are void
            raise CommunicationError("resource_unavailable")
        if not error_name:
            raise CommunicationError("connection_closed")
        if timed_out and read:
            await self._call_bounded(
                exchange,
                exchange._slot.transport.discard_input,
                exchange._flush_bound(),
                read=False,
            )
            exchange._slot.dirty = True
            raise CommunicationError("response_timeout")
        self._io_failed(error_name)

    def _io_failed(self, error_name: str) -> NoReturn:
        self._epoch += 1  # the resource fails as a whole: running exchanges on other slots end
        if self._on_io_error is not None:
            self._on_io_error(error_name)
        raise CommunicationError("resource_unavailable")
