"""D0 (IEC 62056-21 mode D) framing and telegram parsing.

Meters in mode D send a telegram by themselves: an ident line ``/XXXZ...``, data
lines ``C.D.E(value*unit)`` and a closing ``!`` line, optionally wrapped in
STX/ETX with a BCC byte. Everything is bounded: a line has at most 128 characters,
a telegram at most 8 KiB. Errors carry a code only, never text from the data.
"""

from __future__ import annotations

import re
from decimal import Decimal

from confluxius.integrations.meter.telegram import ObisValue, Telegram

MAX_TELEGRAM = 8192
MAX_LINE = 128
_MAX_DIGITS = 28
_MAX_NUMBER_TEXT = 64  # characters; longer device text is no plausible number

_STX = 0x02
_ETX = 0x03

# Same idea as the number rule of the core decoder, without an exponent (D0 has none).
_DECIMAL_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", re.ASCII)
_DATA_LINE = re.compile(
    r"(?:(\d{1,3})-(\d{1,3}):)?(\d{1,3})\.(\d{1,3})\.(\d{1,3})"
    r"(?:\*(\d{1,3}))?\(([^()]*)\)(?:\([^()]*\))*",
    re.ASCII,
)

# D0 unit -> (DLMS unit code, power of ten to the base unit)
_UNITS: dict[str, tuple[int, int]] = {
    "kWh": (30, 3),
    "Wh": (30, 0),
    "kW": (27, 3),
    "W": (27, 0),
    "V": (35, 0),
    "A": (33, 0),
    "Hz": (44, 0),
}


class D0Error(Exception):
    """Structural D0 error; ``code`` is one of a fixed set of short identifiers."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class D0Framer:
    """Cuts a byte stream into complete D0 telegrams (``/`` up to ``!`` CR LF).

    A telegram wrapped in STX/ETX is verified with its BCC; the returned frame
    never contains STX, ETX or the BCC byte. Scanning is incremental: every byte is
    examined a bounded number of times, however the stream is split.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped = 0
        self._prev_stx = False  # last discarded byte before a "/" was STX
        self._active = False  # buf starts with "/" and a scan is in progress
        self._pos = 0  # start of the first line not yet taken over
        self._out = bytearray()
        self._first = True
        self._bcc_from = -1  # index in buf where the BCC range starts, -1 = no STX
        self._closed = False  # "!" line seen, waiting for ETX and BCC

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        frames: list[bytes] = []
        while True:
            if not self._active:
                start = self._buf.find(b"/")
                if start < 0:
                    self._prev_stx = bool(self._buf) and self._buf[-1] == _STX
                    self._buf.clear()
                    return frames
                stx_before = self._buf[start - 1] == _STX if start > 0 else self._prev_stx
                del self._buf[:start]
                self._begin(stx_before)
            status = self._scan()
            if status == "more":
                return frames
            if status == "bad":
                self.dropped += 1
                self._active = False
                self._prev_stx = False
                del self._buf[:1]
                continue
            frames.append(bytes(self._out))
            del self._buf[: self._pos]
            self._active = False
            self._prev_stx = False

    def _begin(self, stx_before: bool) -> None:
        self._active = True
        self._pos = 0
        self._out = bytearray()
        self._first = True
        self._bcc_from = 0 if stx_before else -1
        self._closed = False

    def _take_line(self) -> str | None:
        """Consume the next line; "more" or "bad" when that is not possible, else None."""
        buf = self._buf
        nl = buf.find(b"\n", self._pos)
        if nl < 0:
            if len(buf) - self._pos > MAX_LINE + 2 or len(buf) > MAX_TELEGRAM:
                return "bad"
            return "more"
        if nl + 1 > MAX_TELEGRAM:
            return "bad"
        body = bytes(buf[self._pos : nl + 1])
        if body[:1] == bytes([_STX]):
            if self._bcc_from < 0:
                self._bcc_from = self._pos + 1
            body = body[1:]
        if not self._first and body[:1] == b"/":
            return "bad"  # a new telegram starts: this one was cut off
        if len(body.rstrip(b"\r\n")) > MAX_LINE:
            return "bad"
        self._out += body
        self._pos = nl + 1
        self._first = False
        self._closed = body.startswith(b"!")
        return None

    def _check_bcc(self) -> str:
        """After the last line: the block check character, when the telegram has one."""
        buf = self._buf
        if self._bcc_from < 0:
            return "ok"
        if self._pos + 2 > len(buf):
            return "more"
        if buf[self._pos] != _ETX:
            return "bad"
        bcc = 0
        for byte in buf[self._bcc_from : self._pos + 1]:
            bcc ^= byte
        if bcc != buf[self._pos + 1]:
            return "bad"
        self._pos += 2
        return "ok"

    def _scan(self) -> str:
        """Advance the scan; "more", "bad" or "ok" (``_pos`` is then the consumed length)."""
        while not self._closed:
            verdict = self._take_line()
            if verdict is not None:
                return verdict
        return self._check_bcc()


