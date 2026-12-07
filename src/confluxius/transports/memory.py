"""In-memory transport: two connected ends that deliver byte by byte like a wire."""

from __future__ import annotations

import asyncio

from confluxius.core.clock import Clock, within

_BROKEN = "memory link broken"


class _LinkState:
    def __init__(self) -> None:
        self.broken = False


class MemoryTransport:
    """One end of an in-memory link; works without a prior `open()`."""

    def __init__(
        self,
        clock: Clock,
        state: _LinkState,
        seconds_per_byte: float,
        keys: frozenset[str],
    ) -> None:
        self._clock = clock
        self._state = state
        self._seconds_per_byte = seconds_per_byte
        self._keys = keys
        self._peer: MemoryTransport | None = None
        self._buffer = bytearray()
        self._changed = asyncio.Event()
        self.opened = 0
        self.closed = 0

    @classmethod
    def pair(
        cls,
        clock: Clock,
        *,
        seconds_per_byte: float = 0.0,
        keys: frozenset[str] = frozenset({"memory"}),
    ) -> tuple[MemoryTransport, MemoryTransport]:
        state = _LinkState()
        first = cls(clock, state, seconds_per_byte, keys)
        second = cls(clock, state, seconds_per_byte, keys)
        first._peer = second
        second._peer = first
        return first, second

    @property
    def keys(self) -> frozenset[str]:
        return self._keys

    @property
    def byte_seconds(self) -> float:
        return self._seconds_per_byte

    @property
    def connect_seconds(self) -> float:
        return 0.0

    def break_link(self) -> None:
        """Make every call on both ends fail with OSError and wake running reads."""
        self._state.broken = True
        self._changed.set()
        if self._peer is not None:
            self._peer._changed.set()

    def repair(self) -> None:
        self._state.broken = False

    async def open(self) -> None:
        self.opened += 1
        self._check()

    async def close(self, timeout: float) -> bool:
        self.closed += 1
        return True

    async def write(self, data: bytes) -> None:
        self._check()
        peer = self._peer
        if peer is None:
            return
        if self._seconds_per_byte <= 0:
            peer._feed(data)
            return
        for value in data:
            await self._clock.sleep(self._seconds_per_byte)
            self._check()
            peer._feed(bytes((value,)))

    async def read(self, size: int, timeout: float) -> bytes:
        self._check()
        if len(self._buffer) < size:
            if timeout <= 0:
                raise TimeoutError
            await within(self._clock, self._wait_for(size), timeout)
        return self._take(size)

    async def read_some(self, timeout: float) -> bytes:
        self._check()
        if not self._buffer and timeout > 0:
            try:
                await within(self._clock, self._wait_for(1), timeout)
            except TimeoutError:
                return b""
        return self._take(len(self._buffer))

    async def discard_input(self) -> None:
        self._check()
        self._buffer.clear()

    async def drain_input(self) -> None:
        self._check()
        self._buffer.clear()

    def _check(self) -> None:
        if self._state.broken:
            raise OSError(_BROKEN)

    def _feed(self, data: bytes) -> None:
        self._buffer.extend(data)
        self._changed.set()

    def _take(self, size: int) -> bytes:
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    async def _wait_for(self, size: int) -> None:
        while True:
            self._check()
            if len(self._buffer) >= size:
                return
            self._changed.clear()
            await self._changed.wait()
