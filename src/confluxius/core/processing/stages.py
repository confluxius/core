"""The single processing stages in Decimal arithmetic, and the reverse chain."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping, Sequence
from decimal import (
    ROUND_HALF_EVEN,
    Decimal,
    InvalidOperation,
    localcontext,
)
from typing import Any

from confluxius.core.processing.decode import StageFailure, int_in_range
from confluxius.core.processing.specs import BYTE_TYPES, TYPE_WIDTH, UNIT_FACTORS
from confluxius.plugin_api.contracts import Value
from confluxius.plugin_api.formula import arithmetic
from confluxius.plugin_api.reading import Raw

_ONE = Decimal(1)


def _num(value: object) -> Decimal:
    return Decimal(str(value))


def plain(value: Decimal) -> Decimal:
    """Integral values without exponent (`5000`), others without trailing zeros."""
    if not value.is_finite():
        return value
    if value == 0:
        return Decimal(0)
    if value == value.to_integral_value():
        if value.adjusted() > 100:
            return value  # keep the exponent form rather than build a huge integer
        with localcontext() as context:
            context.prec = 200
            return value.quantize(_ONE)
    return value.normalize()


def apply_invalid(value: Decimal | bool | str, spec: Sequence[Any]) -> None:
    """Raise StageFailure("no_value") if the value equals one of the invalid markers."""
    for item in spec:
        if isinstance(value, bool) or isinstance(item, bool):
            hit = isinstance(value, bool) and isinstance(item, bool) and value == item
        elif isinstance(value, Decimal):
            hit = isinstance(item, (int, float, Decimal)) and value == _num(item)
        else:
            hit = value == item
        if hit:
            raise StageFailure("no_value")


def apply_scale(value: Decimal, spec: Mapping[str, Any]) -> Decimal:
    try:
        with arithmetic():
            result = value * _num(spec.get("factor", 1)) / _num(spec.get("divisor", 1))
            return result + _num(spec.get("offset", 0))
    except ArithmeticError:
        raise StageFailure("arithmetic") from None


def apply_map(value: Decimal | bool | str, spec: Mapping[str, Any]) -> str:
    table = spec["values"]
    if isinstance(value, str):
        candidates: list[Any] = [value]
    elif isinstance(value, bool):
        candidates = [int(value), str(int(value))]
    else:
        text = str(plain(value))
        candidates = [text]
        if len(text) <= 30 and text.lstrip("-").isdigit():
            candidates.insert(0, int(text))
    for key in candidates:
        if key in table:
            return str(table[key])
    raise StageFailure("unmapped")


def apply_plausible(value: Any, spec: Mapping[str, Any], last_valid: Value) -> None:
    """Check limits, step and monotony; texts and booleans are not checked."""
    if not isinstance(value, Decimal):
        return
    try:
        with arithmetic():
            if "min" in spec and value < _num(spec["min"]):
                raise StageFailure("out_of_range")
            if "max" in spec and value > _num(spec["max"]):
                raise StageFailure("out_of_range")
            if isinstance(last_valid, Decimal):
                if "max_step" in spec and abs(value - last_valid) > _num(spec["max_step"]):
                    raise StageFailure("step_too_large")
                if spec.get("monotonic") and value < last_valid:
                    raise StageFailure("decreasing")
    except ArithmeticError:
        raise StageFailure("arithmetic") from None


def _unit_factor(from_unit: str | None, unit: str | None) -> Decimal:
    if not from_unit or not unit or from_unit == unit:
        return _ONE
    try:
        return UNIT_FACTORS[(from_unit, unit)]
    except KeyError:
        raise StageFailure("arithmetic") from None  # the loader rejects this beforehand


def apply_normalize(value: Decimal, spec: Mapping[str, Any], unit: str | None) -> Decimal:
    try:
        with arithmetic():
            result = value * _unit_factor(spec.get("from_unit"), unit)
            if spec.get("invert"):
                result = -result
            if "digits" in spec:
                return result.quantize(Decimal(1).scaleb(-int(spec["digits"])), ROUND_HALF_EVEN)
            return plain(result)
    except ArithmeticError:
        raise StageFailure("arithmetic") from None


def reverse(
    value: Decimal,
    stages: Mapping[str, Any],
    addressing: str,
    defaults: Mapping[str, str],
    unit: str | None,
) -> Raw:
    """Turn a physical value back into raw data (normalize, scale and decode reversed)."""
    spec = stages["decode"]
    kind = spec["type"]
    if addressing not in ("register", "offset") or kind in ("string", "bool", *BYTE_TYPES):
        raise StageFailure("undecodable")
    if not value.is_finite():
        raise StageFailure("out_of_range")
    try:
        with arithmetic():
            result = value
            normalize = stages.get("normalize", {})
            if normalize.get("invert"):
                result = -result
            result = result / _unit_factor(normalize.get("from_unit"), unit)
            scale = stages.get("scale", {})
            result = (result - _num(scale.get("offset", 0))) * _num(scale.get("divisor", 1))
            result = result / _num(scale.get("factor", 1))
            data = _encode(result, kind)
    except ArithmeticError:
        raise StageFailure("arithmetic") from None
    return _to_raw(data, addressing, spec, defaults)


def _encode(value: Decimal, kind: str) -> bytes:
    if kind in ("f32", "f64"):
        try:
            number = float(value)
            if not math.isfinite(number):
                raise StageFailure("out_of_range")
            return struct.pack(">f" if kind == "f32" else ">d", number)
        except (OverflowError, struct.error):
            raise StageFailure("out_of_range") from None
    try:
        number = int(value.quantize(_ONE, ROUND_HALF_EVEN))
    except InvalidOperation:
        raise StageFailure("out_of_range") from None
    if not int_in_range(number, kind):
        raise StageFailure("out_of_range")
    return number.to_bytes(2 * TYPE_WIDTH[kind], "big", signed=kind[0] == "s")


def _to_raw(
    data: bytes, addressing: str, spec: Mapping[str, Any], defaults: Mapping[str, str]
) -> Raw:
    if addressing == "offset":  # the value's bytes are one sequence
        return (
            data[::-1]
            if (spec.get("byte_order") or defaults.get("byte_order")) == "little"
            else data
        )
    words = [int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2)]
    if (spec.get("byte_order") or defaults.get("byte_order")) == "little":
        words = [((w & 0xFF) << 8) | (w >> 8) for w in words]
    if (spec.get("word_order") or defaults.get("word_order")) == "little":
        words.reverse()
    return tuple(words)
