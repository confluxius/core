"""The last telegram of a meter as a feedback report may show it: every value by its code,
numbers as they were sent, no text but the firmware, and the telegram in the strict mask."""

from __future__ import annotations

from collections.abc import Container
from datetime import datetime
from typing import Any

from confluxius.integrations.meter.anonymize import (
    METER_NUMBERS,
    anonymize_d0_frame,
    anonymize_sml_frame,
    hides_all,
)
from confluxius.integrations.meter.catalog import (
    _FIRMWARE,
    _cde,
    build_profile,
    point_name,
)
from confluxius.integrations.meter.d0 import D0Error
from confluxius.integrations.meter.sml import SmlError
from confluxius.integrations.meter.telegram import ObisValue, Telegram


def _firmware_text(telegram: Telegram, value: str) -> str:
    if telegram.format != "sml":
        return value
    octets = bytes.fromhex(value)
    printable = all(32 <= byte < 127 for byte in octets)
    return octets.decode("ascii") if printable else value


def _value(telegram: Telegram, item: ObisValue, points: Container[str]) -> dict[str, Any]:
    raw: str | None = None
    if not isinstance(item.value, str):
        raw = str(int(item.value.scaleb(-item.scaler)))
    elif _cde(item.code) == _FIRMWARE:
        raw = _firmware_text(telegram, item.value)
    name = point_name(item.code)
    return {
        "code": item.code,
        "raw": raw,
        "scaler": item.scaler,
        "unit": item.unit,
        "point": name if name in points else None,
        "text": isinstance(item.value, str),
        "sent": item.sent or None,
    }


def _telegram_text(telegram_format: str, frame: bytes) -> str | None:
    """The whole telegram in the strict mask; None if it cannot be masked."""
    try:
        if telegram_format == "sml":
            wire = anonymize_sml_frame(frame, strict=True)
            return wire.hex() if hides_all(wire) else None
        return anonymize_d0_frame(frame, strict=True).decode("latin-1")
    except (SmlError, D0Error, ValueError, IndexError):
        return None


def message(
    frame: bytes, telegram: Telegram, received_at: datetime, *, dropped: int, failed: int
) -> dict[str, Any]:
    points = build_profile(telegram).points
    values = [
        _value(telegram, item, points)
        for item in telegram.values
        if not (_cde(item.code) or "").startswith(METER_NUMBERS)
    ]
    return {
        "format": telegram.format,
        "telegram": _telegram_text(telegram.format, frame),
        "telegram_encoding": "hex" if telegram.format == "sml" else "text",
        "size": len(frame),
        "values": values,
        "received_at": received_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dropped": dropped,
        "failed": failed,
    }
