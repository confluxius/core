"""Decoding of raw device data into a value, per addressing kind."""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from confluxius.core.processing.specs import BYTE_TYPES, TYPE_WIDTH
from confluxius.plugin_api.reading import Raw, StageFailure

_INT_BITS = {"u8": 8, "s8": 8, "u16": 16, "s16": 16, "u32": 32, "s32": 32, "u64": 64, "s64": 64}
_INT_TEXT = re.compile(r"[+-]?\d{1,20}", re.ASCII)
# linear: every digit run has exactly one way to be matched (no nested optional quantifiers)
_DECIMAL_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
_MAX_NUMBER_TEXT = 64  # characters; longer device text is no plausible number
MAX_SIGNIFICANT_DIGITS = 28  # of a number decoded from a JSON path
MAX_TEXT_CHARS = 256  # of a text decoded from a JSON path or a field, and of a postprocess text
# an exponent this large, with a mantissa of at most 64 characters, is far beyond the 28-digit bound
_HUGE_EXPONENT = 1000


def int_in_range(number: int, kind: str) -> bool:
    bits = _INT_BITS[kind]
    if kind[0] == "s":
        return -(1 << (bits - 1)) <= number < (1 << (bits - 1))
    return 0 <= number < (1 << bits)


def width(addressing: str, decode: Mapping[str, Any], address: Mapping[str, Any]) -> int:
    """Width of a point: registers for `register`, bytes for `offset`, else 1. A string has its
    own length over `register` and `offset`; elsewhere (`path`, `field`) it has no length."""
    kind = decode["type"]
    if kind == "string" and addressing in ("register", "offset"):
        return int(address["length"])
    if addressing == "register":
        return TYPE_WIDTH[kind]
    if addressing == "offset":
        return 1 if kind == "bool" or kind in BYTE_TYPES else 2 * TYPE_WIDTH[kind]
    return 1


def decode(
    raw: Raw, addressing: str, spec: Mapping[str, Any], defaults: Mapping[str, str]
) -> Decimal | bool | str:
    """Decode raw data; raises StageFailure("undecodable") if it does not fit the type."""
    kind = spec["type"]
    if addressing == "register":
        if not isinstance(raw, (tuple, list)) or not raw:
            raise StageFailure("undecodable")
        return _from_words(raw, kind, spec, defaults)
    if addressing == "offset":
        if not isinstance(raw, bytes):
            raise StageFailure("undecodable")
        return _from_bytes(raw, kind, spec, defaults)
    if addressing == "field":
        if not isinstance(raw, str):
            raise StageFailure("undecodable")
        return _from_text(raw.strip(), kind)
    if addressing == "path":
        return _from_scalar(raw, kind)
    raise StageFailure("undecodable")


def _order(spec: Mapping[str, Any], defaults: Mapping[str, str], key: str) -> str:
    return spec.get(key) or defaults.get(key) or "big"


def _to_bytes(words: Sequence[Any], spec: Mapping[str, Any], defaults: Mapping[str, str]) -> bytes:
    if any(isinstance(w, bool) or not isinstance(w, int) or not 0 <= w <= 0xFFFF for w in words):
        raise StageFailure("undecodable")
    ordered = list(words)
    if _order(spec, defaults, "word_order") == "little":
        ordered.reverse()
    byte_order = "little" if _order(spec, defaults, "byte_order") == "little" else "big"
    return b"".join(w.to_bytes(2, byte_order) for w in ordered)


def _from_words(
    words: Sequence[Any], kind: str, spec: Mapping[str, Any], defaults: Mapping[str, str]
) -> Decimal | bool | str:
    if kind == "bool":
        if len(words) != 1:
            raise StageFailure("undecodable")
        item = words[0]
        if isinstance(item, bool):
            return item
        if not isinstance(item, int) or not 0 <= item <= 0xFFFF:
            raise StageFailure("undecodable")
        if "bit" in spec:
            return bool((item >> spec["bit"]) & 1)
        return item != 0
    if kind == "string":  # profile defaults do not apply to text, only the point's own setting
        return _text(_to_bytes(words, spec, {}), spec)
    if kind in BYTE_TYPES or len(words) != TYPE_WIDTH[kind]:  # a byte is no register
        raise StageFailure("undecodable")
    return _from_data(_to_bytes(words, spec, defaults), kind)


