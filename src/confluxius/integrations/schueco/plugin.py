"""Protocol plugin that provides the "schueco" adapter."""

from confluxius.integrations.schueco.client import SchuecoClient
from confluxius.integrations.schueco.reading import SchuecoReader
from confluxius.plugin_api import Link, PointReader, ProtocolAdapter


class SchuecoAdapter(ProtocolAdapter):
    def __init__(self) -> None:
        self._reader = SchuecoReader()

    def client(self, adapter: str, link: Link) -> SchuecoClient:
        if adapter == "schueco":
            return SchuecoClient(link)
        raise ValueError(f"unknown adapter: {adapter}")

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter == "schueco" else None
