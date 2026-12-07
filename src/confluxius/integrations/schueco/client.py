"""Schüco client: one request and its answer over the link of a transaction."""

from __future__ import annotations

from confluxius.integrations.schueco import framing
from confluxius.plugin_api import CommunicationError, Link


def _address_of(text: str) -> int:
    if text.isascii() and text.isdigit() and 1 <= int(text) <= 99:
        return int(text)
    raise CommunicationError("invalid_address")


class SchuecoClient:
    """Sends one command to the device of the link and returns the payload text of its answer.

    An answer of another device or to another command, a wrong check byte and bytes after the
    answer are frame errors and never values. The session flushes the input after a timeout."""

    def __init__(self, link: Link) -> None:
        self._link = link

    async def query(self, command: str) -> str:
        address = _address_of(self._link.address)
        await self._link.send(framing.request(address, command))
        buffer = b""
        while True:
            buffer += await self._link.receive_some()
            end = framing.frame_end(buffer)
            if end is None:
                if len(buffer) > framing.MAX_FRAME:
                    raise CommunicationError("response_too_large")
                continue
            if end > framing.MAX_FRAME:
                raise CommunicationError("response_too_large")
            if end < len(buffer):
                raise CommunicationError("frame_error", reason="trailing")
            try:
                return framing.payload(buffer, address, command)
            except framing.FrameError as error:
                raise CommunicationError("frame_error", reason=error.reason) from None
