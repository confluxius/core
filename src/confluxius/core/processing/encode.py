"""Encoding of a setpoint into register words: the exact inverse of decode and scale, or nothing."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from confluxius.core.processing.decode import decode, int_in_range
from confluxius.core.processing.specs import BYTE_TYPES, TYPE_WIDTH
from confluxius.core.processing.stages import _num, _to_raw, apply_invalid, apply_scale
from confluxius.plugin_api.formula import arithmetic
from confluxius.plugin_api.reading import StageFailure

# the only stages that may be present for writing: each is the identity or has an exact inverse
WRITABLE_STAGES = frozenset({"decode", "invalid", "scale", "plausible"})


class NotRepresentable(ValueError):
    """The value has no exact representation in the point's register(s); it is never rounded."""


def encode(
    value: Decimal,
    stages: Mapping[str, Any],
    addressing: str,
    defaults: Mapping[str, str],
) -> tuple[int, ...] | bool:
    """Register words, or a single bit as a bool, that decode back to `value`."""
    spec = stages["decode"]
    kind = spec["type"]
    if any(stages.get(name) for name in stages if name not in WRITABLE_STAGES):
        raise NotRepresentable  # any other stage has no exact inverse (or none that is built)
    if kind == "bool":
        return _flag(value, spec, stages)
    if addressing != "register" or kind in ("string", "f32", "f64", *BYTE_TYPES):
        raise NotRepresentable
    words = _words(_raw_integer(value, stages.get("scale", {}), kind), kind, spec, defaults)
    _verify(value, words, stages, spec, defaults)
    return words


def representable(
    value: Decimal,
    stages: Mapping[str, Any],
    addressing: str,
    defaults: Mapping[str, str],
) -> bool:
    try:
        encode(value, stages, addressing, defaults)
    except NotRepresentable:
        return False
    return True


def _flag(value: Decimal, spec: Mapping[str, Any], stages: Mapping[str, Any]) -> bool:
    """A single bit: 1 or 0. A bit inside a word is refused, a write would clear its neighbours."""
    if "bit" in spec or value not in (0, 1):
        raise NotRepresentable
    flag = bool(value)
    _not_invalid(flag, stages)
    return flag


def _not_invalid(decoded: Decimal | bool | str, stages: Mapping[str, Any]) -> None:
    """A raw value the read side would mark as invalid cannot be a setpoint."""
    try:
        apply_invalid(decoded, stages.get("invalid", ()))
    except StageFailure:
        raise NotRepresentable from None


def _raw_integer(value: Decimal, scale: Mapping[str, Any], kind: str) -> int:
    """(value - offset) * divisor / factor, which must be a whole number that fits the type."""
    if not value.is_finite():
        raise NotRepresentable
    try:
        with arithmetic():
            result = (value - _num(scale.get("offset", 0))) * _num(scale.get("divisor", 1))
            result = result / _num(scale.get("factor", 1))
    except ArithmeticError:
        raise NotRepresentable from None
    if result != result.to_integral_value():
        raise NotRepresentable
    number = int(result)
    if not int_in_range(number, kind):
        raise NotRepresentable
    return number


def _words(
    number: int, kind: str, spec: Mapping[str, Any], defaults: Mapping[str, str]
) -> tuple[int, ...]:
    data = number.to_bytes(2 * TYPE_WIDTH[kind], "big", signed=kind[0] == "s")
    return tuple(_to_raw(data, "register", spec, defaults))  # type: ignore[arg-type]


def _verify(
    value: Decimal,
    words: tuple[int, ...],
    stages: Mapping[str, Any],
    spec: Mapping[str, Any],
    defaults: Mapping[str, str],
) -> None:
    """Counter-check: reading the words back through decode and scale must give `value`."""
    try:
        back = decode(words, "register", spec, defaults)
        _not_invalid(back, stages)
        if isinstance(back, Decimal) and "scale" in stages:
            back = apply_scale(back, stages["scale"])
    except StageFailure:
        raise NotRepresentable from None
    if isinstance(back, bool):
        back = Decimal(int(back))
    if back != value:
        raise NotRepresentable
