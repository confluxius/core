"""The profile of a plant, built from what it reports. No I/O.

The device offers a point once the plant has shown it: a meter, a battery, an inverter or the
daily yield once seen stay, so that a night or a lost inverter removes nothing."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from confluxius.integrations.fronius.answers import Flow, Inverter
from confluxius.integrations.fronius.types import model_name
from confluxius.plugin_api import Discovery, EntityDescription, EntityType, Verification
from confluxius.plugin_api.profile import DeviceProfile, ProfilePoint, ProfileVariant
from confluxius.plugin_api.reading import Raw

_BATTERY_MODES = ("bidirectional", "ac-coupled")
_LIMIT = 10_000_000  # W
_POWER = {"decode": {"type": "f64"}, "plausible": {"min": -_LIMIT, "max": _LIMIT}}
_PERCENT = {"decode": {"type": "f64"}, "plausible": {"min": 0, "max": 100}}
_ENERGY = {"decode": {"type": "f64"}, "scale": {"divisor": 1000}, "plausible": {"min": 0}}
_TEXT = {"decode": {"type": "string"}}


@dataclass(frozen=True, slots=True)
class _Kind:
    stages: Mapping[str, Any]
    measurement_class: str = "other"
    unit: str | None = None
    behavior: str = "measurement"
    role: str = "none"
    sign: str = "none"


_SITE: dict[str, _Kind] = {
    "pv_power": _Kind(_POWER, "power", "W", role="pv_production"),
    "energy_total": _Kind(_ENERGY, "energy", "kWh", "total_increasing"),
}
_METER: dict[str, _Kind] = {
    "grid_power": _Kind(_POWER, "power", "W", role="grid_power", sign="positive_import"),
    "house_power": _Kind(_POWER, "power", "W"),  # the balance computes the consumption itself
    "self_consumption": _Kind(_PERCENT, unit="%"),
    "autonomy": _Kind(_PERCENT, unit="%"),
}
_BATTERY: dict[str, _Kind] = {
    "battery_power": _Kind(_POWER, "power", "W", role="battery_power", sign="positive_charge"),
}
_PERIODS: dict[str, _Kind] = {
    "energy_day": _Kind(_ENERGY, "energy", "kWh", "total_resetting"),
    "energy_year": _Kind(_ENERGY, "energy", "kWh", "total_resetting"),
}
_INVERTER_TEXTS = ("model", "serial", "status")
_CHARGE = _Kind(_PERCENT, "battery_level", "%")


@dataclass(frozen=True, slots=True)
class Plant:
    """What the plant has shown so far."""

    mode: str
    has_energy_day: bool
    inverters: tuple[Inverter, ...]  # every one seen, by number
    listed: frozenset[str]  # the numbers of those that are there now
    batteries: tuple[str, ...]  # inverters that have reported a state of charge
    firmware: str


def _rank(mode: str) -> int:
    if mode == "produce-only":
        return 0
    return 2 if mode in _BATTERY_MODES else 1


def _merge(old: Inverter | None, new: Inverter) -> Inverter:
    """`new`, with what it does not tell taken from `old`."""
    if old is None:
        return new
    return Inverter(
        new.number, new.model or old.model, new.serial or old.serial, new.status or old.status
    )


def _inverters(
    flow: Flow, told: tuple[Inverter, ...] | None, before: Plant | None
) -> tuple[Inverter, ...]:
    known = {i.number: i for i in before.inverters} if before else {}
    for number, device_type in flow.types.items():
        known.setdefault(number, Inverter(number, model_name(device_type), "", ""))
    for inverter in told or ():
        known[inverter.number] = _merge(known.get(inverter.number), inverter)
    return tuple(known[number] for number in sorted(known, key=int))


def _has_periods(flow: Flow, inverters: tuple[Inverter, ...]) -> bool:
    """Daily and yearly yield: told, or to be expected. Only a GEN24 never tells them; for any
    other inverter they are offered also while they are missing, so that a restart at night does
    not take them away."""
    told = any(flow.site.get(name) is not None for name in _PERIODS)
    return told or any(i.model and i.model != model_name(1) for i in inverters)


def learn(
    flow: Flow, inverters: tuple[Inverter, ...] | None, firmware: str, before: Plant | None
) -> Plant:
    """The plant after a power flow; `inverters` is the latest inverter info, None before the
    first one."""
    mode = flow.mode
    if before is not None and _rank(before.mode) > _rank(mode):
        mode = before.mode
    known = _inverters(flow, inverters, before)
    listed = flow.types if inverters is None else (i.number for i in inverters)
    batteries = set(flow.soc) | set(before.batteries if before else ())
    periods = _has_periods(flow, known) or bool(before and before.has_energy_day)
    return Plant(
        mode=mode,
        has_energy_day=periods,
        inverters=known,
        listed=frozenset(listed),
        batteries=tuple(sorted(batteries, key=int)),
        firmware=firmware or (before.firmware if before else ""),
    )


def _site_kinds(plant: Plant) -> dict[str, _Kind]:
    kinds = dict(_SITE)
    if _rank(plant.mode) >= 1:
        kinds |= _METER
    if _rank(plant.mode) >= 2:
        kinds |= _BATTERY
    if plant.has_energy_day:
        kinds |= _PERIODS
    return kinds


def _point(
    name: str, kind: _Kind, text: str, params: Mapping[str, str] | None = None
) -> ProfilePoint:
    description = EntityDescription(
        point=name,
        name=f"fronius.point.{text}",
        entity_type=EntityType.SENSOR,
        measurement_class=kind.measurement_class,
        unit=kind.unit,
        value_behavior=kind.behavior,
        sign_convention=kind.sign,
        role=kind.role,
        name_params=params or {},
    )
    return ProfilePoint(name=name, entity=description, stages=dict(kind.stages))


def _inverter_points(plant: Plant, inverter: Inverter) -> list[ProfilePoint]:
    params = {"n": inverter.number}
    points = [
        _point(f"inverter_{inverter.number}_{what}", _Kind(_TEXT), f"inverter_{what}", params)
        for what in _INVERTER_TEXTS
        if getattr(inverter, what)
    ]
    if inverter.number in plant.batteries:
        name = f"inverter_{inverter.number}_soc"
        points.append(_point(name, _CHARGE, "inverter_soc", params))
    return points


def build(plant: Plant, key: str, interval: float) -> tuple[DeviceProfile, Discovery]:
    """The `stream` profile and the device of a plant."""
    points = [_point(name, kind, name) for name, kind in _site_kinds(plant).items()]
    for inverter in plant.inverters:
        points += _inverter_points(plant, inverter)
    variant = ProfileVariant(
        name="stream",
        transport="http",
        points=MappingProxyType({point.name: MappingProxyType({}) for point in points}),
        addressing="path",
    )
    model = ", ".join(dict.fromkeys(i.model for i in plant.inverters if i.model))
    profile = DeviceProfile(
        key="fronius",
        manufacturer="Fronius",
        model=model,
        firmware_from=None,
        firmware_to=None,
        verification=Verification.UNVERIFIED,
        points=MappingProxyType({point.name: point for point in points}),
        variants={"stream": variant},
        test_cases=(),
    )
    discovery = Discovery(
        device_key=key,
        name="Fronius",
        manufacturer="Fronius",
        model=model,
        firmware=plant.firmware,
        entities=tuple(point.entity for point in points if point.entity is not None),
        push_interval_seconds=interval,
    )
    return profile, discovery


def _inverter_raws(inverter: Inverter, flow: Flow) -> dict[str, Raw]:
    prefix = f"inverter_{inverter.number}_"
    found: dict[str, Raw] = {
        prefix + what: value for what in _INVERTER_TEXTS if (value := getattr(inverter, what))
    }
    if inverter.number in flow.soc:
        found[prefix + "soc"] = flow.soc[inverter.number]
    return found


def raws(plant: Plant, flow: Flow) -> dict[str, Raw]:
    """The values of a power flow by point name; a point without a value is left out."""
    site = _site_kinds(plant)
    found: dict[str, Raw] = {
        name: value for name, value in flow.site.items() if name in site and value is not None
    }
    for inverter in plant.inverters:
        if inverter.number in plant.listed:
            found |= _inverter_raws(inverter, flow)
    return found
