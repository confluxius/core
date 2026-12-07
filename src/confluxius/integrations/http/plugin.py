"""Protocol plugin that provides the "http" adapter."""

from confluxius.integrations.http.client import HttpClient
from confluxius.integrations.http.reading import PathReader
from confluxius.plugin_api import Link, PointReader, ProtocolAdapter


class HttpAdapter(ProtocolAdapter):
    def __init__(self) -> None:
        self._reader = PathReader()

    def client(self, adapter: str, link: Link) -> HttpClient:
        if adapter != "http":
            raise ValueError(f"unknown adapter: {adapter}")
        return HttpClient(link)

    def reader(self, adapter: str) -> PointReader | None:
        return self._reader if adapter == "http" else None
