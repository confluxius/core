"""Primitive encodings of MQTT 3.1.1: remaining length and length-prefixed strings."""

from confluxius.plugin_api import CommunicationError

MAX_REMAINING_LENGTH = 268_435_455


def encode_length(n: int) -> bytes:
    """The variable-length "remaining length" field (spec 2.2.3)."""
    if not 0 <= n <= MAX_REMAINING_LENGTH:
        raise ValueError("length out of range")
    out = bytearray()
    while True:
        digit, n = n % 128, n // 128
        out.append(digit | 0x80 if n else digit)
        if not n:
            return bytes(out)


def decode_length(data: bytes, start: int) -> tuple[int, int] | None:
    """Value and byte count of the remaining length at `start`; None while it is incomplete,
    `frame_error` if it would take a fifth byte."""
    value = 0
    for index in range(4):
        position = start + index
        if position >= len(data):
            return None
        byte = data[position]
        value += (byte & 0x7F) << (7 * index)
        if not byte & 0x80:
            return value, index + 1
    raise CommunicationError("frame_error")


def encode_string(text: str) -> bytes:
    """A UTF-8 string with its two-byte length (spec 1.5.3)."""
    raw = text.encode("utf-8")
    if len(raw) > 0xFFFF:
        raise ValueError("string too long")
    return len(raw).to_bytes(2, "big") + raw
