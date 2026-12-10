"""Daly client: one request and the frames of its answer over the link of a transaction."""

from __future__ import annotations

from confluxius.integrations.daly import framing
from confluxius.plugin_api import CommunicationError, Link


class DalyClient:
    """Sends one data ID to the BMS of the link and returns the data bytes of each frame of the
    answer. A wrong check byte, an answer to another request and bytes after the last frame are
    frame errors and never values. The session flushes the input after a timeout.

    With `partial` (the cells: the pack may have fewer or more cells than the profile) fewer
    frames than asked are fine once one has arrived and the silence follows, and surplus whole
    frames are ignored; a broken frame is still an error."""

    def __init__(self, link: Link) -> None:
        self._link = link

    async def query(self, command: str, frames: int = 1, partial: bool = False) -> list[bytes]:
        number = int(command, 16)
        await self._link.send(framing.request(number))
        wanted = frames * framing.FRAME
        buffer = await self._collect(wanted, partial)
        buffer = self._whole_frames(buffer, wanted, partial)
        try:
            return [
                framing.parse(buffer[start : start + framing.FRAME], number)
                for start in range(0, len(buffer), framing.FRAME)
            ]
        except framing.FrameError as error:
            raise CommunicationError("frame_error", reason=error.reason) from None

    def _whole_frames(self, buffer: bytes, wanted: int, partial: bool) -> bytes:
        """The bytes of the frames to parse. Strict: exactly the frames asked for. Partial: the
        whole frames among the first `wanted` bytes; anything else (a cut-off frame, surplus
        frames, fewer frames) may still be on its way, so the next transaction cleans the input
        first."""
        if not partial:
            if len(buffer) > wanted:
                raise CommunicationError("frame_error", reason="trailing")
            if len(buffer) % framing.FRAME:
                raise CommunicationError("frame_error", reason="size")
            return buffer
        usable = min(len(buffer) // framing.FRAME * framing.FRAME, wanted)
        if usable != len(buffer) or usable < wanted:
            self._link.reset()
        return buffer[:usable]

    async def _collect(self, wanted: int, partial: bool) -> bytes:
        buffer = b""
        while len(buffer) < wanted:
            try:
                buffer += await self._link.receive_some()
            except CommunicationError as error:
                if partial and error.code == "response_timeout" and len(buffer) >= framing.FRAME:
                    break
                raise
        return buffer
