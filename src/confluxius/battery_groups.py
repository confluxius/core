"""Battery groups on the side of the platform: which batteries can be chosen, why a group must
not be saved, and what its page shows. Read-only; the calculation is the plugin's."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from typing import Any

from confluxius.battery_values import GROUP, BatteryValues, is_group, iso, text_of
from confluxius.config.validation import ConfigIssue
from confluxius.core.registry import EntityRecord, Registry, RegistryError
from confluxius.core.state import StateManager
from confluxius.integrations.battery_group.plugin import BatteryGroup
from confluxius.plugin_api.schema import validate

PLUGIN = GROUP
_REMAINING, _CAPACITY, _CELL_DELTA = "capacity_remaining", "capacity", "cell_voltage_delta"

Path = tuple[str | int, ...]


def settings_of(entry: Mapping[str, Any]) -> dict[str, Any]:
    """The settings of a saved group, with the defaults."""
    settings, _ = validate(BatteryGroup.settings_schema, dict(entry.get("settings") or {}))
    assert isinstance(settings, dict)
    return settings


def group_issues(settings: Mapping[str, Any]) -> list[ConfigIssue]:
    """What the schema cannot say; the paths lead from the settings. The plugin would refuse
    the same only at its start, after the change is saved."""
    checked, _ = validate(BatteryGroup.settings_schema, dict(settings))
    assert isinstance(checked, dict)
    batteries = checked["batteries"]
    if not batteries:
        return [_issue(("batteries",), "battery_none")]
    found = [*_battery_issues(batteries), *_reference_issues(checked["reference"], batteries)]
    if checked["clear"] >= checked["hint"]:
        found.append(_issue(("clear",), "battery_limits_order"))
    elif checked["hint"] >= checked["warning"]:
        found.append(_issue(("warning",), "battery_limits_order"))
    return found


def _issue(path: Path, code: str) -> ConfigIssue:
    return ConfigIssue("", path, None, code)


def _battery_issues(batteries: list[dict[str, Any]]) -> Iterable[ConfigIssue]:
    seen: set[str] = set()
    for index, battery in enumerate(batteries):
        soc = battery["soc"]
        if soc in seen:
            yield _issue(("batteries", index, "soc"), "battery_twice")
        seen.add(soc)
        if is_group(soc):
            yield _issue(("batteries", index, "soc"), "battery_is_group")
        if not battery["capacity"] and battery["capacity_ah"] is None:
            yield _issue(("batteries", index, "capacity_ah"), "battery_capacity_missing")


def _reference_issues(reference: str, batteries: list[dict[str, Any]]) -> Iterable[ConfigIssue]:
    if is_group(reference):
        yield _issue(("reference",), "battery_is_group")
    elif any(battery["soc"] == reference for battery in batteries):
        yield _issue(("reference",), "battery_is_reference")


class BatteryGroups:
    def __init__(
        self,
        *,
        registry: Registry,
        states: StateManager,
        describe: Callable[[str], Mapping[str, Any]],
        entry: Callable[[str], Mapping[str, Any] | None],
        entity_name: Callable[[EntityRecord, str], str],
    ) -> None:
        self._registry = registry
        self._describe = describe  # what the running plugin says about itself
        self._entry = entry  # the configuration of an instance
        self._values = BatteryValues(registry, states, entity_name)

    @property
    def values(self) -> BatteryValues:
        return self._values

    def candidates(self, language: str) -> dict[str, Any]:
        """Every state of charge there is; a battery or a shunt, only the person can tell."""
        items = [
            self._candidate(record, language)
            for record in self._values.states_of_charge()
            if not is_group(record.uid)
        ]
        return {"items": sorted(items, key=lambda item: (item["name"].casefold(), item["soc"]))}

    def _candidate(self, record: EntityRecord, language: str) -> dict[str, Any]:
        remaining, capacity = (
            self._values.sibling(record, _REMAINING),
            self._values.sibling(record, _CAPACITY),
        )
        return {
            "soc": record.uid,
            "name": self._values.name(record.uid, language),
            "remaining": remaining,
            "capacity": capacity,
            "power": self._values.directed_power(record),
            "value": text_of(self._values.value(record.uid)),
            "capacity_value": text_of(self._values.value(capacity)),
        }

    def view(self, instance: str, language: str) -> dict[str, Any] | None:
        """What the page of a group shows; None if there is no such group."""
        entry = self._entry(instance)
        if entry is None or entry.get("plugin") != PLUGIN:
            return None
        settings = settings_of(entry)
        said = self._describe(instance)
        reference = settings["reference"]
        return {
            "name": self._group_name(instance),
            "level": said.get("level"),
            "level_since": said.get("level_since"),
            "soc": said.get("soc"),
            "remaining": text_of(self._values.value(f"{PLUGIN}:{instance}:remaining")),
            "capacity": text_of(self._values.value(f"{PLUGIN}:{instance}:capacity")),
            "reference": {
                "name": self._values.name(reference, language),
                "value": said.get("reference"),
            }
            if reference
            else None,
            "deviation": said.get("deviation"),
            "gaps": [self._gap(gap, language) for gap in said.get("gaps", ())],
            "batteries": [self._battery(b, language) for b in settings["batteries"] or ()],
        }

    def _group_name(self, instance: str) -> str:
        try:
            return self._registry.device(f"{PLUGIN}:{instance}").name
        except RegistryError:
            return instance

    def _gap(self, gap: Mapping[str, str], language: str) -> dict[str, Any]:
        uid = gap["source"]
        return {
            "name": self._values.name(uid, language),
            "gap": gap["gap"],
            "since": iso(self._values.measured_at(uid)),
        }

    def _battery(self, battery: Mapping[str, Any], language: str) -> dict[str, Any]:
        soc = self._values.value(battery["soc"])
        typed = not battery["capacity"]
        typed_ah = battery["capacity_ah"]
        capacity = self._values.value(battery["capacity"])
        if typed and typed_ah is not None:
            capacity = Decimal(str(typed_ah))
        remaining = self._values.value(battery["remaining"])
        if not battery["remaining"] and soc is not None and capacity is not None:
            remaining = (capacity * soc / 100).quantize(Decimal("0.1"))
        return {
            "name": self._values.name(battery["soc"], language),
            "soc": text_of(soc),
            "remaining": text_of(remaining),
            "capacity": text_of(capacity),
            "capacity_typed": typed,
            "cell_delta": text_of(self._cell_delta(battery["soc"])),
            "measured_at": iso(self._values.measured_at(battery["soc"])),
        }

    def _cell_delta(self, soc: str) -> Decimal | None:
        try:
            record = self._registry.entity(soc)
        except RegistryError:
            return None
        return self._values.value(self._values.sibling(record, _CELL_DELTA))
