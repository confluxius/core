"""Protocol plugin that provides the "ble_bms" adapter."""

from typing import cast

from confluxius.integrations.ble_bms.client import BleBmsClient
from confluxius.integrations.ble_bms.reading import BleBmsReader
from confluxius.plugin_api import BluetoothLink, Link, PointReader, ProtocolAdapter


class BleBmsAdapter(ProtocolAdapter):
    def __init__(self) -> None:
        self._reader = BleBmsReader()

    def client(self, adapter: str, link: Link) -> BleBmsClient:
        if adapter == "ble_bms":
            # a resource of the kind `bluetooth` hands over this link
            return BleBmsClient(cast(BluetoothLink, link))
        raise ValueError(f"unknown adapter: {adapter}")

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter == "ble_bms" else None
