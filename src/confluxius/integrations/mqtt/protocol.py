"""Sans-IO MQTT 3.1.1 client state machine: no sockets, no time, no asyncio."""

from __future__ import annotations

from collections.abc import Sequence

from confluxius.integrations.mqtt.codec import decode_length, encode_length, encode_string
from confluxius.integrations.mqtt.topics import matches, valid_filter, valid_topic
from confluxius.plugin_api import (
    Acknowledged,
    BrokerEvent,
    BrokerSettings,
    CommunicationError,
    Connected,
    Credentials,
    Delivered,
    Message,
    Pong,
    Refused,
    Skipped,
)

MAX_PACKET = 1_048_576

_CONNECT = 0x10
_PUBLISH = 0x30
_PUBACK = 0x40
_SUBSCRIBE = 0x82
_UNSUBSCRIBE = 0xA2
_PINGREQ = 0xC0
_DISCONNECT = 0xE0
_GRANTED = (0x00, 0x01, 0x02, 0x80)


def _frame_error() -> CommunicationError:
    return CommunicationError("frame_error")


def _parse_connack(body: bytes) -> BrokerEvent | None:
    if len(body) == 2 and body[0] <= 1:
        if body[1] == 0:
            return Connected()
        if body[1] <= 5:
            return Refused(body[1])
    return None


def _packet(first: int, body: bytes) -> bytes:
    return bytes([first]) + encode_length(len(body)) + body


def _will(will: Message | None) -> tuple[int, bytes]:
    """The connect flags and payload part of the Last Will."""
    if will is None:
        return 0, b""
    if will.qos not in (0, 1) or not valid_topic(will.topic) or len(will.payload) > 0xFFFF:
        raise ValueError("invalid will")
    flags = 0x04 | (will.qos << 3) | (0x20 if will.retain else 0)
    return flags, encode_string(will.topic) + len(will.payload).to_bytes(2, "big") + will.payload


def _login(credentials: Credentials | None) -> tuple[int, bytes]:
    """The connect flags and payload part of user name and password."""
    if credentials is None:
        return 0, b""
    password = credentials.password
    secret = password.reveal() if hasattr(password, "reveal") else str(password)
    if "\x00" in credentials.username or "\x00" in secret:
        raise ValueError("invalid credentials")
    if not (credentials.username or secret):
        return 0, b""
    flags = 0x80
    tail = encode_string(credentials.username)
    if secret:
        flags |= 0x40
        tail += encode_string(secret)
    return flags, tail


