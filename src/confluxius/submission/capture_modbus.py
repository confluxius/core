"""Reads the registers the user names, and on request the SunSpec models. Only functions 3
and 4, slowly, and given up when the device stops answering."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass

from confluxius.core.clock import Clock
from confluxius.integrations.modbus.client import ModbusClient
from confluxius.plugin_api import CommunicationError, Link
from confluxius.submission.anonymize_data import Span, anonymize_registers, sunspec_models
from confluxius.submission.format import MAX_REGISTERS
from confluxius.submission.link import CaptureError

BLOCK = 125
PAUSE_SECONDS = 0.2
MAX_TIMEOUTS = 3
PIECES = (8, 4, 2)  # a rejected block is read again in pieces of these lengths
# extra requests for the pieces: a device that rejects all of 2000 registers would need 1766 in
# all, this keeps such a capture well within the three minutes a capture may take
MAX_SPLITS = 500

SUNSPEC_BASES = (40000, 50000, 0)
# what the search for SunSpec needs at the least: the marker, a model head and model 1
SUNSPEC_LEAST = 70
_MARKER = (0x5375, 0x6E53)  # "SunS"
_END_MODEL = 0xFFFF
_TABLES = ("holding", "input")
_NO_TARGET = (0x0A, 0x0B)  # a gateway that cannot reach the unit
_VENDOR_MODELS = 64000  # from here on a maker puts in what it likes
_REGISTER_SPACE = 65536


def parse_span(text: str) -> Span:
    """`holding:START:COUNT` or `input:START:COUNT`; ValueError otherwise."""
    table, start_text, count_text = text.split(":")
    start, count = int(start_text), int(count_text)
    if table not in _TABLES or start < 0 or count < 1 or start + count > _REGISTER_SPACE:
        raise ValueError(f"not a register range: {text}")
    return Span(table, start, count)


class _Reading:
    """The requests of one capture: the pause between them, and what the device answered."""

    def __init__(self, link: Link, *, tcp: bool, clock: Clock) -> None:
        self._link = link
        self._client = ModbusClient(link, tcp=tcp)
        self._clock = clock
        self._asked = False
        self.silent = 0  # requests in a row without an answer
        self.answered = False
        self.unreachable = True  # until anything but a failed connection happens

    async def read(self, table: str, start: int, count: int) -> tuple[int, ...]:
        if self._asked:
            await self._clock.sleep(PAUSE_SECONDS)
        self._asked = True
        action = (
            self._client.read_holding_registers
            if table == "holding"
            else self._client.read_input_registers
        )
        try:
            registers = await action(start, count)
        except CommunicationError as error:
            if error.code == "device_exception" and error.params.get("exception") in _NO_TARGET:
                # the gateway answers for a unit that does not: as good as silence
                self.silent, self.unreachable = self.silent + 1, False
                raise CommunicationError("response_timeout") from None
            if error.code == "device_exception":
                self._heard()
            else:
                self._link.reset()
                self.silent += 1
                self.unreachable = self.unreachable and error.code == "resource_unavailable"
            raise
        self._heard()
        return registers

    def _heard(self) -> None:
        self.silent, self.answered, self.unreachable = 0, True, False


def _block(table: str, start: int, count: int, registers: Sequence[int]) -> dict:
    return {"table": table, "start": start, "count": count, "registers": list(registers)}


async def _ranges(reading: _Reading, ranges: Sequence[Span]) -> list[dict]:
    waiting = deque(
        (span.table, start, min(BLOCK, span.start + span.count - start))
        for span in ranges
        for start in range(span.start, span.start + span.count, BLOCK)
    )
    blocks: list[dict] = []
    splits = MAX_SPLITS
    while waiting and reading.silent < MAX_TIMEOUTS:
        table, start, count = waiting.popleft()
        try:
            blocks.append(_block(table, start, count, await reading.read(table, start, count)))
        except CommunicationError as error:
            pieces = _pieces(table, start, count) if error.code == "device_exception" else []
            if pieces and len(pieces) <= splits:
                splits -= len(pieces)
                waiting.extendleft(reversed(pieces))
                continue
            blocks.append(_failed(table, start, count, error.code, error.params.get("exception")))
    blocks += [_failed(table, start, count, "not_read") for table, start, count in waiting]
    return _joined(blocks)


def _pieces(table: str, start: int, count: int) -> list[tuple[str, int, int]]:
    """A rejected block read again in smaller pieces, so that a gap costs no register beside
    it; nothing for a block that is as small as it gets."""
    size = next((size for size in PIECES if size < count), None)
    if size is None:
        return []
    return [(table, at, min(size, start + count - at)) for at in range(start, start + count, size)]


def _failed(table: str, start: int, count: int, error: str, exception: object = None) -> dict:
    return {"table": table, "start": start, "count": count, "error": error, "exception": exception}


def _joined(blocks: list[dict]) -> list[dict]:
    """Neighbouring blocks that failed alike become one: a gap is one line, and so is what was
    not read when the device fell silent."""
    joined: list[dict] = []
    for block in blocks:
        last = joined[-1] if joined else None
        alike = last is not None and "registers" not in last and "registers" not in block
        alike = alike and all(last[key] == block[key] for key in ("table", "error", "exception"))
        if alike and last["start"] + last["count"] == block["start"]:
            last["count"] += block["count"]
        else:
            joined.append(block)
    return joined


async def _models(reading: _Reading, base: int, budget: int, blocks: list[dict]) -> None:
    """The models behind the marker at `base`, appended to `blocks` as they are read."""
    at = base + len(_MARKER)
    while budget >= 2 and at + 2 <= _REGISTER_SPACE:
        header = await reading.read("holding", at, 2)
        blocks.append(_block("holding", at, 2, header))
        budget -= 2
        model, length = header
        at += 2
        if model == _END_MODEL or length > budget or at + length > _REGISTER_SPACE:
            return
        for start in range(at, at + length, BLOCK):
            count = min(BLOCK, at + length - start)
            blocks.append(
                _block("holding", start, count, await reading.read("holding", start, count))
            )
        budget -= length
        at += length


async def _sunspec(reading: _Reading, budget: int) -> tuple[int | None, list[dict], str]:
    """The base of the SunSpec map, its blocks and how the search ended: `found`, `not_found`,
    `no_room` (the typed ranges used up the registers of the capture) or `stopped` (the device
    fell silent). A time-out ends the search: a device that stays silent for an address it does
    not know shall not be asked again and again."""
    blocks: list[dict] = []
    for base in SUNSPEC_BASES:
        if reading.silent >= MAX_TIMEOUTS:
            return None, blocks, "stopped"
        if budget < len(_MARKER):
            return None, blocks, "no_room"
        try:
            budget -= len(_MARKER)  # every look counts against the limit of the capture
            marker = await reading.read("holding", base, len(_MARKER))
        except CommunicationError as error:
            if error.code == "device_exception":
                continue
            return None, blocks, "stopped"
        if marker != _MARKER:
            continue
        blocks.append(_block("holding", base, len(_MARKER), marker))
        try:
            await _models(reading, base, budget, blocks)
        except CommunicationError:
            pass  # what was read up to here stays
        return base, blocks, "found"
    return None, blocks, "not_found"


@dataclass(frozen=True)
class ModbusReading:
    """The registers as the device sent them: they may still hold a serial number, so this
    stays in memory and only `modbus_result` may be stored or shown."""

    unit: int
    blocks: tuple[dict, ...]
    sunspec_base: int | None
    ranges_typed: bool
    sunspec_search: str = "off"  # or how the search ended, see `_sunspec`


def _nothing_kept(blocks: list[dict], search: str) -> str:
    """Why a device that answered gave nothing to keep: it refused the typed ranges, or it
    answered the search for SunSpec without having it and no range was typed."""
    if blocks:
        return "all_rejected"
    return "no_sunspec" if search == "not_found" else "no_answer"


async def read_modbus(
    link: Link, *, tcp: bool, ranges: Sequence[Span], sunspec: bool, clock: Clock
) -> ModbusReading:
    total = sum(span.count for span in ranges)
    if total > MAX_REGISTERS:
        raise CaptureError("too_many_registers")
    reading = _Reading(link, tcp=tcp, clock=clock)
    blocks = await _ranges(reading, ranges)
    base, search = None, "off"
    if sunspec:
        base, found, search = await _sunspec(reading, MAX_REGISTERS - total)
        blocks += found
    if not reading.answered:
        raise CaptureError("unreachable" if reading.unreachable else "no_answer")
    if not any("registers" in block for block in blocks):
        raise CaptureError(_nothing_kept(blocks, search))
    return ModbusReading(int(link.address), tuple(blocks), base, bool(ranges), search)


def modbus_result(
    reading: ModbusReading, *, blank: Sequence[Span] = (), keep: Sequence[Span] = ()
) -> tuple[dict, str, list[str]]:
    """The data of a snapshot, its anonymisation state and what was replaced."""
    blocks, base = deepcopy(list(reading.blocks)), reading.sunspec_base
    result, replaced = anonymize_registers(blocks, sunspec_base=base, blank=blank, keep=keep)
    # a number stored as a number is recognised by nobody: only a pure map of standard SunSpec
    # models is checked, and only if nothing that was found has been brought back
    checked = not reading.ranges_typed and base is not None
    checked = checked and all(model < _VENDOR_MODELS for model in sunspec_models(blocks, base))
    if keep:
        strict, _ = anonymize_registers(blocks, sunspec_base=base, blank=blank)
        checked = checked and strict == result
    data = {
        "unit": reading.unit,
        "blocks": result,
        "sunspec_base": base,
        "sunspec_search": reading.sunspec_search,
    }
    return data, "checked" if checked else "unchecked", replaced


async def capture_modbus(
    link: Link,
    *,
    tcp: bool,
    ranges: Sequence[Span],
    sunspec: bool,
    clock: Clock,
    blank: Sequence[Span] = (),
    keep: Sequence[Span] = (),
) -> tuple[dict, str, list[str]]:
    """Read and anonymise in one go, as the command does."""
    reading = await read_modbus(link, tcp=tcp, ranges=ranges, sunspec=sunspec, clock=clock)
    return modbus_result(reading, blank=blank, keep=keep)
