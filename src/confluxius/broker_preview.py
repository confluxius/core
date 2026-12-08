"""What the setup of a device shows of the messages it heard: each topic with its text, and
the fields of a JSON object to take a value from.

The paths and values are written so that the device reads exactly them (a test holds the two
together). Payloads come from outside: nothing here may raise or take long."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from decimal import Decimal

_MAX_TEXT = 128
_MAX_FIELDS = 50
_MAX_DEPTH = 6
_MAX_NUMBER = 64
# ASCII: only the digits 0 to 9, not those of other scripts
_MANTISSA = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)", re.ASCII)
_EXPONENT = re.compile(r"[+-]?\d+", re.ASCII)
_BROKEN = (ValueError, ArithmeticError, RecursionError)


def preview(messages: Mapping[str, tuple[bytes | None, bool]]) -> list[dict[str, object]]:
    return [_row(topic, *messages[topic]) for topic in sorted(messages)]


def _row(topic: str, payload: bytes | None, retained: bool) -> dict[str, object]:
    row: dict[str, object] = {
        "topic": topic,
        "retained": retained,
        "text": None,
        "type": None,  # of the whole payload; None: it is no value of its own
        "fields": [],
    }
    try:
        text = None if payload is None else payload.decode("utf-8").strip()
    except UnicodeDecodeError:
        return row
    if text is None:
        return row
    row["text"] = text[:_MAX_TEXT]
    if text.startswith(("{", "[")):
        row["fields"] = _fields(text)
    else:
        row["type"] = _type(text)
    return row


def _fields(text: str) -> list[dict[str, str]]:
    try:
        node = json.loads(text, parse_float=Decimal, parse_constant=str)
    except _BROKEN:
        return []
    found: list[dict[str, str]] = []
    for path, value in _leaves(node, "", 1):
        found.append(_field(path, value))
        if len(found) == _MAX_FIELDS:
            break
    return found


def _leaves(node: object, prefix: str, depth: int) -> Iterator[tuple[str, object]]:
    if not isinstance(node, dict) or depth > _MAX_DEPTH:
        return
    for name, value in node.items():
        if not name or "." in name or not _writable(name):  # a path could not name it
            continue
        path = f"{prefix}{name}"
        if isinstance(value, dict):
            yield from _leaves(value, f"{path}.", depth + 1)
        elif value is not None and not isinstance(value, list) and _writable(str(value)):
            yield path, value


def _field(path: str, value: object) -> dict[str, str]:
    if isinstance(value, bool):
        return {"path": path, "value": "true" if value else "false", "type": "text"}
    text = str(value).strip()
    kind = _type(text)
    shown = str(Decimal(text)) if kind == "number" else text[:_MAX_TEXT]
    return {"path": path, "value": shown, "type": kind}


def _writable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _spells_number(text: str) -> bool:
    mantissa, mark, exponent = text.replace("E", "e").partition("e")
    if _MANTISSA.fullmatch(mantissa) is None:
        return False
    return not mark or _EXPONENT.fullmatch(exponent) is not None


def _type(text: str) -> str:
    if len(text) > _MAX_NUMBER or not _spells_number(text):
        return "text"
    try:
        return "number" if abs(Decimal(text).adjusted()) <= 30 else "text"
    except _BROKEN:
        return "text"
