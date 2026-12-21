"""Byte transport under a communication session, and the timing helpers for serial lines."""

from __future__ import annotations

from typing import Protocol

# Serial line specification V1.02, section 2.5.1.1: above 19200 baud the silent interval between
# frames (t3.5) is fixed at 1.750 ms; at or below it is 3.5 character times.
FIXED_FRAME_GAP = 0.00175
FIXED_GAP_ABOVE_BAUD = 19200


class PeerClosed(Exception):
    """The peer ended a connection that is rebuilt on demand."""


class DatagramTransport(Protocol):
    """Receives whole datagrams (multicast); what a `multicast` resource needs."""

    @property
    def keys(self) -> frozenset[str]:
        """Endpoint keys for uniqueness of resources."""
        ...

    async def open(self) -> None:
        """Raise OSError if the endpoint is not reachable."""
        ...

    async def close(self, timeout: float) -> bool:
        """Never raises; False if a worker did not end in time."""
        ...

    async def receive(self, timeout: float) -> bytes | None:
        """The next datagram; None after `timeout` seconds; OSError on a socket error."""
        ...


class Transport(Protocol):
    @property
    def keys(self) -> frozenset[str]:
        """Endpoint keys for uniqueness of resources."""
        ...

    @property
    def byte_seconds(self) -> float:
        """Wire time per byte; 0.0 for network links."""
        ...

    @property
    def connect_seconds(self) -> float:
        """Longest a write may spend on building a connection first; 0.0 if it never does."""
        ...

    async def open(self) -> None:
        """Raise OSError if the endpoint is not reachable."""
        ...

    async def close(self, timeout: float) -> bool:
        """Never raises. True for a transport that was never opened; False if a worker did
        not end in time."""
        ...

    async def write(self, data: bytes) -> None:
        """Raise OSError on failure."""
        ...

    async def read(self, size: int, timeout: float) -> bytes:
        """Return exactly `size` bytes; raise TimeoutError or OSError."""
        ...

    async def read_some(self, timeout: float) -> bytes:
        """Wait up to `timeout` for the first byte, then return everything buffered at that
        moment; b"" on timeout; `timeout=0.0` returns at once with what is buffered."""
        ...

    async def discard_input(self) -> None:
        """Drop what is buffered and, where the transport cannot tell what is still on its way
        (a network stream), wait until the line has been quiet for a short while. Used after
        a timeout or a failed frame, where a late answer may still arrive."""
        ...

    async def drain_input(self) -> None:
        """Drop only what is buffered at this moment, without waiting for anything. The
        session calls it before the first telegram of every transaction, so it must cost
        no real time."""
        ...


def byte_seconds(baudrate: int, bytesize: int, parity: str, stopbits: int) -> float:
    """Wire time of one byte: start bit, data bits, optional parity bit, stop bits."""
    bits = 1 + bytesize + (0 if parity == "N" else 1) + stopbits
    return bits / baudrate


def frame_gap(baudrate: int, seconds_per_byte: float) -> float:
    """Silent interval between two frames on a serial line."""
    if baudrate > FIXED_GAP_ABOVE_BAUD:
        return FIXED_FRAME_GAP
    return 3.5 * seconds_per_byte
