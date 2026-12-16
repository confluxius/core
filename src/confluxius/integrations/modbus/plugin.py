"""Protocol plugin that provides the "modbus_rtu" and "modbus_tcp" adapters."""

import itertools

from confluxius.integrations.modbus.client import ModbusClient
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.integrations.modbus.writing import ModbusWriter
from confluxius.plugin_api import Link, PointReader, PointWriter, ProtocolAdapter

# Shared by every adapter of the process, so transaction numbers stay unique on a connection even
# when a setup test (with an adapter of its own) borrows the session of a running device: a late
# answer to one of them can never pass for the answer to the other.
_TRANSACTION_IDS = itertools.cycle(range(1, 65536))


class ModbusAdapter(ProtocolAdapter):
    def __init__(self) -> None:
        self._ids = _TRANSACTION_IDS
        self._reader = ModbusReader()
        self._writer = ModbusWriter()

    def client(self, adapter: str, link: Link) -> ModbusClient:
        if adapter == "modbus_rtu":
            return ModbusClient(link, tcp=False)
        if adapter == "modbus_tcp":
            return ModbusClient(link, tcp=True, transaction_ids=self._ids)
        raise ValueError(f"unknown adapter: {adapter}")

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter in ("modbus_rtu", "modbus_tcp") else None

    def writer(self, adapter: str) -> PointWriter | None:
        return self._writer if adapter in ("modbus_rtu", "modbus_tcp") else None
