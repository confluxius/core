"""The Bluetooth radio over a stand-in for the library `bleak`."""

import asyncio
import enum
import logging
import subprocess
import sys
import types

import pytest

from confluxius.core.log_subject import SUBJECT
from confluxius.core.radio import RADIO_PROBLEMS, PeerFailed, PeerNotFound, RadioUnavailable
from confluxius.transports import bluetooth
from confluxius.transports.bluetooth import BluetoothTransport

ADDRESS = "AA:BB:CC:DD:EE:01"


class Reason(enum.Enum):
    NO_BLUETOOTH = 1
    NO_BLE_CENTRAL_ROLE = 2
    POWERED_OFF = 3
    DENIED_BY_SYSTEM = 5


class BleakError(Exception):
    pass


class NotAvailable(BleakError):
    def __init__(self, reason):
        super().__init__("x")
        self.reason = reason


class NotFound(BleakError):
    pass


class DBusError(BleakError):
    def __init__(self, name, details=None):
        super().__init__(name)
        self.dbus_error = name
        self.dbus_error_details = details


class Library:
    """The state of the pretended library: what the next calls do and what happened."""

    def __init__(self):
        self.scan_error = None
        self.connect_error = None
        self.write_error = None
        self.disconnect_error = None
        self.library_says = []  # what the library logs while it connects
        self.connect_waits = False
        self.heard = []  # (address, name, rssi)
        self.log = []
        self.clients = []

    def announce(self, callback):
        for address, name, rssi in self.heard:
            callback(
                types.SimpleNamespace(address=address, name=name),
                types.SimpleNamespace(local_name=name, rssi=rssi),
            )

    def talk(self):
        for level, text, *values in self.library_says:
            logging.getLogger("bleak.backends.bluezdbus.client").log(level, text, *values)

    @staticmethod
    def fail(error):
        if error:
            raise error

    def modules(self):
        lib = self

        class Scanner:
            def __init__(self, detection_callback=None, *, bluez=None):
                self.callback = detection_callback
                lib.adapter = bluez

            async def start(self):
                if lib.scan_error:
                    raise lib.scan_error
                lib.log.append("scan")
                lib.announce(self.callback)

            async def stop(self):
                lib.log.append("scan end")

            async def __aenter__(self):
                await self.start()
                return self

            async def __aexit__(self, *exc):
                await self.stop()

        class Client:
            def __init__(self, address, disconnected_callback=None, *, timeout, bluez=None):
                self.address, self.gone = address, disconnected_callback
                self.notify = {}
                lib.clients.append(self)

            async def connect(self):
                lib.log.append("connect")
                lib.talk()
                if lib.connect_waits:
                    await asyncio.Event().wait()
                lib.fail(lib.connect_error)

            async def start_notify(self, characteristic, callback):
                self.notify[characteristic] = callback

            async def write_gatt_char(self, characteristic, data, response):
                if lib.write_error:
                    raise lib.write_error
                lib.log.append((characteristic, bytes(data), response))

            async def disconnect(self):
                lib.log.append("disconnect")
                lib.fail(lib.disconnect_error)

        main = types.ModuleType("bleak")
        main.BleakScanner, main.BleakClient = Scanner, Client
        exc = types.ModuleType("bleak.exc")
        exc.BleakError = BleakError
        exc.BleakBluetoothNotAvailableError = NotAvailable
        exc.BleakBluetoothNotAvailableReason = Reason
        exc.BleakDeviceNotFoundError = NotFound
        exc.BleakDBusError = DBusError
        return {"bleak": main, "bleak.exc": exc}


@pytest.fixture
def lib(monkeypatch):
    library = Library()
    for name, module in library.modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    return library


