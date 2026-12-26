"""The connections of the platform on their own, without an `App`."""

import asyncio
from types import SimpleNamespace

import pytest

from confluxius.config.validation import RESOURCE_SCHEMA
from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.loadcheck import ResourceInfo
from confluxius.integration_service import LiveStartError
from confluxius.platform_connections import PlatformConnections, resource_of
from confluxius.plugin_api import PluginKind
from confluxius.plugin_api.schema import validate


class Adapter:
    def reader(self, name):
        return SimpleNamespace(addressing="register")


class Broken:
    def __init__(self):
        raise RuntimeError("secret")


def protocol(plugin_class, *adapters):
    manifest = SimpleNamespace(id="proto", kind=PluginKind.PROTOCOL, provides_adapters=adapters)
    return SimpleNamespace(accepted=True, manifest=manifest, plugin_class=plugin_class)


def resource(name, **values):
    entry, issues = validate(RESOURCE_SCHEMA, {"id": name, **values})
    assert not issues
    return entry


def gateway(name="gw"):
    return resource(name, kind="tcp", host="127.0.0.1", port=1502, adapter="modbus_tcp")


def connections():
    return PlatformConnections(FakeClock(), EventBus(), place=dict, calendar=lambda: None, lent={})


def test_before_the_configuration_is_known_there_is_nothing():
    found = connections()

    assert found.manager is None
    assert found.adapter_of("gw") is None
    assert found.lendable("gw") is None
    assert found.dial_broker("gw") is None
    assert found.info("gw") is None
    asyncio.run(found.close(0.0))


def test_a_resource_is_described_by_its_entry():
    found = connections()
    found.prepare([gateway()], [protocol(Adapter, "modbus_tcp")])

    assert found.adapter_of("gw") == "modbus_tcp"
    assert found.adapter_of("other") is None
    assert found.kinds == {"gw": "tcp"}
    assert found.adapter_names == {"gw": "modbus_tcp"}
    assert found.info("gw") == ResourceInfo("tcp", None)
    assert found.reader_addressing() == {"modbus_tcp": "register"}
    assert "127.0.0.1" in found.peer({"connection": {"resource": "gw"}})
    assert found.peer({}) == ""


def test_an_adapter_that_cannot_be_created_leaves_the_resource(caplog):
    found = connections()
    found.prepare([gateway()], [protocol(Broken, "modbus_tcp")])

    assert found.adapters == {}
    assert found.manager is not None
    assert "adapter plugin proto cannot be created: RuntimeError" in caplog.messages
    assert "resource gw: adapter modbus_tcp is not available" in caplog.messages
    assert "secret" not in caplog.text


def test_after_a_failed_preparation_nothing_is_opened():
    found = connections()
    found.prepare([gateway()], [protocol(Adapter, "modbus_tcp")])
    found.forget()

    assert found.manager is None
    assert found.adapters == {}


def test_a_resource_missing_in_the_configuration_is_not_started():
    async def scenario():
        found = connections()
        found.prepare([], [protocol(Adapter, "modbus_tcp")])
        config = {"resources": [gateway()]}
        with pytest.raises(LiveStartError, match="start_failed"):
            await found.start(config, "other")
        assert found.entries == {}

    asyncio.run(scenario())


def test_the_resource_of_an_entry():
    assert resource_of({"connection": {"resource": "gw"}}) == "gw"
    assert resource_of({"connection": None}) == ""


def test_a_resource_added_while_running_has_its_kind_and_facts():
    # a device the wizard just added was reported as attached "unknown" until the next start
    found = connections()
    found.prepare([], [protocol(Adapter, "modbus_tcp")])
    assert found.kinds == {} and found.link_facts("gw", 1) is None

    async def scenario():
        await found.start({"resources": [gateway()]}, "gw")
        seen = dict(found.kinds), found.link_facts("gw", 1)
        await found.remove("gw", 0.0)
        await found.close(0.0)
        return seen

    kinds, facts = asyncio.run(scenario())
    assert kinds == {"gw": "tcp"} and found.kinds == {}
    assert facts == {"adapter": "modbus_tcp", "port": 1502, "address": "1"}
