"""Protocol plugin that provides the "modbus_rtu" and "modbus_tcp" adapters."""

import itertools

from confluxius.integrations.modbus.client import ModbusClient
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugin_api import Link, PointReader, ProtocolAdapter


class ModbusAdapter(ProtocolAdapter):
    def __init__(self) -> None:
        # Shared by all TCP clients so that transaction numbers stay unique per adapter.
        self._ids = itertools.cycle(range(1, 65536))
        self._reader = ModbusReader()

    def client(self, adapter: str, link: Link) -> ModbusClient:
        if adapter == "modbus_rtu":
            return ModbusClient(link, tcp=False)
        if adapter == "modbus_tcp":
            return ModbusClient(link, tcp=True, transaction_ids=self._ids)
        raise ValueError(f"unknown adapter: {adapter}")

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter in ("modbus_rtu", "modbus_tcp") else None
