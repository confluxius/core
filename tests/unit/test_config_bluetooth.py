"""The resource kind `bluetooth` in the configuration and the transport factory."""

import pytest

from confluxius.config.validation import CORE_SCHEMA, connection_checks, resource_checks
from confluxius.connection_addresses import holder, taken
from confluxius.core.clock import FakeClock
from confluxius.core.resources import ResourceKind
from confluxius.plugin_api.schema import validate
from confluxius.status import attachment_of
from confluxius.transports import create_transports, resource_spec
from confluxius.transports.bluetooth import BluetoothTransport
from confluxius.transports.resolver import Resolver

RADIO = {"id": "bluetooth", "kind": "bluetooth", "adapter": "ble_bms"}
MAC = "AA:BB:CC:DD:EE:01"


def checked(resources, integrations=()):
    config, issues = validate(
        CORE_SCHEMA, {"resources": list(resources), "integrations": list(integrations)}
    )
    assert not issues, issues
    return config, [
        (i.path[-1], i.code) for i in [*resource_checks(config), *connection_checks(config)]
    ]


def device(name, address, resource="bluetooth"):
    return {
        "id": name,
        "plugin": "bluetooth_battery",
        "connection": {"resource": resource, "address": address},
    }


def test_valid_entries():
    assert checked([RADIO])[1] == []
    assert checked([{**RADIO, "device": "hci0"}])[1] == []
    both = [{**RADIO, "device": "hci0"}, {**RADIO, "id": "second", "device": "hci1"}]
    assert checked(both)[1] == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"adapter": ""}, ("adapter", "required_for_kind")),
        ({"device": "/dev/ttyUSB0"}, ("device", "not_bluetooth_radio")),
        ({"device": "hci0/../x"}, ("device", "not_bluetooth_radio")),
        ({"host": "gw"}, ("host", "not_applicable")),
        ({"connections": 2}, ("connections", "connections_not_allowed")),
    ],
)
def test_a_wrong_entry_is_refused(change, expected):
    assert checked([{**RADIO, **change}])[1] == [expected]


@pytest.mark.parametrize("other", ["", "hci0"])
def test_the_default_radio_may_be_any_radio(other):
    found = checked([{**RADIO, "device": "hci0"}, {**RADIO, "id": "second", "device": other}])[1]
    assert found == [("device", "duplicate_endpoint")]


def test_the_default_radio_first():
    found = checked([RADIO, {**RADIO, "id": "second", "device": "hci1"}])[1]
    assert found == [("device", "duplicate_endpoint")]


@pytest.mark.parametrize("address", ["", "7", 7, "AA:BB", MAC + "0", "AA-BB-CC-DD-EE-01"])
def test_a_wrong_address(address):
    assert checked([RADIO], [device("a", address)])[1] == [("address", "not_bluetooth_address")]


def test_one_battery_twice():
    entries = [device("a", MAC), device("b", MAC.lower())]
    assert checked([RADIO], entries)[1] == [("address", "duplicate_address")]
    assert holder(entries, "bluetooth", MAC.lower())["id"] == "a"
    assert [item["address"] for item in taken(entries, "bluetooth")] == [MAC]


def test_factory():
    config, _ = checked([{**RADIO, "device": "hci1"}])
    [transport] = create_transports(config["resources"][0], FakeClock(), Resolver())
    assert isinstance(transport, BluetoothTransport)
    assert transport.keys == {"bluetooth:hci1"}
    spec = resource_spec(config["resources"][0])
    assert spec.kind is ResourceKind.BLUETOOTH and spec.peer == ""


def test_attachment():
    assert attachment_of("bluetooth", {"bluetooth": "bluetooth"}) == "bluetooth"
