"""Discovery descriptions and state payloads for Home Assistant (MQTT discovery)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from confluxius.plugin_api import EntityInfo, Quality, StateView
from confluxius.plugin_api.export import json_value

_NOT_SAFE = re.compile(r"[^a-zA-Z0-9]+")
_TEXT_LIMIT = 255  # the longest state Home Assistant accepts

_DEVICE_CLASS = {
    "power": "power",
    "energy": "energy",
    "voltage": "voltage",
    "current": "current",
    "frequency": "frequency",
    "temperature": "temperature",
    "battery_level": "battery",
    "power_factor": "power_factor",
}
# measurements without a class of their own in the catalog: the unit alone says what they are
_OTHER_BY_UNIT = {"VA": "apparent_power", "var": "reactive_power"}
# the units Home Assistant accepts per device class (of those the catalog can produce); a unit
# outside the set drops the device class, else Home Assistant refuses the whole description
_UNITS: dict[str, frozenset[str | None]] = {
    "power": frozenset({"W", "kW"}),
    "energy": frozenset({"Wh", "kWh"}),
    "voltage": frozenset({"V"}),
    "current": frozenset({"A"}),
    "frequency": frozenset({"Hz"}),
    "temperature": frozenset({"°C"}),
    "battery": frozenset({"%"}),
    "power_factor": frozenset({None, "%"}),
}
_STATE_CLASS = {
    "measurement": "measurement",
    "total_increasing": "total_increasing",
    "total_resetting": "total_increasing",
}
_NUMERIC = frozenset({"sensor", "number"})

OFFLINE = b'{"value":null,"available":"offline"}'


def _dumps(data: object) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def ident(uid: str) -> str:
    """A stable, distinct id of `[a-zA-Z0-9_-]` for an internal id: a readable slug and the
    start of its SHA-1."""
    slug = _NOT_SAFE.sub("_", uid).strip("_")[:40]
    digest = hashlib.sha1(uid.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    return f"{slug}_{digest}" if slug else digest


@dataclass(frozen=True, slots=True)
class Topics:
    discovery_prefix: str
    base_topic: str
    node_id: str

    def config(self, object_id: str) -> str:
        return f"{self.discovery_prefix}/sensor/{self.node_id}/{object_id}/config"

    def state(self, object_id: str) -> str:
        return f"{self.base_topic}/{self.node_id}/{object_id}"

    @property
    def config_filter(self) -> str:
        return f"{self.discovery_prefix}/sensor/{self.node_id}/+/config"

    def object_of(self, topic: str) -> str | None:
        """The object id of one of this node's description topics, else None."""
        prefix = f"{self.discovery_prefix}/sensor/{self.node_id}/"
        if not topic.startswith(prefix) or not topic.endswith("/config"):
            return None
        object_id = topic[len(prefix) : -len("/config")]
        return object_id if object_id and "/" not in object_id else None


def described(info: EntityInfo) -> bool:
    """Buttons have no state and get no description."""
    return info.entity_type != "button"


def classes(info: EntityInfo) -> dict[str, str]:
    """`device_class`, `state_class` and `unit_of_measurement`, where they apply."""
    if info.entity_type not in _NUMERIC:
        return {}
    result: dict[str, str] = {}
    device_class = _DEVICE_CLASS.get(info.measurement_class)
    if device_class is not None and info.unit not in _UNITS[device_class]:
        device_class = None
    if info.measurement_class == "other" and info.value_behavior == "measurement":
        device_class = _OTHER_BY_UNIT.get(info.unit or "")
    if device_class is not None:
        result["device_class"] = device_class
    state_class = _STATE_CLASS.get(info.value_behavior)
    if info.measurement_class == "other" and info.unit is None:
        state_class = None  # possibly a bool or text value, which a state class makes unavailable
    if state_class is not None and not (device_class == "energy" and state_class == "measurement"):
        result["state_class"] = state_class  # Home Assistant refuses energy as measurement
    if info.unit is not None:
        result["unit_of_measurement"] = info.unit
    return result


def config_payload(
    info: EntityInfo, topics: Topics, *, node_id: str, status: tuple[str, str, str], version: str
) -> bytes:
    object_id = ident(info.entity_uid)
    state_topic = topics.state(object_id)
    status_topic, online, offline = status
    device: dict[str, object] = {
        "identifiers": [f"{node_id}_{ident(info.device.uid)}"],
        "name": info.device.name,
    }
    for key, value in (
        ("manufacturer", info.device.manufacturer),
        ("model", info.device.model),
        ("sw_version", info.device.firmware),
    ):
        if value:
            device[key] = value
    data: dict[str, object] = {
        "name": info.name,
        "unique_id": f"{node_id}_{object_id}",
        "state_topic": state_topic,
        "value_template": "{{ value_json.value }}",
        "availability": [
            {"topic": status_topic, "payload_available": online, "payload_not_available": offline},
            {"topic": state_topic, "value_template": "{{ value_json.available }}"},
        ],
        "availability_mode": "all",
        "device": device,
        "origin": {"name": "confluxius", "sw": version} if version else {"name": "confluxius"},
        **classes(info),
    }
    return _dumps(data)


def state_payload(view: StateView, entity_type: str) -> bytes:
    """The value with its availability; a value that is not valid is sent as unavailable."""
    if view.quality is not Quality.VALID or view.value is None:
        return OFFLINE
    value = view.value
    shown: object
    if isinstance(value, bool) and entity_type == "switch":
        shown = "on" if value else "off"
    elif isinstance(value, bool):
        shown = value
    elif isinstance(value, str):
        shown = value[:_TEXT_LIMIT]
    else:
        shown = json_value(value)
    return _dumps({"value": shown, "available": "online"})
