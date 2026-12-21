"""The last packet of a meter as a feedback report may show it: every value by its channel,
numbers as the meter sent them, the serial number only by its anonymized form, and the packet
with the serial number zeroed."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from confluxius.integrations.sma_energy_meter.anonymize import anonymize_packet, anonymize_serial
from confluxius.integrations.sma_energy_meter.catalog import channel_of
from confluxius.integrations.sma_energy_meter.protocol import Telegram


def _value(point: str, value: Decimal) -> dict[str, Any]:
    channel = channel_of(point)
    raw = int((value * channel.scale).to_integral_value())  # kWh are rounded: not cut off
    return {
        "code": point,
        "raw": str(raw),
        "scaler": 0,
        "unit": None,
        "point": point,
        "text": False,
        "sent": f"{format(value.normalize(), 'f')} {channel.unit}".strip(),
    }


def _text(code: str, raw: str) -> dict[str, Any]:
    return {
        "code": code,
        "raw": raw,
        "scaler": 0,
        "unit": None,
        "point": None,
        "text": True,
        "sent": None,
    }


def message(
    datagram: bytes, telegram: Telegram, received_at: datetime, *, failed: int
) -> dict[str, Any]:
    wire = anonymize_packet(datagram)
    values = [_value(point, value) for point, value in telegram.values.items()]
    values.append(_text("susy_id", str(telegram.susy_id)))
    if telegram.firmware:
        values.append(_text("firmware", telegram.firmware))
    return {
        "format": "speedwire",
        "telegram": None if wire is None else wire.hex(),
        "telegram_encoding": "hex",
        "size": len(datagram),
        "values": values,
        "received_at": received_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dropped": 0,  # foreign traffic is normal on this port and not counted
        "failed": failed,
        "serial": anonymize_serial(telegram.serial),
    }
