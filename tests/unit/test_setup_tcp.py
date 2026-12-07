"""The wizard sets up a device behind a modbus tcp connection: the list, the typed resource, the
resource of the probe and the check of a new resource."""

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import PROBE_RESPONSE_SECONDS, SetupService
from confluxius.web.setup_routes import _Bad, parse_add

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"
# a plugin id of its own: the platform keeps the imported module of a plugin id for the whole
# process, so a copy with another wizard must not share the id with the other tests
PLUGIN_ID = "tcp_unit_device"
WIZARD = """
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            tcp_modes=(
                TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502),
                TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.rtu_over_tcp", 8899),
            ),
        ),
        ("connection", "address", "test", "name"),
    )
"""
TEXTS = {
    "de": {"mode.modbus_tcp": "Modbus TCP", "mode.rtu_over_tcp": "RTU über TCP"},
    "en": {"mode.modbus_tcp": "Modbus TCP", "mode.rtu_over_tcp": "RTU over TCP"},
}


def declare_wizard(root: Path) -> None:
    plugin = root / PLUGIN_ID / "plugin.py"
    source = plugin.read_text(encoding="utf-8")
    source = source.replace(
        "from confluxius.plugin_api import (",
        "from confluxius.plugin_api import (\n    Attachment,\n    Setup,\n    TcpMode,",
        1,
    )
    source = source.replace(
        "class ExampleDevice(DeviceIntegration):\n",
        "class ExampleDevice(DeviceIntegration):" + WIZARD,
        1,
    )
    plugin.write_text(source, encoding="utf-8")
    for language, added in TEXTS.items():
        file = root / PLUGIN_ID / "locales" / f"{language}.json"
        current = json.loads(file.read_text(encoding="utf-8"))
        file.write_text(json.dumps({**current, **added}), encoding="utf-8")


def seen_addresses(calls):
    async def netcheck(host, port, **options):
        calls.append((host, port))
        return host

    return netcheck


def service_of(tmp_path, netcheck=None):
    root = tmp_path / "plugins"
    shutil.copytree(EXAMPLES / "example_device", root / PLUGIN_ID)
    manifest = root / PLUGIN_ID / "manifest.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("id: example_device", f"id: {PLUGIN_ID}"),
        encoding="utf-8",
    )
    declare_wizard(root)
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT, root])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    (tmp_path / "config").mkdir()

    async def ports():
        return []

    service = SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: {"language": "de", "plugins": {"search_paths": []}},
        clock=FakeClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        netcheck=netcheck or seen_addresses([]),
    )
    candidate = next(c for c in candidates if c.manifest.id == PLUGIN_ID)
    return service, candidate


def run(coro):
    return asyncio.run(coro)


def test_the_list_names_the_tcp_modes(tmp_path):
    service, _ = service_of(tmp_path)
    plugin = next(p for p in service.plugins("de") if p["id"] == PLUGIN_ID)
    assert plugin["setup"]["attachment"]["kinds"] == ["tcp"]
    assert plugin["setup"]["attachment"]["tcp_modes"] == [
        {
            "key": "modbus_tcp",
            "adapter": "modbus_tcp",
            "serial_bus": False,
            "label": "Modbus TCP",
            "default_port": 502,
        },
        {
            "key": "rtu_over_tcp",
            "adapter": "modbus_rtu",
            "serial_bus": True,
            "label": "RTU über TCP",
            "default_port": 8899,
        },
    ]


def test_typed_tcp_accepts_a_valid_resource():
    typed = SetupService._typed_tcp(
        {"kind": "tcp", "host": "192.168.1.5", "port": 502, "mode": "modbus_tcp"}
    )
    assert typed == {"kind": "tcp", "host": "192.168.1.5", "port": 502, "mode": "modbus_tcp"}
    assert SetupService._typed_tcp({"kind": "tcp", "host": "h", "mode": "m"})["mode"] == "m"


@pytest.mark.parametrize(
    "resource,code",
    [
        ({"kind": "tcp", "host": "", "mode": "m"}, "unsupported_host"),
        ({"kind": "tcp", "host": 5, "mode": "m"}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "port": 0, "mode": "m"}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "port": 70000, "mode": "m"}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "port": True, "mode": "m"}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "port": "502", "mode": "m"}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h"}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "mode": 5}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "mode": "m", "tls": True}, "invalid_parameter"),
        ({"kind": "tcp", "host": "h", "mode": "m", "username": "u"}, "invalid_parameter"),
    ],
)
def test_typed_tcp_refuses_wrong_shapes(resource, code):
    with pytest.raises(ToolError) as refused:
        SetupService._typed_tcp(resource)
    assert refused.value.code == code


