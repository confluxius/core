"""The developer side of a submission: where do the typed values stand in the registers, what
changed between two snapshots, and which test case follows from a hit.

The file is foreign input: whatever does not have the expected shape is left out."""

from __future__ import annotations

import re
import struct
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from confluxius.core.catalog import default_catalog
from confluxius.plugins.contract import case_text
from confluxius.plugins.profiles import load_profile

FACTORS = tuple(Decimal(text) for text in ("1", "0.001", "0.01", "0.1", "10", "100", "1000"))
POWER_BAND = Decimal("0.1")  # a power moves between reading the display and the capture
_ONE_REGISTER = ("u16", "s16")
_TWO_REGISTERS = ("u32", "s32", "f32")
_MAX_TYPED = 24  # longer than any value on a display
_POINT = re.compile(r"[a-z][a-z0-9_]*")
_GROUPED = re.compile(r"-?\d{1,3}([.,])\d{3}(?:\1\d{3})+")  # two separators or more
_POINT_OR_THOUSANDS = re.compile(r"-?[1-9]\d{0,2}\.\d{3}")  # `1.234`


@dataclass(frozen=True)
class Match:
    table: str
    address: int
    type: str
    word_order: str
    factor: Decimal
    registers: tuple[int, ...]
    value: Decimal


def _is_register(value: object) -> bool:
    return type(value) is int and 0 <= value <= 0xFFFF


def _add_block(tables: dict[str, dict[int, int]], block: object) -> None:
    if not isinstance(block, dict):
        return
    table, start, values = block.get("table"), block.get("start"), block.get("registers")
    if table not in ("holding", "input") or not _is_register(start):
        return
    for offset, register in enumerate(values if isinstance(values, list) else []):
        if _is_register(register) and start + offset <= 0xFFFF:
            tables.setdefault(table, {})[start + offset] = register


def registers(snap: dict) -> dict[str, dict[int, int]]:
    """Table -> address -> register of a snapshot; blocks are joined."""
    tables: dict[str, dict[int, int]] = {}
    data = snap.get("data")
    blocks = data.get("blocks") if isinstance(data, dict) else None
    for block in blocks if isinstance(blocks, list) else []:
        _add_block(tables, block)
    return tables


def _decode(kind: str, words: tuple[int, ...]) -> Decimal | None:
    """The number in the words, the high word first."""
    raw = b"".join(word.to_bytes(2, "big") for word in words)
    if kind == "f32":
        number = Decimal(repr(struct.unpack(">f", raw)[0]))
        return number if number.is_finite() else None
    return Decimal(int.from_bytes(raw, "big", signed=kind.startswith("s")))


def _pair_candidates(
    address: int, pair: tuple[int, int]
) -> Iterator[tuple[int, str, str, tuple, Decimal]]:
    for kind in _TWO_REGISTERS:
        for order in ("big", "little"):
            number = _decode(kind, pair if order == "big" else pair[::-1])
            if number is not None:
                yield address, kind, order, pair, number


def _candidates(values: dict[int, int]) -> Iterator[tuple[int, str, str, tuple, Decimal]]:
    for address in sorted(values):
        first = (values[address],)
        for kind in _ONE_REGISTER:
            number = _decode(kind, first)
            if number is not None:
                yield address, kind, "big", first, number
        if address + 1 in values:
            yield from _pair_candidates(address, (values[address], values[address + 1]))


def _spellings(text: str) -> list[str]:
    """What the typed text can mean, with a point as the decimal sign."""
    if "." in text and "," in text:  # the last of the two is the decimal sign
        decimal = "." if text.rindex(".") > text.rindex(",") else ","
        grouping = "," if decimal == "." else "."
        return [text.replace(grouping, "").replace(decimal, ".")]
    if _GROUPED.fullmatch(text):
        return [text.replace(".", "").replace(",", "")]
    if _POINT_OR_THOUSANDS.fullmatch(text):  # a German display groups with a point
        return [text, text.replace(".", "")]
    return [text.replace(",", ".")]


def _typed(text: str) -> list[Decimal]:
    text = text.strip()
    if len(text) > _MAX_TYPED:
        return []
    numbers = []
    for spelling in _spellings(text):
        try:
            number = Decimal(spelling)
        except InvalidOperation:
            continue
        # a zero is found everywhere and says nothing
        if number.is_finite() and number and abs(number.adjusted()) < _MAX_TYPED:
            numbers.append(number)
    return numbers


def _fits(value: Decimal, typed: Decimal, kind: str) -> bool:
    if kind == "power":
        return abs(value - typed) <= abs(typed) * POWER_BAND
    step = Decimal(1).scaleb(min(0, typed.as_tuple().exponent))
    if abs(value - typed) > step:
        return False
    return value.quantize(step, rounding=ROUND_HALF_UP) == typed


def find_value(snap: dict, value: str, kind: str) -> list[Match]:
    """Every way the typed value can be read from the registers; unscaled hits first."""
    numbers = _typed(value)
    if not numbers:
        return []
    found: list[Match] = []
    for table, values in registers(snap).items():
        for address, name, order, words, number in _candidates(values):
            for factor in FACTORS:
                scaled = number * factor
                if any(_fits(scaled, typed, kind) for typed in numbers):
                    found.append(Match(table, address, name, order, factor, words, scaled))
    types = _ONE_REGISTER + _TWO_REGISTERS
    return sorted(found, key=lambda m: (m.factor != 1, m.address, m.table, types.index(m.type)))


def changed_registers(first: dict, second: dict) -> list[tuple[str, int, int, int]]:
    """`(table, address, old, new)` of every register that both snapshots hold and that differs."""
    before, after = registers(first), registers(second)
    return [
        (table, address, before[table][address], after[table][address])
        for table in sorted(before.keys() & after.keys())
        for address in sorted(before[table].keys() & after[table].keys())
        if before[table][address] != after[table][address]
    ]


def _scale(factor: Decimal) -> str:
    if factor == 1:
        return ""
    if factor > 1:
        return f", scale: {{factor: {factor}}}"
    return f", scale: {{divisor: {int(1 / factor)}}}"


def _expected(match: Match, point: str, raw: str) -> str:
    """What the platform itself reads from these registers, through a profile of one point."""
    text = f"""\
manufacturer: Submission
model: Submission
verification: unverified
defaults: {{byte_order: big, word_order: {match.word_order}}}
points:
  {point}:
    entity: {{name: value, entity_type: sensor, measurement_class: other}}
    stages: {{decode: {{type: {match.type}}}{_scale(match.factor)}}}
variants:
  modbus:
    transport: modbus
    addressing: register
    points:
      {point}: {{address: {match.address}, table: {match.table}}}
test_cases:
  - {{variant: modbus, point: {point}, raw: {{{point}: {raw}}}, expected: "0"}}
"""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "submission.yaml"
        path.write_text(text, encoding="utf-8")
        profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    if profile is None:
        raise ValueError(f"no test case can be made: {problems[0].code}")
    case = profile.test_cases[0]
    return case_text(profile, case.variant, case.raw, case.point)


def test_case(match: Match, point: str) -> str:
    """One line of `test_cases` for a profile; ValueError for a name that is no point name."""
    if not _POINT.fullmatch(point):
        raise ValueError(f"not a point name: {point}")
    raw = f"[{', '.join(str(word) for word in match.registers)}]"
    expected = _expected(match, point, raw)
    return (
        f'  - {{variant: modbus, point: {point}, raw: {{{point}: {raw}}}, expected: "{expected}"}}'
    )
