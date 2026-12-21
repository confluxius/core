"""Entity descriptions and the in-memory profile of the points of a meter packet."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from confluxius.integrations.sma_energy_meter.protocol import CHANNELS, Channel
from confluxius.plugin_api import (
    DeviceProfile,
    EntityDescription,
    EntityType,
    ProfilePoint,
    ProfileVariant,
    Verification,
)
from confluxius.plugin_api.reading import Raw

MANUFACTURER = "SMA"
MODEL = "Energy Meter (EMETER-10, 1.0, 2.0) / Sunny Home Manager 2.0"
_COUNTER = "total_increasing"
_BY_POINT: dict[str, Channel] = {channel.point: channel for channel in CHANNELS.values()}
POINTS: tuple[str, ...] = tuple(_BY_POINT)

# units the catalog does not know (kvarh, kVAh) are left out; the name carries them
_CLASSES = {
    "W": "power",
    "kWh": "energy",
    "V": "voltage",
    "A": "current",
    "Hz": "frequency",
    "": "power_factor",
}
_UNITS = {"W", "kWh", "V", "A", "Hz", "VA", "var"}
# The packets are not authenticated: the upper limits lie far above any house or business, and
# keep one absurd counter from making every real reading after it a decreasing one.
_PLAUSIBLE: dict[str, tuple[tuple[str, Any], ...]] = {
    "V": (("min", 0), ("max", 1000)),
    "Hz": (("min", 40), ("max", 70)),
    "W": (("min", 0), ("max", 10_000_000)),
    "A": (("min", 0), ("max", 10_000)),
    "kWh": (("min", 0), ("max", 100_000_000), ("monotonic", True)),
}


def channel_of(point: str) -> Channel:
    return _BY_POINT[point]


def entity(point: str) -> EntityDescription:
    channel = _BY_POINT[point]
    unit = channel.unit if channel.unit in _UNITS else None
    measurement_class = _CLASSES.get(channel.unit, "other")
    return EntityDescription(
        point=point,
        name=f"sma_energy_meter.point.{point}",
        entity_type=EntityType.SENSOR,
        measurement_class=measurement_class,
        unit=unit,
        value_behavior=_COUNTER if channel.counter else "measurement",
    )


def build_profile(points: Iterable[str]) -> DeviceProfile:
    """A profile with one entity per given point; field-tested (EMETER-10, firmware 1.2.4.R:
    import and phase values agree with another reading; export not yet confirmed)."""
    profile_points: dict[str, ProfilePoint] = {}
    for point in points:
        channel = _BY_POINT[point]
        stages: dict[str, Any] = {"decode": {"type": "f64"}}
        if channel.unit in _PLAUSIBLE:
            stages["plausible"] = dict(_PLAUSIBLE[channel.unit])
        profile_points[point] = ProfilePoint(name=point, entity=entity(point), stages=stages)
    variant = ProfileVariant(
        name="stream",
        transport="sma_energy_meter",
        points={name: MappingProxyType({}) for name in profile_points},
        addressing="path",
    )
    return DeviceProfile(
        key="sma_energy_meter",
        manufacturer=MANUFACTURER,
        model=MODEL,
        firmware_from=None,
        firmware_to=None,
        verification=Verification.FIELD_TESTED,
        points=profile_points,
        variants={"stream": variant},
        test_cases=(),
    )


def raws(values: dict[str, Decimal] | Any) -> dict[str, Raw]:
    """The values of a packet by point; a point the packet lacks is not in it."""
    return {point: value for point, value in values.items() if point in _BY_POINT}
