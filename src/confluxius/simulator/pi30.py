"""A Voltronic PI30 inverter on its serial line: answers the queries with prepared data."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Collection, Mapping

from confluxius.core.clock import SystemClock
from confluxius.core.transport import Transport
from confluxius.simulator.rtu import StreamTransport

_IDLE_WAIT = 3600.0  # waiting for the start of a request: effectively for ever
_REQUEST_WAIT = 1.0  # the rest of a request that stalls this long is dropped
_MAX_REQUEST = 64
_ESCAPED = (0x28, 0x0D, 0x0A, 0x00)

# answers without the opening bracket, in the layouts of the manufacturer documents
ANSWERS_PI30 = {
    "QPI": "PI30",
    "QID": "92931909100412",
    "QVFW": "VERFW:00123.01",
    "QMOD": "B",
    "QPIWS": "0" * 5 + "1" + "0" * 30,
    "QPIRI": (
        "230.0 21.7 230.0 50.0 21.7 5000 5000 48.0 48.0 46.0 56.4 54.0 0 10 010 1 1 0 6 01 0 0"
        " 54.0 0 1"
    ),
    "QPIGS": (
        "230.0 50.0 230.0 50.0 0460 0400 010 380 52.10 010 085 0035 0003.5 350.0 52.20 00000"
        " 00110110 00 00 00180 010"
    ),
    "QPIGS2": "0003 350.0 52.20 00180 00000000 0000 0000 0000 000.0 00.00 0000 00180",
    "QET": "00123456",
}
ANSWERS_REVO = {
    **ANSWERS_PI30,
    "QPIRI": (
        "230.0 20.0 230.0 50.0 20.0 5500 5500 48.0 44.0 40.0 56.0 54.0 1 60 06 1 0 1 6 01 0 0"
        " 52.0 0 1"
    ),
    "QPIGS": (
        "234.0 50.0 230.0 49.9 0000 0736 013 401 50.00 010 081 0026 0622 311.0 53.00 00000"
        " 00010110 00 00 00622 010"
    ),
}


def _crc(data: bytes) -> int:
    # its own CRC-16/XMODEM, not the plugin's: a mistake shared by both sides would go unnoticed
    value = 0
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x1021 if value & 0x8000 else value << 1) & 0xFFFF
    return value


def _crc_bytes(data: bytes) -> bytes:
    # a byte that could be taken for a framing character goes out incremented by one
    return bytes(b + 1 if b in _ESCAPED else b for b in _crc(data).to_bytes(2, "big"))


def _frame(body: bytes, with_crc: bool = True) -> bytes:
    return body + (_crc_bytes(body) if with_crc else b"") + b"\r"


class Pi30Inverter:
    """Answers `command CRC \r` with the text prepared for the command; commands of `nak` and
    unknown ones get `(NAK`, with the CRC unless `crc_on_nak` is False; commands of `silent` and a request with a
    wrong CRC get no answer. `requests` lists the commands asked."""

    def __init__(
        self,
        answers: Mapping[str, str],
        nak: Collection[str] = (),
        crc_on_nak: bool = True,
        silent: Collection[str] = (),
    ) -> None:
        self.answers = dict(answers)
        self.nak = set(nak)
        self.crc_on_nak = crc_on_nak
        self.silent = set(silent)
        self.requests: list[str] = []

    async def serve(self, transport: Transport) -> None:
        """Answer requests until cancelled or the transport fails with OSError."""
        try:
            while True:
                request = await self._receive(transport)
                answer = self._answer(request) if request is not None else None
                if answer is not None:
                    await transport.write(answer)
        except OSError:
            return

    @staticmethod
    async def _receive(transport: Transport) -> str | None:
        """The command of a request with a right CRC, otherwise None."""
        try:
            data = await transport.read(1, _IDLE_WAIT)
            while not data.endswith(b"\r") and len(data) < _MAX_REQUEST:
                data += await transport.read(1, _REQUEST_WAIT)
        except TimeoutError:
            return None
        body, check = data[:-3], data[-3:-1]
        if not data.endswith(b"\r") or len(data) < 4 or check != _crc_bytes(body):
            return None
        return body.decode("ascii", errors="replace")

    def _answer(self, command: str) -> bytes | None:
        self.requests.append(command)
        if command in self.silent:
            return None
        if command in self.nak or command not in self.answers:
            return _frame(b"(NAK", self.crc_on_nak)
        return _frame(("(" + self.answers[command]).encode("ascii"))


async def serve_pi30_tcp(
    inverter: Pi30Inverter, host: str, port: int, *, seconds_per_byte: float = 0.0
) -> asyncio.Server:
    """Serve the inverter over TCP like a serial network adapter."""
    clock = SystemClock()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(data: bytes) -> None:
            writer.write(data)
            await writer.drain()

        try:
            await inverter.serve(StreamTransport(clock, reader, send, seconds_per_byte))
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    return await asyncio.start_server(handle, host, port)
