"""Protocol plugin that provides the "pi30" adapter."""

from confluxius.integrations.pi30.client import Pi30Client
from confluxius.integrations.pi30.reading import Pi30Reader
from confluxius.plugin_api import Link, PointReader, ProtocolAdapter


class Pi30Adapter(ProtocolAdapter):
    def __init__(self) -> None:
        self._reader = Pi30Reader()

    def client(self, adapter: str, link: Link) -> Pi30Client:
        if adapter == "pi30":
            return Pi30Client(link)
        raise ValueError(f"unknown adapter: {adapter}")

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter == "pi30" else None