def test_import_is_lazy():
    code = (
        "import sys; import confluxius.transports.bluetooth as b; b.BluetoothTransport();"
        "print('bleak' in sys.modules, 'dbus_fast' in sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.split() == ["False", "False"]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (NotAvailable(Reason.NO_BLUETOOTH), "bluetooth_missing"),
        (NotAvailable(Reason.NO_BLE_CENTRAL_ROLE), "bluetooth_missing"),
        (BleakError("adapter 'hci7' not found"), "bluetooth_missing"),
        (DBusError("org.freedesktop.DBus.Error.ServiceUnknown"), "bluetooth_service"),
        (DBusError("org.freedesktop.DBus.Error.NameHasNoOwner"), "bluetooth_service"),
        (FileNotFoundError(2, "x"), "bluetooth_service"),
        (NotAvailable(Reason.POWERED_OFF), "bluetooth_off"),
        (DBusError("org.bluez.Error.NotReady"), "bluetooth_off"),
        (NotAvailable(Reason.DENIED_BY_SYSTEM), "bluetooth_denied"),
        (DBusError("org.freedesktop.DBus.Error.AccessDenied"), "bluetooth_denied"),
        (PermissionError(13, "x"), "bluetooth_denied"),
    ],
)
def test_open_names_the_problem(lib, error, reason):
    lib.scan_error = error
    with pytest.raises(RadioUnavailable) as caught:
        asyncio.run(BluetoothTransport().open())
    assert caught.value.reason == reason
    assert reason in RADIO_PROBLEMS


def test_open_and_close(lib):
    async def main():
        radio = BluetoothTransport("hci1")
        await radio.open()
        return await radio.close(1.0), radio.keys

    assert asyncio.run(main()) == (True, frozenset({"bluetooth:hci1"}))
    assert lib.adapter == {"adapter": "hci1"}


def test_search_returns_each_device_once(lib):
    lib.heard = [
        ("aa:bb:cc:dd:ee:01", "P-24100BNN160-1", -70),
        (ADDRESS, "P-24100BNN160-1", -60),
        ("AA:BB:CC:DD:EE:02", None, -90),
        ("AA:BB:CC:DD:EE:03", "a\x00b\n" + "x" * 300, -80),
    ]
    found = {a.address: a for a in asyncio.run(BluetoothTransport().search(0.01))}
    assert len(found) == 3
    assert found[ADDRESS].rssi == -60
    assert found["AA:BB:CC:DD:EE:02"].name == ""
    odd = found["AA:BB:CC:DD:EE:03"].name
    assert odd.startswith("abx") and len(odd) == 64


def test_a_name_heard_once_is_kept(lib):
    # not every packet carries the name
    lib.heard = [(ADDRESS, "HY24314B-1", -70), (ADDRESS, None, -60)]
    [only] = asyncio.run(BluetoothTransport().search(0.01))
    assert (only.name, only.rssi) == ("HY24314B-1", -60)


def test_search_and_connection_exclude_each_other(lib):
    async def main():
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        search = asyncio.create_task(BluetoothTransport().search(0.01))
        await asyncio.sleep(0.05)
        assert "scan" not in lib.log
        await peer.disconnect()
        await peer.disconnect()  # idempotent: the lock is not released twice
        await search

    asyncio.run(main())
    assert lib.log == ["connect", "disconnect", "scan", "scan end"]


def test_a_peer_writes_and_receives(lib):
    async def main():
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        await peer.subscribe("ffe1")
        await peer.write("ffe1", b"\x01", response=False)
        callback = lib.clients[0].notify["ffe1"]
        callback(None, bytearray(b"ab"))
        callback(None, bytearray(b"c"))
        got = [await peer.receive(), await peer.receive()]
        await peer.disconnect()
        return got

    assert asyncio.run(main()) == [b"ab", b"c"]
    assert ("ffe1", b"\x01", False) in lib.log


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (NotFound("x"), PeerNotFound),
        (TimeoutError(), PeerNotFound),
        (DBusError("org.bluez.Error.Failed"), PeerFailed),
        (EOFError(), PeerFailed),
        (NotAvailable(Reason.POWERED_OFF), RadioUnavailable),
        (DBusError("org.bluez.Error.NotReady"), RadioUnavailable),
    ],
)
def test_failures_become_our_errors(lib, error, expected):
    lib.connect_error = error

    async def main():
        radio = BluetoothTransport()
        with pytest.raises(expected) as caught:
            await radio.connect(ADDRESS, 5)
        assert caught.value.__cause__ is None and ADDRESS not in str(caught.value)
        await asyncio.wait_for(radio.search(0.01), 1)  # the radio is free again

    asyncio.run(main())


def test_a_failed_write(lib):
    lib.write_error = DBusError("org.bluez.Error.Failed")

    async def main():
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        with pytest.raises(PeerFailed):
            await peer.write("ffe1", b"x", response=True)
        await peer.disconnect()

    asyncio.run(main())


