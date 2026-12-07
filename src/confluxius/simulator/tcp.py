"""Modbus TCP (MBAP) server and RTU-over-TCP like a serial gateway."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Sequence

from confluxius.core.clock import SystemClock
from confluxius.integrations.modbus.framing import FrameError, mbap_frame, mbap_header
from confluxius.simulator.rtu import RtuSimulator, StreamTransport
from confluxius.simulator.slave import ModbusSlave


async def serve_tcp(
    slaves: Sequence[ModbusSlave],
    host: str,
    port: int,
    *,
    rtu: bool = False,
    seconds_per_byte: float = 0.0,
) -> asyncio.Server:
    """Start the server; rtu=True carries RTU frames over TCP like a serial gateway."""
    clock = SystemClock()
    by_unit = {slave.unit: slave for slave in slaves}

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(data: bytes) -> None:
            writer.write(data)
            await writer.drain()

        try:
            if rtu:
                transport = StreamTransport(clock, reader, send, seconds_per_byte)
                await RtuSimulator(clock, slaves).serve(transport)
            else:
                await _serve_mbap(clock, by_unit, reader, send)
        except (OSError, asyncio.IncompleteReadError, FrameError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    return await asyncio.start_server(handle, host, port)


async def _serve_mbap(clock, by_unit, reader, send) -> None:
    while True:
        transaction, remaining, unit = mbap_header(await reader.readexactly(7))
        pdu = await reader.readexactly(remaining - 1)
        slave = by_unit.get(unit)
        if slave is None:
            continue
        response = slave.handle(pdu)
        if not await slave.pace(clock):
            continue
        answer_unit = unit % 247 + 1 if slave.faults.corrupt else unit
        await send(mbap_frame(transaction, answer_unit, response))
