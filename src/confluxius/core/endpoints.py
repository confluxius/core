"""Identity keys of communication endpoints.

Two resources that map to the same key would open the same physical endpoint.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_UNSTABLE_SERIAL = re.compile(r"/dev/tty(USB|ACM)\d+")


def serial_key(device: str) -> str:
    """Return the key of a serial device: its path, exactly as Linux tells paths apart."""
    return "serial:" + device


def tcp_key(host: str, port: int) -> str:
    return f"tcp:{host.lower()}:{port}"


def multicast_key(group: str, port: int, interface: str) -> str:
    return f"multicast:{group}:{port}:{interface.lower()}"


BLUETOOTH_ADDRESS = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}")


def bluetooth_key(device: str) -> str:
    return "bluetooth:" + device


def default_port(kind: str, tls: bool) -> int:
    """Return the port of a network resource that names none."""
    if kind == "tcp":
        return 502
    if kind == "http":
        return 443 if tls else 80
    if kind == "mqtt":
        return 8883 if tls else 1883
    raise ValueError(f"resource kind {kind!r} has no port")


def fingerprint_bytes(text: str) -> bytes:
    """Return the 32 bytes of a SHA-256 fingerprint written as hex, with or without colons."""
    return bytes.fromhex(text.replace(":", ""))


def hardware_key(hardware_id: str) -> str:
    return "hwid:" + hardware_id.lower()


def is_unstable_serial_path(device: str) -> bool:
    """Return whether the path is a numbered USB serial node that may change on replug."""
    return _UNSTABLE_SERIAL.fullmatch(device) is not None


def is_serial_bus(entry: Mapping[str, Any]) -> bool:
    """A tcp resource is a serial bus behind a network adapter if `serial_bus` says so, or, when
    it is not set, if the adapter is modbus_rtu (RTU frames run over the connection)."""
    if entry["kind"] != "tcp":
        return False
    serial_bus = entry.get("serial_bus")
    return serial_bus is True or (serial_bus is None and entry["adapter"] == "modbus_rtu")


_LINE_SETTINGS = ("baudrate", "bytesize", "parity", "stopbits")
_BUS_ADDRESS = re.compile(r"\d{1,3}", re.ASCII)


def link_facts(entry: Mapping[str, Any], address: object) -> dict[str, Any]:
    """How a device is reached over the resource `entry`, for a report that leaves the home: the
    protocol, the settings of a serial line or the port, and the address on the bus. Never what
    names a place or a device: no host, no device path, and an address only as a short number."""
    facts: dict[str, Any] = {"adapter": entry.get("adapter") or ""}
    kind = entry["kind"]
    if kind in ("serial", "serial_stream"):
        facts |= {key: entry[key] for key in _LINE_SETTINGS if entry.get(key) is not None}
    elif kind in ("tcp", "http"):
        facts["port"] = entry.get("port") or default_port(kind, bool(entry.get("tls")))
    text = "" if address is None else str(address)
    if _BUS_ADDRESS.fullmatch(text):
        facts["address"] = text
    return facts
