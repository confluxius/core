"""Schemas of the processing stages (decision D7) and the fixed tables they use."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from confluxius.plugin_api.schema import Field

TYPES = ("u8", "s8", "u16", "s16", "u32", "s32", "u64", "s64", "f32", "f64", "string", "bool")
# one byte wide: only at a byte `offset` (a register is two bytes), never written back
BYTE_TYPES = frozenset({"u8", "s8"})
ORDERS = ("big", "little")

# width of a type in registers; a byte address needs twice as many bytes
TYPE_WIDTH: Mapping[str, int] = {
    "u16": 1,
    "s16": 1,
    "u32": 2,
    "s32": 2,
    "u64": 4,
    "s64": 4,
    "f32": 2,
    "f64": 4,
    "bool": 1,
}

# (from_unit, unit of the entity) -> factor that turns a from_unit value into the unit
UNIT_FACTORS: Mapping[tuple[str, str], Decimal] = {
    ("kW", "W"): Decimal(1000),
    ("W", "kW"): Decimal("0.001"),
    ("kWh", "Wh"): Decimal(1000),
    ("Wh", "kWh"): Decimal("0.001"),
    ("EUR/kWh", "ct/kWh"): Decimal(100),
    ("ct/kWh", "EUR/kWh"): Decimal("0.01"),
}

_NAME = r"[a-z_][a-z0-9_]*"

STAGE_SCHEMAS: Mapping[str, Field] = {
    "decode": Field(
        kind="object",
        fields={
            "type": Field(kind="choice", required=True, choices=TYPES),
            "byte_order": Field(kind="choice", choices=ORDERS),
            "word_order": Field(kind="choice", choices=ORDERS),
            "bit": Field(kind="integer", minimum=0, maximum=15),
            "encoding": Field(kind="choice", choices=("ascii", "latin-1", "utf-8")),
        },
    ),
    "invalid": Field(kind="list", item=Field(kind="any")),
    "scale": Field(
        kind="object",
        fields={
            "factor": Field(kind="number"),
            "divisor": Field(kind="number"),
            "offset": Field(kind="number"),
        },
    ),
    "combine": Field(
        kind="object",
        fields={
            "op": Field(kind="choice", required=True, choices=("mul", "pow10", "add")),
            "with": Field(kind="string", required=True, pattern=_NAME),
        },
    ),
    "formula": Field(
        kind="object",
        fields={"expr": Field(kind="string", required=True)},
    ),
    "map": Field(
        kind="object",
        fields={"values": Field(kind="any", required=True)},
    ),
    "plausible": Field(
        kind="object",
        fields={
            "min": Field(kind="number"),
            "max": Field(kind="number"),
            "max_step": Field(kind="number", minimum=0),
            "monotonic": Field(kind="boolean"),
        },
    ),
    "normalize": Field(
        kind="object",
        fields={
            "from_unit": Field(kind="string"),
            "invert": Field(kind="boolean"),
            "digits": Field(kind="integer", minimum=0, maximum=12),
        },
    ),
}
