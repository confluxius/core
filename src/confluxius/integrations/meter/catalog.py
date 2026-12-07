"""OBIS catalog: turns a parsed telegram into entity descriptions and an in-memory profile."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from confluxius.integrations.meter.flags import manufacturer_name
from confluxius.integrations.meter.telegram import ObisValue, Telegram
from confluxius.plugin_api import (
    DeviceProfile,
    EntityDescription,
    EntityType,
    ProfilePoint,
    ProfileVariant,
    Verification,
)
from confluxius.plugin_api.reading import Raw

_CODE = re.compile(r"(?:(\d+)-(\d+):)?(\d+)\.(\d+)\.(\d+)(?:\*(\d+))?")

# DLMS unit codes
_UNIT_CODES = {"Wh": 30, "W": 27, "V": 35, "A": 33, "Hz": 44, "\N{DEGREE SIGN}": 8}
_DEGREE = "\N{DEGREE SIGN}"


@dataclass(frozen=True, slots=True)
class _Entry:
    measurement_class: str
    unit: str
    behavior: str = "measurement"
    plausible: tuple[tuple[str, Any], ...] = ()
    sign_convention: str = "none"


_COUNTER = _Entry("energy", "Wh", "total_increasing", (("min", 0), ("monotonic", True)))
_VOLTAGE = _Entry("voltage", "V", plausible=(("min", 0), ("max", 1000)))
# OBIS active power is positive for import; the user may give it the role grid_power
_POWER = _Entry("power", "W", sign_convention="positive_import")
_CURRENT = _Entry("current", "A")
_ANGLE = _Entry("angle", _DEGREE)

CATALOG: dict[str, _Entry] = {
    **{f"{channel}.8.{tariff}": _COUNTER for channel in (1, 2) for tariff in range(5)},
    **{f"{c}.7.0": _POWER for c in (16, 21, 41, 61, 36, 56, 76)},
    **{f"{c}.7.0": _VOLTAGE for c in (32, 52, 72)},
    **{f"{c}.7.0": _CURRENT for c in (31, 51, 71)},
    "14.7.0": _Entry("frequency", "Hz", plausible=(("min", 40), ("max", 70))),
    **{f"81.7.{e}": _ANGLE for e in (1, 2, 4, 15, 26)},
}

_FIRMWARE = "0.2.0"
PROPERTY_CODES = frozenset({"96.1.0", "0.0.0", "0.0.9", _FIRMWARE})
_COARSE_BLOCKERS = frozenset({"16.7.0", "21.7.0", "41.7.0", "61.7.0", "36.7.0", "56.7.0", "76.7.0"})


@dataclass(frozen=True, slots=True)
class MeterProperties:
    format: str
    server_id: str
    manufacturer: str
    firmware: str
    known: tuple[str, ...]
    unknown: tuple[str, ...]  # OBIS codes
    coarse_counters: bool  # only counters with scaler >= 3 (Wh) and no momentary power


def point_name(code: str) -> str:
    """``1-0:16.7.0*255`` -> ``obis_1_0_16_7_0_255`` (A defaults to 1, B to 0, F to 255)."""
    match = _CODE.fullmatch(code)
    if match is None:
        return "obis_" + re.sub(r"\W+", "_", code).strip("_")
    a, b, c, d, e, f = match.groups()
    return "obis_" + "_".join((a or "1", b or "0", c, d, e, f or "255"))


def _cde(code: str) -> str | None:
    match = _CODE.fullmatch(code)
    return None if match is None else ".".join(match.group(3, 4, 5))


def _catalog_entry(item: ObisValue) -> _Entry | None:
    """The catalog entry of a numeric value with a matching unit and F of 255 or none."""
    match = _CODE.fullmatch(item.code)
    if match is None or match.group(6) not in (None, "255"):
        return None
    entry = CATALOG.get(_cde(item.code) or "")
    if entry is None or not isinstance(item.value, Decimal):
        return None
    if item.unit != _UNIT_CODES[entry.unit]:
        return None
    return entry


def _matched(telegram: Telegram) -> dict[str, tuple[ObisValue, _Entry]]:
    found: dict[str, tuple[ObisValue, _Entry]] = {}
    for item in telegram.values:
        entry = _catalog_entry(item)
        if entry is not None:
            found[point_name(item.code)] = (item, entry)
    return found


def build_profile(telegram: Telegram) -> DeviceProfile:
    """A profile with one entity per catalog value of the telegram."""
    points: dict[str, ProfilePoint] = {}
    for point, (item, entry) in _matched(telegram).items():
        stages: dict[str, Any] = {"decode": {"type": "f64"}}
        if entry.plausible:
            stages["plausible"] = dict(entry.plausible)
        description = EntityDescription(
            point=point,
            name="meter.obis." + (_cde(item.code) or "").replace(".", "_"),
            entity_type=EntityType.SENSOR,
            measurement_class=entry.measurement_class,
            unit=entry.unit,
            value_behavior=entry.behavior,
            sign_convention=entry.sign_convention,
        )
        points[point] = ProfilePoint(name=point, entity=description, stages=stages)
    variant = ProfileVariant(
        name="stream",
        transport="meter",
        points={name: MappingProxyType({}) for name in points},
        addressing="path",
    )
    return DeviceProfile(
        key="meter",
        manufacturer=_manufacturer(telegram),
        model="",
        firmware_from=None,
        firmware_to=None,
        verification=Verification.UNVERIFIED,
        points=points,
        variants={"stream": variant},
        test_cases=(),
    )


def raws(telegram: Telegram) -> dict[str, Raw]:
    """Catalog values by point name, already scaled."""
    return {point: item.value for point, (item, _) in _matched(telegram).items()}


def _text(item: ObisValue | None, hex_text: bool) -> str:
    if item is None or not isinstance(item.value, str):
        return ""
    if not hex_text:
        return item.value
    try:
        return bytes.fromhex(item.value).decode("ascii")
    except ValueError:
        return item.value


def _manufacturer(telegram: Telegram) -> str:
    if telegram.format == "sml":
        # the FLAG id is bytes 2..4 of the server id (hex characters 4..10)
        try:
            return manufacturer_name(bytes.fromhex(telegram.server_id[4:10]).decode("ascii"))
        except ValueError:
            return ""
    return manufacturer_name((telegram.ident or telegram.server_id)[:3])


def properties(telegram: Telegram) -> MeterProperties:
    known: list[str] = []
    unknown: list[str] = []
    counters: list[ObisValue] = []
    present: set[str] = set()
    firmware: ObisValue | None = None
    for item in telegram.values:
        cde = _cde(item.code)
        entry = _catalog_entry(item)
        if entry is not None:
            known.append(item.code)
            present.add(cde or "")
            if entry.measurement_class == "energy":
                counters.append(item)
        elif cde in PROPERTY_CODES:
            known.append(item.code)
            if cde == _FIRMWARE:
                firmware = item
        else:
            unknown.append(item.code)
    coarse = (
        bool(counters)
        and all(item.scaler >= 3 for item in counters)
        and not present & _COARSE_BLOCKERS
    )
    return MeterProperties(
        format=telegram.format,
        server_id=telegram.server_id,
        manufacturer=_manufacturer(telegram),
        firmware=_text(firmware, telegram.format == "sml"),
        known=tuple(known),
        unknown=tuple(unknown),
        coarse_counters=coarse,
    )
