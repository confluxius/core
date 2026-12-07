"""Test doubles for the broker session: a scripted state machine, a bench that wires a
`BrokerSession` to one end of a memory link, and a transport that writes in two halves.

The script protocol: every event ends with `;`.
  to the broker: connect b"C;", ping b"P;", disconnect b"D;", subscribe b"S<f1>,<f2>;",
  unsubscribe b"U<f1>,<f2>;", publish b"M<topic>;" (QoS 1 gets a token)
  from the broker: b"c;" Connected, b"r<n>;" Refused(n), b"a<n>;" Acknowledged (one granted QoS 1
  per filter of SUBSCRIBE n, else ()), b"x<n>;" Acknowledged(n, (0x80,)), b"p;" Pong,
  b"m<topic>;" Delivered(topic, b"v"), b"q<topic>;" Delivered at QoS 1 with the PUBACK b"A;",
  b"s;" Skipped, b"!;" frame error, b"?;" a plain UnicodeDecodeError from plugin code."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.health import BackoffPolicy, DeviceHealth
from confluxius.core.messages import BrokerSession
from confluxius.plugin_api import (
    Acknowledged,
    BrokerEvent,
    CommunicationError,
    Connected,
    Delivered,
    Message,
    Pong,
    Refused,
    Skipped,
)
from confluxius.transports.memory import MemoryTransport


class ScriptedProtocol:
    def __init__(self) -> None:
        self._token = 0
        self._buffer = b""
        self._filters: dict[int, int] = {}  # token of a SUBSCRIBE -> number of filters

    def _next(self) -> int:
        self._token += 1
        return self._token

    def connect(self) -> bytes:
        return b"C;"

    def ping(self) -> bytes:
        return b"P;"

    def disconnect(self) -> bytes:
        return b"D;"

    def subscribe(self, filters: Sequence[str]) -> tuple[int, bytes]:
        token = self._next()
        self._filters[token] = len(filters)
        return token, b"S" + ",".join(filters).encode() + b";"

    def unsubscribe(self, filters: Sequence[str]) -> tuple[int, bytes]:
        return self._next(), b"U" + ",".join(filters).encode() + b";"

    def publish(self, message: Message) -> tuple[int | None, bytes]:
        if message.qos == 2:
            raise ValueError("qos 2")
        token = self._next() if message.qos == 1 else None
        return token, b"M" + message.topic.encode() + b";"

    def receive(self, data: bytes) -> list[BrokerEvent]:
        self._buffer += data
        events: list[BrokerEvent] = []
        while b";" in self._buffer:
            raw, self._buffer = self._buffer.split(b";", 1)
            events.append(self._event(raw))
        return events

    def _event(self, raw: bytes) -> BrokerEvent:
        kind, rest = raw[:1], raw[1:].decode()
        if kind == b"c":
            return Connected()
        if kind == b"r":
            return Refused(int(rest))
        if kind == b"a":
            token = int(rest)
            return Acknowledged(token, (1,) * self._filters.get(token, 0))
        if kind == b"x":
            return Acknowledged(int(rest), (0x80,))
        if kind == b"p":
            return Pong()
        if kind == b"m":
            return Delivered(Message(rest, b"v"), b"")
        if kind == b"q":
            return Delivered(Message(rest, b"v", qos=1), b"A;")
        if kind == b"s":
            return Skipped()
        if kind == b"t":
            return Skipped(b"A;")
        if kind == b"?":
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "secret-looking text")
        raise CommunicationError("frame_error")

    def matches(self, topic_filter: str, topic: str) -> bool:
        return (
            topic_filter == topic
            or topic_filter == "#"
            or (topic_filter.endswith("/#") and topic.startswith(topic_filter[:-1]))
        )

    def valid_filter(self, topic_filter: str) -> bool:
        levels = topic_filter.split("/")
        if not topic_filter:
            return False
        for index, level in enumerate(levels):
            if "#" in level and (level != "#" or index != len(levels) - 1):
                return False
            if "+" in level and level != "+":
                return False
        return True

    def valid_topic(self, topic: str) -> bool:
        return bool(topic) and "+" not in topic and "#" not in topic


class SplitWrite(MemoryTransport):
    """Writes in two halves with a loop turn in between, so that unguarded writers interleave."""

    async def write(self, data: bytes) -> None:
        half = len(data) // 2
        await super().write(data[:half])
        await asyncio.sleep(0)
        await super().write(data[half:])


async def settle() -> None:
    for _ in range(40):
        await asyncio.sleep(0)


def bench(
    clock: FakeClock,
    *,
    transport_class: type[MemoryTransport] = MemoryTransport,
    protocol_factory: Callable[[], ScriptedProtocol] = ScriptedProtocol,
    keepalive: int = 60,
    status: tuple[str, str, str] | None = None,
) -> tuple[BrokerSession, MemoryTransport, list[str]]:
    """A session on one end of a memory link; the other end is the broker. `errors` collects
    what the session reports through `on_io_error`."""
    ours, broker = transport_class.pair(clock, seconds_per_byte=0.0)
    errors: list[str] = []
    health = DeviceHealth(clock, EventBus(), "broker1", BackoffPolicy())
    session = BrokerSession(
        clock,
        ours,
        protocol_factory,
        health,
        5.0,
        keepalive,
        on_io_error=errors.append,
        status=status,
    )
    return session, broker, errors
