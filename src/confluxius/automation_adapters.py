"""What the automation engine needs from the platform: values, outputs and the command core."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from decimal import Decimal

from confluxius.commands import CommandManager
from confluxius.config.notifications import NotificationSettings
from confluxius.control import as_decimal
from confluxius.core.commands import Origin, Submission
from confluxius.core.registry import Registry, RegistryError
from confluxius.core.resources import ResourceError, ResourceKind, ResourceManager
from confluxius.core.state import Quality, StateManager
from confluxius.notify_delivery import Sender
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Message as NotificationText
from confluxius.plugin_api import CommunicationError, EntityType, Message, OutputAction, OutputKind
from confluxius.plugins.instance_facts import InstanceFacts

log = logging.getLogger(__name__)

_BUTTONS = {
    "pulse": OutputAction.PULSE,
    "up": OutputAction.UP,
    "down": OutputAction.DOWN,
    "stop": OutputAction.STOP,
}
_VALUE_KIND = {"position": OutputKind.ROLLER, "level": OutputKind.LIGHT, "set": OutputKind.VALUE}


class StateReadings:
    """The valid values of the entities, and the id of an entity by its uid."""

    def __init__(self, states: StateManager, registry: Registry) -> None:
        self._states = states
        self._registry = registry

    def value(self, entity_id: str) -> Decimal | str | None:
        try:
            record = self._registry.entity_by_id(entity_id)
        except RegistryError:
            return None
        state = self._states.get(record.uid)
        if state is None or state.quality is not Quality.VALID:
            return None
        if isinstance(state.value, str):
            return state.value
        return as_decimal(state.value)

    def entity_id(self, entity_uid: str) -> str | None:
        try:
            return self._registry.entity(entity_uid).entity_id
        except RegistryError:
            return None


class OutputResolver:
    """The entity and the setpoint an action of a rule means: `device` is the device uid and
    `output` the key of the output, as the outputs API lists them."""

    def __init__(self, registry: Registry, host: InstanceFacts) -> None:
        self._registry = registry
        self._host = host

    def entity_known(self, entity_id: str) -> bool:
        try:
            return self._registry.entity_by_id(entity_id).active
        except RegistryError:
            return False

    def resolve(
        self, device: str, output: str, do: str, value: Decimal | int | None
    ) -> tuple[str, Decimal] | None:
        points = self._host.write_points(device)
        names = {name: point for name, point in points.items() if point.output == output}
        if not names:
            return None
        kind = next(iter(names.values())).kind
        for record in self._registry.entities(device):
            point = names.get(record.description.point)
            if point is None or not record.active:
                continue
            found = self._setpoint(record.description.entity_type, point.action, kind, do, value)
            if found is not None:
                return record.entity_id, found
        return None

    @staticmethod
    def _setpoint(
        entity_type: EntityType,
        action: OutputAction | None,
        kind: OutputKind | None,
        do: str,
        value: Decimal | int | None,
    ) -> Decimal | None:
        if do in ("on", "off"):
            if entity_type is EntityType.SWITCH:
                return Decimal(1 if do == "on" else 0)
            return None
        if do in _BUTTONS:
            is_it = entity_type is EntityType.BUTTON and action is _BUTTONS[do]
            return Decimal(1) if is_it else None
        wanted = _VALUE_KIND[do]
        if kind is wanted and entity_type is EntityType.NUMBER and value is not None:
            return Decimal(value)
        return None


class CommandSubmitter:
    """Hands the commands of the rules to the command core, as origin `automation`."""

    def __init__(self, manager: CommandManager) -> None:
        self._manager = manager

    async def submit(self, entity_id: str, setpoint: Decimal, *, key: str) -> Submission:
        return await self._manager.submit(
            entity_id=entity_id, setpoint=setpoint, origin=Origin.AUTOMATION, key=key
        )


SEND_SECONDS = 15.0  # one try: a rule that waits longer would skip its next firings


class AutomationMessenger:
    """The messages of the rules: to a person over the way of the page "notifications", and
    to the broker of an `mqtt` resource. Neither the text nor the payload goes into the log."""

    def __init__(
        self,
        registry: Registry,
        settings: Callable[[], NotificationSettings | None],
        sender: Sender,
        resources: Callable[[], ResourceManager | None],
    ) -> None:
        self._registry = registry
        self._settings = settings
        self._sender = sender
        self._resources = resources

    def notify_available(self) -> bool:
        settings = self._settings()
        return settings is not None and settings.enabled

    def brokers(self) -> list[dict[str, object]]:
        """The broker resources, for the editor: id and whether it is connected now."""
        manager = self._resources()
        if manager is None:
            return []
        return [
            {"id": info.id, "connected": manager.broker_connected(info.id) is True}
            for info in manager.info()
            if info.kind == ResourceKind.MQTT.value
        ]

    def broker_known(self, resource: str) -> bool:
        manager = self._resources()
        if manager is None:
            return False
        try:
            return manager.spec(resource).kind is ResourceKind.MQTT
        except ResourceError:
            return False

    def unit(self, entity_id: str) -> str:
        try:
            return self._registry.entity_by_id(entity_id).description.unit or ""
        except RegistryError:
            return ""

    async def notify(self, title: str, text: str) -> str | None:
        settings = self._settings()
        if settings is None or not settings.enabled:
            return "notifications_off"
        try:
            async with asyncio.timeout(SEND_SECONDS):
                await self._sender.send(settings.active, NotificationText(title, text))
        except SendError as error:
            log.warning("automation message not sent: %s", error.code)
            return "message_failed"
        except TimeoutError:
            log.warning("automation message not sent: timeout")
            return "message_failed"
        return None

    async def publish(
        self, resource: str, topic: str, payload: bytes, *, qos: int, retain: bool
    ) -> str | None:
        manager = self._resources()
        if manager is None:
            return "broker_unknown"
        try:
            session = manager.broker(resource)
        except ResourceError:
            return "broker_unknown"
        try:
            async with asyncio.timeout(SEND_SECONDS):
                await session.publish(Message(topic, payload, qos, retain))
        except ValueError:
            return "mqtt_topic_invalid"
        except (CommunicationError, TimeoutError):
            log.warning("automation MQTT message to %s not sent", resource)
            return "broker_unavailable"
        return None
