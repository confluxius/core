"""The answers of the Solar API as plain data. No I/O.

What a missing value (`null`) means depends on the field: the PV and the battery power are
missing while the inverter does not run or no battery is active, which is 0 W; everything else
that is missing stays without a value."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from confluxius.integrations.fronius.types import model_name

MAX_TEXT = 100
MAX_VALUE = Decimal(10) ** 15  # no value of a plant comes near
MAX_NUMBER = 3  # digits of an inverter number

# point -> (field of `Site`, sign, value of `null`)
SITE_FIELDS: dict[str, tuple[str, int, Decimal | None]] = {
    "pv_power": ("P_PV", 1, Decimal(0)),
    "grid_power": ("P_Grid", 1, None),  # positive: from the grid
    "house_power": ("P_Load", -1, None),  # reported negative while consuming
    "battery_power": ("P_Akku", -1, Decimal(0)),  # reported negative while charging
    "energy_total": ("E_Total", 1, None),
    "energy_day": ("E_Day", 1, None),
    "energy_year": ("E_Year", 1, None),
    "self_consumption": ("rel_SelfConsumption", 1, None),
    "autonomy": ("rel_Autonomy", 1, None),
}


class BadAnswer(Exception):
    """The answer is not what the request promises; the text is the error code."""


@dataclass(frozen=True, slots=True)
class Flow:
    mode: str
    site: Mapping[str, Decimal | None]
    types: Mapping[str, int]  # `DT` by inverter number
    soc: Mapping[str, Decimal]  # state of charge in percent, where an inverter reports it


@dataclass(frozen=True, slots=True)
class Inverter:
    number: str
    model: str
    serial: str
    status: str


def _mapping(value: object) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _body(document: object) -> Mapping:
    head = _mapping(_mapping(document).get("Head"))
    code = _mapping(head.get("Status")).get("Code")
    if not isinstance(code, int):
        raise BadAnswer("frame_error")
    if code != 0:
        raise BadAnswer("device_exception")
    return _mapping(_mapping(document).get("Body"))


def body_data(document: object) -> Mapping:
    """`Body.Data` of a successful answer."""
    data = _body(document).get("Data")
    if not isinstance(data, Mapping):
        raise BadAnswer("frame_error")
    return data


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None  # a text is no number here, whatever it looks like
    number = Decimal(str(value))
    return number if number.is_finite() and abs(number) < MAX_VALUE else None


def _site_value(site: Mapping, field: str, sign: int, missing: Decimal | None) -> Decimal | None:
    if field in site and site[field] is None:
        return missing
    number = _number(site.get(field))
    if number is None:
        return None
    return -number if sign < 0 and number else number


def _numbered(entries: Mapping) -> list[tuple[str, Mapping]]:
    """The entries named by an inverter number, in the order of the numbers."""
    found = [
        (str(number), entry)
        for number, entry in entries.items()
        if str(number).isdecimal() and len(str(number)) <= MAX_NUMBER and isinstance(entry, Mapping)
    ]
    return sorted(found, key=lambda item: int(item[0]))


def _device_type(entry: Mapping) -> int | None:
    value = entry.get("DT")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_flow(document: object) -> Flow:
    """A `GetPowerFlowRealtimeData` answer."""
    data = body_data(document)
    site = _mapping(data.get("Site"))
    mode = site.get("Mode")
    if not isinstance(mode, str):
        raise BadAnswer("frame_error")
    inverters = _numbered(_mapping(data.get("Inverters")))
    types = {n: t for n, entry in inverters if (t := _device_type(entry)) is not None}
    soc = {n: s for n, entry in inverters if (s := _number(entry.get("SOC"))) is not None}
    values = {point: _site_value(site, *rule) for point, rule in SITE_FIELDS.items()}
    return Flow(mode=mode, site=values, types=types, soc=soc)


def _text(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int):
        return ""
    return "".join(c for c in str(value) if c.isprintable())[:MAX_TEXT]


def _inverter(number: str, entry: Mapping) -> Inverter:
    device_type = _device_type(entry)
    return Inverter(
        number=number,
        model="" if device_type is None else model_name(device_type),
        serial=_text(entry.get("UniqueID")),
        status=_text(entry.get("InverterState")) or _text(entry.get("StatusCode")),
    )


def parse_inverters(document: object) -> tuple[Inverter, ...]:
    """A `GetInverterInfo` answer."""
    return tuple(_inverter(*item) for item in _numbered(body_data(document)))


def parse_firmware(document: object) -> str:
    """The firmware of the data logger from a `GetLoggerInfo` answer; "" where the device does
    not tell (a GEN24 answers with an error)."""
    try:
        body = _body(document)
    except BadAnswer:
        return ""
    return _text(_mapping(body.get("LoggerInfo")).get("SWVersion"))
