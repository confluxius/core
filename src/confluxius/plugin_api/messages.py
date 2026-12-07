"""Broker messages of plugin API 0.6.0: publications, neutral broker events and the broker
protocol a protocol plugin implements. The core never sees packet formats, only these values."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol, Self

from confluxius.plugin_api.http import Credentials


@dataclass(frozen=True, slots=True)
class Message:
    """One publication. The payload never appears in `repr`."""

    topic: str
    payload: bytes = field(repr=False)
    qos: int = 0
    retain: bool = False


@dataclass(frozen=True, slots=True)
class BrokerSettings:
    """What a broker session needs to connect; the credentials never appear in `repr`."""

    client_id: str
    keepalive: int
    credentials: Credentials | None = field(repr=False)
    will: Message | None = None  # Last Will: the broker publishes it when the connection breaks


@dataclass(frozen=True, slots=True)
class Connected:
    """CONNACK with return code 0."""


@dataclass(frozen=True, slots=True)
class Refused:
    """CONNACK with a return code other than 0 (1 to 5)."""

    reason: int


@dataclass(frozen=True, slots=True)
class Delivered:
    """A publication received from the broker. `reply` is the PUBACK for QoS 1, else b""."""

    message: Message
    reply: bytes


@dataclass(frozen=True, slots=True)
class Acknowledged:
    """SUBACK (`granted` holds the QoS per filter, 0x80 for a refused one), PUBACK or UNSUBACK
    (`granted` is empty). `token` is the packet identifier."""

    token: int
    granted: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Pong:
    """PINGRESP."""


@dataclass(frozen=True, slots=True)
class Skipped:
    """An oversized publication was read past and discarded. `reply` is its PUBACK for QoS 1."""

    reply: bytes = b""


BrokerEvent = Connected | Refused | Delivered | Acknowledged | Pong | Skipped


class BrokerProtocol(Protocol):
    """The state machine of one MQTT 3.1.1 client. It does no input or output and no timing:
    each method returns the bytes to send, `receive` returns the events of received bytes."""

    def connect(self) -> bytes:
        """The CONNECT packet for the settings of this client."""
        ...

    def subscribe(self, filters: Sequence[str]) -> tuple[int, bytes]:
        """A SUBSCRIBE packet for the filters, with its packet identifier."""
        ...

    def unsubscribe(self, filters: Sequence[str]) -> tuple[int, bytes]:
        """An UNSUBSCRIBE packet for the filters, with its packet identifier."""
        ...

    def publish(self, message: Message) -> tuple[int | None, bytes]:
        """A PUBLISH packet, with its packet identifier only for QoS 1."""
        ...

    def ping(self) -> bytes:
        """A PINGREQ packet."""
        ...

    # Optional (since 0.11.1): `release(token: int) -> None` frees the packet identifier of a
    # QoS 1 publication whose PUBACK did not come in time. The session calls it if present.

    def disconnect(self) -> bytes:
        """A DISCONNECT packet."""
        ...

    def receive(self, data: bytes) -> list[BrokerEvent]:
        """The events of received bytes; `CommunicationError("frame_error")` for a broken stream."""
        ...

    def matches(self, topic_filter: str, topic: str) -> bool:
        """Whether the topic matches the topic filter."""
        ...

    def valid_filter(self, topic_filter: str) -> bool:
        """Whether the string is a valid topic filter."""
        ...

    def valid_topic(self, topic: str) -> bool:
        """Whether the string is a valid topic name (for publications)."""
        ...


class Subscription(Protocol):
    """Messages of one topic filter. Use it as a context manager so it is released:

    `async with connection.subscribe(topic) as messages: async for message in messages: ...`"""

    def __aiter__(self) -> Subscription: ...

    async def __anext__(self) -> Message: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(self, *exc_info: object) -> None: ...

    async def aclose(self) -> None:
        """Release the subscription; idempotent."""
        ...
