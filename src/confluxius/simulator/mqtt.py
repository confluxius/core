"""A small MQTT 3.1.1 broker for tests and demos: login, wildcard subscriptions, QoS 0/1 in both
directions, retained messages, periodic "tick" topics and faults. It has its own tiny codec on
purpose: a mistake shared by client and counterpart would otherwise go unnoticed."""

from __future__ import annotations

import asyncio
import contextlib
import ssl as ssl_module
from collections.abc import Sequence

CONNECT, PUBLISH, PUBACK = 1, 3, 4
SUBSCRIBE, UNSUBSCRIBE, PINGREQ, DISCONNECT = 8, 10, 12, 14
REFUSED_PREFIX = "refuse/"  # a filter below this prefix is answered with 0x80
SUBACK_REFUSED = 0x80


class _Malformed(Exception):
    """A client packet this broker refuses to interpret."""


# --- codec ---------------------------------------------------------------------------------------


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        value, digit = divmod(value, 128)
        out.append(digit | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _packet(first: int, body: bytes = b"") -> bytes:
    return bytes([first]) + _varint(len(body)) + body


def _pack_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return len(raw).to_bytes(2, "big") + raw


def _take_str(data: bytes, pos: int) -> tuple[str, int]:
    raw, end = _take_bytes(data, pos)
    return raw.decode("utf-8"), end


def _take_bytes(data: bytes, pos: int) -> tuple[bytes, int]:
    if pos + 2 > len(data):
        raise _Malformed
    end = pos + 2 + int.from_bytes(data[pos : pos + 2], "big")
    if end > len(data):
        raise _Malformed
    return data[pos + 2 : end], end


async def _read_packet(reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
    """(type, flags, body) of the next packet; IncompleteReadError at the end of the stream."""
    first = (await reader.readexactly(1))[0]
    length, shift = 0, 0
    while True:
        digit = (await reader.readexactly(1))[0]
        length |= (digit & 0x7F) << shift
        shift += 7
        if not digit & 0x80:
            break
    return first >> 4, first & 0x0F, await reader.readexactly(length)


def topic_matches(topic_filter: str, topic: str) -> bool:
    filter_levels = topic_filter.split("/")
    levels = topic.split("/")
    if topic.startswith("$") and filter_levels[0] in ("#", "+"):
        return False
    for index, level in enumerate(filter_levels):
        if level == "#":
            return True
        if index >= len(levels) or (level != "+" and level != levels[index]):
            return False
    return len(levels) == len(filter_levels)


# --- broker --------------------------------------------------------------------------------------


class _Client:
    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        self.filters: dict[str, int] = {}  # filter -> granted QoS
        self.muted = False  # silent broker: nothing is written any more
        self.will: tuple[str, bytes, int, bool] | None = None  # topic, payload, qos, retain
        self.next_id = 0

    def send(self, data: bytes) -> None:
        if not self.muted and not self.writer.is_closing():
            self.writer.write(data)

    def packet_id(self) -> int:
        self.next_id = self.next_id % 65535 + 1
        return self.next_id


class MqttBroker:
    def __init__(
        self,
        *,
        username: str | None = None,
        password: str | None = None,
        refuse: int = 0,
        silent: bool = False,
        tick: Sequence[tuple[str, float]] = (),
    ) -> None:
        self.username = username
        self.password = password
        self.refuse = refuse
        self.silent = silent
        self.tick = tuple(tick)
        self.retained: dict[str, tuple[bytes, int]] = {}  # topic -> (payload, qos)
        self.stats = {
            "connects": 0,
            "subscribes": 0,
            "publishes_in": 0,
            "publishes_out": 0,
            "malformed": 0,
        }
        self._clients: list[_Client] = []
        self._server: asyncio.Server | None = None
        self._handlers: set[asyncio.Task[None]] = set()
        self._writers: set[asyncio.StreamWriter] = set()  # every connection, CONNECT or not
        self.address: tuple[str, int] = ("", 0)
        self._ticks: list[asyncio.Task[None]] = []

    async def start(self, host: str, port: int, *, ssl: ssl_module.SSLContext | None = None) -> int:
        """Listen and start the tick topics; returns the port actually chosen."""
        self._server = await asyncio.start_server(self._serve, host, port, ssl=ssl)
        self._ticks = [
            asyncio.ensure_future(self._tick(topic, seconds)) for topic, seconds in self.tick
        ]
        self.address = self._server.sockets[0].getsockname()[:2]
        return self.address[1]

    def filters(self) -> set[str]:
        """Every filter the connected clients have subscribed to."""
        return {f for client in self._clients for f in client.filters}

    def stop_ticks(self) -> None:
        for task in self._ticks:
            task.cancel()
        self._ticks = []

    def drop_connections(self) -> None:
        for writer in self._writers:
            writer.close()

    async def close(self) -> None:
        self.stop_ticks()
        if self._server is not None:
            self._server.close()
        self.drop_connections()
        handlers = list(self._handlers)
        await asyncio.gather(*handlers, return_exceptions=True)
        if self._server is not None:
            with contextlib.suppress(TimeoutError):  # 3.12+ waits for every client connection
                await asyncio.wait_for(self._server.wait_closed(), 5)

    # --- sending ---------------------------------------------------------------------------

    def deliver(self, topic: str, payload: bytes, qos: int = 0) -> None:
        """One copy per client, however many of its filters match (as Mosquitto does)."""
        for client in self._clients:
            granted = [q for f, q in client.filters.items() if topic_matches(f, topic)]
            if granted:
                self._send_publish(client, topic, payload, min(qos, max(granted)))

    def _send_publish(
        self, client: _Client, topic: str, payload: bytes, qos: int, retain: bool = False
    ) -> None:
        body = _pack_str(topic)
        if qos:
            body += client.packet_id().to_bytes(2, "big")
        client.send(_packet((PUBLISH << 4) | (qos << 1) | int(retain), body + payload))
        self.stats["publishes_out"] += 1

    async def _tick(self, topic: str, seconds: float) -> None:
        counter = 0
        while True:
            await asyncio.sleep(seconds)
            counter += 1
            self.deliver(topic, str(counter).encode())

    # --- serving ---------------------------------------------------------------------------

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._handlers.add(task)
        self._writers.add(writer)
        client = _Client(writer)
        try:
            await self._talk(client, reader)
        except (asyncio.IncompleteReadError, ConnectionError, ssl_module.SSLError):
            pass
        except (_Malformed, IndexError, UnicodeDecodeError):
            self.stats["malformed"] += 1  # the connection is closed below
        finally:
            self._handlers.discard(task)
            self._writers.discard(writer)
            if client in self._clients:
                self._clients.remove(client)
            if client.will is not None:  # ended without DISCONNECT: the will goes out
                self._publish_will(client.will)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def _on_packet(self, client: _Client, kind: int, flags: int, body: bytes) -> bool:
        """Handle one packet after CONNECT; True when the client said goodbye."""
        if kind == PUBLISH:
            self._on_publish(client, flags, body)
            return False
        fixed = 2 if kind in (SUBSCRIBE, UNSUBSCRIBE) else 0
        if flags != fixed:
            raise _Malformed
        if kind == SUBSCRIBE:
            self._on_subscribe(client, body)
        elif kind == UNSUBSCRIBE:
            self._on_unsubscribe(client, body)
        elif kind == PINGREQ:
            client.send(_packet(0xD0))
        elif kind == DISCONNECT:
            client.will = None
            return True
        elif kind != PUBACK:  # a PUBACK from the client needs no action
            raise _Malformed
        return False

    async def _talk(self, client: _Client, reader: asyncio.StreamReader) -> None:
        kind, flags, body = await _read_packet(reader)
        if kind != CONNECT or flags != 0:
            raise _Malformed
        if not self._login(client, body):
            return
        self._clients.append(client)
        while True:
            kind, flags, body = await _read_packet(reader)
            if self._on_packet(client, kind, flags, body):
                return

    def _login(self, client: _Client, body: bytes) -> bool:
        """Answer CONNECT; True if the client is let in."""
        name, pos = _take_str(body, 0)
        if name != "MQTT" or pos + 4 > len(body) or body[pos] != 4:
            raise _Malformed
        flags = body[pos + 1]
        pos += 4  # level, flags, keepalive
        _, pos = _take_str(body, pos)  # client id
        will = None
        if flags & 0x04:  # will topic and message
            will_topic, pos = _take_str(body, pos)
            will_payload, pos = _take_bytes(body, pos)
            will = (will_topic, will_payload, (flags >> 3) & 3, bool(flags & 0x20))
        user = password = None
        if flags & 0x80:
            user, pos = _take_str(body, pos)
        if flags & 0x40:
            raw, pos = _take_bytes(body, pos)
            password = raw.decode("utf-8")
        code = self.refuse
        if (
            not code
            and self.username is not None
            and (user != self.username or password != self.password)
        ):
            code = 4
        self.stats["connects"] += 1
        client.send(_packet(0x20, bytes([0, code])))
        if code:
            return False
        client.muted = self.silent
        client.will = will
        return True

    def _publish_will(self, will: tuple[str, bytes, int, bool]) -> None:
        topic, payload, qos, retain = will
        if retain:
            if payload:
                self.retained[topic] = (payload, min(qos, 1))
            else:
                self.retained.pop(topic, None)
        self.deliver(topic, payload, qos)

    def _on_publish(self, client: _Client, flags: int, body: bytes) -> None:
        qos = (flags >> 1) & 3
        if qos == 3:
            raise _Malformed
        topic, pos = _take_str(body, 0)
        if qos:
            client.send(_packet(PUBACK << 4, body[pos : pos + 2]))
            pos += 2
        payload = body[pos:]
        self.stats["publishes_in"] += 1
        if flags & 1:  # retain
            if payload:
                self.retained[topic] = (payload, min(qos, 1))
            else:
                self.retained.pop(topic, None)
        self.deliver(topic, payload, min(qos, 1))

    def _on_subscribe(self, client: _Client, body: bytes) -> None:
        self.stats["subscribes"] += 1
        packet_id = body[:2]
        pos = 2
        granted = bytearray()
        accepted: dict[str, int] = {}
        while pos < len(body):
            topic_filter, pos = _take_str(body, pos)
            requested = body[pos]  # IndexError if cut off: malformed
            pos += 1
            if topic_filter.startswith(REFUSED_PREFIX):
                granted.append(SUBACK_REFUSED)
            else:
                if requested > 2:
                    raise _Malformed
                granted.append(min(requested, 1))
                accepted[topic_filter] = granted[-1]
                client.filters[topic_filter] = granted[-1]
        client.send(_packet(0x90, packet_id + bytes(granted)))
        for topic, (payload, qos) in self.retained.items():  # once per topic
            levels = [q for f, q in accepted.items() if topic_matches(f, topic)]
            if levels:
                self._send_publish(client, topic, payload, min(qos, max(levels)), retain=True)

    def _on_unsubscribe(self, client: _Client, body: bytes) -> None:
        pos = 2
        while pos < len(body):
            topic_filter, pos = _take_str(body, pos)
            client.filters.pop(topic_filter, None)
        client.send(_packet(0xB0, body[:2]))
