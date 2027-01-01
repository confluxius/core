"""Communication session over a Bluetooth radio: one device at a time, a connection for each
transaction. The queue, the priorities and the health of the devices are those of `Session`."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import Any, TypeVar, cast

from confluxius.core.clock import within
from confluxius.core.log_subject import SUBJECT
from confluxius.core.radio import Peer, PeerFailed, PeerNotFound, Radio, RadioUnavailable
from confluxius.core.request_queue import Grant
from confluxius.core.session import DeviceTiming, Exchange, Session
from confluxius.plugin_api import CommunicationError

log = logging.getLogger(__name__)

T = TypeVar("T")

TRANSACTION_SECONDS = 30.0  # looking for the device, connecting and the answer together
ANSWER_SECONDS = 6.0  # the whole answer, counted from the request
MAX_ATTEMPTS = 2  # connections of one transaction
ATTEMPT_PAUSE = 1.0  # between them, for the device and the radio to settle
ATTEMPT_MIN_SECONDS = 8.0  # less time left than this is not enough for another one


class BluetoothExchange(Exchange):
    """The `BluetoothLink` of one transaction."""

    _peer: Peer | None = None
    _work: asyncio.Future[Any] | None = None
    _hanging_up: asyncio.Future[None] | None = None
    _answer_until = 0.0
    _attempts = 0
    _answered = False
    _broken = False  # the connection failed; only `subscribe` leads on, with a new one

    @property
    def _radio(self) -> Radio:
        return cast(Radio, self._slot.transport)

    def _time_left(self) -> float:
        now = self._session._clock.monotonic()
        return max(0.0, self._started + TRANSACTION_SECONDS - now)

    async def send(self, data: bytes) -> None:
        raise CommunicationError("not_transactional")

    async def receive(self, size: int) -> bytes:
        raise CommunicationError("not_transactional")

    async def subscribe(self, *characteristics: str, settle: float = 0.0) -> None:
        self._check_usable()
        if self._broken:
            await self._start_over()
        if self._peer is None:
            left = self._time_left()
            self._attempts += 1
            self._peer = await self._run(
                self._radio.connect(self._address.upper(), left),
                left,
                "device_not_found",
                phase="connect",
            )
        for characteristic in characteristics:
            await self._run(
                self._connected().subscribe(characteristic),
                self._time_left(),
                "connect_failed",
                phase="subscribe",
            )
        if settle > 0:
            await self._run(
                self._session._clock.sleep(settle), self._time_left(), "transaction_limit"
            )

    async def _start_over(self) -> None:
        """Give up the failed connection and make room for one more attempt."""
        if (
            self._attempts >= MAX_ATTEMPTS
            or self._time_left() < ATTEMPT_PAUSE + ATTEMPT_MIN_SECONDS
        ):
            raise CommunicationError("connect_failed")
        await self.hang_up()
        self._peer = self._hanging_up = None
        self._check_usable()
        await self._run(
            self._session._clock.sleep(ATTEMPT_PAUSE), self._time_left(), "transaction_limit"
        )
        self._check_usable()
        self._broken = False

    async def write(self, characteristic: str, data: bytes, *, response: bool) -> None:
        peer = self._connected()
        self._requests += 1
        await self._run(
            peer.write(characteristic, data, response=response),
            min(ANSWER_SECONDS, self._time_left()),
            "connect_failed",
            phase="write",
        )
        self._answer_until = self._session._clock.monotonic() + ANSWER_SECONDS

    async def receive_some(self) -> bytes:
        peer = self._connected()
        left = self._answer_until - self._session._clock.monotonic()
        piece = await self._run(
            peer.receive(),
            max(0.0, min(left, self._time_left())),
            "response_timeout",
            phase="answer",
        )
        if self._attempts > 1 and not self._answered:
            log.info("bluetooth %s: attempt %d answered", SUBJECT.get(), self._attempts)
        self._answered = True
        return piece

    def _connected(self) -> Peer:
        self._check_usable()
        if self._peer is None:
            raise CommunicationError("connection_closed")
        return self._peer

    def _failed(self, code: str, phase: str, cause: str) -> None:
        """Remember and log a failed connection; the plugin only learns the code."""
        if code not in ("connect_failed", "device_not_found"):
            return
        self._broken = True
        log.info(
            "bluetooth %s: %s failed, attempt %d, after %.1f s: %s",
            SUBJECT.get(),
            phase,
            self._attempts,
            self._session._clock.monotonic() - self._started,
            cause or "no cause given",
        )

    async def _run(self, call: Awaitable[T], bound: float, too_late: str, *, phase: str = "") -> T:
        """One call of the radio, at most `bound` seconds; its failures become codes, raised
        outside the except blocks so that no text of a library hangs on as context."""
        work = self._work = asyncio.ensure_future(call)
        code = cause = ""
        radio_problem = ""
        try:
            return await within(self._session._clock, work, bound)
        except TimeoutError:
            code, cause = too_late, "no result in time"
        except PeerNotFound as error:
            code, cause = "device_not_found", str(error)
        except PeerFailed as error:
            code, cause = "connect_failed", str(error)
        except RadioUnavailable as error:
            radio_problem = error.reason
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if not self._session._closed or (task is not None and task.cancelling()):
                raise
        finally:
            self._work = None
        if self._session._closed:
            raise CommunicationError("closed")
        if radio_problem:
            self._session._io_failed(radio_problem)
        self._failed(code, phase, cause)
        raise CommunicationError(code)

    def interrupt(self) -> None:
        """The session closes: end the call that is running."""
        if self._work is not None:
            self._work.cancel()

    async def hang_up(self) -> None:
        """Disconnect, once. Returns only when it is done, even if the caller is cancelled: a
        device that stays connected is lost to every other program."""
        if self._peer is None:
            return
        if self._hanging_up is None:
            self._hanging_up = asyncio.ensure_future(self._peer.disconnect())
        try:
            await asyncio.shield(self._hanging_up)
        except asyncio.CancelledError:
            await self._hanging_up
            raise

    def release_if_idle(self) -> None:
        """The slot of an expired transaction is free once the device is disconnected."""
        if self._peer is None or (self._hanging_up is not None and self._hanging_up.done()):
            super().release_if_idle()


class BluetoothSession(Session):
    """A `Session` whose transactions yield a `BluetoothLink`; its transport is a `Radio`."""

    _running: BluetoothExchange | None = None

    def close(self) -> None:
        super().close()
        if self._running is not None:
            self._running.interrupt()

    def _exchange(
        self, address: str, timing: DeviceTiming, limit: int, grant: Grant, epoch: int
    ) -> Exchange:
        self._running = BluetoothExchange(
            self, address, timing, limit, self._clock.monotonic(), grant, epoch
        )
        return self._running

    async def _finish(self, exchange: Exchange) -> None:
        assert isinstance(exchange, BluetoothExchange)
        try:
            await exchange.hang_up()
        finally:
            if self._running is exchange:
                self._running = None

    def _longest(self, exchange: Exchange, limit: int) -> float:
        return TRANSACTION_SECONDS

    async def _expire_after(self, exchange: Exchange, limit: int) -> None:
        """A plugin that holds the transaction too long loses the connection."""
        await super()._expire_after(exchange, limit)
        assert isinstance(exchange, BluetoothExchange)
        await exchange.hang_up()
        exchange.release_if_idle()
