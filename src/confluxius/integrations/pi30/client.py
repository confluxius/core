"""PI30 client: one query and its answer over the link of a transaction."""

from __future__ import annotations

from confluxius.integrations.pi30 import framing
from confluxius.plugin_api import CommunicationError, Link


class Pi30Client:
    """Sends one query and returns the payload text of its answer, or None for `(NAK`.

    A wrong CRC and bytes after the answer are frame errors and never values. The session
    flushes the input after a timeout."""

    def __init__(self, link: Link) -> None:
        self._link = link

    async def query(self, command: str) -> str | None:
        await self._link.send(framing.request(command))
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
                return framing.payload(buffer)
            except framing.FrameError as error:
                raise CommunicationError("frame_error", reason=error.reason) from None
