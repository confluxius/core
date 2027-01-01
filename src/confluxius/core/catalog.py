"""Registrable catalogs: the directories an entity description is checked against."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, TypeVar

from confluxius.plugin_api.vocabulary import NONE, EntityDescription

T = TypeVar("T")


class CatalogError(Exception):
    """A catalog violation with a stable code and parameters."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code, params)
        self.code = code
        self.params = params

    def __str__(self) -> str:
        return f"{self.code} {self.params}"


@dataclass(frozen=True, slots=True)
class MeasurementClass:
    key: str
    units: tuple[str, ...] | None
    counter: bool = False


@dataclass(frozen=True, slots=True)
class Role:
    key: str
    signed: bool
    sign_convention: str
    classes: tuple[str, ...]


class Directory(Generic[T]):
    def __init__(self, name: str) -> None:
        self._name = name
        self._items: dict[str, T] = {}

    def register(self, key: str, item: T) -> None:
        if key in self._items:
            raise CatalogError("duplicate_entry", directory=self._name, key=key)
        self._items[key] = item

    def get(self, key: str) -> T:
        try:
            return self._items[key]
        except KeyError:
            raise CatalogError("unknown_entry", directory=self._name, key=key) from None

    def __contains__(self, key: object) -> bool:
        return key in self._items

    def keys(self) -> list[str]:
        return sorted(self._items)


class Catalog:
    def __init__(self) -> None:
        self.units: Directory[str] = Directory("units")
        self.measurement_classes: Directory[MeasurementClass] = Directory("measurement_classes")
        self.value_behaviors: Directory[str] = Directory("value_behaviors")
        self.sign_conventions: Directory[str] = Directory("sign_conventions")
        self.roles: Directory[Role] = Directory("roles")

    def check(self, description: EntityDescription) -> None:
        """Raise CatalogError for the first violation found."""
        measurement_class = self.measurement_classes.get(description.measurement_class)
        self.value_behaviors.get(description.value_behavior)
        self.sign_conventions.get(description.sign_convention)
        role = self.roles.get(description.role)

        unit = description.unit
        if unit is not None:
            self.units.get(unit)
        if measurement_class.units is not None and unit not in measurement_class.units:
            raise CatalogError(
                "unit_not_allowed", unit=unit, measurement_class=description.measurement_class
            )

        if description.value_behavior != "measurement" and not measurement_class.counter:
            raise CatalogError(
                "behavior_needs_counter",
                value_behavior=description.value_behavior,
                measurement_class=description.measurement_class,
            )

        if description.role != NONE:
            if description.measurement_class not in role.classes:
                raise CatalogError(
                    "role_class_mismatch",
                    role=description.role,
                    measurement_class=description.measurement_class,
                )
            # a directed role reads only one direction, whatever the sign of the value
            if role.signed and description.sign_convention != role.sign_convention:
                raise CatalogError(
                    "sign_convention_mismatch",
                    role=description.role,
                    expected=role.sign_convention,
                )

        if description.source_rank < 1:
            raise CatalogError("invalid_source_rank", source_rank=description.source_rank)


def default_catalog() -> Catalog:
    catalog = Catalog()
    for unit in (
        "W",
        "kW",
        "Wh",
        "kWh",
        "V",
        "A",
        "Hz",
        "%",
        "°C",
        "°",
        "m/s",
        "EUR/kWh",
        "ct/kWh",
        "VA",
        "var",
        "Ah",
    ):
        catalog.units.register(unit, unit)
    for measurement_class in (
        MeasurementClass("power", ("W", "kW")),
        MeasurementClass("energy", ("Wh", "kWh"), counter=True),
        MeasurementClass("voltage", ("V",)),
        MeasurementClass("current", ("A",)),
        MeasurementClass("frequency", ("Hz",)),
        MeasurementClass("battery_level", ("%",)),
        MeasurementClass("temperature", ("°C",)),
        MeasurementClass("angle", ("°",)),
        MeasurementClass("power_factor", None),
        MeasurementClass("price", ("EUR/kWh", "ct/kWh")),
        MeasurementClass("other", None, counter=True),
    ):
        catalog.measurement_classes.register(measurement_class.key, measurement_class)
    for behavior in ("measurement", "total_increasing", "total_resetting"):
        catalog.value_behaviors.register(behavior, behavior)
    for convention in (NONE, "positive_import", "positive_charge"):
        catalog.sign_conventions.register(convention, convention)
    directed = ("power", "energy")
    for role in (
        Role(NONE, False, NONE, ()),
        Role("grid_power", True, "positive_import", ("power",)),
        Role("battery_power", True, "positive_charge", ("power",)),
        Role("battery_level", False, NONE, ("battery_level",)),  # no part of the balance
        *(
            Role(key, False, NONE, directed)
            for key in (
                "pv_production",
                "grid_import",
                "grid_export",
                "house_consumption",
                "battery_charge",
                "battery_discharge",
            )
        ),
    ):
        catalog.roles.register(role.key, role)
    return catalog
