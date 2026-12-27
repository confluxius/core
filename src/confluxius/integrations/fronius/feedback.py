"""The last answers of a plant as a feedback report may show them: which values were read, and
the answers themselves. No I/O.

Only what is known to be technical leaves the home (`_NUMBERS`, `_TEXTS`). Everything else, such
as serial numbers, names and places, and also a field nobody knows yet, stays by its name only."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from confluxius.integrations.fronius.answers import SITE_FIELDS, BadAnswer, body_data, parse_flow

MAX_TEXT = 20_000  # characters of one answer in the report
_MAX_DEPTH = 10
_MAX_WORD = 40
_NUMBERS = frozenset(
    [
        "Code",
        "ErrorCode",
        "StatusCode",
        "DT",
        "CID",
        "PVPower",
        "Show",
        "SOC",
        "P",
        "P_PV",
        "P_Grid",
        "P_Load",
        "P_Akku",
        "E_Total",
        "E_Day",
        "E_Year",
        "rel_SelfConsumption",
        "rel_Autonomy",
    ]
)
_TEXTS = frozenset(
    ["Mode", "Battery_Mode", "Meter_Location", "InverterState", "SWVersion", "HWVersion"]
)
_KEY = re.compile(r"[A-Za-z][A-Za-z_]{0,39}|\d{1,3}", re.ASCII)  # no room for a serial number
_WATT, _WATT_HOUR = 27, 30  # the unit codes of the report


@dataclass(frozen=True, slots=True)
class Answer:
    """What came back for one request."""

    received_at: datetime
    status: int | None = None  # None: there was no answer
    size: int = 0
    document: object = None  # the JSON; None: the answer was none
    error: str = ""  # why there was no answer


def _leaf(key: str, value: object) -> object:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value if key in _NUMBERS else "<number>"
    text = str(value)
    known = key in _TEXTS and len(text) <= _MAX_WORD and text.isprintable()
    return text if known else "<text>"


def masked(value: object, key: str = "", depth: int = 0) -> object:
    """`value` with the content of every field that is not known to be technical taken out."""
    if not isinstance(value, Mapping | list):
        return _leaf(key, value)
    if depth >= _MAX_DEPTH:
        return "<deeper>"
    if isinstance(value, list):
        return [masked(entry, key, depth + 1) for entry in value]
    return {
        (name if _KEY.fullmatch(name) else "<key>"): masked(entry, name, depth + 1)
        for name, entry in value.items()
    }


def _answer_text(path: str, answer: Answer) -> str:
    if answer.status is None:
        return f"{path} · {answer.error}"
    head = f"{path} · HTTP {answer.status} · {answer.size} Byte"
    if answer.document is None:
        return f"{head}\n<no json>"
    text = json.dumps(masked(answer.document), indent=1, ensure_ascii=False)
    return f"{head}\n{text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + ' …'}"


def _value(code: str, raw: str, *, sent: str | None = None, unit: int | None = None) -> dict:
    return {
        "code": code,
        "raw": raw,
        "scaler": 0,
        "unit": unit,
        "point": None,
        "text": sent is None,
        "sent": sent,
    }


def _unit(point: str) -> int | None:
    if point.endswith("_power"):
        return _WATT
    return _WATT_HOUR if point.startswith("energy_") else None


def _flow_values(document: object) -> list[dict[str, Any]]:
    """The values of a power flow as they were understood, each with the field it came from."""
    try:
        flow = parse_flow(document)
    except BadAnswer:
        return []
    site = body_data(document)["Site"]
    found = [
        _value(
            point,
            _digits(value),
            sent=f"{SITE_FIELDS[point][0]} {json.dumps(site[SITE_FIELDS[point][0]])}",
            unit=_unit(point),
        )
        for point, value in flow.site.items()
        if value is not None
    ]
    found += [
        _value(f"inverter_{number}_soc", _digits(value), sent=f"SOC {_digits(value)}")
        for number, value in flow.soc.items()
    ]
    return found


def _digits(value: Decimal) -> str:
    return format(value, "f")


def message(
    answers: Mapping[str, Answer], known: Mapping[str, Any], *, failed: int
) -> dict[str, Any] | None:
    """The report on the last answer to each request; `known` is what `describe()` tells. None
    before the first answer."""
    if not answers:
        return None
    flow = next(iter(answers.values()))  # the power flow is always asked first
    values = _flow_values(flow.document)
    values += [
        _value(name, str(known[name]))
        for name in ("model", "firmware", "last_error")
        if known.get(name)
    ]
    return {
        "format": "solar_api",
        "telegram": "\n\n".join(_answer_text(*item) for item in answers.items()),
        "telegram_encoding": "text",
        "size": sum(answer.size for answer in answers.values()),
        "values": values,
        "received_at": max(a.received_at for a in answers.values()).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dropped": 0,
        "failed": failed,
    }
