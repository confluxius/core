"""TCP transport: one stream connection; failures become OSError without OS text.

With `on_demand` (HTTP) the server may end the connection at any time: that is `PeerClosed`,
and the next write builds a new connection. Without it (Modbus TCP) it is a failure."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import ssl
from typing import NoReturn, Protocol

from confluxius.core.clock import Clock, within
from confluxius.core.endpoints import tcp_key
from confluxius.core.transport import PeerClosed
from confluxius.transports.resolver import ResolveFailed, is_ip_literal
from confluxius.transports.tls import TlsFingerprintMismatch, check_fingerprint, client_context

_DISCARD_WAIT = 0.05
_DISCARD_ROUNDS = 64  # a peer that never stops sending must not keep a flush busy for ever

# what a peer that ended or reset the connection looks like to the stream
_PEER_GONE = (
    asyncio.IncompleteReadError,
    ConnectionError,
    ssl.SSLEOFError,
    ssl.SSLZeroReturnError,
)


class _Resolving(Protocol):
    async def resolve(
        self, clock: Clock, host: str, port: int, timeout: float
    ) -> tuple[str, ...]: ...


def _error(code: int | None) -> OSError:
    """An OSError that carries the errno and no text."""
    return OSError() if code is None else OSError(code, "")


def _clean(exc: BaseException) -> OSError:
    """The error without its text. An ssl error keeps its own type (its errno is an SSL code,
    not an OS code, and a log shows only the type); other errors keep their errno."""
    if isinstance(exc, ssl.SSLError):
        return type(exc)()
    return _error(getattr(exc, "errno", None))


class TcpTransport:
    def __init__(
        self,
        clock: Clock,
        host: str,
        port: int,
        *,
        connect_timeout: float = 5.0,
        resolver: _Resolving | None = None,
        tls: bool = False,
        tls_ca_file: str = "",
        fingerprint: bytes | None = None,
        on_demand: bool = False,
        byte_seconds: float = 0.0,
    ) -> None:
        self._clock = clock
        self._host = host
        self._port = port
        self._connect_timeout = connect_timeout
        self._resolver = resolver
        self._tls = tls
        self._tls_ca_file = tls_ca_file
        self._fingerprint = fingerprint
        self._on_demand = on_demand
        self._byte_seconds = byte_seconds  # of the serial bus behind the connection, if any
        self._context: ssl.SSLContext | None = None
        self._keys = frozenset({tcp_key(host, port)})
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._generation = 0
        self._shut = True  # closed (or never opened): a write must not build a connection

    @property
    def keys(self) -> frozenset[str]:
        return self._keys

    @property
    def byte_seconds(self) -> float:
        return self._byte_seconds

    @property
    def connect_seconds(self) -> float:
        return self._connect_timeout if self._on_demand else 0.0

    async def open(self) -> None:
        await self.close(timeout=self._connect_timeout)
        await self._connect()

    async def _connect(self) -> None:
        """Build a connection within one deadline for resolution, connecting and the handshake."""
        generation = self._generation
        try:
            reader, writer = await within(self._clock, self._establish(), self._connect_timeout)
        except TimeoutError:
            raise
        except (ResolveFailed, TlsFingerprintMismatch):
            raise  # these keep their type; both carry no text
        except OSError as exc:
            raise _clean(exc) from None
        if generation != self._generation:  # close() ran while connecting
            writer.close()
            raise _error(errno.ECONNABORTED)
        self._reader, self._writer = reader, writer
        self._shut = False

    async def _establish(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if "%" in self._host:  # a zone id needs a lookup in the default executor: unsupported
            raise ResolveFailed
        context = self._ssl_context()
        addresses = await self._addresses()
        last: OSError | None = None
        for address in addresses:
            try:
                reader, writer = await asyncio.open_connection(
                    address,
                    self._port,
                    ssl=context,
                    server_hostname=self._host if context is not None else None,
                )
            except OSError as exc:  # includes ssl.SSLError
                last = _clean(exc)
                continue
            if self._fingerprint is not None:
                try:
                    check_fingerprint(writer.get_extra_info("ssl_object"), self._fingerprint)
                except BaseException:
                    writer.close()
                    raise
            return reader, writer
        raise last if last is not None else ResolveFailed()

    def _ssl_context(self) -> ssl.SSLContext | None:
        if not self._tls:
            return None
        if self._context is None:  # built once, at the first open
            self._context = client_context(self._tls_ca_file, self._fingerprint)
        return self._context

    async def _addresses(self) -> tuple[str, ...]:
        if self._resolver is not None:
            return await self._resolver.resolve(
                self._clock, self._host, self._port, self._connect_timeout
            )
        if is_ip_literal(self._host):
            return (self._host,)
        raise ResolveFailed

    async def close(self, timeout: float) -> bool:
        self._generation += 1
        self._shut = True
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is None:
            return True
        # closing never raises; the socket is closed anyway
        with contextlib.suppress(Exception):
            writer.close()
            await within(self._clock, writer.wait_closed(), timeout)
        return True

    def _forget(self) -> None:
        """Drop the connection without waiting; the next write builds a new one."""
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is not None:
            with contextlib.suppress(Exception):
                writer.close()

    def _lost(self, generation: int, exc: BaseException) -> NoReturn:
        """The stream ended or failed under a call."""
        if generation != self._generation:  # close() ran meanwhile: not the peer's doing
            raise _error(errno.ECONNABORTED) from None
        if self._on_demand:
            self._forget()
            raise PeerClosed from None
        code = None if isinstance(exc, ssl.SSLError) else getattr(exc, "errno", None)
        raise _error(code or errno.ECONNRESET) from None

    async def write(self, data: bytes) -> None:
        generation = self._generation
        if self._on_demand and not self._shut:
            reader = self._reader
            if self._writer is None or (reader is not None and reader.at_eof()):
                self._forget()
                await self._connect()
                generation = self._generation
        writer = self._need_writer()
        try:
            writer.write(data)
            await within(self._clock, writer.drain(), self._connect_timeout)
        except TimeoutError:
            raise
        except _PEER_GONE as exc:
            self._lost(generation, exc)
        except OSError as exc:
            raise _clean(exc) from None

    async def read(self, size: int, timeout: float) -> bytes:
        reader = self._need_reader()
        generation = self._generation
        try:
            return await within(self._clock, reader.readexactly(size), timeout)
        except TimeoutError:
            raise
        except _PEER_GONE as exc:
            self._lost(generation, exc)
        except OSError as exc:
            raise _clean(exc) from None

    async def read_some(self, timeout: float) -> bytes:
        reader = self._need_reader()
        generation = self._generation
        try:
            data = await within(self._clock, reader.read(4096), timeout)
        except TimeoutError:
            return b""
        except _PEER_GONE as exc:
            self._lost(generation, exc)
        except OSError as exc:
            raise _clean(exc) from None
        if not data:  # the peer closed the connection
            self._lost(generation, ConnectionResetError(errno.ECONNRESET))
        return data

    async def discard_input(self) -> None:
        if self._on_demand:
            # after a timeout or a frame error the state of an HTTP/1.1 connection is unknown
            self._forget()
            return
        for _ in range(_DISCARD_ROUNDS):
            if not await self.read_some(_DISCARD_WAIT):
                return

    async def drain_input(self) -> None:
        if self._on_demand:
            await self._drain_on_demand()
            return
        for _ in range(_DISCARD_ROUNDS):
            if not await self.read_some(0.0):
                return

    async def _drain_on_demand(self) -> None:
        """Never raises: stale bytes or an ended connection are dropped with the connection."""
        if self._reader is None:
            return
        try:
            data = await self.read_some(0.0)
        except (PeerClosed, OSError):
            self._forget()
            return
        if data:
            self._forget()

    def _need_reader(self) -> asyncio.StreamReader:
        if self._reader is None:
            raise _error(errno.ENOTCONN)
        return self._reader

    def _need_writer(self) -> asyncio.StreamWriter:
        if self._writer is None:
            raise _error(errno.ENOTCONN)
        return self._writer
