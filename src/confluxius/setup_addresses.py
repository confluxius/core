"""The check of an address typed in the device wizard: it must lie in the home network."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from typing import Any

from confluxius.core.netguard import check_target, check_targets


def _every_of(netcheck: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[list[str]]]:
    """A check of one address as a check of every address (a check put in for tests)."""

    async def every(host: str, port: int, **options: Any) -> list[str]:
        return [await netcheck(host, port, **options)]

    return every


class AddressCheck:
    def __init__(
        self, netcheck: Callable[..., Awaitable[str]], own_ports: Callable[[], Collection[int]]
    ) -> None:
        self._netcheck = netcheck
        # a broker: every checked address, tried in turn; a check put in for tests stays the one
        self._netcheck_all = check_targets if netcheck is check_target else _every_of(netcheck)
        self._own_ports = own_ports
        # the addresses of this machine; None: the platform asks the system (tests set it)
        self.local_addresses: Callable[[], Collection[str]] | None = None

    async def one(self, host: str, port: int) -> str:
        """The one checked address to connect to."""
        return await self._netcheck(host, port, **self._options())

    async def every(self, host: str, port: int) -> list[str]:
        """Every checked address of a broker, which may run on this machine. All of them:
        `localhost` often comes as ::1 first while the broker listens on IPv4."""
        return await self._netcheck_all(host, port, allow_loopback=True, **self._options())

    def _options(self) -> dict[str, Any]:
        """What the address check needs to know about this platform itself."""
        options: dict[str, Any] = {"own_ports": set(self._own_ports())}
        if self.local_addresses is not None:
            options["local_addresses"] = self.local_addresses
        return options
