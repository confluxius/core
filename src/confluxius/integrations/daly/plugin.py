"""Protocol plugin that provides the "daly" adapter."""

from confluxius.integrations.daly.client import DalyClient
from confluxius.integrations.daly.reading import DalyReader
from confluxius.plugin_api import Link, PointReader, ProtocolAdapter


class DalyAdapter(ProtocolAdapter):
    def __init__(self) -> None:
        self._reader = DalyReader()

    def client(self, adapter: str, link: Link) -> DalyClient:
        if adapter == "daly":
            return DalyClient(link)
        raise ValueError(f"unknown adapter: {adapter}")

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter == "daly" else None
