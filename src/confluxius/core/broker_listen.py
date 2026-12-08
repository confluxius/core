"""Listening at a broker for a moment: what the setup of a device shows to choose from.

Nothing is published and nothing is kept. Topics and payloads are never logged. The time is
bounded however much arrives."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field

from confluxius.core.broker_check import _BAD_LOGIN, _CLOSE_SECONDS
from confluxius.core.clock import Clock, within
from confluxius.core.transport import Transport
from confluxius.plugin_api import (
    Acknowledged,
    BrokerProtocol,
    CommunicationError,
    Connected,
    Delivered,
    Refused,
    Skipped,
)

log = logging.getLogger(__name__)

MAX_TOPICS = 200
MAX_TOPIC_LENGTH = 256  # a longer one could not become a value
MAX_PAYLOAD = 64 * 1024
_LOGIN_SECONDS = 5.0


@dataclass
class Heard:
    problem: str | None = None
    # topic -> (last payload, None if too large to use; whether the broker held it)
    messages: dict[str, tuple[bytes | None, bool]] = field(default_factory=dict)
    truncated: bool = False
    limit: int = MAX_TOPICS

    def add(self, topic: str, payload: bytes, retained: bool) -> None:
        if len(topic) > MAX_TOPIC_LENGTH:
            return
        if topic not in self.messages and len(self.messages) >= self.limit:
            self.truncated = True
            return
        # the flag stays: a later live message does not make the broker forget what it holds
        retained = retained or self.messages.get(topic, (None, False))[1]
        self.messages[topic] = (payload if len(payload) <= MAX_PAYLOAD else None, retained)


async def listen_broker(
    transport: Transport,
    protocol: BrokerProtocol,
    clock: Clock,
    topic_filter: str,
    seconds: float,
    *,
    had_credentials: bool,
    max_topics: int = MAX_TOPICS,
) -> Heard:
    """Log in, subscribe, collect for `seconds` and leave. The problems are those of the
    connection test: `unreachable`, `auth_required`, `auth_failed`, `refused`,
    `not_a_broker`. The transport is closed on every path."""
    heard = Heard(limit=max_topics)
    try:
        try:
            await transport.open()
        except OSError:
            heard.problem = "unreachable"
            return heard
        try:
            reason = await within(clock, _login(transport, protocol), _LOGIN_SECONDS)
            if reason is None:
                await _collect(transport, protocol, clock, topic_filter, seconds, heard)
            elif reason in _BAD_LOGIN:
                heard.problem = "auth_failed" if had_credentials else "auth_required"
            else:
                heard.problem = "refused"
        except (OSError, CommunicationError):
            heard.problem = "not_a_broker"
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("broker listen: the protocol failed: %s", type(error).__name__)
            heard.problem = "not_a_broker"
    finally:
        await transport.close(_CLOSE_SECONDS)
    return heard


async def _login(transport: Transport, protocol: BrokerProtocol) -> int | None:
    """None after an accepted login, else the return code."""
    await transport.write(protocol.connect())
    while True:
        for event in protocol.receive(await transport.read_some(_LOGIN_SECONDS)):
            if isinstance(event, Refused):
                return event.reason
            if isinstance(event, Connected):
                return None
        await asyncio.sleep(0)


async def _collect(
    transport: Transport,
    protocol: BrokerProtocol,
    clock: Clock,
    topic_filter: str,
    seconds: float,
    heard: Heard,
) -> None:
    _token, packet = protocol.subscribe([topic_filter])
    await transport.write(packet)
    with contextlib.suppress(TimeoutError):
        await within(clock, _read(transport, protocol, clock, seconds, heard), seconds)
    with contextlib.suppress(OSError):
        await transport.write(protocol.disconnect())


async def _read(
    transport: Transport, protocol: BrokerProtocol, clock: Clock, seconds: float, heard: Heard
) -> None:
    end = clock.monotonic() + seconds
    while heard.problem is None and clock.monotonic() < end:
        for event in protocol.receive(await transport.read_some(seconds)):
            await _take(transport, event, heard)
        await asyncio.sleep(0)  # a broker that never pauses must not keep the loop


async def _take(transport: Transport, event: object, heard: Heard) -> None:
    if isinstance(event, Delivered):
        heard.add(event.message.topic, event.message.payload, event.message.retain)
    if isinstance(event, Delivered | Skipped) and event.reply:
        await transport.write(event.reply)
    if isinstance(event, Acknowledged) and 0x80 in event.granted:
        heard.problem = "refused"
