"""Schüco point reader for the addressing `field`: one request per command."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from confluxius.plugin_api import PointAddress, ReadRequest
from confluxius.plugin_api.reading import Raw

_COMMAND = re.compile(r"[0-9A-Za-z]")


class SchuecoReader:
    addressing = "field"

    def plan(
        self, addresses: Sequence[PointAddress], options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        by_command: dict[str, list[tuple[str, int]]] = {}
        for item in addresses:
            command = item.address["command"]
            if not isinstance(command, str) or not _COMMAND.fullmatch(command):
                raise ValueError("command_invalid")
            by_command.setdefault(command, []).append((item.point, int(item.address["field"])))
        separator = options.get("separator")
        return [
            ReadRequest(
                key=f"command:{command}",
                points=tuple(point for point, _ in fields),
                data={"command": command, "fields": tuple(fields), "separator": separator},
            )
            for command, fields in by_command.items()
        ]

    async def read(self, client: Any, request: ReadRequest) -> Mapping[str, Raw]:
        text = await client.query(request.data["command"])
        separator = request.data["separator"]
        parts = text.split(separator) if separator else text.split()
        return {
            point: parts[index] for point, index in request.data["fields"] if index < len(parts)
        }
