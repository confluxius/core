"""Daly point reader for the addressing `offset`: one request per data ID.

A point lives at a byte offset of the eight data bytes of its data ID. The cells (`95`) and the
temperatures (`96`) come in several frames of one answer: each frame starts with its number, the
rest are three cell voltages or seven temperatures. The reader puts the rest of all frames into
one row, so a cell or a sensor has one offset however many frames it takes."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from confluxius.integrations.daly import framing
from confluxius.plugin_api import CommunicationError, PointAddress, ReadRequest
from confluxius.plugin_api.reading import Raw

_COMMAND = re.compile(r"[0-9A-Fa-f]{2}")
MAX_FRAMES = 16
_INVALID_FRAME = 0xFF
# data ID -> bytes of each frame after the number of the frame
_MULTI = {"95": 6, "96": 7}


def _frames(command: str, reach: int) -> int:
    """How many frames the points of one data ID need, `reach` being the end of the last one."""
    size = _MULTI.get(command)
    if size is None:
        if reach > framing.DATA:
            raise ValueError("offset_invalid")
        return 1
    frames = -(-reach // size)
    if frames > MAX_FRAMES:
        raise ValueError("offset_invalid")
    return frames


class DalyReader:
    addressing = "offset"

    def plan(
        self, addresses: Sequence[PointAddress], _options: Mapping[str, Any]
    ) -> list[ReadRequest]:
        found: dict[str, list[tuple[str, int, int]]] = {}
        for item in addresses:
            command = item.address["command"]
            offset = item.address["offset"]
            if not isinstance(command, str) or not _COMMAND.fullmatch(command):
                raise ValueError("command_invalid")
            if not isinstance(offset, int) or offset < 0:
                raise ValueError("offset_invalid")
            found.setdefault(command.lower(), []).append((item.point, offset, item.width))
        requests = []
        for command, fields in found.items():
            frames = _frames(command, max(offset + width for _, offset, width in fields))
            requests.append(
                ReadRequest(
                    key=f"command:{command}",
                    points=tuple(point for point, _, _ in fields),
                    data={"command": command, "fields": tuple(fields), "frames": frames},
                )
            )
        # the answers of several frames come last: frames of the BMS may trail in after them
        return sorted(requests, key=lambda request: request.data["command"] in _MULTI)

    async def read(self, client: Any, request: ReadRequest) -> Mapping[str, Raw]:
        command = request.data["command"]
        size = _MULTI.get(command)
        blocks = await client.query(command, request.data["frames"], partial=size is not None)
        if size is None:
            row = blocks[0]
        else:
            # a frame with the number 0xFF is invalid (a filler of the BMS): left out
            blocks = [block for block in blocks if block[0] != _INVALID_FRAME]
            if not blocks:
                raise CommunicationError("frame_error", reason="frame_number")
            # the document counts from 0, other devices from 1: either, without a gap
            first = blocks[0][0]
            if first not in (0, 1) or [block[0] for block in blocks] != list(
                range(first, first + len(blocks))
            ):
                raise CommunicationError("frame_error", reason="frame_number")
            row = b"".join(block[1 : 1 + size] for block in blocks)
        return {
            point: row[offset : offset + width]
            for point, offset, width in request.data["fields"]
            if offset + width <= len(row)
        }
