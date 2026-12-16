"""Simulated Modbus unit: registers, request handling and targeted faults."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml

from confluxius.core.clock import Clock
from confluxius.integrations.modbus.framing import (
    MAX_READ_BITS,
    MAX_READ_REGISTERS,
    MAX_WRITE_BITS,
    MAX_WRITE_REGISTERS,
)

ILLEGAL_FUNCTION = 1
ILLEGAL_ADDRESS = 2
ILLEGAL_VALUE = 3


@dataclass(slots=True)
class Faults:
    delay: float = 0.0  # seconds before every answer
    silent: bool = False  # never answer
    corrupt: bool = False  # answer with a wrong CRC (RTU) or a wrong unit (TCP)
    late: float | None = None  # answer once, after this many seconds, then behave normally


# table name -> whether it holds bits
_TABLES = {"holding": False, "input": False, "coil": True, "discrete": True}


def _load_table(name: str, entries: dict) -> dict[int, int | bool]:
    """The values of one table; ValueError if an address or value is out of range."""
    table: dict[int, int | bool] = {}
    for address, value in entries.items():
        if not _is_int(address) or not 0 <= address <= 65535:
            raise ValueError(f"table {name}: address {address!r} is not 0..65535")
        if _TABLES[name]:
            if not isinstance(value, bool | int) or value not in (0, 1):
                raise ValueError(f"table {name}: value at {address} must be true or false")
            table[address] = bool(value)
        else:
            if not _is_int(value) or not 0 <= value <= 65535:
                raise ValueError(f"table {name}: value at {address} is not 0..65535")
            table[address] = value
    return table


Tables = dict[str, dict[int, int | bool]]


@dataclass(slots=True)
class Values:
    """A values file: tables for every unit, or (with a `units` section) tables per unit."""

    tables: Tables
    units: dict[int, Tables]


def load_values(path: str | Path) -> Values:
    """Read a values file: {holding|input|coil|discrete: {address: value}} for every unit, or
    {units: {unit: {holding|...: {address: value}}}} with its own tables per unit (1..247).

    Raises ValueError or TypeError for anything else; OSError if the file cannot be read."""
    try:
        document = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ValueError("the file is not valid YAML") from error
    if not isinstance(document, dict):
        raise TypeError("the file must hold a mapping of tables")
    if "units" not in document:
        return Values(_load_tables(document), {})
    if len(document) > 1:
        raise ValueError("a file with a units section holds nothing else")
    return Values({}, _load_units(document["units"]))


def _load_units(section: object) -> dict[int, Tables]:
    if not isinstance(section, dict) or not section:
        raise TypeError("units must map unit numbers to tables")
    units: dict[int, Tables] = {}
    for unit, tables in section.items():
        if not _is_int(unit) or not 1 <= unit <= 247:
            raise ValueError(f"unit {unit!r} is not 1..247")
        if not isinstance(tables, dict):
            raise TypeError(f"unit {unit} must hold a mapping of tables")
        units[unit] = _load_tables(tables)
    return units


def _load_tables(document: dict) -> Tables:
    tables: Tables = {}
    for name, entries in document.items():
        if name not in _TABLES:
            raise ValueError(f"unknown table {name!r}, expected one of {', '.join(_TABLES)}")
        if not isinstance(entries, dict):
            raise TypeError(f"table {name} must map addresses to values")
        tables[name] = _load_table(name, entries)
    return tables


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class _Reject(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class ModbusSlave:
    """One unit with four register tables. Faults are applied by the serving side via `pace`."""

    def __init__(
        self,
        unit: int,
        *,
        holding: Mapping[int, int] | None = None,
        inputs: Mapping[int, int] | None = None,
        coils: Mapping[int, bool] | None = None,
        discrete: Mapping[int, bool] | None = None,
        faults: Faults | None = None,
    ) -> None:
        self.unit = unit
        self.holding = dict(holding or {})
        self.inputs = dict(inputs or {})
        self.coils = dict(coils or {})
        self.discrete = dict(discrete or {})
        self.faults = faults if faults is not None else Faults()
        self.requests = 0

    async def pace(self, clock: Clock) -> bool:
        """Wait as the faults demand; False if the unit must not answer at all."""
        if self.faults.silent:
            return False
        if self.faults.late is not None:
            late, self.faults.late = self.faults.late, None
            await clock.sleep(late)
        if self.faults.delay > 0:
            await clock.sleep(self.faults.delay)
        return True

    def handle(self, pdu: bytes) -> bytes:
        """The response PDU for a request PDU; Modbus exceptions 01, 02 and 03 included."""
        self.requests += 1
        function = pdu[0] if pdu else 0
        try:
            return self._dispatch(function, pdu)
        except _Reject as rejected:
            return bytes((function | 0x80, rejected.code))

    def _dispatch(self, function: int, pdu: bytes) -> bytes:
        if function == 1:
            return self._read_bits(pdu, self.coils)
        if function == 2:
            return self._read_bits(pdu, self.discrete)
        if function == 3:
            return self._read_words(pdu, self.holding)
        if function == 4:
            return self._read_words(pdu, self.inputs)
        if function == 5:
            return self._write_coil(pdu)
        if function == 6:
            return self._write_register(pdu)
        if function == 15:
            return self._write_coils(pdu)
        if function == 16:
            return self._write_registers(pdu)
        raise _Reject(ILLEGAL_FUNCTION)

    @staticmethod
    def _range(table: Mapping[int, object], address: int, count: int) -> range:
        addresses = range(address, address + count)
        if any(item not in table for item in addresses):
            raise _Reject(ILLEGAL_ADDRESS)
        return addresses

    def _read_bits(self, pdu: bytes, table: Mapping[int, bool]) -> bytes:
        address, count = _address_and_count(pdu, MAX_READ_BITS)
        packed = bytearray((count + 7) // 8)
        for index, item in enumerate(self._range(table, address, count)):
            if table[item]:
                packed[index // 8] |= 1 << (index % 8)
        return bytes((pdu[0], len(packed))) + bytes(packed)

    def _read_words(self, pdu: bytes, table: Mapping[int, int]) -> bytes:
        address, count = _address_and_count(pdu, MAX_READ_REGISTERS)
        values = [table[item] for item in self._range(table, address, count)]
        return bytes((pdu[0], 2 * count)) + struct.pack(f">{count}H", *values)

    def _write_coil(self, pdu: bytes) -> bytes:
        if len(pdu) != 5:
            raise _Reject(ILLEGAL_VALUE)
        _, address, value = struct.unpack(">BHH", pdu)
        if value not in (0, 0xFF00):
            raise _Reject(ILLEGAL_VALUE)
        self._range(self.coils, address, 1)
        self.coils[address] = value == 0xFF00
        return pdu

    def _write_register(self, pdu: bytes) -> bytes:
        if len(pdu) != 5:
            raise _Reject(ILLEGAL_VALUE)
        _, address, value = struct.unpack(">BHH", pdu)
        self._range(self.holding, address, 1)
        self.holding[address] = value
        return pdu

    def _write_coils(self, pdu: bytes) -> bytes:
        address, count, data = _write_parts(pdu, MAX_WRITE_BITS)
        if len(data) != (count + 7) // 8:
            raise _Reject(ILLEGAL_VALUE)
        for index, item in enumerate(self._range(self.coils, address, count)):
            self.coils[item] = bool(data[index // 8] >> (index % 8) & 1)
        return pdu[:5]

    def _write_registers(self, pdu: bytes) -> bytes:
        address, count, data = _write_parts(pdu, MAX_WRITE_REGISTERS)
        if len(data) != 2 * count:
            raise _Reject(ILLEGAL_VALUE)
        values = struct.unpack(f">{count}H", data)
        for item, value in zip(self._range(self.holding, address, count), values, strict=True):
            self.holding[item] = value
        return pdu[:5]


def _address_and_count(pdu: bytes, limit: int) -> tuple[int, int]:
    if len(pdu) != 5:
        raise _Reject(ILLEGAL_VALUE)
    _, address, count = struct.unpack(">BHH", pdu)
    if not 1 <= count <= limit:
        raise _Reject(ILLEGAL_VALUE)
    return address, count


def _write_parts(pdu: bytes, limit: int) -> tuple[int, int, bytes]:
    if len(pdu) < 6:
        raise _Reject(ILLEGAL_VALUE)
    _, address, count, size = struct.unpack(">BHHB", pdu[:6])
    data = pdu[6:]
    if not 1 <= count <= limit or len(data) != size:
        raise _Reject(ILLEGAL_VALUE)
    return address, count, data
