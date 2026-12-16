"""Which running connections a setup test may borrow, and what the throwaway probe gets."""

import asyncio
import json

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import PROBE_RESOURCE, SetupService

SERIAL = {"id": "bus", "kind": "serial", "device": "/dev/ttyUSB0", "adapter": "modbus_rtu"}
STREAM = {"id": "meter", "kind": "serial_stream", "device": "/dev/ttyUSB1", "adapter": "sml"}
GATEWAY = {
    "id": "gw",
    "kind": "tcp",
    "host": "192.168.1.5",
    "adapter": "modbus_rtu",
    "username": "admin",
    "password": "geheim",
    "response_timeout_seconds": 1.5,
}
BROKER = {"id": "broker", "kind": "mqtt", "host": "192.168.1.8", "adapter": "mqtt"}
SESSION = object()  # stands for the running resource's session


@pytest.fixture(scope="module")
def candidates():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    found = find_plugins([BUILTIN_ROOT])
    check_plugins(found, Environment.current())
    load_plugins(found, translator, default_catalog(), allow_unverified=True)
    return found


def service_of(tmp_path, candidates, *, open_ids=("bus", "gw", "meter", "broker")):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    (tmp_path / "config").mkdir()
    probed = []

    async def ports():
        return []

    async def prober(platform, config_file, instance, *, clock, probe_seconds, lent=None):
        probed.append((json.loads(config_file.read_text(encoding="utf-8")), lent))
        return 0, {"items": []}

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: {"language": "de", "plugins": {"search_paths": []}},
        clock=FakeClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        prober=prober,
        resources=lambda: [SERIAL, STREAM, GATEWAY, BROKER],
    )
    service.lend = lambda rid: SESSION if rid in open_ids else None
    return service, probed


def eastron(resource_id):
    return {
        "plugin": "eastron",
        "resource": {"id": resource_id},
        "settings": {},
        "profile": "sdm120",
        "variant": "modbus",
        "address": 2,
    }


@pytest.mark.parametrize("resource_id", ["bus", "gw"])
def test_a_serial_bus_and_an_rtu_gateway_are_borrowed(tmp_path, candidates, resource_id):
    service, probed = service_of(tmp_path, candidates)
    answer = asyncio.run(service.test(eastron(resource_id)))
    assert answer["ok"] is True
    ((config, lent),) = probed
    assert lent == {PROBE_RESOURCE: SESSION}
    (resource,) = config["resources"]
    assert resource["id"] == PROBE_RESOURCE and resource["kind"] in ("serial", "tcp")
    assert config["integrations"][0]["connection"] == {"resource": PROBE_RESOURCE, "address": 2}


@pytest.mark.parametrize("resource_id", ["meter", "broker", "absent", "", 7])
def test_other_connections_are_refused(tmp_path, candidates, resource_id):
    service, probed = service_of(tmp_path, candidates)
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.test(eastron(resource_id)))
    assert refused.value.code == "invalid_parameter"
    assert probed == []


def test_a_connection_that_is_down_is_a_failed_test_without_a_probe(tmp_path, candidates):
    service, probed = service_of(tmp_path, candidates, open_ids=())
    answer = asyncio.run(service.test(eastron("bus")))
    assert answer["ok"] is False and answer["problem"] == "unreachable"
    assert probed == []


def test_the_probe_takes_over_the_line_but_never_a_login(tmp_path, candidates):
    service, probed = service_of(tmp_path, candidates)
    asyncio.run(service.test(eastron("gw")))
    ((config, _),) = probed
    (resource,) = config["resources"]
    assert resource == {
        "id": PROBE_RESOURCE,
        "kind": "tcp",
        "host": "192.168.1.5",
        "adapter": "modbus_rtu",
        "response_timeout_seconds": 1.5,
    }
    assert "geheim" not in json.dumps(config)
