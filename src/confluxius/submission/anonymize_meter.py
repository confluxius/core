"""Takes the meter numbers out of SML and D0 telegrams; lengths and checksums stay valid."""

from __future__ import annotations

import re

from confluxius.integrations.meter.sml import _Reader, parse_sml
from confluxius.plugin_api import CRC16_X25

_ESC = b"\x1b\x1b\x1b\x1b"
SML_START = _ESC + b"\x01\x01\x01\x01"
_FLAG_OBIS = bytes([1, 0, 96, 50, 1, 1])
_FLAG_WINDOW = 24
# entries that identify the meter, like the D0 lines below
_SML_ID = re.compile(r"\d+-\d+:(?:0\.0\.\d+|96\.1\.\d+)\*\d+")
_MIN_ID = 4  # shorter bytes would be found everywhere

# a data line that identifies the meter: 0.0.x, 96.1.x and its letter form C.1.x
_D0_ID = re.compile(
    r"(?m)^\x02?(?:\d+-\d+:)?(?:0\.0\.\d+|96\.1\.\d+|C\.1\.\d+)(?:\*\d+)?\(([^)*\r\n]*)"
)
_D0_LONG_NUMBER = re.compile(r"\d{8,}", re.ASCII)
_MIN_REPEATED = 3  # a shorter value would be found everywhere


def _crc(data: bytes) -> bytes:
    return CRC16_X25.compute(data).to_bytes(2, "little")


def _replacement_id(server_id: bytes) -> bytes:
    head = b"\x0a\x01XXX"
    return (head + bytes(len(server_id)))[: len(server_id)]


def _fix_message_crcs(payload: bytearray) -> None:
    reader = _Reader(bytes(payload))
    while not reader.at_end():
        start = reader.pos
        reader.node(0)
        end = reader.pos
        # Message tail: 63 CRC CRC 00 (CRC field, end-of-message marker).
        if end - start > 4 and payload[end - 4] == 0x63 and payload[end - 1] == 0x00:
            payload[end - 3 : end - 1] = _crc(bytes(payload[start : end - 4]))


def _hidden(number: bytes) -> bytes:
    """A number of the same length that says nothing: text keeps its shape."""
    if all(32 <= byte < 127 for byte in number):
        return _masked(number.decode("ascii")).encode("ascii")
    return _replacement_id(number)


def _without_identities(frame: bytes, payload: bytearray) -> bytearray:
    """The payload of `frame` with server id, manufacturer flag and meter numbers replaced."""
    telegram = parse_sml(frame)
    server_id = bytes.fromhex(telegram.server_id)
    flag = server_id[2:5]
    at = payload.find(_FLAG_OBIS)
    if at >= 0 and flag:
        lo = at + len(_FLAG_OBIS)
        window = bytes(payload[lo : lo + _FLAG_WINDOW])
        hit = window.find(flag)
        if hit >= 0:
            payload[lo + hit : lo + hit + len(flag)] = b"X" * len(flag)
    if server_id:
        payload = bytearray(bytes(payload).replace(server_id, _replacement_id(server_id)))
    for entry in telegram.values:
        if isinstance(entry.value, str) and _SML_ID.fullmatch(entry.code):
            number = bytes.fromhex(entry.value)
            if len(number) >= _MIN_ID and number != server_id:
                payload = bytearray(bytes(payload).replace(number, _hidden(number)))
    return payload


def anonymize_sml_frame(frame: bytes, keep: bool = False) -> bytes:
    """Rebuild one unescaped frame; returns the escaped bytes ready for the wire.

    Every occurrence of the server id is replaced, length-preserving, by `0a 01 'XXX' 00 ...`,
    and so is every other value of an identification entry; the manufacturer flag in the value of 96.50.1*1 becomes `XXX`. With `keep` nothing is
    replaced but the checksums are still recomputed."""
    padding = frame[-3]
    payload = bytearray(frame[len(SML_START) : -8])
    if not keep:
        payload = _without_identities(frame, payload)
    body = bytes(payload)
    if padding:
        head, tail = body[: len(body) - padding], body[len(body) - padding :]
    else:
        head, tail = body, b""
    fixed = bytearray(head)
    _fix_message_crcs(fixed)
    inner = (bytes(fixed) + tail).replace(_ESC, _ESC + _ESC)
    wire = SML_START + inner + _ESC + bytes([0x1A, padding])
    return wire + _crc(wire)


def _masked(value: str) -> str:
    return "".join("0" if c.isdigit() else "X" if c.isalpha() else c for c in value)


def anonymize_d0_frame(frame: bytes) -> bytes:
    """The telegram with every meter number masked, wherever it occurs; same length."""
    text = frame.decode("latin-1")
    found = [(match.start(1), match.group(1)) for match in _D0_ID.finditer(text)]
    for at, value in found:
        text = text[:at] + _masked(value) + text[at + len(value) :]
    for _, value in found:
        if len(value) >= _MIN_REPEATED:
            text = text.replace(value, _masked(value))
    ident, newline, rest = text.partition("\n")
    ident = _D0_LONG_NUMBER.sub(lambda match: _masked(match.group(0)), ident)
    return (ident + newline + rest).encode("latin-1")
