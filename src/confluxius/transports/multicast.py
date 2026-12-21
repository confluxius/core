"""Multicast transport: receives whole UDP datagrams of one group on a shared port; never sends.

Several receivers (and other programs on the host) may listen on the same port: the socket sets
`SO_REUSEADDR` and, where available, `SO_REUSEPORT`. Linux binds to the group address, so no
unicast datagram and no other group reaches the socket; Windows cannot bind to a multicast
address and binds to the wildcard address."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import socket
import struct
import sys

from confluxius.core.endpoints import multicast_key

# the largest datagram there is: Windows reports one that does not fit as an error
_BUFFER = 65535


class MulticastTransport:
    def __init__(
        self,
        group: str,
        port: int,
        interface: str = "",
        *,
        windows: bool = sys.platform == "win32",
    ) -> None:
        self._group = group
        self._port = port
        self._interface = interface
        self._windows = windows
        self._keys = frozenset({multicast_key(group, port, interface)})
        self._sock: socket.socket | None = None
        self._pending: asyncio.Future[bytes] | None = None

    @property
    def keys(self) -> frozenset[str]:
        return self._keys

    async def open(self) -> None:
        await self.close(timeout=1.0)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            sock.setblocking(False)
            sock.bind(("" if self._windows else self._group, self._port))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, self._membership())
        except OSError as exc:
            sock.close()
            raise OSError(exc.errno, "") from None
        self._sock = sock

    def _membership(self) -> bytes:
        return struct.pack(
            "4s4s",
            socket.inet_aton(self._group),
            socket.inet_aton(self._interface or "0.0.0.0"),
        )

    async def close(self, timeout: float) -> bool:
        sock, self._sock = self._sock, None
        pending, self._pending = self._pending, None
        if pending is not None:
            pending.cancel()
        if sock is None:
            return True
        with contextlib.suppress(OSError):
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_DROP_MEMBERSHIP, self._membership())
        sock.close()
        return True

    async def receive(self, timeout: float) -> bytes | None:
        sock = self._sock
        if sock is None:
            raise OSError(errno.ENOTCONN, "")
        loop = asyncio.get_running_loop()
        pending = self._pending = asyncio.ensure_future(loop.sock_recv(sock, _BUFFER))
        try:
            return await asyncio.wait_for(asyncio.shield(pending), timeout)
        except TimeoutError:
            pending.cancel()
            return None
        except asyncio.CancelledError:
            if pending.cancelled() and self._sock is not sock:  # close() ran under the call
                raise OSError(errno.ECONNABORTED, "") from None
            pending.cancel()
            raise
        except OSError as exc:
            raise OSError(exc.errno, "") from None
        finally:
            if self._pending is pending:
                self._pending = None
