"""A Daly Smart BMS on its UART: answers the requests of the document with prepared data."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping, Sequence

from confluxius.core.clock import SystemClock
from confluxius.core.transport import Transport
from confluxius.simulator.rtu import StreamTransport

_IDLE_WAIT = 3600.0  # waiting for the start of a request: effectively for ever
_REQUEST_WAIT = 1.0  # the rest of a request that stalls this long is dropped


def _frame(command: int, data: bytes, address: int = 0x01) -> bytes:
    # its own check byte, not the plugin's: a mistake shared by both sides would go unnoticed
    assert len(data) == 8, "a frame carries eight data bytes"
    body = bytes((0xA5, address, command, 0x08)) + data
    return body + bytes((sum(body) % 256,))


def cell_frames(cells_mv: Sequence[int]) -> list[bytes]:
    """The frames of the cells (data ID 0x95): the number of the frame, three voltages of two
    bytes, one byte of nothing."""
    frames = []
    for number, start in enumerate(range(0, len(cells_mv), 3)):
        group = list(cells_mv[start : start + 3]) + [0] * 3
        data = bytes((number,)) + b"".join(int(mv).to_bytes(2, "big") for mv in group[:3]) + b"\x00"
        frames.append(_frame(0x95, data))
    return frames


class DalyBms:
    """Answers `A5 40 id 08 ...` with the eight bytes prepared for that data ID; the cells come as
    frames of three. A data ID without data gets no answer. `silent` switches all answers off,
    `requests` lists the data IDs asked."""

    def __init__(self, data: Mapping[int, bytes], cells_mv: Sequence[int] = ()) -> None:
        self.data = {command: bytes(value) for command, value in data.items()}
        self.cells_mv = list(cells_mv)
        self.silent = False
        self.requests: list[int] = []

    async def serve(self, transport: Transport) -> None:
        """Answer requests until cancelled or the transport fails with OSError."""
        try:
            while True:
                request = await self._receive(transport)
                if request is not None:
                    await self._answer(transport, request)
        except OSError:
            return

    @staticmethod
    async def _receive(transport: Transport) -> int | None:
        try:
            if await transport.read(1, _IDLE_WAIT) != b"\xa5":
                return None  # not the start of a request: skip it
            rest = await transport.read(12, _REQUEST_WAIT)
        except TimeoutError:
            return None
        body = b"\xa5" + rest[:-1]
        if rest[0] != 0x40 or rest[2] != 0x08 or rest[-1] != sum(body) % 256:
            return None
        return rest[1]

    async def _answer(self, transport: Transport, command: int) -> None:
        self.requests.append(command)
        if self.silent:
            return
        if command == 0x95 and self.cells_mv:
            await transport.write(b"".join(cell_frames(self.cells_mv)))
        elif command in self.data:
            await transport.write(_frame(command, self.data[command]))


async def serve_daly_tcp(
    bms: DalyBms, host: str, port: int, *, seconds_per_byte: float = 0.0
) -> asyncio.Server:
    """Serve the BMS over TCP like a serial network adapter."""
    clock = SystemClock()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(data: bytes) -> None:
            writer.write(data)
            await writer.drain()

        try:
            await bms.serve(StreamTransport(clock, reader, send, seconds_per_byte))
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    return await asyncio.start_server(handle, host, port)
