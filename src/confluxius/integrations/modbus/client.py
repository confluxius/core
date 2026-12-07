"""Modbus client: one transaction over a `Link`, RTU or TCP framing."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from typing import TypeVar

from confluxius.integrations.modbus import framing
from confluxius.plugin_api import CommunicationError, Link

_MAX_FOREIGN_FRAMES = 3

T = TypeVar("T")


def _unit_of(address: str) -> int:
    if address.isascii() and address.isdigit() and 1 <= int(address) <= 247:
        return int(address)
    raise CommunicationError("invalid_address")


def _frame_error(reason: str) -> CommunicationError:
    return CommunicationError("frame_error", reason=reason)


def _checked(action: Callable[[], T]) -> T:
    """Run a framing function; its errors become communication errors."""
    try:
        return action()
    except framing.FrameError as error:
        raise _frame_error(error.reason) from None


class ModbusClient:
    """Reads and writes registers and coils of one unit through the link of a transaction.

    A frame that does not belong to the request (other unit, function or transaction
    number, wrong checksum, wrong length) is never returned as a value."""

    def __init__(
        self, link: Link, *, tcp: bool, transaction_ids: Iterator[int] | None = None
    ) -> None:
        self._link = link
        self._tcp = tcp
        self._unit = _unit_of(link.address)
        self._ids = transaction_ids if transaction_ids is not None else itertools.count(1)

    async def read_coils(self, address: int, count: int) -> tuple[bool, ...]:
        return await self._read(1, address, count, framing.bits)

    async def read_discrete_inputs(self, address: int, count: int) -> tuple[bool, ...]:
        return await self._read(2, address, count, framing.bits)

    async def read_holding_registers(self, address: int, count: int) -> tuple[int, ...]:
        return await self._read(3, address, count, framing.registers)

    async def read_input_registers(self, address: int, count: int) -> tuple[int, ...]:
        return await self._read(4, address, count, framing.registers)

    async def write_coil(self, address: int, value: bool) -> None:
        await self._write(framing.write_coil_request(address, value))

    async def write_register(self, address: int, value: int) -> None:
        await self._write(framing.write_register_request(address, value))

    async def write_coils(self, address: int, values: Sequence[bool]) -> None:
        await self._write(framing.write_coils_request(address, values))

    async def write_registers(self, address: int, values: Sequence[int]) -> None:
        await self._write(framing.write_registers_request(address, values))

    async def _read(
        self, function: int, address: int, count: int, parse: Callable[[bytes, int], T]
    ) -> T:
        request = framing.read_request(function, address, count)
        pdu = await self._exchange(request)
        return _checked(lambda: parse(pdu, count))

    async def _write(self, request: bytes) -> None:
        pdu = await self._exchange(request)
        # The answer repeats the request (function 5, 6) or its first five bytes (15, 16).
        expected = request if request[0] in (5, 6) else request[:5]
        if pdu != expected:
            raise _frame_error("echo")

    async def _exchange(self, request: bytes) -> bytes:
        """Send the request and return the PDU of its answer; exception answers raise."""
        function = request[0]
        if self._tcp:
            transaction = (next(self._ids) - 1) % 0xFFFF + 1
            await self._link.send(framing.mbap_frame(transaction, self._unit, request))
            pdu = await self._receive_tcp(transaction)
        else:
            await self._link.send(framing.rtu_frame(self._unit, request))
            pdu = await self._receive_rtu(function)
        if pdu[0] & 0x7F != function:
            raise _frame_error("function")
        code = _checked(lambda: framing.exception_code(pdu))
        if code is not None:
            raise CommunicationError("device_exception", function=function, exception=code)
        return pdu

    async def _receive_rtu(self, function: int) -> bytes:
        head = await self._link.receive(2)
        if head[1] & 0x7F != function:
            raise _frame_error("function")
        if head[1] & 0x80:
            rest = await self._link.receive(3)
        elif function in (1, 2, 3, 4):
            count = await self._link.receive(1)
            rest = count + await self._link.receive(count[0] + 2)
        else:
            rest = await self._link.receive(6)
        return _checked(lambda: framing.rtu_pdu(head + rest, self._unit))

    async def _receive_tcp(self, transaction: int) -> bytes:
        for _ in range(_MAX_FOREIGN_FRAMES + 1):
            header = await self._link.receive(7)
            number, remaining, unit = _checked(partial(framing.mbap_header, header))
            pdu = await self._link.receive(remaining - 1)
            if number != transaction:
                continue  # a late answer of an earlier transaction: discard and read on
            if unit != self._unit:
                raise _frame_error("unit")
            return pdu
        raise _frame_error("transaction")