def _number(text: str) -> Decimal | None:
    if len(text) > _MAX_NUMBER_TEXT or not _DECIMAL_TEXT.fullmatch(text):
        return None
    return Decimal(text)


def _entry(match: re.Match[str]) -> ObisValue | None:
    a, b, c, d, e, f, raw = match.groups()
    code = f"{a or '1'}-{b or '0'}:{c}.{d}.{e}*{f or '255'}"
    text, _, unit_text = raw.partition("*")
    unit = _UNITS.get(unit_text)
    if unit is None:
        return ObisValue(code, text, None, 0)
    number = _number(text)
    if number is None:
        return None
    if len(number.as_tuple().digits) > _MAX_DIGITS:
        return None  # same 28-digit bound as the core; scaleb below is then exact
    value = number.scaleb(unit[1])
    exponent = value.as_tuple().exponent
    scaler = min(0, exponent) if isinstance(exponent, int) else 0
    return ObisValue(code, value, unit[0], scaler, sent=raw)


def _telegram_lines(frame: bytes) -> tuple[str, list[str]]:
    """The identification and the data lines of a frame; raises D0Error."""
    if len(frame) > MAX_TELEGRAM:
        raise D0Error("too_long")
    text = frame.decode("latin-1").replace("\x02", "").replace("\x03", "")
    lines = text.splitlines()
    if not lines or not lines[0].startswith("/"):
        raise D0Error("no_ident")
    ident = lines[0][1:]
    if not ident:
        raise D0Error("no_ident")
    if len(lines[0]) > MAX_LINE:
        raise D0Error("line_too_long")
    return ident, lines[1:]


def _read_values(lines: list[str]) -> tuple[list[ObisValue], dict[tuple[str, str, str], str]]:
    """The values of the data lines, and the text values by their OBIS group C.D.E."""
    values: list[ObisValue] = []
    ids: dict[tuple[str, str, str], str] = {}
    for line in lines:
        if len(line) > MAX_LINE:
            raise D0Error("line_too_long")
        match = _DATA_LINE.fullmatch(line)
        if match is None:
            continue
        entry = _entry(match)
        if entry is None:
            continue
        values.append(entry)
        key = (match.group(3), match.group(4), match.group(5))
        if isinstance(entry.value, str) and entry.value:
            ids.setdefault(key, entry.value)
    return values, ids


def parse_d0(frame: bytes) -> Telegram:
    """Parse one D0 telegram (as cut by ``D0Framer``) into a ``Telegram``."""
    ident, lines = _telegram_lines(frame)
    values, ids = _read_values(lines)
    # the meter number: 0.0.0, 96.1.0, 96.1.255 (0-0:96.1.255 is the usual DLMS spelling) or 0.0.9
    server_id = (
        ids.get(("0", "0", "0"))
        or ids.get(("96", "1", "0"))
        or ids.get(("96", "1", "255"))
        or ids.get(("0", "0", "9"))
    )
    return Telegram(
        format="d0",
        server_id=server_id or ident,
        ident=ident,
        values=tuple(values),
        real_id=bool(server_id),
    )
