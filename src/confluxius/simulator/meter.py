"""A meter that sends fixed telegrams at a fixed interval.

``MeterSender`` cycles through telegrams. ``rising_sml`` and ``rising_d0`` build a
telegram source from the frames of a capture file whose energy counters keep rising
when the file is cycled, so a monotonic check never sees a counter step back.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import threading
from collections.abc import Callable, Sequence
from decimal import Decimal

from confluxius.core.clock import Clock, SystemClock
from confluxius.core.transport import Transport
from confluxius.plugin_api import CRC16_X25

_ESC = b"\x1b\x1b\x1b\x1b"
_START = _ESC + b"\x01\x01\x01\x01"
_COUNTER = re.compile(rb"\x07\x01\x00[\x01\x02]\x08.\xff", re.DOTALL)


class MeterSender:
    """Sends ONE telegram per interval, cycling through the list; the first one at once.

    ``telegrams`` is a fixed list or a function from the running number of the telegram
    (0, 1, 2 ...) to its bytes. With ``chunk_bytes`` > 0 a telegram is written in pieces of
    that size, each followed by the wire time of its bytes (``byte_seconds``), like an
    optical head that hands over what it has just received."""

    def __init__(
        self,
        clock: Clock,
        telegrams: Sequence[bytes] | Callable[[int], bytes],
        interval: float,
        *,
        chunk_bytes: int = 0,
        byte_seconds: float = 0.0,
    ) -> None:
        self._clock = clock
        self._telegrams = telegrams
        self._interval = interval
        self._chunk = max(0, chunk_bytes)
        self._byte_seconds = byte_seconds

    async def _write(self, transport: Transport, telegram: bytes) -> None:
        if self._chunk <= 0:
            await transport.write(telegram)
            return
        for at in range(0, len(telegram), self._chunk):
            piece = telegram[at : at + self._chunk]
            await transport.write(piece)
            if at + self._chunk < len(telegram):  # the wire time of these bytes passes
                await self._clock.sleep(len(piece) * self._byte_seconds)

    def _telegram(self, index: int) -> bytes | None:
        if callable(self._telegrams):
            return self._telegrams(index)
        if not self._telegrams:
            return None
        return self._telegrams[index % len(self._telegrams)]

    async def run(self, transport: Transport) -> None:
        """Send until cancelled or the transport fails with OSError."""
        index = 0
        try:
            while True:
                telegram = self._telegram(index)
                if telegram is None:
                    return
                await self._write(transport, telegram)
                index += 1
                await self._clock.sleep(self._interval)
        except OSError:
            return


# --- SML -----------------------------------------------------------------------


def _crc(data: bytes) -> bytes:
    return CRC16_X25.compute(data).to_bytes(2, "little")


def _element_end(data: bytes, pos: int, depth: int = 0) -> int | None:
    """End of the TL-encoded element at ``pos`` (lists are walked), None if malformed."""
    if pos >= len(data) or depth > 8:
        return None
    first = data[pos]
    if first == 0x00:
        return pos + 1
    length = first & 0x0F
    tl = 1
    more = bool(first & 0x80)
    while more:
        if pos + tl >= len(data) or tl >= 4:
            return None
        length = (length << 4) | (data[pos + tl] & 0x0F)
        more = bool(data[pos + tl] & 0x80)
        tl += 1
    if (first >> 4) & 0x07 != 7:
        end = pos + length
        return end if length >= tl and end <= len(data) else None
    end = pos + tl
    for _ in range(length):
        end = _element_end(data, end, depth + 1)
        if end is None:
            return None
    return end


def _integer_at(payload: bytes, at: int) -> tuple[int, int, int] | None:
    """(start, end, value) of the integer after the five fields that follow an entry name."""
    start = at
    for _ in range(5):  # name, status, time, unit, scaler
        end = _element_end(payload, start)
        if end is None:
            return None
        start = end
    end = _element_end(payload, start)
    if end is None or end - start < 2 or end - start > 9:
        return None
    first = payload[start]
    kind = (first >> 4) & 0x07
    if kind not in (5, 6) or first & 0x80:
        return None
    return start, end, int.from_bytes(payload[start + 1 : end], "big", signed=kind == 5)


def _counter_spans(payload: bytes) -> dict[bytes, tuple[int, int, int, int]]:
    """OBIS bytes -> (start, end, value, size) of every 1.8.x/2.8.x integer in a payload."""
    spans: dict[bytes, tuple[int, int, int, int]] = {}
    for match in _COUNTER.finditer(payload):
        found = _integer_at(payload, match.start())
        if found is not None:
            start, end, value = found
            spans[match.group()[1:]] = (start, end, value, end - start - 1)
    return spans


def _fix_message_crcs(payload: bytearray) -> None:
    pos = 0
    while pos < len(payload):
        end = _element_end(bytes(payload), pos)
        if end is None:
            return
        # Message tail: 63 CRC CRC 00 (CRC field, end-of-message marker).
        if end - pos > 4 and payload[end - 4] == 0x63 and payload[end - 1] == 0x00:
            payload[end - 3 : end - 1] = _crc(bytes(payload[pos : end - 4]))
        pos = end


def _split_sml(data: bytes) -> list[bytes]:
    """The frames of a capture as they are on the wire, each from its start escape."""
    starts = [m.start() for m in re.finditer(re.escape(_START), data)]
    frames = []
    for begin, end in zip(starts, [*starts[1:], len(data)], strict=True):
        frame = data[begin:end]
        if len(frame) >= len(_START) + 8 and frame[-8:-3] == _ESC + b"\x1a":
            frames.append(frame)
    return frames


def _widened(value: int, size: int, signed: bool) -> tuple[int, bytes]:
    """Integer element bytes for ``value``: the same width if it fits, else the next of 1/2/4/8.

    Never negative for a signed field; clamped at the maximum of 8 bytes."""
    for width in sorted({size, *(w for w in (1, 2, 4, 8) if w > size)}):
        bits = 8 * width - (1 if signed else 0)
        if value < (1 << bits) or width == 8:
            value = min(value, (1 << bits) - 1)
            kind = 5 if signed else 6
            return width, bytes([(kind << 4) | (width + 1)]) + value.to_bytes(width, "big")
    raise AssertionError("unreachable")


def _sml_wire(frame: bytes, changes: dict[bytes, int]) -> bytes:
    """A wire frame with the given counters replaced (widened if needed), CRCs recomputed."""
    padding = frame[-3]
    payload = bytearray(frame[len(_START) : -8])
    head = bytearray(payload[: len(payload) - padding])
    spans = _counter_spans(bytes(head))
    # From the back, so that a wider element does not move the ones still to be written.
    for obis, (start, end, _, size) in sorted(spans.items(), key=lambda i: -i[1][0]):
        if obis in changes:
            signed = (head[start] >> 4) & 0x07 == 5
            head[start:end] = _widened(max(changes[obis], 0), size, signed)[1]
    _fix_message_crcs(head)
    padding = -len(head) % 4
    wire = _START + bytes(head) + bytes(padding) + _ESC + bytes([0x1A, padding])
    return wire + _crc(wire)


def rising_sml(data: bytes) -> Callable[[int], bytes]:
    """Telegram n of the cycled frames of ``data``; every 1.8.x/2.8.x counter keeps rising.

    Inside the file the counters rise as they do there; each further cycle adds the rise
    of the whole file plus one more step (at least one raw unit)."""
    frames = _split_sml(data)
    if not frames:
        raise ValueError("no SML frame")
    spans = [_counter_spans(frame[len(_START) : len(frame) - 8 - frame[-3]]) for frame in frames]
    periods: dict[bytes, int] = {}
    for obis in spans[0]:
        if all(obis in each for each in spans):
            first, last = spans[0][obis][2], spans[-1][obis][2]
            step = (last - first) // (len(frames) - 1) if len(frames) > 1 else 0
            periods[obis] = (last - first) + max(1, step)

    def telegram(index: int) -> bytes:
        cycle, which = divmod(index, len(frames))
        changes = {obis: spans[which][obis][2] + cycle * rise for obis, rise in periods.items()}
        return _sml_wire(frames[which], changes)

    return telegram


# --- D0 ------------------------------------------------------------------------

_D0_TELEGRAM = re.compile(rb"(?s)/.*?\n!\r?\n")
_D0_COUNTER = re.compile(rb"(?m)^((?:\d+-\d+:)?[12]\.8\.\d+(?:\*\d+)?)\((\d+(?:\.\d*)?)")


def _d0_texts(frame: bytes) -> dict[bytes, bytes]:
    return {m.group(1): m.group(2) for m in _D0_COUNTER.finditer(frame)}


def _d0_render(frame: bytes, values: dict[bytes, Decimal]) -> bytes:
    def replace(match: re.Match[bytes]) -> bytes:
        key, text = match.group(1), match.group(2)
        if key not in values:
            return match.group(0)
        decimals = len(text.partition(b".")[2])
        new = f"{values[key]:.{decimals}f}".encode().rjust(len(text), b"0")
        return match.group(0)[: match.start(2) - match.start(0)] + new

    return _D0_COUNTER.sub(replace, frame)


def rising_d0(data: bytes) -> Callable[[int], bytes]:
    """Telegram n of the cycled mode-D telegrams of ``data`` with rising 1.8.x/2.8.x counters."""
    frames = _D0_TELEGRAM.findall(data)
    if not frames:
        raise ValueError("no D0 telegram")
    texts = [_d0_texts(frame) for frame in frames]
    counters = [{k: Decimal(v.decode()) for k, v in each.items()} for each in texts]
    periods: dict[bytes, Decimal] = {}
    for key in counters[0]:
        if all(key in each for each in counters):
            first, last = counters[0][key], counters[-1][key]
            step = (last - first) / (len(frames) - 1) if len(frames) > 1 else Decimal(0)
            unit = Decimal(1).scaleb(-len(texts[0][key].partition(b".")[2]))
            periods[key] = (last - first) + max(unit, step)

    def telegram(index: int) -> bytes:
        cycle, which = divmod(index, len(frames))
        values = {key: counters[which][key] + cycle * rise for key, rise in periods.items()}
        return _d0_render(frames[which], values)

    return telegram


def rising_telegrams(data: bytes, fmt: str | None = None) -> Callable[[int], bytes]:
    """Choose SML or D0 (by ``fmt`` or by the content) and build the telegram source."""
    if fmt is None:
        fmt = "sml" if data.startswith(_START) else "d0"
    if fmt == "sml":
        return rising_sml(data)
    if fmt == "d0":
        return rising_d0(data)
    raise ValueError("format")


# --- pseudo terminals ----------------------------------------------------------


def serve_meter_ptys(
    sources: Sequence[Callable[[int], bytes]],
    interval: float,
    *,
    chunk_bytes: int = 0,
    byte_seconds: float = 0.0,
) -> tuple[list[str], threading.Event]:
    """One pseudo terminal per source (Linux); each sends its telegrams in a daemon thread.

    Returns the slave paths and an event that stops the threads. Nothing is ever read."""
    import tty  # POSIX only

    stop = threading.Event()
    paths: list[str] = []
    opened: list[tuple[int, int]] = []
    try:
        for _ in sources:
            master, slave = os.openpty()
            opened.append((master, slave))
            tty.setraw(slave)
            os.set_blocking(master, False)
            paths.append(os.ttyname(slave))
        for (master, slave), source in zip(opened, sources, strict=True):
            threading.Thread(
                target=_run_pty,
                args=(master, slave, source, interval, stop, chunk_bytes, byte_seconds),
                name="confluxius-simulator-meter",
                daemon=True,
            ).start()
    except BaseException:
        for fds in opened:
            for fd in fds:
                with contextlib.suppress(OSError):
                    os.close(fd)
        raise
    return paths, stop


def _run_pty(
    master: int,
    slave: int,
    source: Callable[[int], bytes],
    interval: float,
    stop: threading.Event,
    chunk_bytes: int = 0,
    byte_seconds: float = 0.0,
) -> None:
    try:
        asyncio.run(_send(master, source, interval, stop, chunk_bytes, byte_seconds))
    finally:
        os.close(master)
        os.close(slave)


class _MasterWriter:
    """Write side of a pseudo terminal master; frames are written whole or not at all."""

    def __init__(self, master: int, write: Callable[[int, memoryview], int] = os.write) -> None:
        self._master = master
        self._write = write

    async def write(self, data: bytes) -> None:
        view = memoryview(data)
        first = True
        while view:
            try:
                view = view[self._write(self._master, view) :]
            except BlockingIOError:
                if first:
                    return  # nobody reads: the whole telegram is lost, like on a real line
                await asyncio.sleep(0.001)  # finish the frame that is already begun
            first = False


async def _send(
    master: int,
    source: Callable[[int], bytes],
    interval: float,
    stop: threading.Event,
    chunk_bytes: int = 0,
    byte_seconds: float = 0.0,
) -> None:
    sender = MeterSender(
        SystemClock(), source, interval, chunk_bytes=chunk_bytes, byte_seconds=byte_seconds
    )
    task = asyncio.create_task(sender.run(_MasterWriter(master)))  # type: ignore[arg-type]
    try:
        while not stop.is_set() and not task.done():
            await asyncio.sleep(0.05)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
