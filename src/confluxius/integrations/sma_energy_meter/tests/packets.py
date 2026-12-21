"""Builder of synthetic Speedwire meter packets for the tests of this plugin."""

from __future__ import annotations

import struct
from collections.abc import Mapping

DEFAULT_FIRMWARE = b"\x02\x03\x04R"


def build_packet(
    serial: int,
    channels: Mapping[tuple[int, int], int],
    *,
    protocol: int = 0x6069,
    susy_id: int = 349,
    firmware: bytes = DEFAULT_FIRMWARE,
    ticker_ms: int = 3_451_005,
    channel: int = 0,
) -> bytes:
    """One packet; ``channels`` maps (measurement, type) to the raw integer (type 8: 8 bytes)."""
    body = struct.pack(">HHII", protocol, susy_id, serial, ticker_ms)
    for (measurement, kind), raw in channels.items():
        size = 8 if kind == 8 else 4
        body += bytes([channel, measurement, kind, 0]) + raw.to_bytes(size, "big")
    if firmware:
        body += bytes([144, 0, 0, 0]) + firmware
    return (
        b"SMA\x00"
        + struct.pack(">HHIH", 4, 0x02A0, 1, len(body))
        + struct.pack(">H", 0x0010)
        + body
        + bytes(4)
    )