@pytest.mark.parametrize(
    "mode,adapter,serial_bus,port",
    [("modbus_tcp", "modbus_tcp", False, 502), ("rtu_over_tcp", "modbus_rtu", True, 8899)],
)
def test_the_probe_resource_of_each_mode(tmp_path, mode, adapter, serial_bus, port):
    calls = []
    service, candidate = service_of(tmp_path, seen_addresses(calls))
    typed = {"kind": "tcp", "host": "192.168.1.5", "mode": mode}
    resource = run(service._tcp_resource(candidate, typed))
    assert resource == {
        "kind": "tcp",
        "adapter": adapter,
        "serial_bus": serial_bus,
        "host": "192.168.1.5",
        "port": port,
        "response_timeout_seconds": PROBE_RESPONSE_SECONDS,
    }
    assert calls == [("192.168.1.5", port)]


def test_a_typed_port_wins_over_the_default_of_the_mode(tmp_path):
    service, candidate = service_of(tmp_path)
    typed = {"kind": "tcp", "host": "h", "port": 1502, "mode": "modbus_tcp"}
    assert run(service._tcp_resource(candidate, typed))["port"] == 1502


def test_an_unknown_mode_is_refused(tmp_path):
    service, candidate = service_of(tmp_path)
    with pytest.raises(ToolError) as refused:
        run(service._tcp_resource(candidate, {"kind": "tcp", "host": "h", "mode": "nothing"}))
    assert refused.value.code == "invalid_parameter"


def refusing(code):
    async def netcheck(host, port, **options):
        raise ToolError(code)

    return netcheck


def test_an_address_outside_the_home_network_is_refused_by_the_probe(tmp_path):
    service, candidate = service_of(tmp_path, refusing("address_not_allowed"))
    with pytest.raises(ToolError) as refused:
        run(
            service._tcp_resource(
                candidate, {"kind": "tcp", "host": "8.8.8.8", "mode": "modbus_tcp"}
            )
        )
    assert refused.value.code == "address_not_allowed"


def test_check_resource_matches_adapter_and_serial_bus_to_a_mode(tmp_path):
    calls = []
    service, _ = service_of(tmp_path, seen_addresses(calls))
    run(service.check_resource(PLUGIN_ID, {"kind": "tcp", "adapter": "modbus_tcp", "host": "h"}))
    run(
        service.check_resource(
            PLUGIN_ID,
            {"kind": "tcp", "adapter": "modbus_rtu", "serial_bus": True, "host": "h", "port": 1},
        )
    )
    run(service.check_resource(PLUGIN_ID, {"kind": "tcp", "adapter": "modbus_rtu", "host": "h"}))
    assert calls == [("h", 502), ("h", 1), ("h", 8899)]  # the default port of the mode


@pytest.mark.parametrize(
    "resource",
    [
        {"kind": "tcp", "adapter": "modbus_tcp", "serial_bus": True, "host": "h"},  # no such mode
        {"kind": "tcp", "adapter": "modbus_rtu", "serial_bus": False, "host": "h"},
        {"kind": "tcp", "adapter": "nothing", "host": "h"},
        {"kind": "tcp", "adapter": "modbus_tcp", "host": ""},
        {"kind": "tcp", "adapter": "modbus_tcp", "host": "h", "tls": True},
    ],
)
def test_check_resource_refuses_a_resource_no_mode_describes(tmp_path, resource):
    service, _ = service_of(tmp_path)
    with pytest.raises(ToolError):
        run(service.check_resource(PLUGIN_ID, resource))


def test_check_resource_refuses_an_address_outside_the_home_network(tmp_path):
    service, _ = service_of(tmp_path, refusing("address_not_allowed"))
    with pytest.raises(ToolError) as refused:
        run(
            service.check_resource(
                PLUGIN_ID, {"kind": "tcp", "adapter": "modbus_tcp", "host": "8.8.8.8"}
            )
        )
    assert refused.value.code == "address_not_allowed"


# --- the shape of the request of the route -------------------------------------------------------


def add_body(resource):
    integration = {"id": "dev", "plugin": PLUGIN_ID, "connection": {"resource": "bus"}}
    return {"integration": integration, "resource": resource}


def test_the_route_accepts_a_tcp_resource():
    resource = {"id": "bus", "kind": "tcp", "adapter": "modbus_rtu", "host": "h", "port": 8899}
    _, _, found = parse_add(add_body({**resource, "serial_bus": True}))
    assert found["serial_bus"] is True


@pytest.mark.parametrize(
    "extra",
    [{"tls": True}, {"username": "u"}, {"password": "p"}, {"serial_bus": "yes"}, {"device": "x"}],
)
def test_the_route_refuses_what_a_tcp_resource_does_not_have(extra):
    resource = {"id": "bus", "kind": "tcp", "adapter": "modbus_tcp", "host": "h", **extra}
    with pytest.raises(_Bad):
        parse_add(add_body(resource))


def test_the_route_needs_a_host_for_a_tcp_resource():
    with pytest.raises(_Bad):
        parse_add(add_body({"id": "bus", "kind": "tcp", "adapter": "modbus_tcp"}))
