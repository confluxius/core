"""A `Link` over one transport, for a capture outside the platform: no queue, no health, no
retries. After a failure the connection is built anew before the next telegram."""

from __future__ import annotations

from collections.abc import MutableMapping

from confluxius.core.transport import PeerClosed, Transport
from confluxius.plugin_api import CommunicationError, Credentials

_CLOSE_SECONDS = 1.0


class CaptureError(Exception):
    """Nothing could be captured. `code`: unreachable, no_answer, no_sunspec, all_rejected, login_refused, too_many_registers or
    too_many_addresses."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class DirectLink:
    def __init__(
        self,
        transport: Transport,
        *,
        address: str = "",
        peer: str = "",
        credentials: Credentials | None = None,
        response_timeout: float = 2.0,
    ) -> None:
        self._transport = transport
        self._address = address
        self._peer = peer
        self._credentials = credentials
        self._timeout = response_timeout
        self._memo: dict[str, object] = {}
        self._broken = True  # not open yet

    @property
    def address(self) -> str:
        return self._address

    @property
    def peer(self) -> str:
        return self._peer

    @property
    def credentials(self) -> Credentials | None:
        return self._credentials

    @property
    def memo(self) -> MutableMapping[str, object]:
        return self._memo

    def reset(self) -> None:
        self._broken = True

    def _failed(self, error: Exception) -> CommunicationError:
        self._broken = True
        if isinstance(error, TimeoutError):
            return CommunicationError("response_timeout")
        if isinstance(error, PeerClosed):
            return CommunicationError("connection_closed")
        return CommunicationError("resource_unavailable")

    async def send(self, data: bytes) -> None:
        try:
            if self._broken:
                await self._transport.close(timeout=_CLOSE_SECONDS)
                try:
                    await self._transport.open()
                except OSError:  # a time-out while connecting means: not there
                    raise CommunicationError("resource_unavailable") from None
                self._broken = False
            await self._transport.drain_input()
            await self._transport.write(data)
        except (OSError, PeerClosed) as error:
            raise self._failed(error) from None

    async def receive(self, size: int) -> bytes:
        try:
            return await self._transport.read(size, self._timeout)
        except (OSError, PeerClosed) as error:
            raise self._failed(error) from None

    async def receive_some(self) -> bytes:
        try:
            data = await self._transport.read_some(self._timeout)
            if not data:
                raise TimeoutError
            return data
        except (OSError, PeerClosed) as error:
            raise self._failed(error) from None

    async def close(self) -> None:
        self._broken = True
        await self._transport.close(timeout=_CLOSE_SECONDS)