def _from_bytes(
    raw: bytes, kind: str, spec: Mapping[str, Any], defaults: Mapping[str, str]
) -> Decimal | bool | str:
    """Decode the bytes of an `offset` address; the value's bytes are one sequence."""
    if kind == "string":  # bytes in text order
        return _text(raw, spec)
    if kind == "bool":
        if len(raw) != 1:
            raise StageFailure("undecodable")
        if "bit" in spec:
            if spec["bit"] > 7:
                raise StageFailure("undecodable")
            return bool((raw[0] >> spec["bit"]) & 1)
        return raw[0] != 0
    if len(raw) != (1 if kind in BYTE_TYPES else 2 * TYPE_WIDTH[kind]):
        raise StageFailure("undecodable")
    data = raw[::-1] if _order(spec, defaults, "byte_order") == "little" else raw
    return _from_data(data, kind)


def _from_data(data: bytes, kind: str) -> Decimal:
    """Decode big-endian bytes of a numeric type."""
    if kind in _INT_BITS:
        return Decimal(int.from_bytes(data, "big", signed=kind[0] == "s"))
    if kind == "f32":
        number = struct.unpack(">f", data)[0]
        if not math.isfinite(number):
            raise StageFailure("undecodable")
        return _bounded(Decimal(_shortest_f32(number, data)))
    number = struct.unpack(">d", data)[0]
    if not math.isfinite(number):
        raise StageFailure("undecodable")
    return _bounded(Decimal(repr(number)))


def _shortest_f32(number: float, data: bytes) -> str:
    """Shortest decimal text (1 to 9 significant digits) that packs to the same 4 bytes."""
    text = f"{number:.9g}"
    for digits in range(1, 10):
        candidate = f"{number:.{digits}g}"
        try:
            if struct.pack(">f", float(candidate)) == data:
                return candidate
        except OverflowError:
            continue
    return text


def _bounded(value: Decimal) -> Decimal:
    """Above 28 digits is a fault; below 1e-28 is a device's way to say zero."""
    if not value.is_finite():
        raise StageFailure("undecodable")
    if value == 0:
        return Decimal(0)
    if value.adjusted() > 28:
        raise StageFailure("undecodable")
    if value.adjusted() < -28:
        return Decimal(0)
    return value


def _significant_digits(value: Decimal) -> int:
    """Digits without trailing zeros, counted from the tuple: a context would round them away."""
    digits = list(value.as_tuple().digits)
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
    return len(digits)


def _text(data: bytes, spec: Mapping[str, Any]) -> str:
    try:
        return data.decode(spec.get("encoding", "ascii")).rstrip("\x00 ")
    except UnicodeDecodeError:
        raise StageFailure("undecodable") from None


def _checked_int(number: int, kind: str) -> Decimal:
    if not int_in_range(number, kind):
        raise StageFailure("undecodable")
    return Decimal(number)


def _from_text(text: str, kind: str) -> Decimal | bool | str:
    if kind == "string":
        return _scalar_text(text)  # the same bound as a text from a JSON path
    if kind == "bool":
        if text in ("0", "1"):
            return text == "1"
        raise StageFailure("undecodable")
    if len(text) > _MAX_NUMBER_TEXT:
        raise StageFailure("undecodable")
    if kind in _INT_BITS:
        if not _INT_TEXT.fullmatch(text):
            raise StageFailure("undecodable")
        return _checked_int(int(text), kind)
    if not _DECIMAL_TEXT.fullmatch(text):
        raise StageFailure("undecodable")
    mantissa, _, exponent = text.lower().partition("e")
    if exponent and abs(int(exponent)) > _HUGE_EXPONENT:
        # decided from the text: Decimal() itself refuses such exponents on 32-bit platforms
        if not mantissa.strip("+-0."):
            return Decimal(0)
        if exponent.startswith("-"):
            return Decimal(0)
        raise StageFailure("undecodable")
    return _bounded(Decimal(text))


def _scalar_text(raw: object) -> str:
    if not isinstance(raw, str):
        raise StageFailure("undecodable")
    text = raw.rstrip("\x00 ")
    if len(text) > MAX_TEXT_CHARS:
        raise StageFailure("undecodable")
    return text


def _scalar_bool(raw: object) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str) and raw.lower() in ("on", "off"):  # a switch reported as text
        return raw.lower() == "on"
    raise StageFailure("undecodable")


def _scalar_number(raw: object, kind: str) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, Decimal)):
        raise StageFailure("undecodable")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise StageFailure("undecodable")
        value = Decimal(repr(raw))
    else:
        value = Decimal(raw)
    if not value.is_finite() or _significant_digits(value) > MAX_SIGNIFICANT_DIGITS:
        raise StageFailure("undecodable")
    value = _bounded(value)
    if kind in _INT_BITS:
        if value != value.to_integral_value():
            raise StageFailure("undecodable")
        return _checked_int(int(value), kind)
    return value


def _from_scalar(raw: object, kind: str) -> Decimal | bool | str:
    if kind == "string":
        return _scalar_text(raw)
    if kind == "bool":
        return _scalar_bool(raw)
    return _scalar_number(raw, kind)
