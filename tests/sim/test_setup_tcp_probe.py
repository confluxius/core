"""The connection test of the wizard for a device behind a tcp connection: the real service, the
real probe and the real modbus transport against a simulated device, in both modes. The simulator
listens on loopback, which the address check refuses for a typed address, so the test lets the
check through for loopback (`allow_loopback`) and keeps every other rule."""

import asyncio
import functools
import shutil

import pytest
from test_reading_end_to_end import example_plugins, free_port

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import SetupService
from confluxius.simulator.slave import Faults, ModbusSlave
from confluxius.simulator.tcp import serve_tcp

WIZARD = """
    wizard = Setup(
        Attachment(
            kinds=("tcp",),
            tcp_modes=(
                TcpMode("modbus_tcp", "modbus_tcp", False, "mode.a"),
                TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.b"),
            ),
        ),
        ("connection", "address", "test", "name"),
    )
"""
REGISTERS = {30775: 500, 30776: 1, 40100: 1000}
# a plugin id of its own: the platform keeps the imported module of a plugin id for the whole
# process, so a copy with another wizard must not share the id with the other tests
PLUGIN_ID = "tcp_sim_device"


def service_of(tmp_path):
    root = tmp_path / "plugins"
    shutil.copytree(example_plugins() / "example_device", root / PLUGIN_ID)
    manifest = root / PLUGIN_ID / "manifest.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("id: example_device", f"id: {PLUGIN_ID}"),
        encoding="utf-8",
    )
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
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT, root])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=True)
    config = tmp_path / "config"
    config.mkdir()

    async def ports():
        return []

    return SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: {
            "language": "de",
            "location": {"timezone": "Europe/Berlin"},
            "plugins": {"search_paths": [root.as_posix()]},
        },
        clock=SystemClock(),
        platform=GenericPlatform(config, tmp_path / "data"),
        translator=translator,
        netcheck=functools.partial(check_target, allow_loopback=True),
    )


def draft(port, mode, **changes):
    return {
        "plugin": PLUGIN_ID,
        "resource": {"kind": "tcp", "host": "127.0.0.1", "port": port, "mode": mode},
        "settings": {"serial": "sn9"},
        "profile": "ex_1000",
        "variant": "modbus",
        "address": 1,
        **changes,
    }


async def against(service, port, body, *, rtu, faults=None):
    slave = ModbusSlave(1, holding=dict(REGISTERS), faults=faults)
    server = await serve_tcp([slave], "127.0.0.1", port, rtu=rtu)
    try:
        return await service.test(body)
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize(
    "mode,rtu",
    [("modbus_tcp", False), ("rtu_over_tcp", True)],
)
def test_a_device_behind_tcp_is_read_in_each_mode(tmp_path, mode, rtu):
    service = service_of(tmp_path)
    port = free_port()
    answer = asyncio.run(against(service, port, draft(port, mode), rtu=rtu))
    assert answer["ok"] is True and answer["problem"] is None
    values = {row["point"]: row["value"] for row in answer["entities"]}
    assert values["ac_power"] == "5000"


def test_the_wrong_mode_does_not_read_the_device(tmp_path):
    service = service_of(tmp_path)
    port = free_port()
    # the device speaks Modbus TCP but the person chose RTU over TCP
    answer = asyncio.run(against(service, port, draft(port, "rtu_over_tcp"), rtu=False))
    assert answer["ok"] is False


def test_a_silent_device_is_not_read(tmp_path):
    service = service_of(tmp_path)
    port = free_port()
    answer = asyncio.run(
        against(service, port, draft(port, "modbus_tcp"), rtu=False, faults=Faults(silent=True))
    )
    assert answer["ok"] is False


def test_an_address_outside_the_home_network_is_refused_before_anything_is_sent(tmp_path):
    service = service_of(tmp_path)
    body = draft(502, "modbus_tcp")
    body["resource"]["host"] = "8.8.8.8"
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.test(body))
    assert refused.value.code == "address_not_allowed"
