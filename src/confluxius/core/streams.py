"""Receiver side of a stream resource: a sending meter writes, one receiver reads (D13)."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from typing import Self

from confluxius.core.clock import Clock
from confluxius.core.health import Availability, DeviceHealth
from confluxius.core.transport import Transport
from confluxius.plugin_api import CommunicationError

QUEUE_BLOCKS = 64  # chunks kept for a receiver that reads slower than the meter sends
READ_SLICE = 1.0  # longest single wait inside the read loop, in seconds
READ_COALESCE_SECONDS = 0.05  # the same pause where somebody waits for the result of a listening
# Pause after a non-empty read, so that bytes collect into larger chunks: every chunk wakes the
# thread of the port and the event loop, day and night (measured on a Pi 2). The system keeps 4096
# bytes meanwhile, more than arrive at 115200 baud.
RECEIVE_PAUSE_SECONDS = 0.25


class _Attachment:
    """The iterator a receiver gets; a plain object, so that it claims the stream at once."""

    def __init__(self, owner: StreamReceiver, busy: bool) -> None:
        self._owner = owner
        self._busy = busy
        self.token = object()  # the owner holds this, not the iterator: dropping it releases

    def __aiter__(self) -> _Attachment:
        return self

    async def __anext__(self) -> bytes:
        if self._busy:
            raise CommunicationError("stream_busy")
        return await self._owner._next(self)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if not self._busy:
            self._owner._release(self)

    def __del__(self) -> None:  # backstop only: `async with` releases deterministically
        try:
            if not self._busy:
                self._owner._release(self)
        except Exception:  # noqa: BLE001, S110 - e.g. the event loop is already closed
            pass


class StreamReceiver:
    def __init__(
        self,
        clock: Clock,
        health: DeviceHealth,
        transport: Transport,
        absence: float,
        *,
        on_io_error: Callable[[str], None],
    ) -> None:
        self._clock = clock
        self._health = health
        self._transport = transport
        self._absence = absence
        self._on_io_error = on_io_error
        self._attached: object | None = None  # token of the attachment that owns the stream
        self._queue: deque[bytes] = deque()
        self._arrived = asyncio.Event()
        self._closed = False
        self.dropped = 0
        self.chunks = 0  # chunks handed to an attached receiver

    def attach(self) -> _Attachment:
        """Claim the stream now; a second claim yields an iterator that raises `stream_busy`."""
        if self._attached is not None:
            return _Attachment(self, busy=True)
        attachment = _Attachment(self, busy=False)
        self._attached = attachment.token
        self._queue.clear()
        return attachment

    def close(self) -> None:
        """End the stream for good: a waiting receiver gets `closed`."""
        self._closed = True
        self._arrived.set()

    async def run(self) -> None:
        """Read until an I/O error (reported through `on_io_error`) or cancellation."""
        last_byte = self._clock.monotonic()
        wait = min(READ_SLICE, self._absence)
        while True:
            try:
                data = await self._transport.read_some(wait)
            except OSError as error:  # TimeoutError is an OSError
                self._on_io_error(type(error).__name__)
                return
            now = self._clock.monotonic()
            if data:
                last_byte = now
                self._health.set_availability("", Availability.ONLINE)
                self._deliver(data)
                await self._clock.sleep(RECEIVE_PAUSE_SECONDS)
            elif now - last_byte >= self._absence:
                self._health.set_availability("", Availability.OFFLINE)

    def _deliver(self, data: bytes) -> None:
        if self._attached is None:
            return  # nobody listens: not counted as lost
        if len(self._queue) >= QUEUE_BLOCKS:
            self._queue.popleft()
            self.dropped += 1
        self._queue.append(data)
        self.chunks += 1
        self._arrived.set()

    async def _next(self, attachment: _Attachment) -> bytes:
        while True:
            if self._attached is not attachment.token:
                raise StopAsyncIteration
            if self._queue:
                return self._queue.popleft()
            if self._closed:
                raise CommunicationError("closed")
            self._arrived.clear()
            await self._arrived.wait()

    def _release(self, attachment: _Attachment) -> None:
        if self._attached is attachment.token:
            self._attached = None
            self._queue.clear()
            self._arrived.set()  # a pending __anext__ ends
