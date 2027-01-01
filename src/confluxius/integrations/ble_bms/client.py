"""Client of the adapter `ble_bms`: one status request and its answer over a Bluetooth link."""

from __future__ import annotations

from confluxius.integrations.ble_bms import framing
from confluxius.plugin_api import BluetoothLink, CommunicationError


class BleBmsClient:
    """Asks for a status by its name; arbitrary bytes cannot be sent. An answer that is too
    long, has another head or a wrong check sum is a frame error and never a value."""

    def __init__(self, link: BluetoothLink) -> None:
        self._link = link

    async def query(self, status: str) -> bytes:
        """The data of the answer, as `Status.check` returns them."""
        wanted = framing.STATUS[status]
        try:
            return await self._ask(wanted)
        except CommunicationError as error:
            if error.code != "connect_failed":
                raise
        # asking only reads, so it may be repeated; the link connects anew, once
        return await self._ask(wanted)

    async def _ask(self, wanted: framing.Status) -> bytes:
        await self._link.subscribe(*wanted.notify, settle=wanted.settle)
        await self._link.write(wanted.write_to, wanted.request, response=wanted.response)
        frame = b""
        while len(frame) < wanted.size:
            frame += await self._link.receive_some()
        try:
            if len(frame) != wanted.size:
                raise framing.FrameError("size")
            return wanted.check(frame)
        except framing.FrameError as error:
            raise CommunicationError("frame_error", reason=error.reason) from None
