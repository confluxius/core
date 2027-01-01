"""How a new device or export target may be connected: the broker, the server, the multicast
group or the Bluetooth radio it names is checked against what its plugin declares, and the platform fills in what is
not the caller's to choose. Nothing is saved or opened here."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from confluxius.core.endpoints import default_port
from confluxius.core.export_selection import new_selection, selection_problem
from confluxius.plugin_api.schema import Field, hidden_fields

# connections of a resource the platform sets up for a server target: a slow target does
# not hold up a second one at the same server
SERVER_CONNECTIONS = 2
# what the caller may say about the connection and the resource of a server target
_SERVER_CONNECTION_KEYS = frozenset({"resource", "address"})
_SERVER_RESOURCE_KEYS = frozenset({"id", "kind", "host", "port"})
# where Home Assistant says "online" itself, as long as nobody changed it there
_HA_BIRTH_TOPIC = "homeassistant/status"


@dataclass(frozen=True, slots=True)
class ExportAttachment:
    """How the platform connects an export target that is set up in the interface."""

    kind: str  # "broker" or "server"
    adapter: str
    base_topic: str = ""  # the default of the base topic of a broker target
    port: int | None = None  # the default port of a server target


class ConnectionRefused(Exception):
    """The connection of a new entry is wrong; `field` names what, as `invalid_parameter`."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


class ConnectionPlatform(Protocol):
    """What the running platform says about its plugins and connections."""

    def is_export(self, plugin: str) -> bool:
        """Whether this plugin is an export target."""
        ...

    def broker_adapter(self, plugin: str) -> str | None:
        """The adapter of the broker connection a device or service plugin may bring
        with it, or None if it reads no broker."""
        ...

    def multicast_group(self, plugin: str) -> tuple[str, int] | None:
        """Group and port a device plugin declares for the attachment kind `multicast`, or
        None if it has none."""
        ...

    def bluetooth_adapter(self, plugin: str) -> str | None:
        """The adapter of a plugin for Bluetooth devices, or None for any other."""
        ...

    def known_devices(self) -> tuple[str, ...]:
        """The uids of all devices the platform knows, whoever registered them."""
        ...

    def resource_users(self, resource_id: str) -> tuple[str, ...] | None:
        """The plugins of the running instances on this resource, from whatever file; None:
        the platform does not run a resource of this id."""
        ...


def _endpoint(resource: Mapping[str, Any]) -> tuple[str, object]:
    """Host and port of an HTTP resource; the spelling of a host does not make another one."""
    host = str(resource.get("host") or "").strip().lower().rstrip(".")
    return host, resource.get("port") or default_port("http", False)


def _target_settings(integration: Mapping[str, Any]) -> Mapping[str, Any]:
    """The settings of a target; what to send is its selection, not a setting."""
    settings = integration.get("settings")
    settings = settings if isinstance(settings, Mapping) else {}
    for name in ("include", "exclude"):
        if name in settings:
            raise ConnectionRefused(f"integration.settings.{name}")
    return settings


