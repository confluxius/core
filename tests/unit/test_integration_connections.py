"""What a new device or target may say about its connection, as one piece."""

import pytest

from confluxius.integration_connections import (
    SERVER_CONNECTIONS,
    ConnectionRefused,
    ExportAttachment,
    IntegrationConnections,
)
from confluxius.plugin_api.schema import Field

SCHEMA = Field(
    kind="object",
    fields={
        "login": Field(kind="boolean", default=False),
        "user": Field(kind="string", visible_when={"login": True}),
        "base_topic": Field(kind="string", default="confluxius"),
        "birth_topic": Field(kind="string"),
        "discovery_prefix": Field(kind="string", default="homeassistant"),
    },
)
ATTACHMENTS = {
    "influx": ExportAttachment("server", "http", "", 8086),
    "sink": ExportAttachment("broker", "mqtt", "confluxius", 1883),
}
GROUP = ("239.12.255.254", 9522)
CHOICE = {"new_devices": True}


class Platform:
    def __init__(self, users=None):
        self.users = users or {}

    def is_export(self, plugin):
        return plugin in ATTACHMENTS or plugin == "yaml_only"

    def broker_adapter(self, plugin):
        return "mqtt_read" if plugin == "reader" else None

    def multicast_group(self, plugin):
        return GROUP if plugin == "caster" else None

    def bluetooth_adapter(self, plugin):
        return "ble_bms" if plugin == "bluetooth_battery" else None

    def known_devices(self):
        return ("m:a",)

    def resource_users(self, resource_id):
        return self.users.get(resource_id)


def connections(**users):
    return IntegrationConnections(Platform(users), ATTACHMENTS.get, lambda plugin: SCHEMA)


def entry(plugin, resource="r", **more):
    return {"id": "x", "plugin": plugin, "connection": {"resource": resource}, **more}


def refused(integration, resource):
    with pytest.raises(ConnectionRefused) as caught:
        connections().check(integration, resource)
    return caught.value.field


HTTP = {"id": "r", "kind": "http", "host": "nas"}
MQTT = {"id": "r", "kind": "mqtt", "host": "nas"}
CAST = {"id": "r", "kind": "multicast", "group": GROUP[0], "port": GROUP[1]}


def test_an_ordinary_device_keeps_what_it_says():
    device = entry("meter")
    assert connections().check(device, None) == (device, None)
    assert connections().check(device, HTTP) == (device, HTTP)


@pytest.mark.parametrize(
    ("integration", "resource", "field"),
    [
        (entry("meter", export_selection=CHOICE), HTTP, "integration.export_selection"),
        (entry("meter"), MQTT, "resource"),  # reads no broker
        (entry("reader", "other"), MQTT, "resource"),
        (entry("meter"), CAST, "resource"),  # no group of its own
        (entry("caster"), {**CAST, "port": 1}, "resource"),
        (entry("sink"), MQTT, "integration.export_selection"),
        (
            entry("sink", export_selection={**CHOICE, "devices": {"m:z": "all"}}),
            MQTT,
            "integration.export_selection.devices",
        ),
        (entry("yaml_only", export_selection=CHOICE), MQTT, "integration.plugin"),
        (entry("sink", export_selection=CHOICE), HTTP, "resource"),
        (
            entry("sink", export_selection=CHOICE, settings={"include": {}}),
            MQTT,
            "integration.settings.include",
        ),
        (
            entry("influx", export_selection=CHOICE, settings={"exclude": {}}),
            HTTP,
            "integration.settings.exclude",
        ),
        (entry("influx", export_selection=CHOICE), {**HTTP, "username": "a"}, "resource"),
        (entry("influx", export_selection=CHOICE), None, "resource"),
    ],
)
def test_a_wrong_connection_is_refused_at_its_field(integration, resource, field):
    assert refused(integration, resource) == field


def test_the_platform_completes_the_connections_it_knows():
    check = connections().check
    assert check(entry("caster"), CAST)[1] == CAST
    assert check(entry("reader"), MQTT)[1] == {**MQTT, "adapter": "mqtt_read"}
    target, resource = check(entry("sink", export_selection=CHOICE), MQTT)
    assert resource == {**MQTT, "adapter": "mqtt", "status_topic": "confluxius/status"}
    assert target["export_selection"]["new_devices"] is True
    settings = {"login": False, "user": "a"}
    target, resource = check(entry("influx", export_selection=CHOICE, settings=settings), HTTP)
    assert target["settings"] == {"login": False}  # a field that does not apply is dropped
    assert target["connection"] == {"resource": "r", "address": "x"}
    assert resource == {**HTTP, "port": 8086, "adapter": "http", "connections": SERVER_CONNECTIONS}


def test_a_second_server_target_shares_the_connection_or_gets_a_free_name():
    known = {**HTTP, "port": 8086, "adapter": "http", "connections": 2}
    previous = {"resources": [known], "integrations": [entry("influx")]}
    wanted = {**known, "host": "NAS."}
    shared = connections(r=("influx",)).place_server_target(previous, entry("influx"), wanted)
    assert shared == (entry("influx"), None)
    # a device uses it too: another resource, under the next name nobody has
    used = connections(r=("influx", "shelly"), r_2=())
    target, resource = used.place_server_target(previous, entry("influx"), wanted)
    assert (target["connection"]["resource"], resource["id"]) == ("r_3", "r_3")


@pytest.mark.parametrize(
    ("plugin", "resources", "fits"),
    [("caster", [CAST], True), ("caster", [{**CAST, "port": 1}], False), ("meter", [CAST], False)]
    + [("meter", [HTTP], True), ("meter", [], True)],
)
def test_an_existing_multicast_resource_must_be_that_of_the_plugin(plugin, resources, fits):
    assert connections().fits_existing({"resources": resources}, entry(plugin)) is fits


@pytest.mark.parametrize(
    ("plugin", "settings", "reserved"),
    [
        ("sink", {}, False),
        ("sink", {"base_topic": "homeassistant"}, True),
        ("sink", {"base_topic": "ha", "discovery_prefix": "ha"}, True),
        ("sink", {"base_topic": "ha", "birth_topic": "ha/status"}, True),
        ("influx", {"base_topic": "homeassistant"}, False),
    ],
)
def test_the_status_topic_is_none_of_home_assistant(plugin, settings, reserved):
    assert connections().base_topic_reserved(plugin, SCHEMA, settings) is reserved
