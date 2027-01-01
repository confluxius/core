"""Transports: the byte links under communication sessions, and the factory that builds them
from a `resources` entry of the configuration."""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Mapping
from typing import Any

from confluxius.core.clock import Clock
from confluxius.core.endpoints import (
    default_port,
    fingerprint_bytes,
    is_serial_bus,
    is_unstable_serial_path,
)
from confluxius.core.health import BackoffPolicy
from confluxius.core.resources import ResourceKind, ResourceSpec
from confluxius.core.session import SessionLimits
from confluxius.core.transport import DatagramTransport, Transport, byte_seconds, frame_gap
from confluxius.plugin_api import Credentials, Secret
from confluxius.transports.bluetooth import BluetoothTransport
from confluxius.transports.multicast import MulticastTransport
from confluxius.transports.resolver import Resolver
from confluxius.transports.serial import SerialTransport
from confluxius.transports.tcp import TcpTransport

log = logging.getLogger(__name__)


def _port(entry: Mapping[str, Any]) -> int:
    return entry["port"] or default_port(entry["kind"], entry.get("tls", False))


def _bus_byte_seconds(entry: Mapping[str, Any]) -> float:
    """The wire time of one byte of the bus behind a tcp resource; 0 for any other link."""
    if not is_serial_bus(entry):
        return 0.0
    return byte_seconds(entry["baudrate"], entry["bytesize"], entry["parity"], entry["stopbits"])


def create_transports(
    entry: Mapping[str, Any], clock: Clock, resolver: Resolver
) -> list[Transport | DatagramTransport]:
    """Build the transports of a validated resource entry, one per connection (none is opened).

    The TLS context is built by the transport at its first open (decision D8), so a missing CA
    file fails the open of this resource and not the start of the platform."""
    if entry["kind"] in ("tcp", "http", "mqtt"):
        on_demand = entry["kind"] == "http"  # mqtt keeps its one link open (decision D13)
        fingerprint = entry.get("tls_fingerprint", "")
        return [
            TcpTransport(
                clock,
                entry["host"],
                _port(entry),
                resolver=resolver,
                tls=bool(entry.get("tls", False)),
                tls_ca_file=entry.get("tls_ca_file", ""),
                fingerprint=fingerprint_bytes(fingerprint) if fingerprint else None,
                on_demand=on_demand,
                byte_seconds=_bus_byte_seconds(entry),
            )
            for _ in range(entry.get("connections", 1))
        ]
    if entry["kind"] == "bluetooth":
        return [BluetoothTransport(entry["device"])]
    if entry["kind"] == "multicast":
        return [MulticastTransport(entry["group"], entry["port"], entry["interface"])]
    if is_unstable_serial_path(entry["device"]):
        # the path itself is a setting value and stays out of the log
        log.warning(
            "resource %s uses an unstable device path; prefer /dev/serial/by-id or by-path",
            entry["id"],
        )
    return [
        SerialTransport(
            entry["device"],
            baudrate=entry["baudrate"],
            bytesize=entry["bytesize"],
            parity=entry["parity"],
            stopbits=entry["stopbits"],
            hardware_id=entry["hardware_id"],
        )
    ]


def peer_of(entry: Mapping[str, Any]) -> str:
    """`host`, or `host:port` if the port is not the default of the scheme; IPv6 literals in
    brackets. Empty for serial resources."""
    if entry["kind"] not in ("tcp", "http", "mqtt"):
        return ""
    host = entry["host"]
    try:
        if isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address):
            host = f"[{host}]"
    except ValueError:
        pass
    port = _port(entry)
    if port == default_port(entry["kind"], entry.get("tls", False)):
        return host
    return f"{host}:{port}"


BROKER_RETRY_MAX = 60.0  # an exporter should not wait ten minutes for its broker
HTTP_RETRY_MAX = 30.0  # a failed try at a LAN device costs almost nothing
DEVICE_RETRY_MAX = 600.0
HTTP_REOPEN_MAX = 30.0  # the same for the pause between two reopen attempts
REOPEN_MAX = 300.0
# a device out of reach takes half a minute, and several may stand in the queue before the next
BLUETOOTH_QUEUE_SECONDS = 180.0
RESPONSE_SECONDS = 1.0
SERVER_RESPONSE_SECONDS = 5.0  # a web server or broker, maybe on the internet


def _retry_max(entry: Mapping[str, Any]) -> float:
    """The longest block of the device health: as set, else by kind (broker, LAN, bus)."""
    value = entry.get("device_retry_max_seconds")
    if value is not None:
        return value
    return {"mqtt": BROKER_RETRY_MAX, "http": HTTP_RETRY_MAX}.get(entry["kind"], DEVICE_RETRY_MAX)


def _response_timeout(entry: Mapping[str, Any]) -> float:
    """How long an answer may take: as set, else by kind (server, the rest)."""
    value = entry.get("response_timeout_seconds")
    if value is not None:
        return value
    return SERVER_RESPONSE_SECONDS if entry["kind"] in ("http", "mqtt") else RESPONSE_SECONDS


def _queue_timeout(entry: Mapping[str, Any]) -> float:
    """How long a request may wait for its turn."""
    value = entry["queue_timeout_seconds"]
    return max(value, BLUETOOTH_QUEUE_SECONDS) if entry["kind"] == "bluetooth" else value


def _reopen_max(entry: Mapping[str, Any]) -> float:
    """The longest pause between reopen attempts: as set, else by kind (LAN, the rest)."""
    value = entry.get("reopen_max_seconds")
    if value is not None:
        return value
    return HTTP_REOPEN_MAX if entry["kind"] == "http" else REOPEN_MAX


def resource_spec(entry: Mapping[str, Any]) -> ResourceSpec:
    """Limits and times of a validated resource entry; the frame gap follows decision D7."""
    kind = ResourceKind(entry["kind"])
    gap = entry["frame_gap_seconds"]
    if gap is None:
        if kind in (ResourceKind.TCP, ResourceKind.HTTP, ResourceKind.MQTT) and not is_serial_bus(
            entry
        ):
            gap = 0.0
        else:
            per_byte = byte_seconds(
                entry["baudrate"], entry["bytesize"], entry["parity"], entry["stopbits"]
            )
            gap = frame_gap(entry["baudrate"], per_byte)
    username = entry.get("username", "")
    if isinstance(username, Secret):
        username = username.reveal()  # protocols need the text, not the placeholder
    credentials = None
    if username:
        password = entry.get("password", "")
        credentials = Credentials(
            str(username), password if isinstance(password, Secret) else Secret(str(password))
        )
    return ResourceSpec(
        id=entry["id"],
        kind=kind,
        adapter=entry["adapter"],
        limits=SessionLimits(
            response_timeout=_response_timeout(entry),
            frame_gap=gap,
            max_requests=entry["max_requests"],
            contiguous_max_requests=entry["contiguous_max_requests"],
        ),
        queue_timeout=_queue_timeout(entry),
        backoff=BackoffPolicy(
            failures_before_block=entry["failures_before_block"],
            initial=entry["device_retry_initial_seconds"],
            maximum=_retry_max(entry),
        ),
        reopen_initial=entry["reopen_initial_seconds"],
        reopen_max=_reopen_max(entry),
        absence=entry["absence_seconds"],
        peer=peer_of(entry),
        credentials=credentials,
        client_id=entry.get("client_id", ""),
        keepalive=entry.get("keepalive_seconds", 60),
        status=(
            (entry["status_topic"], entry["status_online"], entry["status_offline"])
            if entry.get("status_topic")
            else None
        ),
    )
