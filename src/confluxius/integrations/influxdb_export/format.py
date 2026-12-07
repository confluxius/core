"""History rows as InfluxDB line protocol, the same for version 1 and 2:

    <measurement class>,entity=<entity id>[,unit=<unit>] <field> <milliseconds>

Numbers go into the float field `value`, truth values into `state`, texts into `text`, so that
one series never gets two types. Only valid values are written. A value that the server could
not take unchanged is refused here and not altered."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from confluxius.plugin_api import HistoryRow, Quality, Value
from confluxius.plugin_api.export import export_number

MAX_TEXT_BYTES = 65536  # InfluxDB's limit of a text field
_MAX_FLOAT = Decimal(sys.float_info.max)
_TINY_EXPONENT = -400  # below this a number is 0 as a float


@dataclass(frozen=True, slots=True)
class Packet:
    body: bytes  # the lines, in the order of the rows, separated by "\n"
    lines: int
    refused: int  # values that cannot be sent
    entities: frozenset[str] = frozenset()  # the entity ids of the lines
    times_ms: tuple[int, ...] = ()  # the times of the lines, in their order


def encode(rows: Sequence[HistoryRow]) -> Packet:
    """The rows to send. A row without a valid value is left out and not counted."""
    lines: list[bytes] = []
    entities: set[str] = set()
    times: list[int] = []
    refused = 0
    for row in rows:
        if row.quality is not Quality.VALID or row.value is None:
            continue
        line = _line(row)
        if line is None:
            refused += 1
            continue
        lines.append(line)
        entities.add(row.entity.entity_id)
        times.append(row.ts_ms)
    return Packet(b"\n".join(lines), len(lines), refused, frozenset(entities), tuple(times))


def _line(row: HistoryRow) -> bytes | None:
    entity = row.entity
    measurement = entity.measurement_class or "other"
    tags = [("entity", entity.entity_id)]
    if entity.unit:
        tags.append(("unit", entity.unit))
    # a line break ends a line; a name ending in a backslash would swallow what follows it
    for name in (measurement, *(value for _key, value in tags)):
        if "\n" in name or "\r" in name or name.endswith("\\"):
            return None
    field = _field(row.value)
    if field is None:
        return None
    head = measurement.replace(",", "\\,").replace(" ", "\\ ")
    head += "".join(f",{key}={_tag(value)}" for key, value in tags)
    try:
        return f"{head} {field} {row.ts_ms}".encode()
    except UnicodeError:
        return None


def _tag(value: str) -> str:
    return value.replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def _field(value: Value) -> str | None:
    if isinstance(value, bool):  # before the number: True is also an int
        return "state=true" if value else "state=false"
    if isinstance(value, Decimal):
        number = _number(value)
        return None if number is None else f"value={number}"
    text = str(value)  # line breaks stay: inside the quotes they end no line
    try:
        if len(text.encode()) > MAX_TEXT_BYTES:
            return None
    except UnicodeError:
        return None
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'text="{escaped}"'


def _number(value: Decimal) -> str | None:
    """A decimal as a float of line protocol (digits without a suffix)."""
    # the range is checked first: written out, a huge or tiny exponent takes a million digits
    if not value.is_finite() or value.copy_abs() > _MAX_FLOAT:
        return None
    if value.is_zero() or value.adjusted() < _TINY_EXPONENT:
        return "0"
    return format(export_number(value), "f")
