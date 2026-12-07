"""Topic and payload of one exported state."""

from __future__ import annotations

import json
from datetime import UTC
from decimal import Decimal
from typing import Literal

from confluxius.plugin_api import Quality, StateView, Value
from confluxius.plugin_api.export import export_number
from confluxius.plugin_api.export import json_value as _json_value


def topic_for(base_topic: str, entity_id: str) -> str:
    return f"{base_topic}/{entity_id}"


def payload_for(view: StateView, mode: Literal["value", "json"]) -> bytes | None:
    """The payload of a state; None if it is not sent. `value`: the plain value of a valid
    state; `json`: value, unit, quality and time of every state."""
    if mode == "value":
        if view.quality is not Quality.VALID or view.value is None:
            return None
        return _plain(view.value).encode("utf-8")
    data = {
        "value": _json_value(view.value),
        "unit": view.unit,
        "quality": str(view.quality),
        "measured_at": view.measured_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _plain(value: Value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format(export_number(value), "f")  # no exponent; only a computed value rounded
    return str(value)


def sendable(view: StateView, mode: Literal["value", "json"]) -> bool:
    """True if `payload_for` sends something for this state (decided without building it)."""
    return mode == "json" or (view.quality is Quality.VALID and view.value is not None)
