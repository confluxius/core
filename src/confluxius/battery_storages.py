"""The storage of the plant on the energy page: which value it is, and what it says now.

Batteries, their shunt and the inverter often report the same storage. They are never added up:
the role a person gave decides, else a battery group, else the only state of charge there is."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from confluxius.battery_groups import BatteryGroups
from confluxius.battery_values import is_group, iso, text_of
from confluxius.charge_history import ChargeHistory
from confluxius.core.balance import BATTERY, assign
from confluxius.core.registry import EntityRecord, Registry

ROLE = "battery_level"
NO_ROLE = "none"
_SINGLE_BATTERIES = ("daly_bms:", "bluetooth_battery:")  # plugins for one battery each
# the points of the energy in Ah: remaining, whole
_OF_A_BATTERY = ("capacity_remaining", "capacity")
_OF_A_GROUP = ("remaining", "capacity")


@dataclass(frozen=True, slots=True)
class Choice:
    records: tuple[EntityRecord, ...] = ()
    candidates: int = 0  # more than one, and nothing says which it is
    suggest_group: bool = False  # several of them are single batteries


class BatteryStorages:
    def __init__(
        self,
        *,
        registry: Registry,
        groups: BatteryGroups,
        role_source: Callable[[EntityRecord], str],
        history: ChargeHistory | None = None,
    ) -> None:
        self._registry = registry
        self._groups = groups
        self._values = groups.values
        self._role_source = role_source  # "config": a person set the role, also "none"
        self._history = history

    def chosen(self) -> Choice:
        known = self._values.states_of_charge()
        marked = [r for r in known if r.description.role == ROLE]
        if marked:
            return Choice(tuple(marked))
        left = [r for r in known if self._role_source(r) != "config"]
        groups = [r for r in left if is_group(r.uid)]
        if groups:
            return Choice(tuple(groups))
        if len(left) <= 1:
            return Choice(tuple(left))
        return Choice(candidates=len(left), suggest_group=self._batteries(left) > 1)

    def _batteries(self, records: Sequence[EntityRecord]) -> int:
        return sum(
            1
            for r in records
            if r.uid.startswith(_SINGLE_BATTERIES) or self._values.sibling(r, "capacity")
        )

    def now(self, language: str) -> dict[str, Any]:
        choice = self.chosen()
        items = [self._item(record, language) for record in self._sorted(choice, language)]
        flowing = any(item["power_w"] is not None for item in items)
        return {
            "items": items,
            "candidates": choice.candidates,
            "suggest_group": choice.suggest_group,
            "counted": not flowing or self._counted(),
        }

    def today(self) -> date | None:
        """At the place of the plant; None: there is no history to ask."""
        return None if self._history is None else self._history.today()

    async def curve(self, day: date, language: str) -> dict[str, Any]:
        """The day of the storage that is chosen now, also for a day long ago."""
        history = self._history
        assert history is not None  # `today` has told
        items = []
        for record in self._sorted(self.chosen(), language):
            found = await history.curve(record.uid, day)
            items.append(
                {
                    "entity_id": record.entity_id,
                    "name": self._name(record, language),
                    "slot_seconds": found.slot_seconds,
                    "values": [text_of(value) for value in found.values],
                    "lowest": _moment(found.extreme(min)),
                    "highest": _moment(found.extreme(max)),
                }
            )
        return {
            "date": day.isoformat(),
            "zone": str(history.zone()),
            "start": history.start_of(day).isoformat(),
            "items": items,
        }

    def _sorted(self, choice: Choice, language: str) -> list[EntityRecord]:
        def key(record: EntityRecord) -> tuple[str, str]:
            return (self._name(record, language).casefold(), record.uid)

        return sorted(choice.records, key=key)

    def _name(self, record: EntityRecord, language: str) -> str:
        return self._values.name(record.uid, language) or record.entity_id

    def _item(self, record: EntityRecord, language: str) -> dict[str, Any]:
        points = _OF_A_GROUP if is_group(record.uid) else _OF_A_BATTERY
        remaining, capacity = (
            self._values.value(self._values.sibling(record, point)) for point in points
        )
        return {
            "entity_id": record.entity_id,
            "name": self._name(record, language),
            "soc": text_of(self._values.value(record.uid)),
            "power_w": text_of(self._power(record)),
            "remaining": text_of(remaining),
            "capacity": text_of(capacity),
            "measured_at": iso(self._values.measured_at(record.uid)),
            "group": self._group(record, language) if is_group(record.uid) else None,
        }

    def _group(self, record: EntityRecord, language: str) -> dict[str, Any] | None:
        instance = self._registry.device(record.device_uid).device_key
        seen = self._groups.view(instance, language)
        if seen is None:
            return None
        reference = seen["reference"] or {}
        return {
            "instance": instance,
            "level": seen["level"],
            "level_since": seen["level_since"],
            "reference_name": reference.get("name"),
            "reference": reference.get("value"),
        }

    def _power_sources(self, record: EntityRecord) -> list[str]:
        """The power of the same device: one that says its direction, or one per direction."""
        by_role: dict[str, list[str]] = {}
        for other in self._values.siblings(record):
            if other.description.measurement_class == "power":
                by_role.setdefault(other.description.role, []).append(other.uid)
        signed = by_role.get("battery_power", [])
        if len(signed) == 1:
            return [signed[0]]
        single = self._values.directed_power(record)
        if single:
            return [single]
        pair = [by_role.get(quantity, []) for quantity in BATTERY]
        return [p[0] for p in pair] if all(len(p) == 1 for p in pair) else []

    def _power(self, record: EntityRecord) -> Decimal | None:
        """In W, positive while it is charged."""
        found = [self._values.watts(uid) for uid in self._power_sources(record)]
        if not found or found[0] is None:
            return None
        if len(found) == 1:
            return found[0]
        return None if found[1] is None else found[0] - found[1]

    def _counted(self) -> bool:
        """Whether anything tells the balance of charging or discharging."""
        sources = assign(self._registry.entities()).sources
        return any(sources[quantity] for quantity in BATTERY)


def _moment(found: tuple[Decimal, datetime] | None) -> dict[str, str] | None:
    return None if found is None else {"value": str(found[0]), "at": found[1].isoformat()}
