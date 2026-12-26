"""The connections of the platform: the adapters of the protocol plugins, the configured resources
and what an integration gets to reach its device or server."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, cast

from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.core.broker_check import generate_client_id
from confluxius.core.bus import EventBus
from confluxius.core.clock import Clock
from confluxius.core.endpoints import is_serial_bus, link_facts
from confluxius.core.loadcheck import ResourceInfo
from confluxius.core.resources import (
    ResourceError,
    ResourceKind,
    ResourceManager,
    ResourceSpec,
    ResourceStatus,
)
from confluxius.core.session import DeviceTiming, Session
from confluxius.core.sun import NightRule
from confluxius.core.suncalendar import SunCalendar
from confluxius.core.tool_errors import ToolError
from confluxius.core.transport import Transport
from confluxius.integration_service import LiveStartError
from confluxius.plugin_api import (
    BrokerProtocol,
    BrokerSettings,
    Connection,
    Message,
    PluginKind,
    ProtocolAdapter,
)
from confluxius.plugin_api.schema import validate
from confluxius.plugins.connections import ManagedConnection
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.profiles import variant_pause
from confluxius.transports import create_transports, peer_of, resource_spec
from confluxius.transports.resolver import Resolver

log = logging.getLogger(__name__)

PROBE_SERVER = "probe_server"  # the resource of one test of a server target
PROBE_SERVER_SECONDS = 5.0  # how long its server may take to answer
PROBE_CLOSE_SECONDS = 2.0

# the least a target that sends from the history waits for an answer: InfluxDB 1 gives up a
# write after 10 s and has to be able to say so
EXPORT_RESPONSE_TIMEOUT = 15.0


def resource_of(entry: Mapping) -> str:
    """The id of the resource an integration entry is connected to; "" without one."""
    return str((entry.get("connection") or {}).get("resource") or "")


def _offers_broker(adapter: ProtocolAdapter) -> bool:
    return type(adapter).broker is not ProtocolAdapter.broker


def broker_factory(
    adapter: ProtocolAdapter, name: str, spec: ResourceSpec
) -> Callable[[], BrokerProtocol]:
    """The factory of an `mqtt` resource. The client id is chosen once here, so that every
    connection of the resource reuses it (decision D7)."""
    will = None
    if spec.status is not None:
        topic, _online, offline = spec.status
        will = Message(topic, offline.encode(), 1, True)
    settings = BrokerSettings(
        spec.client_id or generate_client_id(), spec.keepalive, spec.credentials, will
    )
    return lambda: adapter.broker(name, settings)


class PlatformConnections:
    """Made once by `App`; `prepare` fills it when the configuration is known. Until then, and in
    diagnose mode, there is no `manager`. `place` and `calendar` are read when asked, so that a
    changed location counts at once; a probe borrows the sessions of `lent`."""

    def __init__(
        self,
        clock: Clock,
        bus: EventBus,
        *,
        place: Callable[[], Mapping],
        calendar: Callable[[], SunCalendar | None],
        lent: Mapping[str, Session],
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._place = place
        self._calendar = calendar
        self._lent = dict(lent)
        self.manager: ResourceManager | None = None
        self.resolver: Resolver | None = None
        self.adapters: dict[str, ProtocolAdapter] = {}
        self.entries: dict[str, dict] = {}  # the configured resources, by id
        self._adapter_names: dict[str, str] = {}  # configured resource id -> adapter name
        self._rejected: set[str] = set()

    @property
    def kinds(self) -> dict[str, str]:
        """Configured resource id -> its kind, also of one that was added while running."""
        return {resource_id: entry["kind"] for resource_id, entry in self.entries.items()}

    def link_facts(self, resource_id: str, address: object) -> dict[str, Any] | None:
        """What a report says about the way to a device; None without a configured resource."""
        entry = self.entries.get(resource_id)
        return None if entry is None else link_facts(entry, address)

    def prepare(self, entries: list[dict], candidates: list[Candidate]) -> None:
        """Register the configured resources and create one adapter object per protocol plugin.

        A rejected or unusable resource only produces log entries; the platform keeps running."""
        manager = ResourceManager(self._clock, self._bus)
        self.resolver = Resolver()
        self.adapters = {}
        for candidate in candidates:
            manifest = candidate.manifest
            if (
                not candidate.accepted
                or manifest is None
                or manifest.kind is not PluginKind.PROTOCOL
                or candidate.plugin_class is None
            ):
                continue
            try:
                adapter = cast(ProtocolAdapter, candidate.plugin_class())  # its kind says so
            except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                log.error(
                    "adapter plugin %s cannot be created: %s", manifest.id, type(error).__name__
                )
                continue
            for name in manifest.provides_adapters:
                self.adapters.setdefault(name, adapter)
        self._adapter_names = {entry["id"]: entry["adapter"] for entry in entries}
        self.entries = {entry["id"]: entry for entry in entries}
        self._rejected = set()
        for entry in entries:
            try:
                self._add(manager, entry)
            except ResourceError as error:
                log.error("resource %s rejected: %s", entry["id"], error.code)
                self._rejected.add(entry["id"])
                continue
            if entry["adapter"] and entry["adapter"] not in self.adapters:
                log.error("resource %s: adapter %s is not available", entry["id"], entry["adapter"])
        self.manager = manager

    def _add(self, manager: ResourceManager, entry: dict) -> None:
        """Register one resource entry, or borrow it when the probe was lent its session."""
        lent = self._lent.get(entry["id"])
        if lent is not None:
            manager.lend(resource_spec(entry), lent)
            return
        spec, transports, broker = self._parts(entry)
        manager.register(spec, transports, broker=broker)

    def _parts(self, entry: dict):
        """Spec, transports and broker of one resource entry; `ResourceError` if it is unusable."""
        assert self.resolver is not None
        spec = resource_spec(entry)
        broker = None
        if spec.kind is ResourceKind.MQTT:
            adapter = self.adapters.get(entry["adapter"])
            if adapter is None or not _offers_broker(adapter):
                raise ResourceError("adapter_unavailable")
            broker = broker_factory(adapter, entry["adapter"], spec)
        return spec, create_transports(entry, self._clock, self.resolver), broker

    def reader_addressing(self) -> dict[str, str]:
        """Adapter name -> addressing of its point reader; adapters without a reader are absent."""
        found: dict[str, str] = {}
        for name, adapter in self.adapters.items():
            try:
                reader = adapter.reader(name)
            except Exception as error:  # noqa: BLE001 - plugin code; only the type is logged
                log.error("adapter %s: reader failed: %s", name, type(error).__name__)
                continue
            if reader is not None:
                found[name] = reader.addressing
        return found

    def forget(self) -> None:
        """The preparation of the plugins failed: nothing is opened."""
        self.manager = None
        self.adapters = {}

    @property
    def adapter_names(self) -> Mapping[str, str]:
        """Configured resource id -> adapter name."""
        return self._adapter_names

    def connection_for(self, entry: dict, known: dict[str, Candidate]) -> Connection | None:
        """The connection of one integration entry; None (with a log entry) if it is unusable."""
        wanted = entry["connection"]
        resource = wanted["resource"]
        candidate = known.get(entry["plugin"])
        if (
            not resource
            or not entry["enabled"]
            or candidate is None
            or not candidate.accepted
            or candidate.manifest is None
            or self.manager is None
        ):
            return None
        adapter_name = self._adapter_names.get(resource, "")
        adapter = self.adapters.get(adapter_name)
        if resource in self._rejected:
            # the connection still exists; its transactions answer resource_unavailable
            log.error("integration %s: no usable connection (resource_unavailable)", entry["id"])
        else:
            reason = None
            if adapter_name and adapter is None:
                reason = "adapter_unavailable"
            elif adapter_name and adapter_name not in candidate.manifest.adapters:
                reason = "adapter_mismatch"
            if reason is not None:
                log.error("integration %s: no usable connection (%s)", entry["id"], reason)
                return None
        timeout = wanted["response_timeout_seconds"]
        # a target that sends from the history is no device: a database answers after it has
        # written, which takes longer than a device on a bus gets
        long_answers = candidate.manifest.reads_history
        if long_answers and timeout is None:
            timeout = max(self._timeout(resource), EXPORT_RESPONSE_TIMEOUT)
        pause = wanted["min_pause_seconds"]
        if pause is None:  # the entry names none: the profile may ask for one
            pause = variant_pause(candidate.profiles, entry["profile"], entry["variant"]) or 0.0
        timing = DeviceTiming(
            response_timeout=timeout,
            min_pause=pause,
            extends_transaction=long_answers,
        )
        self._register_night_rule(entry, resource, str(wanted["address"]))
        return ManagedConnection(
            self.manager, resource, str(wanted["address"]), adapter_name, adapter, timing
        )

    def _timeout(self, resource_id: str) -> float:
        """The response timeout of a resource; 0 for one that was rejected."""
        assert self.manager is not None
        try:
            return self.manager.spec(resource_id).limits.response_timeout
        except ResourceError:
            return 0.0

    def _register_night_rule(self, entry: dict, resource: str, address: str) -> None:
        """A device that is dark at night is expected to be offline between the sun times."""
        availability = entry["availability"]
        location = self._place()
        if self.manager is None:
            return
        if not availability["offline_at_night"]:
            self._drop_night_rule(resource, address)
            return
        if None in (location.get("latitude"), location.get("longitude"), location.get("timezone")):
            log.warning("integration %s: night rule not registered (no_location)", entry["id"])
            return
        if self._calendar() is None:
            log.warning("integration %s: night rule not registered (timezone_unknown)", entry["id"])
            return
        try:
            rule = NightRule(
                self._calendar,
                after_sunset_minutes=availability["after_sunset_minutes"],
                before_sunrise_minutes=availability["before_sunrise_minutes"],
            )
            self.manager.health(resource).expect_offline(address, rule)
        except ResourceError as error:
            # a rejected resource is not registered
            log.warning("integration %s: night rule not registered (%s)", entry["id"], error.code)

    def _drop_night_rule(self, resource: str, address: str) -> None:
        """The instance was started again without the setting: the rule it had before goes."""
        if self.manager is None:
            return
        try:
            self.manager.health(resource).expect_offline(address, None)
        except ResourceError:
            return  # a rejected resource has no rules

    async def start(self, config: Mapping, resource_id: str) -> None:
        """Open the resource of the configuration; `resource_busy` if it is open already."""
        assert self.manager is not None
        resource = next((r for r in config["resources"] if r["id"] == resource_id), None)
        if resource is None:
            raise LiveStartError("start_failed")
        try:
            spec, transports, broker = self._parts(resource)
            self.entries[resource_id] = resource
            self._adapter_names[resource_id] = resource["adapter"]
            status = await self.manager.add(spec, transports, broker=broker)
        except ResourceError as error:
            self.entries.pop(resource_id, None)
            self._adapter_names.pop(resource_id, None)
            busy = error.code == "duplicate_resource"
            raise LiveStartError("resource_busy" if busy else "resource_unavailable") from error
        if status is ResourceStatus.FAILED:
            log.warning("resource %s cannot be opened yet; it is retried", resource_id)

    async def remove(self, resource_id: str, window: float) -> None:
        """Close a resource nobody needs any more."""
        if self.manager is not None:
            await self.manager.remove(resource_id, window)
        self.entries.pop(resource_id, None)
        self._adapter_names.pop(resource_id, None)

    @asynccontextmanager
    async def probe_server(
        self, adapter_name: str, address: str, port: int, host: str
    ) -> AsyncIterator[ManagedConnection]:
        """A connection of its own for one test of a server target: to the checked `address`,
        naming the typed `host`. It lies in a manager of its own, so it neither collides with
        a resource of the platform at the same server nor shows up anywhere."""
        adapter = self.adapters.get(adapter_name)
        if adapter is None or self.resolver is None:
            raise ToolError("setup_unavailable")
        checked, issues = validate(
            RESOURCE_SCHEMA,
            {
                "id": PROBE_SERVER,
                "kind": "http",
                "adapter": adapter_name,
                "host": address,
                "port": port,
                "response_timeout_seconds": PROBE_SERVER_SECONDS,
            },
        )
        if issues:
            raise ToolError("invalid_parameter")
        entry = cast("dict[str, Any]", checked)
        spec = replace(resource_spec(entry), peer=peer_of({**entry, "host": host}))
        manager = ResourceManager(self._clock, EventBus())
        try:
            await manager.add(spec, create_transports(entry, self._clock, self.resolver))
            yield ManagedConnection(
                manager,
                spec.id,
                PROBE_SERVER,
                adapter_name,
                adapter,
                DeviceTiming(response_timeout=PROBE_SERVER_SECONDS),
            )
        finally:
            await manager.remove(spec.id, PROBE_CLOSE_SECONDS)

    def dial_broker(self, resource: str) -> tuple[Transport, BrokerProtocol, bool] | None:
        """A new, unopened connection to the broker of an open resource, and whether it logs in;
        None for any other resource."""
        wanted = self.entries.get(resource)
        if (
            self.manager is None
            or wanted is None
            or self.manager.broker_connected(resource) is None
        ):
            return None
        adapter = self.adapters.get(wanted["adapter"])
        if adapter is None or self.resolver is None:
            return None
        spec = resource_spec(wanted)
        # a client id of its own, and no last will: the platform's connection stays
        settings = BrokerSettings(generate_client_id(), spec.keepalive, spec.credentials)
        return (
            # a broker is never reached by datagrams
            cast(Transport, create_transports(wanted, self._clock, self.resolver)[0]),
            adapter.broker(wanted["adapter"], settings),
            spec.credentials is not None,
        )

    def adapter_of(self, resource_id: str) -> str | None:
        """The adapter of a resource; None for an unknown one."""
        if self.manager is None:
            return None
        try:
            return self.manager.spec(resource_id).adapter
        except ResourceError:
            return None

    def info(self, resource: str) -> ResourceInfo | None:
        """Kind and baudrate of a resource for the load check; None for kinds that are not
        checked (mqtt, serial_stream) and unknown resources."""
        entry = self.entries.get(resource)
        if entry is None:
            return None
        kind = entry["kind"]
        if kind == "serial":
            return ResourceInfo("serial", entry["baudrate"])
        if kind == "tcp":
            return ResourceInfo("tcp", entry["baudrate"] if is_serial_bus(entry) else None)
        if kind == "http":
            return ResourceInfo("http", None)
        return None

    def serial_devices(self) -> dict[str, str]:
        """Serial devices the configured resources use (device -> resource id)."""
        return {
            entry["device"]: resource_id
            for resource_id, entry in self.entries.items()
            if entry["kind"] in ("serial", "serial_stream")
        }

    def lendable(self, resource_id: str) -> Session | None:
        """The session of an open resource, for a setup test that borrows its connection."""
        return self.manager.lendable(resource_id) if self.manager is not None else None

    def peer(self, entry: Mapping) -> str:
        """The address of the connection of an integration entry; "" if it has none."""
        resource = self.entries.get(resource_of(entry))
        return "" if resource is None else peer_of(resource)

    async def close(self, deadline: float) -> None:
        """Close all resources; bounded by the deadline."""
        try:
            if self.manager is not None:
                await self.manager.close(deadline)
        except Exception as error:  # noqa: BLE001 - a failing manager must not block the rest
            log.error("cannot close resources: %s", type(error).__name__)
        finally:
            if self.resolver is not None:
                self.resolver.close()
