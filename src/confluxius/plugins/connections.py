"""The `Connection` a plugin instance gets: its resource, its address, and the adapter that
turns a transaction's link into a protocol client."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from confluxius.core.resources import ResourceError, ResourceManager
from confluxius.core.session import DeviceTiming
from confluxius.plugin_api import (
    CommunicationError,
    Datagrams,
    Message,
    PointReader,
    PointWriter,
    Priority,
    ProtocolAdapter,
    Stream,
    Subscription,
)

log = logging.getLogger(__name__)

# A plugin cannot import the core's ResourceError; these are the codes it sees instead.
_TRANSLATED = {
    "not_a_stream": "not_a_stream",
    "not_transactional": "not_transactional",
    "not_a_broker": "not_a_broker",
    "not_multicast": "not_multicast",
    "unknown_resource": "resource_unavailable",
}


def _translate(error: ResourceError) -> CommunicationError:
    # code only: no parameters, no exception text
    return CommunicationError(_TRANSLATED.get(error.code, "resource_unavailable"))


class ManagedConnection:
    def __init__(
        self,
        manager: ResourceManager,
        resource: str,
        address: str,
        adapter_name: str,
        adapter: ProtocolAdapter | None,
        timing: DeviceTiming,
    ) -> None:
        self._manager = manager
        self._resource = resource
        self._address = address
        self._adapter_name = adapter_name
        self._adapter = adapter
        self._timing = timing

    @property
    def resource(self) -> str:
        """The resource the connection uses (for the load check)."""
        return self._resource

    @property
    def address(self) -> str:
        """The address the device is set up with, as text."""
        return self._address

    @property
    def response_timeout(self) -> float | None:
        """The device's own response timeout; None: the one of the resource."""
        return self._timing.response_timeout

    @property
    def min_pause(self) -> float:
        """The device's pause between two requests (for the load check)."""
        return self._timing.min_pause

    @asynccontextmanager
    async def transaction(
        self,
        priority: Priority = Priority.SCHEDULED,
        *,
        contiguous: bool = False,
        respect_health: bool = False,
    ) -> AsyncIterator[Any]:
        try:
            session = self._manager.session(self._resource)
            max_wait = self._manager.spec(self._resource).queue_timeout
        except ResourceError as error:
            raise _translate(error) from None
        if self._adapter is None:
            raise CommunicationError("not_transactional")
        async with session.transaction(
            self._address,
            priority,
            contiguous=contiguous,
            respect_health=respect_health,
            timing=self._timing,
            max_wait=max_wait,
        ) as link:
            yield self._adapter.client(self._adapter_name, link)

    def offline_expected(self) -> bool:
        """True while the device at this address is expected to be silent (night rule)."""
        try:
            return self._manager.health(self._resource).offline_expected(self._address)
        except ResourceError:
            return False

    def reader(self) -> PointReader | None:
        """The adapter's point reader for this connection's adapter name, if it has one."""
        if self._adapter is None:
            return None
        try:
            return self._adapter.reader(self._adapter_name)
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("adapter %s: reader failed: %s", self._adapter_name, type(error).__name__)
            return None

    def writer(self) -> PointWriter | None:
        """The adapter's point writer for this connection's adapter name, if it has one."""
        if self._adapter is None:
            return None
        try:
            return self._adapter.writer(self._adapter_name)
        except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
            log.error("adapter %s: writer failed: %s", self._adapter_name, type(error).__name__)
            return None

    def stream(self) -> Stream:
        try:
            return self._manager.stream(self._resource)
        except ResourceError as error:
            raise _translate(error) from None

    def datagrams(self) -> Datagrams:
        try:
            return self._manager.datagrams(self._resource)
        except ResourceError as error:
            raise _translate(error) from None

    def subscribe(self, topic_filter: str) -> Subscription:
        try:
            return self._manager.broker(self._resource).subscribe(topic_filter)
        except ResourceError as error:
            raise _translate(error) from None

    @property
    def status_topic(self) -> str:
        try:
            return self._manager.broker(self._resource).status_topic
        except ResourceError:
            return ""

    @property
    def status_online(self) -> str:
        try:
            return self._manager.broker(self._resource).status_online
        except ResourceError:
            return ""

    @property
    def status_offline(self) -> str:
        try:
            return self._manager.broker(self._resource).status_offline
        except ResourceError:
            return ""

    @property
    def connected(self) -> bool:
        try:
            return self._manager.broker(self._resource).connected
        except ResourceError:
            return False

    @property
    def connections(self) -> int:
        try:
            return self._manager.broker(self._resource).connections
        except ResourceError:
            return 0

    async def wait_disconnected(self, connection: int) -> None:
        try:
            session = self._manager.broker(self._resource)
        except ResourceError as error:
            raise _translate(error) from None
        await session.wait_disconnected(connection)

    async def wait_connected(self, after: int = 0) -> int:
        try:
            session = self._manager.broker(self._resource)
        except ResourceError as error:
            raise _translate(error) from None
        return await session.wait_connected(after)

    async def publish(
        self, topic: str, payload: bytes, *, qos: int = 0, retain: bool = False
    ) -> None:
        if qos not in (0, 1):
            raise ValueError("qos must be 0 or 1")
        try:
            session = self._manager.broker(self._resource)
        except ResourceError as error:
            raise _translate(error) from None
        await session.publish(Message(topic, payload, qos, retain))
