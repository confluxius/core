"""The address check for a device the user types in the wizard (phase 10d).

The platform asks the address on behalf of a browser. Without a check, anyone with the operator
role could point it at the loopback services of the platform's own machine or at the internet.
So a typed address must lie in the home network: private IPv4 ranges, link-local and unique-local
IPv6. Loopback, unspecified, multicast, public and reserved addresses are refused, `localhost` by
name as well. A name counts only if **every** address it resolves to is allowed, and the one
checked address is handed back so that the connection goes to exactly it (no second resolution
between the check and the connect).

An MQTT broker is the one exception for a typed address: it may run on this machine
(`allow_loopback`), as a Mosquitto beside the platform often does. Talking to it sends nothing but
an MQTT login, and the answer says no more than whether a broker answered.

The `presets` of a plugin (a service on the internet) are not checked here: the plugin fixes
them, the user never types them.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Collection

from confluxius.core.tool_errors import ToolError

__all__ = ["check_target", "system_resolver"]

Resolver = Callable[[str, int], Awaitable[list[str]]]

_ALLOWED = tuple(
    ipaddress.ip_network(net)
    for net in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "fe80::/10",
        "fc00::/7",
    )
)
_MAX_HOST = 253
RESOLVE_SECONDS = 5.0


async def system_resolver(host: str, port: int) -> list[str]:
    """All addresses of `host` as text; an empty list if the name does not resolve."""
    loop = asyncio.get_running_loop()
    try:
        found = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return list(dict.fromkeys(item[4][0] for item in found))


def _bindable(text: str) -> bool:
    """Whether `text` is an address of this machine: only an own address can be bound to.
    Covers every interface and family (a second network card, a container bridge, IPv6)."""
    family = socket.AF_INET6 if ":" in text else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.bind((text, 0))
    except OSError:
        return False
    return True


def _own(address: str, local_addresses: Callable[[], Collection[str]] | None) -> bool:
    if local_addresses is not None:
        return address in set(local_addresses())
    return _bindable(address)


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _allowed(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in net for net in _ALLOWED)


def _supported(host: object, port: object) -> bool:
    """Whether host and port have a form worth looking at."""
    return not (
        not isinstance(host, str)
        or not host
        or len(host) > _MAX_HOST
        or "%" in host
        or any(c.isspace() for c in host)
        or isinstance(port, bool)
        or not isinstance(port, int)
        or not 1 <= port <= 65535
    )


async def _resolved(
    host: str, port: int, resolver: Resolver, resolve_seconds: float, allow_loopback: bool
) -> list[str]:
    """The addresses of a host name; `ToolError` for a local name (unless loopback is allowed)
    or none in time."""
    name = host.lower().rstrip(".")
    if not allow_loopback and (name == "localhost" or name.endswith(".localhost")):
        raise ToolError("address_not_allowed")
    try:
        found = await asyncio.wait_for(resolver(host, port), resolve_seconds)
    except TimeoutError:
        found = []
    if not found:
        raise ToolError("unreachable")
    return found


def _checked(text: str, allow_loopback: bool) -> str:
    """The address as text if it may be reached, else `ToolError`."""
    address = _address(text)
    if address is None:
        raise ToolError("address_not_allowed")
    if allow_loopback and address.is_loopback:
        return str(address)
    if not _allowed(address):
        raise ToolError("address_not_allowed")
    return str(address)


async def check_targets(
    host: str,
    port: int,
    *,
    own_ports: Collection[int] = (),
    resolver: Resolver = system_resolver,
    local_addresses: Callable[[], Collection[str]] | None = None,
    allow_loopback: bool = False,
    resolve_seconds: float = RESOLVE_SECONDS,
) -> list[str]:
    """Every checked address of `host` as text, in the order of the lookup, or `ToolError` as in
    `check_target`. A connection tries them one after the other: a name such as `localhost`
    often comes as `::1` first, while the server listens on IPv4 only."""
    if not _supported(host, port):
        raise ToolError("unsupported_host")
    literal = _address(host.strip("[]"))
    if literal is not None:
        found = [str(literal) if literal.version == 4 else host.strip("[]")]
    else:
        found = await _resolved(host, port, resolver, resolve_seconds, allow_loopback)
    checked = [_checked(text, allow_loopback) for text in found]
    if port in own_ports and any(_own(address, local_addresses) for address in checked):
        raise ToolError("own_port")
    return checked


async def check_target(
    host: str,
    port: int,
    *,
    own_ports: Collection[int] = (),
    resolver: Resolver = system_resolver,
    local_addresses: Callable[[], Collection[str]] | None = None,
    allow_loopback: bool = False,
    resolve_seconds: float = RESOLVE_SECONDS,
) -> str:
    """The checked address of `host` as text, or `ToolError` (`unsupported_host`,
    `address_not_allowed`, `own_port`, `unreachable`). `allow_loopback` is for an MQTT broker,
    for tests and for `confluxius capture`, run at the machine itself; for any other address
    typed in the web interface it is never set. `local_addresses` replaces the question to the machine which addresses
    are its own (tests)."""
    checked = await check_targets(
        host,
        port,
        own_ports=own_ports,
        resolver=resolver,
        local_addresses=local_addresses,
        allow_loopback=allow_loopback,
        resolve_seconds=resolve_seconds,
    )
    return checked[0]
