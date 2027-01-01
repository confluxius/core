"""Point reader of the adapter `ble_bms` for the addressing `offset`.

A point names the status it comes from (`command`) and its byte offset in the data of the answer. All points
of one status come from one request."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from confluxius.integrations.ble_bms.framing import STATUS
from confluxius.plugin_api import PointAddress, ReadRequest
from confluxius.plugin_api.reading import Raw


class BleBmsReader:
    addressing = "offset"

    def plan(
        self, addresses: Sequence[PointAddress], options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        found: dict[str, list[tuple[str, int, int]]] = {}
        for item in addresses:
            status = item.address["command"]
            offset = item.address["offset"]
            if not isinstance(status, str) or status not in STATUS:
                raise ValueError("command_invalid")
            if not isinstance(offset, int) or not 0 <= offset <= STATUS[status].data - item.width:
                raise ValueError("offset_invalid")
            found.setdefault(status, []).append((item.point, offset, item.width))
        return [
            ReadRequest(
                key=f"status:{status}",
                points=tuple(point for point, _, _ in fields),
                data={"status": status, "fields": tuple(fields)},
            )
            for status, fields in found.items()
        ]

    async def read(self, client: Any, request: ReadRequest) -> Mapping[str, Raw]:
        data = await client.query(request.data["status"])
        return {
            point: data[offset : offset + width] for point, offset, width in request.data["fields"]
        }