class IntegrationConnections:
    def __init__(
        self,
        platform: ConnectionPlatform,
        export_attachment: Callable[[str], ExportAttachment | None],
        settings_schema: Callable[[str], Field | None],
    ) -> None:
        self._platform = platform
        # how an export is connected in the interface; None: it cannot be set up there
        self._export_attachment = export_attachment
        self._settings_schema = settings_schema  # plugin id -> its settings schema; None: unknown

    def check(
        self, integration: Mapping[str, Any], resource: Mapping[str, Any] | None
    ) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
        """Both entries as they are to be saved, or `ConnectionRefused`."""
        plugin = str(integration.get("plugin", ""))
        if self._platform.is_export(plugin):
            return self._check_target(integration, resource, plugin)
        return self._check_device(integration, resource, plugin)

    def _check_device(
        self, integration: Mapping[str, Any], resource: Mapping[str, Any] | None, plugin: str
    ) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
        """The rules of a device or service: nothing that only a target may bring."""
        if "export_selection" in integration:
            raise ConnectionRefused("integration.export_selection")
        if resource is None:
            return integration, None
        if resource.get("kind") == "multicast":
            return self._check_multicast_device(integration, resource, plugin)
        if resource.get("kind") == "bluetooth":
            return self._check_bluetooth_device(integration, resource, plugin)
        if resource.get("kind") == "mqtt":
            return self._check_broker_reader(integration, resource, plugin)
        return integration, resource

    def _check_target(
        self, integration: Mapping[str, Any], resource: Mapping[str, Any] | None, plugin: str
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """The rules of an export target. The platform sets the adapter and the status topic of
        the broker connection itself, and completes the selection."""
        chosen = integration.get("export_selection")
        if chosen is None or selection_problem(chosen) is not None:
            raise ConnectionRefused("integration.export_selection")
        known = tuple(self._platform.known_devices())
        if set(chosen.get("devices", {})) - set(known):
            raise ConnectionRefused("integration.export_selection.devices")
        attachment = self._export_attachment(plugin)
        if attachment is None:
            raise ConnectionRefused("integration.plugin")
        completed = {**integration, "export_selection": new_selection(chosen, known)}
        if attachment.kind == "server":
            return self._check_server_target(completed, resource, attachment)
        if resource is None or resource.get("kind") != "mqtt":
            raise ConnectionRefused("resource")
        return self._check_broker_target(completed, resource, attachment)

    def fits_existing(self, previous: Mapping[str, Any], integration: Mapping[str, Any]) -> bool:
        """False if the connection names an existing multicast resource that is not the
        plugin's (another group or port, or a plugin without a multicast attachment), or a
        Bluetooth radio with another adapter than the plugin's."""
        connection = integration.get("connection")
        wanted = connection.get("resource") if isinstance(connection, Mapping) else None
        for entry in previous.get("resources", []):
            if entry.get("id") == wanted and entry.get("kind") == "multicast":
                declared = self._platform.multicast_group(str(integration.get("plugin", "")))
                return declared is not None and (entry.get("group"), entry.get("port")) == declared
            if entry.get("id") == wanted and entry.get("kind") == "bluetooth":
                adapter = self._platform.bluetooth_adapter(str(integration.get("plugin", "")))
                return adapter is not None and entry.get("adapter") == adapter
        return True

    def _check_multicast_device(
        self, integration: Mapping[str, Any], resource: Mapping[str, Any], plugin: str
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """A device on a multicast group: the group and port are the plugin's, not the
        client's; the connection names the resource. Only `interface` is the client's."""
        declared = self._platform.multicast_group(plugin)
        connection = integration.get("connection")
        if (
            declared is None
            or not isinstance(connection, Mapping)
            or connection.get("resource") != resource.get("id")
            or (resource.get("group"), resource.get("port")) != declared
        ):
            raise ConnectionRefused("resource")
        return integration, resource

    def _check_bluetooth_device(
        self, integration: Mapping[str, Any], resource: Mapping[str, Any], plugin: str
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """A device at a Bluetooth radio: its connection names the resource, which gets the
        adapter of the plugin."""
        adapter = self._platform.bluetooth_adapter(plugin)
        connection = integration.get("connection")
        if (
            adapter is None
            or set(resource) - {"id", "kind", "device"}
            or not isinstance(connection, Mapping)
            or connection.get("resource") != resource.get("id")
        ):
            raise ConnectionRefused("resource")
        return integration, {**resource, "adapter": adapter}

    def _check_broker_reader(
        self, integration: Mapping[str, Any], resource: Mapping[str, Any], plugin: str
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """A device that reads a broker: its connection names the resource, which gets the
        adapter. It publishes nothing, so it has no status topic."""
        adapter = self._platform.broker_adapter(plugin)
        connection = integration.get("connection")
        if (
            adapter is None
            or not isinstance(connection, Mapping)
            or connection.get("resource") != resource.get("id")
        ):
            raise ConnectionRefused("resource")
        return integration, {**resource, "adapter": adapter}

    @staticmethod
    def _check_broker_target(
        integration: Mapping[str, Any],
        resource: Mapping[str, Any],
        attachment: ExportAttachment,
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """A target at a broker: its connection names the resource, which gets the adapter and
        the status topic; the topics to send are the selection, not settings."""
        connection = integration.get("connection")
        if not isinstance(connection, Mapping) or connection.get("resource") != resource.get("id"):
            raise ConnectionRefused("resource")
        settings = _target_settings(integration)
        base_topic = settings.get("base_topic") or attachment.base_topic
        return (
            integration,
            {**resource, "adapter": attachment.adapter, "status_topic": f"{base_topic}/status"},
        )

    def _check_server_target(
        self,
        integration: Mapping[str, Any],
        resource: Mapping[str, Any] | None,
        attachment: ExportAttachment,
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """A target at an HTTP server: its login is among its settings, and everything about
        the connection but the address is the platform's. Settings of fields that do not apply
        are dropped here, before any of them is kept as a secret."""
        connection = integration.get("connection")
        if (
            resource is None
            or resource.get("kind") != "http"
            or set(resource) - _SERVER_RESOURCE_KEYS
            or not isinstance(connection, Mapping)
            or set(connection) - _SERVER_CONNECTION_KEYS
            or connection.get("resource") != resource.get("id")
        ):
            raise ConnectionRefused("resource")
        settings = _target_settings(integration)
        schema = self._settings_schema(str(integration.get("plugin", "")))
        if schema is None:
            raise ConnectionRefused("integration.plugin")
        hidden = hidden_fields(schema, settings)
        settings = {k: v for k, v in settings.items() if k not in hidden}
        port = resource.get("port")
        return (
            {
                **integration,
                "settings": settings,
                # two targets may share a connection: each is told apart by its own address
                "connection": {
                    "resource": resource.get("id"),
                    "address": str(integration.get("id")),
                },
            },
            {
                **resource,
                "port": attachment.port if port is None else port,
                "adapter": attachment.adapter,
                "connections": SERVER_CONNECTIONS,
            },
        )

    def is_server_target(self, integration: Mapping[str, Any]) -> bool:
        plugin = str(integration.get("plugin", ""))
        if not self._platform.is_export(plugin):
            return False
        attachment = self._export_attachment(plugin)
        return attachment is not None and attachment.kind == "server"

    def place_server_target(
        self,
        previous: Mapping[str, Any],
        integration: Mapping[str, Any],
        resource: Mapping[str, Any],
    ) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
        """Where a new server target connects: a connection the version already has to this
        server, if only server targets use it (then there is no new resource), else the new
        resource, under the next free name."""
        shared = self._shared_resource(previous, resource)
        if shared is not None:
            return self._connected(integration, shared), None
        taken = {str(r.get("id")) for r in previous.get("resources", [])}
        asked = wanted = str(resource.get("id"))
        number = 2
        while wanted in taken or self._platform.resource_users(wanted) is not None:
            wanted, number = f"{asked}_{number}", number + 1
        return self._connected(integration, wanted), {**resource, "id": wanted}

    @staticmethod
    def _connected(integration: Mapping[str, Any], resource_id: str) -> Mapping[str, Any]:
        """The entry with its connection at this resource."""
        connection = {**integration["connection"], "resource": resource_id}
        return {**integration, "connection": connection}

    def _shared_resource(
        self, previous: Mapping[str, Any], wanted: Mapping[str, Any]
    ) -> str | None:
        """A resource of the version that a new server target may use as well."""

        def server_target(plugin: object) -> bool:
            found = self._export_attachment(str(plugin))
            return found is not None and found.kind == "server"

        for resource in previous.get("resources", []):
            if (
                resource.get("kind") != "http"
                or _endpoint(resource) != _endpoint(wanted)
                or resource.get("tls")
                or resource.get("username")
                or resource.get("adapter") != wanted.get("adapter")
                or resource.get("connections", 1) < SERVER_CONNECTIONS
            ):
                continue
            resource_id = str(resource.get("id"))
            running = self._platform.resource_users(resource_id)
            if running is None:
                continue  # the platform does not have it: a new target would find nothing
            saved = [
                e.get("plugin")
                for e in previous.get("integrations", [])
                if (e.get("connection") or {}).get("resource") == resource_id
            ]
            if all(server_target(plugin) for plugin in (*saved, *running)):
                return resource_id
        return None

    def base_topic_reserved(self, plugin: str, schema: Field, settings: Mapping[str, Any]) -> bool:
        """The status topic of a target lies under its base topic, and the platform publishes
        there on its own. True: it is a topic Home Assistant speaks on, which it must never be."""
        attachment = self._export_attachment(plugin)
        if attachment is None or attachment.kind != "broker":
            return False

        def value_of(name: str) -> object:
            spec = schema.fields.get(name)
            return settings.get(name) or (None if spec is None else spec.default)

        foreign = {_HA_BIRTH_TOPIC, value_of("birth_topic")}
        prefix = value_of("discovery_prefix")
        if prefix:
            foreign.add(f"{prefix}/status")
        return f"{settings.get('base_topic') or attachment.base_topic}/status" in foreign
