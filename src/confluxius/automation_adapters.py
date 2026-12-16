"""What the automation engine needs from the platform: values, outputs and the command core."""

from __future__ import annotations

from decimal import Decimal

from confluxius.commands import CommandManager
from confluxius.control import as_decimal
from confluxius.core.commands import Origin, Submission
from confluxius.core.registry import Registry, RegistryError
from confluxius.core.state import Quality, StateManager
from confluxius.plugin_api import EntityType, OutputAction, OutputKind
from confluxius.plugins.host import PluginHost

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

    def __init__(self, registry: Registry, host: PluginHost) -> None:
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
