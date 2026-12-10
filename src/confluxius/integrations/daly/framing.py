"""Frames of the Daly UART protocol (document "Daly UART/485 Communications Protocol" V1.2).

Both directions are 13 bytes: the start `0xA5`, an address, the data ID, the length (always 8),
eight data bytes and a check byte, the low byte of the sum of all bytes before it. The upper
computer asks with the address `0x40` and eight bytes of nothing, the BMS answers with the
address `0x01` and the same data ID. One request asks one data ID."""

from __future__ import annotations

FRAME = 13
DATA = 8
START = 0xA5
HOST = 0x40  # the upper computer (the older version of the document names 0x80)
BMS = 0x01


class FrameError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def request(command: int) -> bytes:
    """The request for one data ID."""
    body = bytes((START, HOST, command, DATA)) + bytes(DATA)
    return body + bytes((checksum(body),))


def parse(frame: bytes, command: int) -> bytes:
    """The eight data bytes of one answer; raises FrameError with the reason."""
    if len(frame) != FRAME:
        raise FrameError("size")
    if frame[0] != START:
        raise FrameError("start")
    if frame[1] != BMS:
        raise FrameError("address")
    if frame[2] != command:
        raise FrameError("command")
    if frame[3] != DATA:
        raise FrameError("format")
    if checksum(frame[:-1]) != frame[-1]:
        raise FrameError("checksum")
    return frame[4:-1]
