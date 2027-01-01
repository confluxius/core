"""Communication contracts: priorities, stable error codes, and the views a plugin gets."""

from __future__ import annotations

from collections.abc import MutableMapping
from contextlib import AbstractAsyncContextManager
from enum import IntEnum
from typing import Any, Protocol, Self

from confluxius.plugin_api.http import Credentials
from confluxius.plugin_api.messages import Subscription


class Priority(IntEnum):
    """Queue priority of a transaction; a lower value is served first."""

    CONTROL = 0
    MANUAL = 1
    SCHEDULED = 2
    MAINTENANCE = 3


COMMUNICATION_CODES = frozenset(
    {
        "auth_failed",
        "auth_required",
        "closed",
        "connect_failed",
        "connection_closed",
        "device_blocked",
        "device_exception",
        "device_not_found",
        "frame_error",
        "invalid_address",
        "not_a_broker",
        "not_a_stream",
        "not_multicast",
        "not_transactional",
        "overdue",
        "queue_timeout",
        "resource_unavailable",
        "response_too_large",
        "response_timeout",
        "stream_busy",
        "subscription_refused",
        "transaction_limit",
    }
)


class CommunicationError(Exception):
    """A failed exchange with a stable code; never carries bytes or OS text."""

    def __init__(self, code: str, **params: object) -> None:
        if code not in COMMUNICATION_CODES:
            raise ValueError(f"unknown communication code: {code}")
        super().__init__(code, params)
        self.code = code
        self.params = params

    def __str__(self) -> str:
        return f"{self.code} {self.params}"


class Link(Protocol):
    """One transaction's view of the bus, bound to one device address."""

    @property
    def address(self) -> str: ...

    async def send(self, data: bytes) -> None: ...

    async def receive(self, size: int) -> bytes:
        """Return exactly `size` bytes."""
        ...

    async def receive_some(self) -> bytes:
        """Return at least one byte, everything buffered at that moment; `response_timeout`
        if nothing arrives within the response timeout."""
        ...

    def reset(self) -> None:
        """The state of the connection is undetermined: before the next send it is flushed
        or, for a connection on demand, rebuilt."""
        ...

    @property
    def peer(self) -> str:
        """`host` or `host:port` (port only if not the default of the scheme) of a network
        resource; "" for a serial one."""
        ...

    @property
    def credentials(self) -> Credentials | None: ...

    @property
    def memo(self) -> MutableMapping[str, object]:
        """Scratch memory of this connection, cleared whenever the resource is opened."""
        ...


class BluetoothLink(Protocol):
    """One transaction with a Bluetooth device (since 0.33.3): the platform connects with the
    first `subscribe` and disconnects when the transaction ends, whatever happens in it.

    `device_not_found`: out of reach, off, or connected to another program. `connect_failed`:
    the device refused or dropped the connection; after it, calling `subscribe` again connects
    anew after a short pause, once per transaction and only while there is time for it. Repeat
    the whole request then, and only one that changes nothing in the device. A characteristic is
    named by its UUID, the short form ("ffe1") included."""

    @property
    def address(self) -> str: ...

    async def subscribe(self, *characteristics: str, settle: float = 0.0) -> None:
        """Receive the notifications of these characteristics; then wait `settle` seconds, for
        devices that need a moment before the first request."""
        ...

    async def write(self, characteristic: str, data: bytes, *, response: bool) -> None:
        """Send `data`, with or without a confirmation of the device. The time for the answer
        starts anew."""
        ...

    async def receive_some(self) -> bytes:
        """The next piece of the answer; `response_timeout` when the answer takes too long as
        a whole, however many pieces came."""
        ...


class Stream(Protocol):
    """Chunks of a sending device. Use it as a context manager so the stream is released:

    `async with connection.stream() as chunks: async for chunk in chunks: ...`"""

    def __aiter__(self) -> Stream: ...

    async def __anext__(self) -> bytes: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(self, *exc_info: object) -> None: ...

    async def aclose(self) -> None:
        """Release the stream; idempotent."""
        ...


class Datagrams(Protocol):
    """The datagrams of a multicast group, one `bytes` each, every receiver gets all of them.
    Use it as a context manager so the receiver is released:

    `async with connection.datagrams() as datagrams: async for datagram in datagrams: ...`"""

    def __aiter__(self) -> Datagrams: ...

    async def __anext__(self) -> bytes: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(self, *exc_info: object) -> None: ...

    async def aclose(self) -> None:
        """Release the receiver; idempotent."""
        ...


class Connection(Protocol):
    """What a device integration gets for its configured resource and address."""

    def transaction(
        self,
        priority: Priority = Priority.SCHEDULED,
        *,
        contiguous: bool = False,
        respect_health: bool = False,
    ) -> AbstractAsyncContextManager[Any]:
        """Yield the adapter's client for one transaction. With `respect_health` a control
        transaction is refused (`device_blocked`) too while the health check blocks the device."""
        ...

    @property
    def address(self) -> str:
        """The address the device is set up with at its resource (since 0.33.0), as text: a
        serial number on a multicast resource, a unit id on a bus; empty if it has none."""
        ...

    def stream(self) -> Stream:
        """Claim the received chunks; stream resources only. Consumers should use
        `async with connection.stream() as chunks: async for chunk in chunks: ...`."""
        ...

    def datagrams(self) -> Datagrams:
        """Receive every datagram of the multicast group (since 0.33.0); multicast resources
        only (`not_multicast` otherwise). Several receivers may listen at the same time; a
        plugin never sends. Use `async with connection.datagrams() as datagrams: ...`."""
        ...

    def subscribe(self, topic_filter: str) -> Subscription:
        """Receive the messages of a topic filter; broker resources only (`not_a_broker`
        otherwise). The filter is checked at once: `ValueError` if it is invalid. Several
        subscribers may share a filter; a refused filter ends their iteration with
        `subscription_refused`."""
        ...

    @property
    def status_topic(self) -> str:
        """The status topic of the broker resource (`online`/`offline` with a Last Will);
        empty without one and for other resources."""
        ...

    @property
    def status_online(self) -> str:
        """The payload of the status topic while connected; empty without a status topic."""
        ...

    @property
    def status_offline(self) -> str:
        """The payload of the status topic as Last Will; empty without a status topic."""
        ...

    @property
    def connected(self) -> bool:
        """Whether the broker connection stands right now (since 0.30.0); False for other
        resources."""
        ...

    @property
    def connections(self) -> int:
        """How many broker connections have been made (since 0.30.0): the number of the
        current one while `connected`; 0 for other resources."""
        ...

    async def wait_disconnected(self, connection: int) -> None:
        """Wait until the broker connection with this number is gone (since 0.30.0); it
        returns at once for an older one. Broker resources only (`not_a_broker` otherwise),
        `closed` once the resource has ended."""
        ...

    async def wait_connected(self, after: int = 0) -> int:
        """Wait until the broker connection stands and more than `after` connections have been
        made; returns their number. The status `online` is out before this returns. Broker
        resources only (`not_a_broker` otherwise), `closed` once the resource has ended."""
        ...

    async def publish(
        self, topic: str, payload: bytes, *, qos: int = 0, retain: bool = False
    ) -> None:
        """Publish one message; broker resources only (`not_a_broker` otherwise). QoS 0 or 1
        only, `ValueError` for QoS 2. Returns after the PUBACK for QoS 1, `response_timeout`
        if it does not come, `connection_closed` if the connection breaks first."""
        ...
