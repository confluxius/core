"""What the core needs of a Bluetooth radio: open it, search, connect to one device at a time.

No Bluetooth library here: `transports/bluetooth.py` fulfils this with one."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from confluxius.core.transport import Transport

# why a radio cannot be used: no radio, no Bluetooth service, switched off, no permission
RADIO_PROBLEMS = ("bluetooth_missing", "bluetooth_service", "bluetooth_off", "bluetooth_denied")


class RadioUnavailable(OSError):
    """The radio itself cannot be used; `reason` is one of RADIO_PROBLEMS."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class PeerNotFound(Exception):
    """The device does not answer the search: out of reach, off, or connected elsewhere.

    The text of this and of PeerFailed is the cause for the log; it never names a device."""


class PeerFailed(Exception):
    """Connecting, subscribing or writing failed, or the connection broke off."""


@dataclass(frozen=True, slots=True)
class Advertisement:
    """A device heard in a search. The name comes from a stranger: text only, never a key."""

    address: str
    name: str
    rssi: int  # signal strength in dBm, closer to 0 is stronger


class Peer(Protocol):
    """A connected device. Every method but `disconnect` raises PeerFailed or RadioUnavailable."""

    async def subscribe(self, characteristic: str) -> None: ...

    async def write(self, characteristic: str, data: bytes, *, response: bool) -> None: ...

    async def receive(self) -> bytes:
        """The next piece of a notification; waits without a limit of its own."""
        ...

    async def disconnect(self) -> None:
        """Never raises and takes a few seconds at most; idempotent."""
        ...


class Radio(Transport, Protocol):
    """A Bluetooth radio as the transport of a resource; its byte methods are not usable."""

    async def search(self, seconds: float) -> list[Advertisement]:
        """Every device heard, once each. Raises RadioUnavailable."""
        ...

    async def connect(self, address: str, timeout: float) -> Peer:
        """Look for the device and connect. Raises PeerNotFound, PeerFailed, RadioUnavailable."""
        ...
