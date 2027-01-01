"""The Bluetooth radio with the real classes of `bleak`; only their part that talks to the system
is pretended. A stand-in for the library accepts calls that the library itself refuses."""

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import bleak
import pytest
from bleak.backends.bluezdbus import client
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.client import BaseBleakClient
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import BaseBleakScanner
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakDBusError
from bleak.uuids import normalize_uuid_str

from confluxius.core.radio import PeerFailed, RadioUnavailable
from confluxius.transports import bluetooth
from confluxius.transports.bluetooth import BluetoothTransport

ADDRESS = "AA:BB:CC:DD:EE:01"


class Scanner(BaseBleakScanner):
    def __init__(self, detection_callback, service_uuids, _mode, **_options):
        super().__init__(detection_callback, service_uuids)

    async def start(self):
        device = BLEDevice(ADDRESS, "HY24314B-1", None)
        for callback in self._ad_callbacks.values():
            callback(device, SimpleNamespace(local_name="HY24314B-1", rssi=-60))

    async def stop(self):
        """Nothing runs."""


class Client(BaseBleakClient):
    """A battery that sends back every request on its characteristic FFE1."""

    is_connected = False
    mtu_size = 23
    written: ClassVar[list] = []

    async def connect(self, pair, **_options):
        services = BleakGATTServiceCollection()
        service = BleakGATTService(None, 1, normalize_uuid_str("ffe0"))
        services.add_service(service)
        for handle, uuid in ((2, "ffe1"), (3, "ffe2")):
            uuid = normalize_uuid_str(uuid)
            services.add_characteristic(
                BleakGATTCharacteristic(None, handle, uuid, ["notify"], lambda: 20, service)
            )
        self.services = services
        self.is_connected = True
        self.notify = None

    async def disconnect(self):
        self.is_connected = False
        self._disconnected_callback()

    async def start_notify(self, characteristic, callback, **_options):
        self.notify = callback

    async def write_gatt_char(self, characteristic, data, response):
        self.written.append((characteristic.uuid[4:8], bytes(data), response))
        self.notify(bytearray(data))

    async def _unused(self, *_args, **_options):
        raise NotImplementedError

    pair = unpair = read_gatt_char = read_gatt_descriptor = _unused
    write_gatt_descriptor = stop_notify = _unused


@pytest.fixture(autouse=True)
def system(monkeypatch):
    monkeypatch.setattr(bleak, "get_platform_scanner_backend_type", lambda: (Scanner, "x"))
    monkeypatch.setattr(bleak, "get_platform_client_backend_type", lambda: (Client, "x"))
    monkeypatch.setattr(Client, "written", [])


@pytest.mark.parametrize("device", ["", "hci1"])
def test_open_works(device):
    asyncio.run(BluetoothTransport(device).open())


def test_search_works():
    [found] = asyncio.run(BluetoothTransport().search(0.01))
    assert (found.address, found.name, found.rssi) == (ADDRESS, "HY24314B-1", -60)


def test_a_request_is_answered_and_the_end_noticed():
    async def main():
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        await peer.subscribe("ffe1")
        await peer.write("ffe1", b"\x01\x02", response=False)
        answer = await peer.receive()
        await peer.disconnect()
        with pytest.raises(PeerFailed):
            await peer.receive()
        return answer

    assert asyncio.run(main()) == b"\x01\x02"
    assert Client.written == [("ffe1", b"\x01\x02", False)]


def test_an_unknown_characteristic_is_a_problem_of_the_device():
    async def main():
        peer = await BluetoothTransport().connect(ADDRESS, 5)
        try:
            with pytest.raises(PeerFailed):
                await peer.subscribe("fff1")
        finally:
            await peer.disconnect()

    asyncio.run(main())


def test_a_mistake_in_the_program_does_not_pass_for_a_missing_radio(monkeypatch, caplog):
    async def broken(_self):
        raise TypeError(f"something with {ADDRESS}")

    monkeypatch.setattr(Scanner, "start", broken)
    with caplog.at_level(logging.WARNING), pytest.raises(RadioUnavailable) as caught:
        asyncio.run(BluetoothTransport().open())
    assert caught.value.reason != "bluetooth_missing"
    assert "TypeError" in caplog.text
    assert ADDRESS not in caplog.text


def test_the_library_still_says_what_we_listen_for():
    source = Path(client.__file__).read_text(encoding="utf-8")
    assert client.logger.name == bluetooth._LIBRARY_LOGGER
    assert [text for text in bluetooth._REMARKS if text not in source] == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (["le-connection-abort-by-remote"], " (le-connection-abort-by-remote)"),
        (["ATT error: 0x0e"], " (ATT error: 0x0e (Unlikely Error))"),
        (["ATT error: 0xzz"], ""),
        ([5], ""),
        ([], ""),
    ],
)
def test_the_cause_of_a_real_bus_error(body, expected):
    error = BleakDBusError("org.bluez.Error.Failed", body)
    assert bluetooth._cause(error) == "BleakDBusError org.bluez.Error.Failed" + expected
