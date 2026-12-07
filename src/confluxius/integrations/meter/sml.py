"""SML transport framing (version 1) and SML_GetList.Res parsing.

Everything here is bounded: frames are at most 8 KiB, lists nest at most 8 deep,
integers have at most 8 bytes and scalers outside -28..28 skip their entry.
Errors carry a code only, never text taken from the parsed data.
"""

from __future__ import annotations

from decimal import Decimal

from confluxius.integrations.meter.telegram import ObisValue, Telegram
from confluxius.plugin_api import CRC16_X25

MAX_FRAME = 8192
MAX_WIRE = 2 * MAX_FRAME + 16  # hard cap for buffered transmitted bytes
MAX_DEPTH = 8
MAX_INT_BYTES = 8
MAX_SCALER = 28
MAX_SERVER_ID = 64  # bytes

_ESC = b"\x1b\x1b\x1b\x1b"
_START = _ESC + b"\x01\x01\x01\x01"
_END_TAG = 0x1A
_GET_LIST_RES = 0x0701


class SmlError(Exception):
    """Structural SML error; ``code`` is one of a fixed set of short identifiers."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _crc_ok(frame: bytes) -> bool:
    return CRC16_X25.compute(frame[:-2]).to_bytes(2, "little") == frame[-2:]


class SmlFramer:
    """Cuts a byte stream into complete, CRC-checked SML transport frames.

    Scanning is incremental: the scan position and the unescaped bytes so far are kept
    between feeds, so every byte is examined a bounded number of times, however small the
    chunks are."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped = 0
        self._active = False  # buf starts with the start sequence and a scan is in progress
        self._pos = len(_START)  # first byte of buf not yet taken over into _out
        self._out = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        frames: list[bytes] = []
        while True:
            if not self._active:
                start = self._buf.find(_START)
                if start < 0:
                    # Keep a possible partial start sequence at the tail, drop the rest.
                    del self._buf[: max(0, len(self._buf) - (len(_START) - 1))]
                    return frames
                del self._buf[:start]
                self._active = True
                self._pos = len(_START)
                self._out = bytearray(_START)
            status = self._scan()
            if status == "more":
                if len(self._buf) > MAX_WIRE:
                    self._drop()
                    continue
                return frames
            if status == "bad":
                self._drop()
                continue
            frames.append(bytes(self._out))
            del self._buf[: self._pos]
            self._active = False

    def _drop(self) -> None:
        self.dropped += 1
        self._active = False
        del self._buf[: len(_START)]

    def _scan(self) -> str:
        """Advance the scan of the frame at the buffer start.

        Returns "more" when data is missing, "bad" for a broken frame and "ok" for a good
        one (``_pos`` is then the number of transmitted bytes; ``_out`` the unescaped frame)."""
        buf = self._buf
        out = self._out
        i = self._pos
        while True:
            esc = buf.find(_ESC, i)
            if esc < 0:
                # take over everything but a possible partial escape at the tail
                safe = max(i, len(buf) - (len(_ESC) - 1))
                out += buf[i:safe]
                self._pos = safe
                return "bad" if len(out) > MAX_FRAME else "more"
            out += buf[i:esc]
            i = esc
            if len(out) > MAX_FRAME:
                return "bad"
            if i + 8 > len(buf):
                self._pos = i
                return "more"
            marker = buf[i + 4 : i + 8]
            if marker == _ESC:  # escaped escape sequence
                out += _ESC
                i += 8
            elif marker[0] == _END_TAG:
                out += buf[i : i + 8]
                i += 8
                break
            else:
                return "bad"
        return self._finish(i)

    def _finish(self, end: int) -> str:
        """A frame whose end tag was found: "ok" if it is not too long and its CRC is right."""
        if len(self._out) > MAX_FRAME:
            return "bad"
        # SML 1.04: the CRC covers the transmitted (escaped) bytes, start escape to NN.
        if _crc_ok(bytes(self._buf[:end])):
            self._pos = end
            return "ok"
        return "bad"


