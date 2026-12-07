"""Diagnostic text that is safe to log: no source lines, no exception messages."""

from __future__ import annotations

import ipaddress
import traceback
from types import TracebackType


def frames_text(trace: TracebackType | None) -> str:
    """One line per frame (file, line, function). Source lines can carry setting values."""
    return "".join(
        f"  {frame.filename}:{frame.lineno} in {frame.name}\n"
        for frame in traceback.extract_tb(trace)
    )


def is_private_host(host: str) -> bool:
    """True for `localhost`, loopback and the addresses of a home network: RFC 1918, link-local
    (`169.254.0.0/16`, `fe80::/10`) and unique local (`fc00::/7`). IPv4-mapped IPv6 and any other
    name are not."""
    if is_local_host(host):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return False
        return address.is_link_local or address in _UNIQUE_LOCAL
    return address.is_link_local or any(address in net for net in _RFC1918)


_UNIQUE_LOCAL = ipaddress.ip_network("fc00::/7")
_RFC1918 = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def is_local_host(host: str) -> bool:
    """True for `localhost` and loopback IP addresses; IPv4-mapped IPv6 and anything else is not."""
    if host.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return False
    return address.is_loopback
