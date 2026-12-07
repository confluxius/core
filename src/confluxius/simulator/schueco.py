"""A Schüco RS485 bus with several inverters: answers from a file, silence and broken frames."""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from confluxius.core.clock import SystemClock
from confluxius.core.transport import Transport
from confluxius.simulator.rtu import StreamTransport

_IDLE_WAIT = 3600.0  # waiting for the start of a request: effectively for ever
_REQUEST_WAIT = 1.0  # the rest of a request that stalls this long is dropped
_COMMAND = re.compile(r"[0-9A-Za-z]")
_TEXT = re.compile(r"[ -~]*")
CORRUPT_KINDS = ("checksum", "truncated", "address")


def _check_texts(address: int, command: object, texts: object) -> list[str]:
    if not isinstance(command, str) or not _COMMAND.fullmatch(command):
        raise ValueError(f"address {address}: command {command!r} is not one character")
    if not isinstance(texts, list) or not texts:
        raise ValueError(f"address {address}, command {command}: no answers")
    for text in texts:
        if not isinstance(text, str) or not _TEXT.fullmatch(text):
            raise ValueError(f"address {address}, command {command}: answers are printable ASCII")
    return list(texts)


def _check_answers(address: object, commands: object) -> dict[str, list[str]]:
    """The commands of one address with their lists of answers; ValueError if wrong."""
    if isinstance(address, bool) or not isinstance(address, int) or not 1 <= address <= 99:
        raise ValueError(f"address {address!r} is not 1..99")
    if not isinstance(commands, dict) or not commands:
        raise ValueError(f"address {address}: map commands to lists of answers")
    return {command: _check_texts(address, command, texts) for command, texts in commands.items()}


def load_answers(path: str | Path) -> dict[int, dict[str, list[str]]]:
    """Read an answers file: {address 1..99: {command: [payload text, ...]}}.

    Raises ValueError for anything else; OSError if the file cannot be read."""
    try:
        document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ValueError("the file is not valid YAML") from error
    if not isinstance(document, dict) or not document:
        raise ValueError("the file must map addresses to commands")
    return {address: _check_answers(address, commands) for address, commands in document.items()}


@dataclass
class SchuecoFaults:
    silent: set[int] = field(default_factory=set)  # addresses that do not answer (night)
    corrupt: str | None = None  # one of CORRUPT_KINDS
    corrupt_every: int = 0  # every n-th answer is corrupted; 0: none
    delay: float = 0.115  # seconds before an answer, like the devices


def answer_frame(address: int, command: str, text: str) -> bytes:
    # its own check byte, not the plugin's: a mistake shared by both sides would go unnoticed
    body = f"*{address:02d}{command}{text} ".encode("ascii")
    return b"\n" + body + bytes((sum(body) % 256,)) + b"\r"


class SchuecoBus:
    """Answers `#aaC\\r` with the next payload of that address and command, in turn.

    Unknown addresses and commands, and silent addresses, get no answer. `faults` may be
    changed while the bus runs."""

    def __init__(
        self, answers: dict[int, dict[str, list[str]]], faults: SchuecoFaults | None = None
    ) -> None:
        self._answers = answers
        self.faults = faults if faults is not None else SchuecoFaults()
        self._turn: dict[tuple[int, str], int] = {}
        self._sent = 0

    async def serve(self, transport: Transport) -> None:
        """Answer requests until cancelled or the transport fails with OSError."""
        try:
            while True:
                request = await self._receive(transport)
                if request is not None:
                    await self._answer(transport, *request)
        except OSError:
            return

    @staticmethod
    async def _receive(transport: Transport) -> tuple[int, str] | None:
        try:
            if await transport.read(1, _IDLE_WAIT) != b"#":
                return None  # not the start of a request: skip it
            rest = await transport.read(4, _REQUEST_WAIT)
        except TimeoutError:
            return None
        digits, command, end = rest[:2], rest[2:3].decode("latin-1"), rest[3:]
        if not (digits.isdigit() and _COMMAND.fullmatch(command) and end == b"\r"):
            return None
        return int(digits), command

    async def _answer(self, transport: Transport, address: int, command: str) -> None:
        texts = self._answers.get(address, {}).get(command)
        if not texts or address in self.faults.silent:
            return
        turn = self._turn.get((address, command), 0)
        self._turn[(address, command)] = turn + 1
        text = texts[turn % len(texts)]
        self._sent += 1
        every = self.faults.corrupt_every
        broken = self.faults.corrupt if every > 0 and self._sent % every == 0 else None
        if broken == "address":
            out = answer_frame(address % 99 + 1, command, text)
        else:
            out = answer_frame(address, command, text)
            if broken == "checksum":
                out = out[:-2] + bytes((out[-2] ^ 0xFF,)) + b"\r"
            elif broken == "truncated":
                out = out[:-3]
        if self.faults.delay > 0:
            await asyncio.sleep(self.faults.delay)
        await transport.write(out)


async def serve_schueco_tcp(
    bus: SchuecoBus, host: str, port: int, *, seconds_per_byte: float = 0.0
) -> asyncio.Server:
    """Serve the bus over TCP like an RS485 network adapter."""
    clock = SystemClock()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def send(data: bytes) -> None:
            writer.write(data)
            await writer.drain()

        try:
            await bus.serve(StreamTransport(clock, reader, send, seconds_per_byte))
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    return await asyncio.start_server(handle, host, port)
