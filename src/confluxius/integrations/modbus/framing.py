"""Modbus framing as pure functions: CRC, RTU and MBAP frames, request and response PDUs."""

from __future__ import annotations

import struct
from collections.abc import Sequence

from confluxius.plugin_api import CRC16_MODBUS

MAX_READ_REGISTERS = 125
MAX_READ_BITS = 2000
MAX_WRITE_REGISTERS = 123
MAX_WRITE_BITS = 1968

_MAX_ADDRESS = 0xFFFF
_COUNT_RANGE_MESSAGE = "count out of range"
_MAX_MBAP_REMAINING = 254  # unit identifier plus the longest PDU (253 bytes)


class FrameError(ValueError):
    """A received frame is unusable; `reason` is crc, unit, function, length or protocol."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def crc16(data: bytes) -> bytes:
    """Modbus CRC-16 as two bytes, low byte first."""
    return CRC16_MODBUS.compute(data).to_bytes(2, "little")


def rtu_frame(unit: int, pdu: bytes) -> bytes:
    body = bytes((unit,)) + pdu
    return body + crc16(body)


def rtu_pdu(frame: bytes, unit: int) -> bytes:
    """The PDU of a complete RTU frame; checks the CRC first, then the unit."""
    if len(frame) < 4:
        raise FrameError("length")
    if crc16(frame[:-2]) != frame[-2:]:
        raise FrameError("crc")
    if frame[0] != unit:
        raise FrameError("unit")
    return frame[1:-2]


def mbap_frame(transaction: int, unit: int, pdu: bytes) -> bytes:
    return struct.pack(">HHHB", transaction, 0, len(pdu) + 1, unit) + pdu


def mbap_header(header: bytes) -> tuple[int, int, int]:
    """Parse the 7 header bytes: (transaction, remaining, unit).

    `remaining` is the protocol's length field, which counts the unit byte already in the
    header, so the PDU that follows has `remaining - 1` bytes."""
    if len(header) != 7:
        raise FrameError("length")
    transaction, protocol, remaining, unit = struct.unpack(">HHHB", header)
    if protocol != 0:
        raise FrameError("protocol")
    if not 2 <= remaining <= _MAX_MBAP_REMAINING:
        raise FrameError("length")
    return transaction, remaining, unit


def _check_address(address: int) -> None:
    if not isinstance(address, int) or not 0 <= address <= _MAX_ADDRESS:
        raise ValueError("address out of range")


def _check_word(value: int) -> None:
    if not isinstance(value, int) or not 0 <= value <= 0xFFFF:
        raise ValueError("value out of range")


def read_request(function: int, address: int, count: int) -> bytes:
    if function in (1, 2):
        limit = MAX_READ_BITS
    elif function in (3, 4):
        limit = MAX_READ_REGISTERS
    else:
        raise ValueError("not a read function")
    _check_address(address)
    if not isinstance(count, int) or not 1 <= count <= limit or address + count > _MAX_ADDRESS + 1:
        raise ValueError(_COUNT_RANGE_MESSAGE)
    return struct.pack(">BHH", function, address, count)


def write_coil_request(address: int, value: bool) -> bytes:
    _check_address(address)
    return struct.pack(">BHH", 5, address, 0xFF00 if value else 0)


def write_register_request(address: int, value: int) -> bytes:
    _check_address(address)
    _check_word(value)
    return struct.pack(">BHH", 6, address, value)


def write_coils_request(address: int, values: Sequence[bool]) -> bytes:
    _check_address(address)
    count = len(values)
    if not 1 <= count <= MAX_WRITE_BITS or address + count > _MAX_ADDRESS + 1:
        raise ValueError(_COUNT_RANGE_MESSAGE)
    packed = bytearray((count + 7) // 8)
    for index, value in enumerate(values):
        if value:
            packed[index // 8] |= 1 << (index % 8)
    return struct.pack(">BHHB", 15, address, count, len(packed)) + bytes(packed)


def write_registers_request(address: int, values: Sequence[int]) -> bytes:
    _check_address(address)
    count = len(values)
    if not 1 <= count <= MAX_WRITE_REGISTERS or address + count > _MAX_ADDRESS + 1:
        raise ValueError(_COUNT_RANGE_MESSAGE)
    for value in values:
        _check_word(value)
    return struct.pack(">BHHB", 16, address, count, 2 * count) + struct.pack(f">{count}H", *values)


def _data(pdu: bytes, functions: tuple[int, ...], size: int) -> bytes:
    if len(pdu) < 2 or pdu[0] not in functions:
        raise FrameError("function")
    if pdu[1] != size or len(pdu) != 2 + size:
        raise FrameError("length")
    return pdu[2:]


def registers(pdu: bytes, count: int) -> tuple[int, ...]:
    data = _data(pdu, (3, 4), 2 * count)
    return struct.unpack(f">{count}H", data)


def bits(pdu: bytes, count: int) -> tuple[bool, ...]:
    data = _data(pdu, (1, 2), (count + 7) // 8)
    return tuple(bool(data[index // 8] >> (index % 8) & 1) for index in range(count))


def exception_code(pdu: bytes) -> int | None:
    """The exception code of an exception response, None for a normal response."""
    if not pdu:
        raise FrameError("length")
    if not pdu[0] & 0x80:
        return None
    if len(pdu) != 2:
        raise FrameError("length")
    return pdu[1]
