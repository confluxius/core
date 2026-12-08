"""What a payload says, and when a value is passed on. No input or output and no clock: the
plugin brings the payloads and the time.

Payloads come from outside: nothing here may raise, take long or keep the payload."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

MAX_PAYLOAD = 64 * 1024
MAX_TEXT = 128  # the longest text a rule can compare
_MAX_EXPONENT = 30  # no measured value is beyond this, in either direction
_MAX_NUMBER = 64  # nor longer than this: a history must not fill with digits
_MIN_GAP = 1.0  # seconds between two publications of one value
# ASCII: only the digits 0 to 9, not those of other scripts
_MANTISSA = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)", re.ASCII)
_EXPONENT = re.compile(r"[+-]?\d+", re.ASCII)
_BROKEN = (ValueError, ArithmeticError, RecursionError)

Scalar = Decimal | str


@dataclass(frozen=True, slots=True)
class Definition:
    key: str
    name: str
    topic: str
    path: str
    type: str  # "number" or "text"
    unit: str
    timeout_minutes: int


def extract(payload: bytes, path: str, type: str) -> tuple[Scalar | None, str | None]:
    """The value of a payload, or None and the reason."""
    if len(payload) > MAX_PAYLOAD:
        return None, "too_large"
    try:
        text = payload.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None, "not_text"
    if path:
        found, reason = _field(text, path)
        if reason is not None:
            return None, reason
        if isinstance(found, list):
            return None, "not_a_number" if type == "number" else "field_missing"
        text = _as_text(found)
    if not _writable(text):
        return None, "not_text"
    if type == "text":
        return text[:MAX_TEXT], None
    number = _number(text)
    return (None, "not_a_number") if number is None else (number, None)


def _writable(text: str) -> bool:
    """JSON can spell half a character; neither the database nor the API can write it."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _field(text: str, path: str) -> tuple[object, str | None]:
    """The entry at `path` ("a.b") of a JSON object."""
    try:
        node = json.loads(text, parse_float=Decimal, parse_constant=str)
    except _BROKEN:
        return None, "not_json"
    for name in path.split("."):
        if not isinstance(node, dict) or name not in node:
            return None, "field_missing"
        node = node[name]
    if node is None or isinstance(node, dict):
        return None, "field_missing"
    return node, None


def _as_text(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def _spells_number(text: str) -> bool:
    mantissa, mark, exponent = text.replace("E", "e").partition("e")
    if _MANTISSA.fullmatch(mantissa) is None:
        return False
    return not mark or _EXPONENT.fullmatch(exponent) is not None


def _number(text: str) -> Decimal | None:
    if len(text) > _MAX_NUMBER or not _spells_number(text):
        return None
    try:
        number = Decimal(text)
    except _BROKEN:
        return None
    return number if abs(number.adjusted()) <= _MAX_EXPONENT else None


@dataclass(slots=True)
class _Entry:
    timeout: float  # seconds; 0: a value never runs out
    sent: Scalar | None = None
    sent_at: float | None = None  # None: nothing passed on since the last reset
    waiting: bool = False
    pending: Scalar | None = None
    runs_out: float | None = None


class ValueBook:
    """What was passed on for each value. Only changes go out, each value at most once a
    second (the last one wins), and a value with a timeout turns None without a message."""

    def __init__(self, definitions: Iterable[Definition]) -> None:
        self._entries = {d.key: _Entry(d.timeout_minutes * 60.0) for d in definitions}

    def offer(self, key: str, value: Scalar | None, now: float) -> bool:
        """A message said `value` (None: nothing usable); True: pass it on now."""
        entry = self._entries[key]
        if entry.timeout:
            entry.runs_out = now + entry.timeout
        entry.waiting = False
        if entry.sent_at is not None:
            if value == entry.sent:
                return False
            if now < entry.sent_at + _MIN_GAP:
                entry.waiting, entry.pending = True, value
                return False
        entry.sent, entry.sent_at = value, now
        return True

    def due(self, now: float) -> list[tuple[str, Scalar | None]]:
        """What has to be passed on by `now` without a new message."""
        out: list[tuple[str, Scalar | None]] = []
        for key, entry in self._entries.items():
            if entry.runs_out is not None and now >= entry.runs_out:
                entry.runs_out, entry.waiting = None, False
                if entry.sent is not None:
                    entry.sent, entry.sent_at = None, now
                    out.append((key, None))
            elif entry.waiting and now >= entry.sent_at + _MIN_GAP:
                entry.waiting = False
                entry.sent, entry.sent_at = entry.pending, now
                out.append((key, entry.sent))
        return out

    def next_deadline(self) -> float | None:
        times = [e.runs_out for e in self._entries.values() if e.runs_out is not None]
        times += [e.sent_at + _MIN_GAP for e in self._entries.values() if e.waiting]
        return min(times, default=None)

    def current(self, key: str) -> Scalar | None:
        return self._entries[key].sent

    def reset(self, held_from: float | None = None) -> None:
        """Forget everything. With `held_from` the unavailable counts as passed on then:
        the next value follows a second later."""
        for entry in self._entries.values():
            entry.sent = entry.runs_out = None
            entry.sent_at = held_from
            entry.waiting = False
