"""A pretended Bluetooth radio with pretended devices, for tests of everything above it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from confluxius.core.clock import Clock
from confluxius.core.endpoints import bluetooth_key
from confluxius.core.radio import Advertisement, PeerFailed, PeerNotFound, RadioUnavailable

Answer = Callable[[str, bytes], Sequence[bytes]]


@dataclass
class MemoryDevice:
    """`answer` gets characteristic and request and returns the pieces of the notification."""

    name: str
    answer: Answer = lambda _characteristic, _data: ()
    rssi: int = -60
    present: bool = True
    refuses: bool = False  # connecting fails
    drops: bool = False  # the connection breaks off instead of an answer
    refusals: int = 0  # so many connections fail, then they work
    breaks: int = 0  # so many connections break off, then they last
    attempts: int = 0  # connections tried
    subscribed: list[str] = field(default_factory=list)
    written: list[tuple[str, bytes, bool]] = field(default_factory=list)


class _MemoryPeer:
    def __init__(self, radio: MemoryRadio, address: str) -> None:
        self._radio = radio
        self._address = address
        self._device = radio.devices[address]
        self._device.subscribed.clear()
        self._pieces: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._open = True

    def _check(self) -> None:
        if self._radio.problem:
            raise RadioUnavailable(self._radio.problem)
        if not self._open:
            raise PeerFailed

    async def subscribe(self, characteristic: str) -> None:
        self._check()
        self._device.subscribed.append(characteristic)

    async def write(self, characteristic: str, data: bytes, *, response: bool) -> None:
        self._check()
        self._device.written.append((characteristic, data, response))
        if self._device.drops or self._device.breaks > 0:
            self._device.breaks -= 1
            self._pieces.put_nowait(None)
            return
        for piece in self._device.answer(characteristic, data):
            self._pieces.put_nowait(piece)

    async def receive(self) -> bytes:
        piece = await self._pieces.get()
        if piece is None:
            raise PeerFailed("broken off")
        return piece

    async def disconnect(self) -> None:
        if self._open:
            self._open = False
            self._radio.connected.discard(self._address)
            self._radio.disconnects += 1
            self._radio.lock.release()


class MemoryRadio:
    """`problem` (one of RADIO_PROBLEMS) switches the radio off; `connected` holds the
    addresses connected now, `most` how many there ever were at a time."""

    def __init__(self, clock: Clock, devices: dict[str, MemoryDevice], *, device: str = "") -> None:
        self._clock = clock
        self.devices = devices
        self._keys = frozenset({bluetooth_key(device)})
        self.problem = ""
        self.connect_time = 1.0
        self.connected: set[str] = set()
        self.most = 0
        self.connects = 0
        self.disconnects = 0
        self.searches = 0
        self.lock = asyncio.Lock()

    @property
    def keys(self) -> frozenset[str]:
        return self._keys

    @property
    def byte_seconds(self) -> float:
        return 0.0

    @property
    def connect_seconds(self) -> float:
        return 0.0

    def _check(self) -> None:
        if self.problem:
            raise RadioUnavailable(self.problem)

    async def open(self) -> None:
        self._check()

    async def close(self, timeout: float) -> bool:
        return True

    async def search(self, seconds: float) -> list[Advertisement]:
        async with self.lock:
            self._check()
            await self._clock.sleep(seconds)
            self.searches += 1
            return [
                Advertisement(address, item.name, item.rssi)
                for address, item in self.devices.items()
                if item.present
            ]

    async def connect(self, address: str, timeout: float) -> _MemoryPeer:
        await self.lock.acquire()
        try:
            self._check()
            item = self.devices.get(address)
            if item is None or not item.present:
                await self._clock.sleep(timeout)
                raise PeerNotFound
            item.attempts += 1
            await self._clock.sleep(self.connect_time)
            self._check()
            if item.refuses or item.refusals > 0:
                item.refusals -= 1
                raise PeerFailed
        except BaseException:
            self.lock.release()
            raise
        self.connected.add(address)
        self.connects += 1
        self.most = max(self.most, len(self.connected))
        return _MemoryPeer(self, address)

    async def write(self, data: bytes) -> None:
        raise OSError

    async def read(self, size: int, timeout: float) -> bytes:
        raise OSError

    async def read_some(self, timeout: float) -> bytes:
        raise OSError

    async def discard_input(self) -> None:
        """Nothing is buffered."""

    async def drain_input(self) -> None:
        """Nothing is buffered."""
