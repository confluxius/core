"""Receiver side of a multicast resource: every attached receiver gets every datagram."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from typing import Self

from confluxius.core.clock import Clock
from confluxius.core.health import Availability, DeviceHealth
from confluxius.core.transport import DatagramTransport
from confluxius.plugin_api import CommunicationError

QUEUE_DATAGRAMS = 64  # datagrams kept per receiver that reads slower than they arrive
READ_SLICE = 1.0  # longest single wait inside the read loop, in seconds


class _Slot:
    """What the hub keeps of one receiver: its queue and its wake-up."""

    def __init__(self) -> None:
        self.queue: deque[bytes] = deque()
        self.arrived = asyncio.Event()
        self.released = False


class Datagrams:
    """The async iterator of datagrams one receiver gets; `aclose()` is idempotent."""

    def __init__(self, hub: DatagramHub, slot: _Slot) -> None:
        self._hub = hub
        self._slot = slot

    def __aiter__(self) -> Datagrams:
        return self

    async def __anext__(self) -> bytes:
        return await self._hub._next(self._slot)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        self._hub._release(self._slot)

    def __del__(self) -> None:  # backstop only: `async with` releases deterministically
        try:
            self._hub._release(self._slot)
        except Exception:  # noqa: BLE001, S110 - e.g. the event loop is already closed
            pass


class DatagramHub:
    def __init__(
        self,
        clock: Clock,
        health: DeviceHealth,
        transport: DatagramTransport,
        absence: float,
        on_io_error: Callable[[str], None],
    ) -> None:
        self._clock = clock
        self._health = health
        self._transport = transport
        self._absence = absence
        self._on_io_error = on_io_error
        self._slots: list[_Slot] = []
        self._closed = False
        self.received = 0  # datagrams that arrived on the transport
        self.dropped = 0  # datagrams a slow receiver lost

    def attach(self) -> Datagrams:
        slot = _Slot()
        self._slots.append(slot)
        return Datagrams(self, slot)

    def close(self) -> None:
        """End the hub for good: waiting receivers get `closed`."""
        self._closed = True
        for slot in self._slots:
            slot.arrived.set()

    async def run(self) -> None:
        """Read until an I/O error (reported through `on_io_error`) or cancellation."""
        last = self._clock.monotonic()
        wait = min(READ_SLICE, self._absence)
        while True:
            try:
                datagram = await self._transport.receive(wait)
            except OSError as error:
                self._on_io_error(type(error).__name__)
                return
            now = self._clock.monotonic()
            if datagram is not None:
                last = now
                self.received += 1
                self._health.set_availability("", Availability.ONLINE)
                self._deliver(datagram)
            elif now - last >= self._absence:
                self._health.set_availability("", Availability.OFFLINE)

    def _deliver(self, datagram: bytes) -> None:
        for slot in self._slots:
            if len(slot.queue) >= QUEUE_DATAGRAMS:
                slot.queue.popleft()
                self.dropped += 1
            slot.queue.append(datagram)
            slot.arrived.set()

    async def _next(self, slot: _Slot) -> bytes:
        while True:
            if slot.released:
                raise StopAsyncIteration
            if slot.queue:
                return slot.queue.popleft()
            if self._closed:
                raise CommunicationError("closed")
            slot.arrived.clear()
            await slot.arrived.wait()

    def _release(self, slot: _Slot) -> None:
        if slot.released:
            return
        slot.released = True
        slot.queue.clear()
        if slot in self._slots:
            self._slots.remove(slot)
        slot.arrived.set()  # a pending __anext__ ends
