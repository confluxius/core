"""Checksums and framing helpers shared by protocol and device plugins."""

from __future__ import annotations

from dataclasses import dataclass, field

from confluxius.plugin_api.communication import CommunicationError, Link

_HEX_DIGITS = frozenset(b"0123456789abcdefABCDEF")


def _reflect16(value: int) -> int:
    return int(f"{value:016b}"[::-1], 2)


def _reflected_entry(byte: int, reflected: int) -> int:
    crc = byte
    for _ in range(8):
        crc = (crc >> 1) ^ reflected if crc & 1 else crc >> 1
    return crc


def _forward_entry(byte: int, poly: int) -> int:
    crc = byte << 8
    for _ in range(8):
        crc = ((crc << 1) ^ poly) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _build_table(poly: int, reflect_in: bool) -> tuple[int, ...]:
    if reflect_in:
        reflected = _reflect16(poly)
        return tuple(_reflected_entry(byte, reflected) for byte in range(256))
    return tuple(_forward_entry(byte, poly) for byte in range(256))


@dataclass(frozen=True, slots=True)
class Crc16:
    """A table-driven 16-bit CRC described by the usual catalogue parameters."""

    poly: int
    init: int
    reflect_in: bool
    reflect_out: bool
    xor_out: int
    _table: tuple[int, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_table", _build_table(self.poly, self.reflect_in))

    def compute(self, data: bytes) -> int:
        table = self._table
        if self.reflect_in:
            crc = _reflect16(self.init)
            for byte in data:
                crc = (crc >> 8) ^ table[(crc ^ byte) & 0xFF]
        else:
            crc = self.init
            for byte in data:
                crc = ((crc << 8) & 0xFFFF) ^ table[(crc >> 8) ^ byte]
        if self.reflect_in != self.reflect_out:
            crc = _reflect16(crc)
        return crc ^ self.xor_out


CRC16_MODBUS = Crc16(0x8005, 0xFFFF, True, True, 0x0000)
CRC16_XMODEM = Crc16(0x1021, 0x0000, False, False, 0x0000)
CRC16_X25 = Crc16(0x1021, 0xFFFF, True, True, 0xFFFF)
CRC16_KERMIT = Crc16(0x1021, 0x0000, True, True, 0x0000)


def sum8(data: bytes) -> int:
    """The sum of all bytes modulo 256."""
    return sum(data) & 0xFF


def to_hex_text(data: bytes) -> bytes:
    """Upper-case hexadecimal ASCII text of the bytes."""
    return data.hex().upper().encode("ascii")


def from_hex_text(text: bytes | str) -> bytes:
    """Bytes from hexadecimal text; only [0-9A-Fa-f], even length, no white space."""
    raw = text.encode("ascii", "replace") if isinstance(text, str) else bytes(text)
    if len(raw) % 2 or not set(raw) <= _HEX_DIGITS:
        raise ValueError("not hexadecimal text")
    return bytes.fromhex(raw.decode("ascii"))


def from_bcd(data: bytes) -> int:
    """The number of packed binary coded decimal bytes, most significant first."""
    value = 0
    for byte in data:
        high, low = byte >> 4, byte & 0x0F
        if high > 9 or low > 9:
            raise ValueError("not a BCD digit")
        value = value * 100 + high * 10 + low
    return value


async def read_until(link: Link, terminator: bytes, *, limit: int) -> bytes:
    """Collect `link.receive_some()` chunks until the buffer contains `terminator`.

    `limit` bounds the bytes before the terminator (a part of exactly `limit` bytes is
    accepted), also when the terminator arrives in the same oversized chunk; such a
    part is `response_too_large`. Bytes after the terminator are a `frame_error`.
    An empty `terminator` is a `ValueError`. Timeouts of the link pass through."""
    if not terminator:
        raise ValueError("terminator must not be empty")
    buffer = b""
    while True:
        buffer += await link.receive_some()
        found = buffer.find(terminator)
        if found >= 0:
            if found > limit:
                raise CommunicationError("response_too_large")
            if found + len(terminator) != len(buffer):
                raise CommunicationError("frame_error")
            return buffer
        # A terminator may still start in the last len(terminator) - 1 bytes, so only
        # the bytes before that tail are known to belong to the part before it.
        if len(buffer) - (len(terminator) - 1) > limit:
            raise CommunicationError("response_too_large")
