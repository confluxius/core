"""PI30 point reader for the addressing `field`: one query per command."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from confluxius.integrations.pi30.framing import QUERY
from confluxius.plugin_api import CommunicationError, PointAddress, ReadRequest
from confluxius.plugin_api.reading import Raw

_LOG = logging.getLogger(__name__)
_MODE_COMMAND = "QMOD"


def _pick(parts: Sequence[str], index: int, char: int | None) -> str | None:
    """The field `index`, or one character of it; None when either is missing."""
    if index >= len(parts):
        return None
    value = parts[index]
    if char is None:
        return value
    return value[char] if char < len(value) else None


class Pi30Reader:
    addressing = "field"

    def __init__(self) -> None:
        self._unsupported: set[str] = set()

    def plan(
        self, addresses: Sequence[PointAddress], options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        by_command: dict[str, list[tuple[str, int, int | None]]] = {}
        for item in addresses:
            command = item.address["command"]
            if not isinstance(command, str) or not QUERY.fullmatch(command):
                raise ValueError("command_invalid")
            char = item.address.get("char")
            by_command.setdefault(command, []).append(
                (item.point, int(item.address["field"]), None if char is None else int(char))
            )
        return [
            ReadRequest(
                key=f"command:{command}",
                points=tuple(point for point, _, _ in fields),
                data={"command": command, "fields": tuple(fields)},
            )
            for command, fields in by_command.items()
        ]

    async def read(self, client: Any, request: ReadRequest) -> Mapping[str, Raw]:
        command = request.data["command"]
        text = await client.query(command)
        if text is None:
            if command not in self._unsupported:
                self._unsupported.add(command)
                _LOG.info("pi30 command %s not supported", command)
            return {}
        parts = text.split()
        if command == _MODE_COMMAND and (len(parts) != 1 or len(parts[0]) != 1):
            raise CommunicationError("frame_error", reason="unexpected")
        picked = {point: _pick(parts, index, char) for point, index, char in request.data["fields"]}
        return {point: value for point, value in picked.items() if value is not None}
