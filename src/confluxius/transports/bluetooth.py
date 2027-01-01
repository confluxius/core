"""Bluetooth Low Energy over BlueZ: the only place that knows the library `bleak`.

The library is imported on the first use of a radio, never at the start of a platform without
Bluetooth devices. confluxius only uses a radio that is switched on; it never switches one on."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import re
import unicodedata
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any
from weakref import WeakKeyDictionary

from confluxius.core.endpoints import bluetooth_key
from confluxius.core.log_subject import SUBJECT
from confluxius.core.radio import Advertisement, PeerFailed, PeerNotFound, RadioUnavailable

log = logging.getLogger(__name__)

MAX_NAME = 64
DISCONNECT_SECONDS = 5.0

_REASONS = {
    "NO_BLUETOOTH": "bluetooth_missing",
    "NO_BLE_CENTRAL_ROLE": "bluetooth_missing",
    "POWERED_OFF": "bluetooth_off",
    "DENIED_BY_USER": "bluetooth_denied",
    "DENIED_BY_SYSTEM": "bluetooth_denied",
    "DENIED_BY_UNKNOWN": "bluetooth_denied",
}
_DBUS_ERRORS = {
    "org.freedesktop.DBus.Error.ServiceUnknown": "bluetooth_service",
    "org.freedesktop.DBus.Error.NameHasNoOwner": "bluetooth_service",
    "org.freedesktop.DBus.Error.NoReply": "bluetooth_service",
    "org.freedesktop.DBus.Error.AccessDenied": "bluetooth_denied",
    "org.bluez.Error.NotReady": "bluetooth_off",
}

# what a text of the library must look like to get into the log: no digits, colons, underscores or
# slashes, so neither an address nor a path nor a serial number fits
_HARMLESS = re.compile(r"[A-Za-z][A-Za-z ,.()-]*|ATT error: 0x[0-9a-f]{2}( \([A-Za-z -]+\))?")
_ERROR_NAME = re.compile(r"[A-Za-z]+(\.[A-Za-z]+)+")

# the library tells these only its log, with the address in the text; ours names them itself
_LIBRARY_LOGGER = "bleak.backends.bluezdbus.client"
_REMARKS = {
    'skipping calling "Connect"': "already connected",
    "retry due to le-connection-abort-by-local": "retried by the library",
    "Failed to cancel connection": "cancelling failed",
}
_remarks: ContextVar[list[str] | None] = ContextVar("bluetooth_remarks", default=None)

# one user of a radio at a time: a search and a connection disturb each other. The setup wizard
# opens a radio of its own beside a running resource, so the lock belongs to the radio.
_locks: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = WeakKeyDictionary()


def _lock(device: str) -> asyncio.Lock:
    return _locks.setdefault(asyncio.get_running_loop(), {}).setdefault(device, asyncio.Lock())


class _Remarks(logging.Handler):
    """Collects what the library says about the connection the current task is making."""

    def emit(self, record: logging.LogRecord) -> None:
        heard = _remarks.get()
        if heard is None:
            return
        text = str(record.msg)
        heard.extend(remark for start, remark in _REMARKS.items() if text.startswith(start))


def _cause(error: Exception) -> str:
    """The error for the log, without anything that could name a device."""
    from bleak.exc import BleakDBusError, BleakDeviceNotFoundError, BleakError

    parts = [type(error).__name__]
    text = ""
    if isinstance(error, BleakDBusError):
        if _ERROR_NAME.fullmatch(error.dbus_error):
            parts.append(error.dbus_error)
        with contextlib.suppress(Exception):  # the library interprets whatever the bus sent
            text = str(error.dbus_error_details or "")
    elif isinstance(error, BleakError) and not isinstance(error, BleakDeviceNotFoundError):
        text = str(error)
    if _HARMLESS.fullmatch(text):
        parts.append(f"({text})")
    remarks = _remarks.get()
    return " ".join(parts) + ("; " + ", ".join(remarks) if remarks else "")


def _library() -> Any:
    """The library, imported now. Its messages name the address of the device: none gets out."""
    for name in ("bleak", "dbus_fast"):
        logger = logging.getLogger(name)
        if logger.propagate:
            logger.propagate = False
            logger.addHandler(logging.NullHandler())
            if name == "bleak":
                talker = logging.getLogger(_LIBRARY_LOGGER)
                talker.setLevel(logging.DEBUG)
                talker.addHandler(_Remarks())
    import bleak

    return bleak


def _reason(error: Exception) -> str | None:
    """Why the radio cannot be used, or None if the error is about something else."""
    from bleak.exc import BleakBluetoothNotAvailableError, BleakDBusError

    if isinstance(error, BleakBluetoothNotAvailableError):
        return _REASONS.get(error.reason.name, "bluetooth_service")
    if isinstance(error, BleakDBusError):
        return _DBUS_ERRORS.get(error.dbus_error)
    if isinstance(error, PermissionError):
        return "bluetooth_denied"
    if isinstance(error, OSError) and not isinstance(error, TimeoutError):
        return "bluetooth_service"  # no system bus, or it went away
    return None


def _unnamed(error: Exception) -> str:
    """The reason for an error of the radio that has no code of its own."""
    from bleak.exc import BleakError

    if isinstance(error, BleakError):
        return "bluetooth_missing"  # an unknown adapter
    # only the kind of the error: its text may name a device
    log.warning("unexpected Bluetooth error: %s", type(error).__name__)
    return "bluetooth_service"


def _ignore(_device: Any, _data: Any) -> None:
    """For a search whose result nobody needs; the library insists on two parameters."""


@contextlib.contextmanager
def _radio_errors() -> Iterator[None]:
    """For calls that concern only the radio: whatever fails there is a problem of the radio."""
    problem = ""
    try:
        yield
    except Exception as error:  # noqa: BLE001 - the library has many; none may get out
        problem = _reason(error) or _unnamed(error)
    if problem:
        raise RadioUnavailable(problem)


@contextlib.contextmanager
def _peer_errors() -> Iterator[None]:
    """For calls that concern a device. Raised outside the except block: the texts of the
    library name the address and must not hang on as context."""
    from bleak.exc import BleakDeviceNotFoundError

    failure: Exception | None = None
    try:
        yield
    except Exception as error:  # noqa: BLE001 - see `_radio_errors`
        problem = _reason(error)
        if problem is not None:
            failure = RadioUnavailable(problem)
        elif isinstance(error, (BleakDeviceNotFoundError, TimeoutError)):
            failure = PeerNotFound(_cause(error))
        else:
            failure = PeerFailed(_cause(error))
    if failure is not None:
        raise failure


def _clean(name: str | None) -> str:
    """A name from the air: without control characters and of a bounded length."""
    shown = "".join(c for c in (name or "") if not unicodedata.category(c).startswith("C"))
    return shown.strip()[:MAX_NAME]


async def _hang_up(client: Any) -> None:
    """Disconnect whatever happens to the caller; bounded, and it never raises."""

    async def work() -> None:
        try:
            await asyncio.wait_for(client.disconnect(), DISCONNECT_SECONDS)
        except Exception as error:  # noqa: BLE001 - the caller goes on without this device
            log.info("bluetooth %s: disconnecting failed: %s", SUBJECT.get(), _cause(error))

    task = asyncio.ensure_future(work())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task  # bounded: the device must be free for the maker's app
        raise


class _Peer:
    def __init__(self, client: Any, lock: asyncio.Lock) -> None:
        self._client = client
        self._lock = lock
        self._pieces: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._open = True

    def dropped(self) -> None:
        """The device ended the connection."""
        self._pieces.put_nowait(None)

    async def subscribe(self, characteristic: str) -> None:
        with _peer_errors():
            await self._client.start_notify(
                characteristic, lambda _, data: self._pieces.put_nowait(bytes(data))
            )

    async def write(self, characteristic: str, data: bytes, *, response: bool) -> None:
        with _peer_errors():
            await self._client.write_gatt_char(characteristic, data, response=response)

    async def receive(self) -> bytes:
        piece = await self._pieces.get()
        if piece is None:
            self._pieces.put_nowait(None)  # the next call ends as well
            raise PeerFailed("broken off")
        return piece

    async def disconnect(self) -> None:
        if not self._open:
            return
        self._open = False
        try:
            await _hang_up(self._client)
        finally:
            self._lock.release()


class BluetoothTransport:
    """The radio `device` (such as hci0; empty: the first one that is switched on)."""

    def __init__(self, device: str = "") -> None:
        self._device = device
        self._keys = frozenset({bluetooth_key(device)})

    @property
    def keys(self) -> frozenset[str]:
        return self._keys

    @property
    def byte_seconds(self) -> float:
        return 0.0

    @property
    def connect_seconds(self) -> float:
        return 0.0

    def _which(self) -> dict[str, str]:
        return {"adapter": self._device} if self._device else {}

    async def open(self) -> None:
        """Check that the radio can be used, by a search that ends at once."""
        library = _library()
        async with _lock(self._device):
            with _radio_errors():
                scanner = library.BleakScanner(_ignore, bluez=self._which())
                await scanner.start()
                await scanner.stop()

    async def close(self, timeout: float) -> bool:
        return True  # nothing is held between two connections

    async def search(self, seconds: float) -> list[Advertisement]:
        library = _library()
        found: dict[str, Advertisement] = {}

        def heard(device: Any, data: Any) -> None:
            address = str(device.address).upper()
            before = found.get(address)
            name = _clean(data.local_name or device.name) or (before.name if before else "")
            found[address] = Advertisement(address, name, int(data.rssi))

        async with _lock(self._device):
            with _radio_errors():
                async with library.BleakScanner(heard, bluez=self._which()):
                    await asyncio.sleep(seconds)
        return list(found.values())

    async def connect(self, address: str, timeout: float) -> _Peer:
        library = _library()
        lock = _lock(self._device)
        await lock.acquire()
        _remarks.set([])
        connected = False
        peer: _Peer | None = None

        def gone(_: Any) -> None:
            if peer is not None:
                peer.dropped()

        client = library.BleakClient(address, gone, timeout=timeout, bluez=self._which())
        try:
            peer = _Peer(client, lock)
            with _peer_errors():
                await client.connect()
            connected = True
            return peer
        finally:
            if not connected:
                try:
                    await _hang_up(client)
                finally:
                    lock.release()

    async def write(self, data: bytes) -> None:
        raise OSError(errno.EOPNOTSUPP, "")

    async def read(self, size: int, timeout: float) -> bytes:
        raise OSError(errno.EOPNOTSUPP, "")

    async def read_some(self, timeout: float) -> bytes:
        raise OSError(errno.EOPNOTSUPP, "")

    async def discard_input(self) -> None:
        """Nothing is buffered between two connections."""

    async def drain_input(self) -> None:
        """Nothing is buffered between two connections."""
