"""Frames of the Voltronic PI30 protocol, queries only.

Request: the command (`Q` and up to 15 capitals or digits), the CRC-16, CR.
Answer: `(`, the payload text, the CRC-16, CR. The CRC is CRC-16/XMODEM (polynomial 0x1021,
start 0, high byte first) over everything before it; a CRC byte that equals 0x28, 0x0D, 0x0A
or 0x00 is sent one higher, so that it never looks like a bracket or a line end."""

from __future__ import annotations

import re

MAX_FRAME = 512  # bytes of an answer, CR included

_CR = 0x0D
QUERY = re.compile(r"Q[0-9A-Z]{1,15}")
_ESCAPED = frozenset((0x28, 0x0D, 0x0A, 0x00))
_NAK = b"(NAK"


class FrameError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def crc(data: bytes) -> bytes:
    """CRC-16/XMODEM of `data`, two bytes, high byte first, with the escaped bytes moved."""
    value = 0
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x1021) & 0xFFFF if value & 0x8000 else (value << 1) & 0xFFFF
    return bytes(b + 1 if b in _ESCAPED else b for b in divmod(value, 256))


def request(command: str) -> bytes:
    """The request for one query command; anything else is refused."""
    if not QUERY.fullmatch(command):
        raise ValueError("command_invalid")
    data = command.encode("ascii")
    return data + crc(data) + b"\r"


def frame_end(buffer: bytes) -> int | None:
    """The length up to and including the first CR, or None while more is needed."""
    cr = buffer.find(b"\r")
    return None if cr < 0 else cr + 1


def payload(frame: bytes) -> str | None:
    """The text of a complete answer without bracket, CRC and CR; None for `(NAK`.

    Raises FrameError with the reason start, format or checksum."""
    if frame[:1] != b"(" or frame[-1:] != bytes((_CR,)):
        raise FrameError("start")
    body = frame[:-1]
    if body == _NAK:
        return None
    if len(body) < 3:
        raise FrameError("format")
    data, check = body[:-2], body[-2:]
    if crc(data) != check:
        raise FrameError("checksum")
    if data == _NAK:
        return None
    try:
        return data[1:].decode("ascii")
    except UnicodeDecodeError:
        raise FrameError("format") from None