class MqttProtocol:
    """One MQTT 3.1.1 client: clean session, optional Last Will, QoS 0 and 1."""

    def __init__(self, settings: BrokerSettings) -> None:
        self._settings = settings
        self._buffer = bytearray()
        self._skip = 0
        self._last_id = 0
        self._pending: dict[int, str] = {}
        self._filters: dict[int, int] = {}  # id of a SUBSCRIBE -> number of its filters

    # --- packets to send -------------------------------------------------------------------

    def connect(self) -> bytes:
        settings = self._settings
        if not 0 <= settings.keepalive <= 0xFFFF:
            raise ValueError("keepalive out of range")
        will_flags, will_part = _will(settings.will)
        login_flags, login_part = _login(settings.credentials)
        flags = 0x02 | will_flags | login_flags
        tail = will_part + login_part
        body = (
            encode_string("MQTT")
            + bytes([0x04, flags])
            + settings.keepalive.to_bytes(2, "big")
            + encode_string(settings.client_id)
            + tail
        )
        return _packet(_CONNECT, body)

    def subscribe(self, filters: Sequence[str]) -> tuple[int, bytes]:
        if not filters:
            raise ValueError("no filters")
        entries = b"".join(encode_string(f) + b"\x01" for f in filters)
        encode_length(2 + len(entries))
        token = self._next_id("sub")
        self._filters[token] = len(filters)
        return token, _packet(_SUBSCRIBE, token.to_bytes(2, "big") + entries)

    def unsubscribe(self, filters: Sequence[str]) -> tuple[int, bytes]:
        if not filters:
            raise ValueError("no filters")
        entries = b"".join(encode_string(f) for f in filters)
        encode_length(2 + len(entries))
        token = self._next_id("unsub")
        return token, _packet(_UNSUBSCRIBE, token.to_bytes(2, "big") + entries)

    def publish(self, message: Message) -> tuple[int | None, bytes]:
        if message.qos not in (0, 1):
            raise ValueError("unsupported qos")
        first = _PUBLISH | (message.qos << 1) | int(message.retain)
        body = encode_string(message.topic)
        encode_length(len(body) + 2 + len(message.payload))  # validates before an id is taken
        token = None
        if message.qos == 1:
            token = self._next_id("pub")
            body += token.to_bytes(2, "big")
        return token, _packet(first, body + message.payload)

    def release(self, token: int) -> None:
        """Free the identifier of a publication whose PUBACK never came."""
        if self._pending.get(token) == "pub":
            del self._pending[token]

    def ping(self) -> bytes:
        return bytes([_PINGREQ, 0])

    def disconnect(self) -> bytes:
        return bytes([_DISCONNECT, 0])

    # --- topic helpers ---------------------------------------------------------------------

    def matches(self, topic_filter: str, topic: str) -> bool:
        return matches(topic_filter, topic)

    def valid_filter(self, topic_filter: str) -> bool:
        return valid_filter(topic_filter)

    def valid_topic(self, topic: str) -> bool:
        return valid_topic(topic)

    # --- packet identifiers ----------------------------------------------------------------

    def _next_id(self, kind: str) -> int:
        for _ in range(65535):
            self._last_id = self._last_id % 65535 + 1
            if self._last_id not in self._pending:
                self._pending[self._last_id] = kind
                return self._last_id
        raise RuntimeError("no free packet identifier")

    # --- receiving -------------------------------------------------------------------------

    def _drain_skip(self) -> bool:
        """Discard what is left of an oversized PUBLISH; True while more of it is to come."""
        if self._skip:
            dropped = min(self._skip, len(self._buffer))
            del self._buffer[:dropped]
            self._skip -= dropped
        return bool(self._skip)

    def _take_packet(self, length: tuple[int, int], events: list[BrokerEvent]) -> bool:
        """Take the packet at the start of the buffer into `events`; False when the bytes of
        the packet (or of the part of an oversized one that is needed) are not all there."""
        remaining, size = length
        header = 1 + size
        buffer = self._buffer
        first = buffer[0]
        self._check_header(first, remaining)
        if remaining > MAX_PACKET:
            event = self._skip_publish(first, remaining, header)
            if event is None:
                return False
            events.append(event)
            return True
        if len(buffer) < header + remaining:
            return False
        body = bytes(buffer[header : header + remaining])
        del buffer[: header + remaining]
        events.append(self._parse(first, body))
        return True

    def receive(self, data: bytes) -> list[BrokerEvent]:
        """Events of received bytes. Raises only `CommunicationError("frame_error")`, never with
        topic or payload text."""
        events: list[BrokerEvent] = []
        buffer = self._buffer
        buffer += data
        while True:
            if self._drain_skip() or not buffer:
                return events
            try:
                length = decode_length(buffer, 1)
                if length is None or not self._take_packet(length, events):
                    return events
            except CommunicationError:
                self._reset()
                raise

    @staticmethod
    def _check_header(first: int, remaining: int) -> None:
        """Reject reserved and broker-only types, wrong flags and impossible lengths before
        the body is buffered."""
        kind, flags = first >> 4, first & 0x0F
        if kind == _PUBLISH >> 4:
            qos = (flags >> 1) & 3
            if qos > 1 or (qos == 0 and flags & 0x08):
                raise _frame_error()
            return
        if flags != 0 or remaining > MAX_PACKET:
            raise _frame_error()
        fixed = {2: 2, 4: 2, 11: 2, 13: 0}
        if kind in fixed:
            if remaining != fixed[kind]:
                raise _frame_error()
        elif kind != 9 or remaining < 3:
            raise _frame_error()

    def _reset(self) -> None:
        self._buffer.clear()
        self._skip = 0

    def _skip_publish(self, first: int, remaining: int, header: int) -> BrokerEvent | None:
        """An oversized PUBLISH: read up to its packet identifier, discard the rest. None while
        the bytes needed for that are missing."""
        qos = (first >> 1) & 3
        if qos > 1:
            raise _frame_error()
        buffer = self._buffer
        reply = b""
        consumed = 0
        if qos == 1:
            if len(buffer) < header + 2:
                return None
            topic_length = int.from_bytes(buffer[header : header + 2], "big")
            consumed = 2 + topic_length + 2
            if consumed > remaining:
                raise _frame_error()
            if len(buffer) < header + consumed:
                return None
            token = bytes(buffer[header + consumed - 2 : header + consumed])
            if token == b"\x00\x00":
                raise _frame_error()
            reply = bytes([_PUBACK, 2]) + token
        del buffer[: header + consumed]
        self._skip = remaining - consumed
        return Skipped(reply)

    def _parse(self, first: int, body: bytes) -> BrokerEvent:
        kind, flags = first >> 4, first & 0x0F
        if kind == 3:
            return self._parse_publish(flags, body)
        event = self._parse_control(kind, flags, body)
        if event is None:
            raise _frame_error()
        return event

    def _parse_control(self, kind: int, flags: int, body: bytes) -> BrokerEvent | None:
        """A packet that is not a PUBLISH, or None when it is malformed."""
        if flags != 0:
            return None
        if kind == 2:
            return _parse_connack(body)
        if kind == 4 and len(body) == 2:
            return self._acknowledge(body, (), "pub")
        if kind == 9 and len(body) >= 3:
            granted = tuple(body[2:])
            if all(code in _GRANTED for code in granted):
                return self._acknowledge(body[:2], granted, "sub")
        elif kind == 11 and len(body) == 2:
            return self._acknowledge(body, (), "unsub")
        elif kind == 13 and not body:
            return Pong()
        return None

    def _acknowledge(self, ident: bytes, granted: tuple[int, ...], kind: str) -> Acknowledged:
        token = int.from_bytes(ident, "big")
        if self._pending.get(token, kind) != kind:
            raise _frame_error()
        self._pending.pop(token, None)
        expected = self._filters.pop(token, None)
        if kind == "sub" and expected is not None and expected != len(granted):
            raise _frame_error()  # one return code per filter
        return Acknowledged(token, granted)

    @staticmethod
    def _parse_publish(flags: int, body: bytes) -> Delivered:
        qos = (flags >> 1) & 3
        if qos > 1 or (qos == 0 and flags & 0x08) or len(body) < 2:
            raise _frame_error()
        topic_length = int.from_bytes(body[:2], "big")
        end = 2 + topic_length
        if end > len(body):
            raise _frame_error()
        try:
            topic = body[2:end].decode("utf-8")
        except UnicodeDecodeError:
            raise _frame_error() from None
        if not valid_topic(topic):
            raise _frame_error()
        reply = b""
        if qos == 1:
            if end + 2 > len(body):
                raise _frame_error()
            ident = body[end : end + 2]
            if ident == b"\x00\x00":
                raise _frame_error()
            reply = bytes([_PUBACK, 2]) + ident
            end += 2
        return Delivered(Message(topic, body[end:], qos, bool(flags & 1)), reply)