# --- parsing -----------------------------------------------------------------


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def at_end(self) -> bool:
        return self.pos >= len(self.data)

    def _header(self) -> tuple[int, int, int] | None:
        """The type and length of the next element and the bytes of its TL field; None for the
        end-of-message marker."""
        data = self.data
        if self.pos >= len(data):
            raise SmlError("truncated")
        first = data[self.pos]
        self.pos += 1
        if first == 0x00:
            return None  # end-of-message marker
        kind = (first >> 4) & 0x07
        length = first & 0x0F
        more = bool(first & 0x80)
        tl_bytes = 1
        while more:
            if self.pos >= len(data) or tl_bytes >= 4:
                raise SmlError("truncated")
            nxt = data[self.pos]
            self.pos += 1
            tl_bytes += 1
            length = (length << 4) | (nxt & 0x0F)
            more = bool(nxt & 0x80)
        return kind, length, tl_bytes

    def node(self, depth: int) -> object:
        """Parse one TL-encoded element. Octets -> bytes, ints -> int, lists -> list."""
        header = self._header()
        if header is None:
            return None  # end-of-message marker
        kind, length, tl_bytes = header
        data = self.data
        if kind == 7:
            if depth + 1 > MAX_DEPTH:
                raise SmlError("too_deep")
            if length > len(data) - self.pos:
                raise SmlError("truncated")
            return [self.node(depth + 1) for _ in range(length)]
        size = length - tl_bytes
        if size < 0 or size > len(data) - self.pos:
            raise SmlError("truncated")
        chunk = data[self.pos : self.pos + size]
        self.pos += size
        return _scalar(kind, chunk, size)


def _scalar(kind: int, chunk: bytes, size: int) -> object:
    """The value of an octet string, integer or boolean element."""
    if kind == 0:
        return bytes(chunk)
    if kind in (5, 6):
        if size > MAX_INT_BYTES:
            raise SmlError("integer_too_long")
        if size == 0:
            raise SmlError("malformed")
        return int.from_bytes(chunk, "big", signed=kind == 5)
    if kind == 4:
        if size != 1:
            raise SmlError("malformed")
        return chunk[0] != 0
    raise SmlError("malformed")


def _obis(name: object) -> str | None:
    if not isinstance(name, bytes) or len(name) != 6:
        return None
    a, b, c, d, e, f = name
    return f"{a}-{b}:{c}.{d}.{e}*{f}"


def _int_or(value: object, default: int | None) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _entry(item: object) -> ObisValue | None:
    if not isinstance(item, list) or len(item) < 6:
        return None
    code = _obis(item[0])
    value = item[5]
    if code is None or value is None or isinstance(value, list):
        return None
    unit = _int_or(item[3], None)
    scaler = _int_or(item[4], 0) or 0
    if not -MAX_SCALER <= scaler <= MAX_SCALER:
        return None
    if isinstance(value, bytes):
        return ObisValue(code, value.hex(), unit, scaler)
    return ObisValue(code, Decimal(int(value)).scaleb(scaler), unit, scaler)


def parse_sml(frame: bytes) -> Telegram:
    """Parse the SML_GetList.Res of an unescaped, CRC-checked frame."""
    if len(frame) > MAX_FRAME:
        raise SmlError("too_long")
    if len(frame) < len(_START) + 8 or not frame.startswith(_START):
        raise SmlError("truncated")
    if frame[-8:-3] != _ESC + bytes([_END_TAG]):
        raise SmlError("truncated")
    padding = frame[-3]
    payload = frame[len(_START) : -8]
    if padding > 3 or padding > len(payload):
        raise SmlError("malformed")
    reader = _Reader(payload[: len(payload) - padding])
    while not reader.at_end():
        message = reader.node(0)
        if not isinstance(message, list) or len(message) < 4:
            continue
        body = message[3]
        if not isinstance(body, list) or len(body) != 2 or body[0] != _GET_LIST_RES:
            continue
        telegram = _get_list(body[1])
        if telegram is not None:
            return telegram
    raise SmlError("no_get_list")


def _get_list(body: object) -> Telegram | None:
    if not isinstance(body, list) or len(body) < 5:
        return None
    server_id = body[1]
    val_list = body[4]
    if not isinstance(server_id, bytes) or not isinstance(val_list, list):
        return None
    if len(server_id) > MAX_SERVER_ID:
        raise SmlError("server_id_too_long")  # the id becomes a device key: keep it bounded
    values = tuple(v for v in (_entry(item) for item in val_list) if v is not None)
    return Telegram(format="sml", server_id=server_id.hex(), values=values)
