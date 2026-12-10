"""Tasmota catalog: turns the answer of `Status 0` into an in-memory profile.

Pure functions, no I/O. A relay is a text `ON`/`OFF` under `StatusSTS` (`POWER` for a single
relay, `POWER1` to `POWERn` for several); a sensor is an object under `StatusSNS` whose numbers
`Temperature`, `Humidity` and `Pressure` become points; the energy monitor of a plug
(`StatusSNS.ENERGY`) gives power, voltage, current and the energy total. A point exists only
for a value the device reports. The cyclic reading asks `Status 11` (states) and `Status 10` (sensors).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from confluxius.plugin_api import (
    DeviceProfile,
    Discovery,
    EntityDescription,
    EntityType,
    OutputAction,
    OutputKind,
    ProfilePoint,
    ProfileVariant,
    ReadGroup,
    Verification,
    WritePoint,
)

STATUS_STATES = "/cm?cmnd=Status%2011"
STATUS_SENSORS = "/cm?cmnd=Status%2010"
RELAY_CHANNEL = r"(3[0-2]|[12][0-9]|[1-9])"  # the channels of Tasmota, plain digits only
RELAY_POINT = re.compile(f"relay_{RELAY_CHANNEL}", re.ASCII)

_DEGREE_C = "\N{DEGREE SIGN}C"
_BOOL = {"type": "bool"}
_NUMBER = {"type": "f64"}
_POWER_KEY = re.compile(f"POWER{RELAY_CHANNEL}?", re.ASCII)
# (field of the sensor, point suffix, measurement class, unit)
_SENSOR_FIELDS = (
    ("Temperature", "temperature", "temperature", _DEGREE_C),
    ("Humidity", "humidity", "humidity", "%"),
    ("Pressure", "pressure", "pressure", "hPa"),
)
_ENERGY = "ENERGY"
# the energy monitor: (field, point, measurement class, unit, value behavior); a field that is a
# list (one value per phase of a multi-phase monitor) is no single number and is left out
_ENERGY_FIELDS = (
    ("Power", "energy_power", "power", "W", "measurement"),
    ("Voltage", "energy_voltage", "voltage", "V", "measurement"),
    ("Current", "energy_current", "current", "A", "measurement"),
    ("Total", "energy_total", "energy", "kWh", "total_increasing"),
)


@dataclass(frozen=True, slots=True)
class TasmotaInfo:
    mac: str
    firmware: str
    module: int | None
    name: str


@dataclass(frozen=True, slots=True)
class Built:
    profile: DeviceProfile
    discovery: Discovery
    unknown: tuple[str, ...]  # sensors left out (a temperature in Fahrenheit)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def device_key(mac: str) -> str:
    return re.sub(r"[^0-9A-Fa-f]", "", mac).upper()


def parse_info(status0: Mapping[str, Any]) -> TasmotaInfo:
    """Identity of a device from its `Status 0` answer."""
    status = _mapping(status0.get("Status"))
    names = status.get("FriendlyName")
    first = names[0] if isinstance(names, list) and names else ""
    module = status.get("Module")
    return TasmotaInfo(
        mac=_text(_mapping(status0.get("StatusNET")).get("Mac")),
        firmware=_text(_mapping(status0.get("StatusFWR")).get("Version")).split("(")[0],
        module=module if isinstance(module, int) and not isinstance(module, bool) else None,
        name=_text(status.get("DeviceName")) or _text(first),
    )


class _Points:
    def __init__(self) -> None:
        self.profile_points: dict[str, ProfilePoint] = {}
        self.addresses: dict[str, Mapping[str, Any]] = {}
        self.writes: list[WritePoint] = []
        self.states: list[str] = []
        self.sensors: list[str] = []

    def relay(self, number: int, path: str) -> None:
        point = f"relay_{number}"
        write = WritePoint(
            point=point,
            minimum=Decimal(0),
            maximum=Decimal(1),
            step=Decimal(1),
            confirm_seconds=10,
            tolerance=Decimal(0),
            min_interval_seconds=2,
            output=point,
            kind=OutputKind.SWITCH,
            action=OutputAction.STATE,
        )
        self.writes.append(write)
        description = EntityDescription(
            point=point,
            name="tasmota.point.relay",
            entity_type=EntityType.SWITCH,
            measurement_class="other",
            unit=None,
            value_behavior="measurement",
            name_params={"channel": str(number)},
        )
        self.profile_points[point] = ProfilePoint(
            name=point, entity=description, stages={"decode": dict(_BOOL)}, write=write
        )
        self.addresses[point] = MappingProxyType({"path": path, "request": STATUS_STATES})
        self.states.append(point)

    def sensor(
        self,
        point: str,
        kind: str,
        sensor: str,
        path: str,
        cls: str,
        unit: str,
        behavior: str = "measurement",
    ) -> None:
        description = EntityDescription(
            point=point,
            name=f"tasmota.point.{kind}",
            entity_type=EntityType.SENSOR,
            measurement_class=cls,
            unit=unit,
            value_behavior=behavior,
            name_params={"sensor": sensor},
        )
        self.profile_points[point] = ProfilePoint(
            name=point, entity=description, stages={"decode": dict(_NUMBER)}
        )
        self.addresses[point] = MappingProxyType({"path": path, "request": STATUS_SENSORS})
        self.sensors.append(point)


def _relays(status0: Mapping[str, Any], points: _Points) -> None:
    states = _mapping(status0.get("StatusSTS"))
    found: dict[int, str] = {}
    for key, value in states.items():
        match = _POWER_KEY.fullmatch(key)
        if match is None or not isinstance(value, str) or value.lower() not in ("on", "off"):
            continue
        found[int(match.group(1) or 1)] = key
    if any(key != "POWER" for key in found.values()):  # several relays: POWER1 to POWERn only
        found = {n: key for n, key in found.items() if key != "POWER"}
    for number in sorted(found):
        points.relay(number, f"StatusSTS.{found[number]}")


def _sensors(status0: Mapping[str, Any], points: _Points) -> tuple[str, ...]:
    readings = _mapping(status0.get("StatusSNS"))
    # a value in another unit than the one shown (Fahrenheit, mmHg) is never shown as °C or hPa
    allowed = {
        "temperature": readings.get("TempUnit") in (None, "C"),
        "pressure": readings.get("PressureUnit") in (None, "hPa"),
    }
    unknown: list[str] = []
    for name, node in readings.items():
        if name == _ENERGY:
            _energy(_mapping(node), points)
        elif isinstance(node, Mapping) and _sensor(name, node, allowed, points):
            unknown.append(name)
    return tuple(unknown)


def _energy(node: Mapping[str, Any], points: _Points) -> None:
    """The points of the energy monitor that reports single numbers."""
    for field, point, cls, unit, behavior in _ENERGY_FIELDS:
        if _number(node.get(field)):
            path = f"StatusSNS.{_ENERGY}.{field}"
            points.sensor(point, point, _ENERGY, path, cls, unit, behavior)


def _sensor(
    name: str, node: Mapping[str, Any], allowed: Mapping[str, bool], points: _Points
) -> bool:
    """The points of one sensor. True if a value was left out for its unit."""
    prefix = re.sub(r"\W+", "_", name).strip("_").lower()
    if not prefix:
        return False
    left_out = False
    for field, kind, cls, unit in _SENSOR_FIELDS:
        if not _number(node.get(field)):
            continue
        if not allowed.get(kind, True):
            left_out = True
            continue
        point = f"{prefix}_{kind}"
        if point not in points.profile_points:
            points.sensor(point, kind, name, f"StatusSNS.{name}.{field}", cls, unit)
    return left_out


def build(info: TasmotaInfo, status0: Mapping[str, Any], interval: float) -> Built:
    """Profile and discovery of one device, from what its `Status 0` shows."""
    points = _Points()
    _relays(status0, points)
    unknown = _sensors(status0, points)
    module = f"Module {info.module}" if info.module is not None else "Tasmota"
    variant = ProfileVariant(
        name="http",
        transport="http",
        points=MappingProxyType(dict(points.addresses)),
        addressing="path",
        options=MappingProxyType({"request": STATUS_STATES}),
    )
    profile = DeviceProfile(
        key="tasmota_module_" + (str(info.module) if info.module is not None else "unknown"),
        manufacturer="Tasmota",
        model=module,
        firmware_from=None,
        firmware_to=None,
        # built from what the device reports; the release of each device decides on writing
        verification=Verification.DEVICE_REPORTED,
        points=MappingProxyType(dict(points.profile_points)),
        variants={"http": variant},
        test_cases=(),
    )
    groups = tuple(
        ReadGroup(name=name, points=tuple(names), interval_seconds=interval)
        for name, names in (("status", points.states), ("sensors", points.sensors))
        if names
    )
    discovery = Discovery(
        device_key=device_key(info.mac),
        name=info.name or "Tasmota",
        manufacturer="Tasmota",
        model=module,
        firmware=info.firmware,
        entities=tuple(p.entity for p in points.profile_points.values() if p.entity is not None),
        read_groups=groups,
        write_points=tuple(points.writes),
    )
    return Built(profile=profile, discovery=discovery, unknown=unknown)