def test_drop_while_waiting(lib):
    async def main():
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        waiting = asyncio.create_task(peer.receive())
        await asyncio.sleep(0)
        lib.clients[0].gone(lib.clients[0])
        with pytest.raises(PeerFailed):
            await asyncio.wait_for(waiting, 1)
        with pytest.raises(PeerFailed):
            await asyncio.wait_for(peer.receive(), 1)
        await peer.disconnect()

    asyncio.run(main())


def test_cancelled_connect_releases_the_radio(lib):
    lib.connect_waits = True

    async def main():
        radio = BluetoothTransport()
        task = asyncio.create_task(radio.connect(ADDRESS, 5))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(radio.search(0.01), 1)

    asyncio.run(main())
    assert "disconnect" in lib.log


def test_library_log_is_silent(lib):
    seen = []

    class Keep(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    handler = Keep()
    logging.getLogger().addHandler(handler)
    try:
        asyncio.run(BluetoothTransport().open())
        logging.getLogger("bleak.backends.bluezdbus.client").warning("dev_AA_BB_CC_DD_EE_01")
        logging.getLogger("dbus_fast.message_bus").error("dev_AA_BB_CC_DD_EE_01")
    finally:
        logging.getLogger().removeHandler(handler)
    assert seen == []


def test_bytes_are_not_for_a_radio():
    async def main():
        radio = BluetoothTransport()
        for call in (radio.write(b"x"), radio.read(1, 0.1), radio.read_some(0.1)):
            with pytest.raises(OSError):
                await call
        await radio.discard_input()
        await radio.drain_input()

    asyncio.run(main())
    assert bluetooth.BluetoothTransport().byte_seconds == 0.0


def detail_of(lib, error):
    lib.connect_error = error

    async def main():
        with pytest.raises((PeerFailed, PeerNotFound)) as caught:
            await BluetoothTransport().connect(ADDRESS, 5)
        return str(caught.value)

    return asyncio.run(main())


FAILED = "org.bluez.Error.Failed"


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        (
            DBusError(FAILED, "le-connection-abort-by-remote"),
            f"DBusError {FAILED} (le-connection-abort-by-remote)",
        ),
        (
            DBusError(FAILED, "ATT error: 0x0e (Unlikely Error)"),
            f"DBusError {FAILED} (ATT error: 0x0e (Unlikely Error))",
        ),
        (DBusError(FAILED), f"DBusError {FAILED}"),
        (
            BleakError("failed to discover services, device disconnected"),
            "BleakError (failed to discover services, device disconnected)",
        ),
        (NotFound(f"Device with address {ADDRESS} was not found."), "NotFound"),
        (TimeoutError(), "TimeoutError"),
        (EOFError(), "EOFError"),
        # a text that could name a device stays inside
        (DBusError(FAILED, "dev_AA_BB_CC_DD_EE_01"), f"DBusError {FAILED}"),
        (DBusError(f"/org/bluez/{ADDRESS}"), "DBusError"),
        (BleakError("P-24100BNN160-A00818 is gone"), "BleakError"),
        (BleakError("AA:BB:CC:DD:EE:FF"), "BleakError"),
    ],
)
def test_the_cause_without_the_device(lib, error, detail):
    assert detail_of(lib, error) == detail


def test_the_cause_tells_what_the_library_noticed(lib):
    lib.library_says = [
        (logging.DEBUG, 'skipping calling "Connect" since %s is already connected', "/dev_AA_BB"),
        (logging.DEBUG, "retry due to le-connection-abort-by-local"),
        (logging.DEBUG, "retry due to le-connection-abort-by-local"),
        (logging.DEBUG, "Connecting to BlueZ path %s", "/dev_AA_BB"),
        (logging.WARNING, f"Failed to cancel connection (/dev_AA_BB): {ADDRESS}"),
    ]
    assert detail_of(lib, EOFError()) == (
        "EOFError; already connected, retried by the library, retried by the library, "
        "cancelling failed"
    )


def test_a_failed_disconnect_is_logged(lib, caplog):
    caplog.set_level(logging.INFO)
    lib.disconnect_error = DBusError(FAILED, "dev_AA_BB_CC_DD_EE_01")

    async def main():
        token = SUBJECT.set("battery_1/main")
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        await peer.disconnect()
        SUBJECT.reset(token)
        await asyncio.wait_for(BluetoothTransport().search(0.01), 1)  # free all the same

    asyncio.run(main())
    assert f"bluetooth battery_1/main: disconnecting failed: DBusError {FAILED}" in caplog.text
    assert "AA_BB" not in caplog.text
