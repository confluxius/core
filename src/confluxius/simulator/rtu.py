"""Modbus RTU slave side over any `Transport`, plus a stream-based transport with wire timing."""

from __future__ import annotations

import asyncio
import errno
from collections.abc import Awaitable, Callable, Sequence

from confluxius.core.clock import Clock, within
from confluxius.core.transport import Transport
from confluxius.integrations.modbus.framing import crc16, rtu_frame
from confluxius.simulator.slave import ModbusSlave

_IDLE_WAIT = 3600.0  # waiting for the first bytes of a request: effectively for ever
_MID_FRAME_WAIT = 1.0  # a frame that stalls this long is dropped
_UNKNOWN_FUNCTION_WAIT = 0.05  # length of an unknown function is unknown: take what arrives
_DISCARD_ROUNDS = 64
_CHUNK_SECONDS = 0.01  # wire time of one piece of an answer on a slow line


class RtuSimulator:
    def __init__(self, clock: Clock, slaves: Sequence[ModbusSlave]) -> None:
        self._clock = clock
        self._slaves = {slave.unit: slave for slave in slaves}

    async def serve(self, transport: Transport) -> None:
        """Answer requests until cancelled or the transport fails with OSError."""
        try:
            while True:
                frame = await self._receive(transport)
                if frame is not None:
                    await self._answer(transport, frame)
        except OSError:
            return

    async def _receive(self, transport: Transport) -> bytes | None:
        try:
            head = await transport.read(2, _IDLE_WAIT)
        except TimeoutError:
            return None
        try:
            return head + await self._rest(transport, head[1])
        except TimeoutError:
            await transport.discard_input()
            return None

    @staticmethod
    async def _rest(transport: Transport, function: int) -> bytes:
        if 1 <= function <= 6:
            return await transport.read(6, _MID_FRAME_WAIT)
        if function in (15, 16):
            first = await transport.read(5, _MID_FRAME_WAIT)
            return first + await transport.read(first[4] + 2, _MID_FRAME_WAIT)
        return await transport.read_some(_UNKNOWN_FUNCTION_WAIT)

    async def _answer(self, transport: Transport, frame: bytes) -> None:
        if len(frame) < 4 or crc16(frame[:-2]) != frame[-2:]:
            await transport.discard_input()  # resynchronise: the rest is probably garbage too
            return
        slave = self._slaves.get(frame[0])
        if slave is None:
            return
        response = slave.handle(frame[1:-2])
        if not await slave.pace(self._clock):
            return
        out = rtu_frame(slave.unit, response)
        if slave.faults.corrupt:
            out = out[:-1] + bytes((out[-1] ^ 0xFF,))
        await transport.write(out)


class StreamTransport:
    """A `Transport` over an asyncio stream reader and a send function.

    The simulator itself provides the wire time: `write` waits `seconds_per_byte` per byte."""

    def __init__(
        self,
        clock: Clock,
        reader: asyncio.StreamReader,
        send: Callable[[bytes], Awaitable[None]],
        seconds_per_byte: float = 0.0,
    ) -> None:
        self._clock = clock
        self._reader = reader
        self._send = send
        self._seconds_per_byte = seconds_per_byte

    @property
    def keys(self) -> frozenset[str]:
        return frozenset()

    @property
    def byte_seconds(self) -> float:
        return self._seconds_per_byte

    @property
    def connect_seconds(self) -> float:
        return 0.0

    async def open(self) -> None:
        return None

    async def close(self, timeout: float) -> bool:
        return True

    async def write(self, data: bytes) -> None:
        if self._seconds_per_byte <= 0:
            await self._send(data)
            return
        # like a real slave: the first bytes leave at once and the rest follows at the line
        # speed, in chunks of about _CHUNK_SECONDS of wire time each
        chunk = max(1, int(_CHUNK_SECONDS / self._seconds_per_byte))
        for start in range(0, len(data), chunk):
            part = data[start : start + chunk]
            await self._clock.sleep(len(part) * self._seconds_per_byte)
            await self._send(part)

    async def read(self, size: int, timeout: float) -> bytes:
        try:
            return await within(self._clock, self._reader.readexactly(size), timeout)
        except asyncio.IncompleteReadError:
            raise OSError(errno.ECONNRESET) from None

    async def read_some(self, timeout: float) -> bytes:
        try:
            data = await within(self._clock, self._reader.read(4096), timeout)
        except TimeoutError:
            return b""
        if not data:
            raise OSError(errno.ECONNRESET)
        return data

    async def discard_input(self) -> None:
        for _ in range(_DISCARD_ROUNDS):
            if not await self.read_some(0.0):
                return

    async def drain_input(self) -> None:
        await self.discard_input()
