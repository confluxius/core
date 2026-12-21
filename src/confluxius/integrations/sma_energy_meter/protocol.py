"""Speedwire meter packets (protocol id 0x6069) of the SMA Energy Meter.

``parse`` is total: it never raises and returns ``None`` for anything that is not a
complete meter packet (inverter packets, foreign traffic, cut or damaged datagrams).
Nothing is logged here; the port is shared with other Speedwire traffic.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

MAGIC = b"SMA\x00"
PROTOCOL_METER = 0x6069
_NET_TAG = 0x0010  # "SMA Net 2", version 0

_HEADER = 16  # magic, tag0 block, group, data length, "SMA Net 2" tag
_END_TAG = 4
_IDENT = 12  # protocol id, SUSy-ID, serial, ticker
_VALUE_CHANNELS = (0, 1)  # measuring channel (B): 0 as real meters send it, 1 in the example
_INFO_CHANNEL = 144  # manufacturer specific (B): software version
_TYPE_ACTUAL = 4
_TYPE_COUNTER = 8
_REVISIONS = "SABREN"


@dataclass(frozen=True, slots=True)
class Channel:
    point: str
    unit: str
    scale: Decimal
    counter: bool


@dataclass(frozen=True, slots=True)
class Telegram:
    susy_id: int
    serial: int
    ticker_ms: int
    values: Mapping[str, Decimal]
    firmware: str


_POWER = Decimal(10)
_MILLI = Decimal(1000)
_WS_PER_KWH = Decimal(3_600_000)


def _build_channels() -> dict[tuple[int, int], Channel]:
    channels: dict[tuple[int, int], Channel] = {}

    def add(measurement: int, point: str, unit: str, scale: Decimal, counter: bool = False) -> None:
        kind = _TYPE_COUNTER if counter else _TYPE_ACTUAL
        channels[(measurement, kind)] = Channel(point, unit, scale, counter)

    for index, name, power_unit, energy_unit in (
        (1, "import", "W", "kWh"),
        (2, "export", "W", "kWh"),
        (3, "reactive_import", "var", "kvarh"),
        (4, "reactive_export", "var", "kvarh"),
        (9, "apparent_import", "VA", "kVAh"),
        (10, "apparent_export", "VA", "kVAh"),
    ):
        add(index, f"{name}_power", power_unit, _POWER)
        add(index, f"{name}_energy", energy_unit, _WS_PER_KWH, counter=True)
    add(13, "power_factor", "", _MILLI)
    add(14, "frequency", "Hz", _MILLI)
    for phase in (1, 2, 3):
        offset = 20 * phase
        add(offset + 1, f"l{phase}_import_power", "W", _POWER)
        add(offset + 2, f"l{phase}_export_power", "W", _POWER)
        add(offset + 11, f"l{phase}_current", "A", _MILLI)
        add(offset + 12, f"l{phase}_voltage", "V", _MILLI)
        add(offset + 13, f"l{phase}_power_factor", "", _MILLI)
    return channels


CHANNELS: Mapping[tuple[int, int], Channel] = _build_channels()


def _firmware(raw: bytes) -> str:
    revision = chr(raw[3]) if chr(raw[3]) in _REVISIONS else "?"
    return f"{raw[0]}.{raw[1]}.{raw[2]}.{revision}"


def _entries(data: bytes, start: int, end: int) -> list[tuple[int, int, int, bytes]] | None:
    """The entries (channel, measurement, type, raw value) between ``start`` and ``end``; None
    if they do not tile or the size of one is unknown: the rest cannot be read then."""
    entries = []
    pos = start
    while pos < end:
        if end - pos < 4:
            return None
        channel, measurement, kind, _tariff = data[pos : pos + 4]
        if kind not in (0, _TYPE_ACTUAL, _TYPE_COUNTER):
            return None
        pos += 4
        size = 8 if kind == _TYPE_COUNTER else 4
        if pos + size > end:
            return None
        entries.append((channel, measurement, kind, data[pos : pos + size]))
        pos += size
    return entries


def _read(entries: list[tuple[int, int, int, bytes]]) -> tuple[dict[str, Decimal], str]:
    """The values by point and the firmware; entries that are not known are left out."""
    values: dict[str, Decimal] = {}
    firmware = ""
    for channel, measurement, kind, raw in entries:
        if channel == _INFO_CHANNEL and measurement == 0 and kind == 0:
            firmware = _firmware(raw)
            continue
        known = CHANNELS.get((measurement, kind)) if channel in _VALUE_CHANNELS else None
        if known is not None:
            values[known.point] = Decimal(int.from_bytes(raw, "big")) / known.scale
    return values, firmware


def parse(datagram: bytes) -> Telegram | None:
    """The telegram of a complete meter packet, else None; never raises."""
    try:
        return _parse(bytes(datagram))
    except (struct.error, ValueError, TypeError, ArithmeticError):
        return None


def _parse(data: bytes) -> Telegram | None:
    if len(data) < _HEADER + _IDENT + _END_TAG or not data.startswith(MAGIC):
        return None
    length, tag, protocol = struct.unpack_from(">HHH", data, 12)
    if tag != _NET_TAG or protocol != PROTOCOL_METER or length < _IDENT:
        return None
    end = _HEADER + length
    if len(data) < end + _END_TAG or data[end : end + _END_TAG] != bytes(_END_TAG):
        return None
    susy_id, serial, ticker = struct.unpack_from(">HII", data, 18)
    entries = _entries(data, _HEADER + _IDENT, end)
    if entries is None:
        return None
    values, firmware = _read(entries)
    return Telegram(susy_id, serial, ticker, values, firmware)
