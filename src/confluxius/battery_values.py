"""The states of charge the platform knows, and what else the same battery reports. Read-only."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from confluxius.core.registry import EntityRecord, Registry, RegistryError
from confluxius.core.state import StateManager
from confluxius.plugins.source_watch import source_value

GROUP = "battery_group"  # the plugin
CHARGING = "positive_charge"


def is_soc(record: EntityRecord) -> bool:
    description = record.description
    return description.measurement_class == "battery_level" and description.unit == "%"


def is_group(uid: str) -> bool:
    return uid.startswith(f"{GROUP}:")


class BatteryValues:
    def __init__(
        self,
        registry: Registry,
        states: StateManager,
        entity_name: Callable[[EntityRecord, str], str],
    ) -> None:
        self._registry = registry
        self._states = states
        self._entity_name = entity_name

    def states_of_charge(self) -> list[EntityRecord]:
        return [r for r in self._registry.entities() if r.active and is_soc(r)]

    def _alone(self, record: EntityRecord) -> bool:
        """The device has one state of charge: everything else it reports belongs to it."""
        siblings = self._registry.entities(record.device_uid)
        return sum(1 for other in siblings if other.active and is_soc(other)) <= 1

    def siblings(self, record: EntityRecord) -> list[EntityRecord]:
        """The other values of the same battery."""
        if not self._alone(record):
            return []
        return [r for r in self._registry.entities(record.device_uid) if r.active]

    def sibling(self, record: EntityRecord, point: str) -> str:
        """Another value of the same battery; empty if there is none."""
        found = (o.uid for o in self.siblings(record) if o.description.point == point)
        return next(found, "")

    def directed_power(self, record: EntityRecord) -> str:
        """The one power of the same battery that says which way it flows; else empty."""
        found = [
            other.uid
            for other in self.siblings(record)
            if other.description.measurement_class == "power"
            and other.description.sign_convention == CHARGING
        ]
        return found[0] if len(found) == 1 else ""

    def name(self, uid: str, language: str) -> str | None:
        """The name of the device, with that of the value where it has several of them."""
        try:
            record = self._registry.entity(uid)
            name = self._registry.device(record.device_uid).name
        except RegistryError:
            return None
        if self._alone(record):
            return name
        return f"{name} – {self._entity_name(record, language)}"

    def value(self, uid: str) -> Decimal | None:
        found = source_value(self._registry, self._states, uid) if uid else None
        return None if found is None else found.value

    def watts(self, uid: str) -> Decimal | None:
        found = source_value(self._registry, self._states, uid) if uid else None
        if found is None or found.value is None:
            return None
        return found.value * 1000 if found.unit == "kW" else found.value

    def measured_at(self, uid: str) -> datetime | None:
        state = self._states.get(uid)
        return None if state is None else state.measured_at


def text_of(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()
