"""Frames of the Schüco protocol.

Request: `#`, the address in two digits, the command character, CR (`#010\\r`).
Answer: an optional LF, `*`, address, command, the payload text, a space, the check byte P,
CR. P is the sum of all bytes from `*` up to and including the space before it, modulo 256,
sent as a raw byte; it may itself be CR or a space."""

from __future__ import annotations

MAX_FRAME = 256  # bytes of an answer, LF and CR included

_CR = 0x0D
_SPACE = 0x20
_STAR = 0x2A
_LF = 0x0A
_HEAD = 4  # "*", two address digits, command


class FrameError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def request(address: int, command: str) -> bytes:
    """The request for one command of one device; the caller checks both."""
    return f"#{address:02d}{command}\r".encode("ascii")


def checksum(data: bytes) -> int:
    return sum(data) % 256


def frame_end(buffer: bytes) -> int | None:
    """The length of the first complete answer in `buffer`, or None while more is needed.

    The first CR ends the answer, unless it is the check byte itself: then the space before
    it closes the payload and the sum up to there is 0x0D, and the answer ends one byte later.
    Both readings cannot hold at once (with P = 0x20 the longer body would sum to 0x40). If a
    garbled answer happens to fit the second reading, the request ends by its response
    timeout instead of a frame error."""
    cr = buffer.find(b"\r")
    if cr < 0:
        return None
    start = 1 if buffer[:1] == bytes((_LF,)) else 0  # where payload() expects the "*"
    if buffer[start : start + 1] != bytes((_STAR,)) or cr - start < 2:
        return cr + 1  # payload() names the error
    body = buffer[start : cr - 1]
    if body.endswith(b" ") and checksum(body) == buffer[cr - 1]:
        return cr + 1
    if buffer[cr - 1] == _SPACE and checksum(buffer[start:cr]) == _CR:
        return cr + 2 if len(buffer) > cr + 1 else None
    return cr + 1


def payload(frame: bytes, address: int, command: str) -> str:
    """The payload text of a complete answer; raises FrameError with the reason."""
    data = frame[1:] if frame[:1] == bytes((_LF,)) else frame
    if data[:1] != bytes((_STAR,)):
        raise FrameError("start")
    # head, space, check byte, CR
    if len(data) < _HEAD + 3 or data[-1] != _CR or data[-3] != _SPACE:
        raise FrameError("format")
    if data[1:3] != f"{address:02d}".encode("ascii"):
        raise FrameError("address")
    if data[3:4] != command.encode("ascii"):
        raise FrameError("command")
    body = data[:-2]
    if checksum(body) != data[-2]:
        raise FrameError("checksum")
    try:
        return body[_HEAD:-1].decode("ascii")
    except UnicodeDecodeError:
        raise FrameError("format") from None
