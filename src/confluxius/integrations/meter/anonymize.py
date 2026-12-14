"""Takes the meter numbers out of SML and D0 telegrams; lengths and checksums stay valid.

`strict` is for a report that leaves the home on its own word: besides the meter numbers it
takes every text of the telegram but the firmware."""

from __future__ import annotations

import re

from confluxius.integrations.meter.catalog import _FIRMWARE, _cde
from confluxius.integrations.meter.sml import SmlFramer, _obis, _Reader, parse_sml
from confluxius.integrations.meter.telegram import ObisValue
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

# strict D0: a data line (a code and groups in brackets), its groups, and what may stay as it is
_D0_DATA_LINE = re.compile(
    r"\x02?(?:(?:\d{1,3}-\d{1,3}:)?(?:[0-9A-Z]{1,3}\.){1,2}[0-9A-Z]{1,3}(?:\*\d{1,3})?)?"
    r"(?:\([^()\r\n]*\))+\r?",
    re.ASCII,
)
_D0_GROUP = re.compile(r"\(([^()\r\n]*)\)")
_D0_NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:\*[^)]*)?", re.ASCII)
_ENTRY_FIELDS = 6  # name, status, time, unit, scaler, value (and a signature after it)
# the fields of a message body that are ids or signatures, by the tag of the body: codepage,
# client and request file of an open, signature of a close, client and signature of a list
_HEADER_FIELDS = {0x0101: (0, 1, 2), 0x0201: (0,), 0x0701: (0, 5)}
_MESSAGE_FIELDS = 4  # transaction id, group, abort on error, body (and checksum, end)
METER_NUMBERS = ("0.0.", "96.1.")  # the codes under which a meter sends its own number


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


class _Located(bytes):
    """An octet string that knows where it lies in the payload."""

    at = 0


class _Locator(_Reader):
    def node(self, depth: int) -> object:
        value = super().node(depth)
        if not isinstance(value, bytes):
            return value
        located = _Located(value)
        located.at = self.pos - len(value)
        return located


def _hide(node: object, payload: bytearray) -> None:
    """Replace, in place, every octet string in `node`."""
    if isinstance(node, _Located) and node:
        payload[node.at : node.at + len(node)] = _hidden(bytes(node))
    elif isinstance(node, list):
        for child in node:
            _hide(child, payload)


def _hide_texts(node: object, payload: bytearray) -> None:
    """Replace the value and the signature of every list entry in `node`; the firmware stays.

    Looks into every list, also into one that reads like an entry itself: a client or a
    transaction id of six bytes is shaped like an OBIS code."""
    if not isinstance(node, list):
        return
    for child in node:
        _hide_texts(child, payload)
    if len(node) < _ENTRY_FIELDS:
        return
    name, *_ = node
    code = _obis(name)
    if code is None or _cde(code) == _FIRMWARE:
        return
    for value in node[_ENTRY_FIELDS - 1 :]:
        _hide(value, payload)


def _hide_header(message: object, payload: bytearray) -> None:
    """Replace the transaction id of a message and the ids and signatures of its body."""
    if not isinstance(message, list) or len(message) < _MESSAGE_FIELDS:
        return
    _hide(message[0], payload)
    body = message[3]
    if not isinstance(body, list) or len(body) != 2:
        return
    tag, content = body
    if isinstance(tag, int) and isinstance(content, list):
        for at in _HEADER_FIELDS.get(tag, ()):
            if at < len(content):
                _hide(content[at], payload)


def _without_texts(payload: bytearray) -> None:
    reader = _Locator(bytes(payload))
    while not reader.at_end():
        message = reader.node(0)
        _hide_header(message, payload)
        _hide_texts(message, payload)


def anonymize_sml_frame(frame: bytes, keep: bool = False, *, strict: bool = False) -> bytes:
    """Rebuild one unescaped frame; returns the escaped bytes ready for the wire.

    Every occurrence of the server id is replaced, length-preserving, by `0a 01 'XXX' 00 ...`,
    and so is every other value of an identification entry; the manufacturer flag in the value of 96.50.1*1 becomes `XXX`. With `keep` nothing is
    replaced but the checksums are still recomputed. `strict` also replaces every other octet
    string of a list entry, except the firmware."""
    padding = frame[-3]
    payload = bytearray(frame[len(SML_START) : -8])
    if not keep:
        payload = _without_identities(frame, payload)
    if strict:
        _without_texts(payload)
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


def _says_nothing(entry: ObisValue) -> bool:
    code = _cde(entry.code) or ""
    if code == _FIRMWARE:
        return True
    if isinstance(entry.value, str):
        octets = bytes.fromhex(entry.value)
        return not octets or _hidden(octets) == octets
    return not code.startswith(METER_NUMBERS) or entry.value == 0


def hides_all(wire: bytes) -> bool:
    """Whether a strictly masked SML telegram, read back, holds no readable text but the
    firmware and no meter number sent as a number."""
    frames = SmlFramer().feed(wire)
    return len(frames) == 1 and all(map(_says_nothing, parse_sml(frames[0]).values))


def _masked(value: str) -> str:
    return "".join("0" if c.isdigit() else "X" if c.isalpha() else c for c in value)


def _masked_group(match: re.Match[str]) -> str:
    value = match.group(1)
    return match.group(0) if _D0_NUMBER.fullmatch(value) else f"({_masked(value)})"


def _strict_line(line: str) -> str:
    """A data line with every value masked that is no number; the firmware line stays. The end
    of the telegram stays too; anything else is masked as a whole."""
    if line.startswith("!") or not line.strip("\x02\x03\r "):
        return line
    if not _D0_DATA_LINE.fullmatch(line):
        return _masked(line)
    code, bracket, rest = line.partition("(")
    if _cde(code.strip("\x02")) == _FIRMWARE:
        return line
    return code + _D0_GROUP.sub(_masked_group, bracket + rest)


def anonymize_d0_frame(frame: bytes, *, strict: bool = False) -> bytes:
    """The telegram with every meter number masked, wherever it occurs; same length. `strict`
    also masks every value that is no number, except the firmware."""
    text = frame.decode("latin-1")
    found = [(match.start(1), match.group(1)) for match in _D0_ID.finditer(text)]
    for at, value in found:
        text = text[:at] + _masked(value) + text[at + len(value) :]
    for _, value in found:
        if len(value) >= _MIN_REPEATED:
            text = text.replace(value, _masked(value))
    ident, newline, rest = text.partition("\n")
    ident = _D0_LONG_NUMBER.sub(lambda match: _masked(match.group(0)), ident)
    if strict:
        rest = "\n".join(_strict_line(line) for line in rest.split("\n"))
    return (ident + newline + rest).encode("latin-1")
