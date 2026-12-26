"""The network connection test of the wizard against a simulated Shelly: the real service, the real
probe and the real HTTP client. The simulator listens on loopback, which the address check refuses
for a typed address, so the test lets the check through for loopback (`allow_loopback`) and keeps
every other rule."""

import asyncio
import functools
from pathlib import Path

import pytest
from test_shelly_end_to_end import free_port

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import SystemClock
from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.platform import GenericPlatform
from confluxius.plugins.compat import Environment
from confluxius.plugins.discovery import BUILTIN_ROOT, check_plugins, find_plugins, load_plugins
from confluxius.setup_service import SetupService
from confluxius.simulator.http import HttpDevice, load_routes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "shelly"
SETTINGS = {
    "language": "de",
    "location": {"latitude": 51.2, "longitude": 6.8, "timezone": "Europe/Berlin"},
    "plugins": {"search_paths": []},
}


def service_of(tmp_path):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    candidates = find_plugins([BUILTIN_ROOT])
    check_plugins(candidates, Environment.current())
    load_plugins(candidates, translator, default_catalog(), allow_unverified=False)
    config = tmp_path / "config"
    config.mkdir()

    async def ports():
        return []

    return SetupService(
        candidates=lambda: candidates,
        ports=ports,
        settings=lambda: SETTINGS,
        clock=SystemClock(),
        platform=GenericPlatform(config, tmp_path / "data"),
        translator=translator,
        netcheck=functools.partial(check_target, allow_loopback=True),
    )


def draft(port, **resource):
    return {
        "plugin": "shelly",
        "resource": {"kind": "http", "host": "127.0.0.1", "port": port, **resource},
        "settings": {"interval_seconds": 1},
    }


async def against(device, port, service, body):
    server = await device.serve("127.0.0.1", port)
    try:
        return await service.test(body)
    finally:
        server.close()
        device.drop_connections()
        await server.wait_closed()


def routes():
    return load_routes(FIXTURES / "routes_gen1_plugs.yaml")


def test_a_shelly_with_a_password_is_found_and_its_identity_shown(tmp_path):
    port = free_port()
    device = HttpDevice(auth="basic", username="admin", password="pw", routes=routes())
    service = service_of(tmp_path)
    answer = asyncio.run(
        against(device, port, service, draft(port, username="admin", password="pw"))
    )
    assert answer["ok"] is True and answer["problem"] is None
    assert answer["device"]
    assert answer["entities"]
    assert "pw" not in str(answer)


def test_a_missing_password_is_named(tmp_path):
    port = free_port()
    device = HttpDevice(auth="basic", username="admin", password="pw", routes=routes())
    answer = asyncio.run(against(device, port, service_of(tmp_path), draft(port)))
    assert (answer["ok"], answer["problem"]) == (False, "auth_required")


def test_a_wrong_password_is_named(tmp_path):
    port = free_port()
    device = HttpDevice(auth="basic", username="admin", password="pw", routes=routes())
    body = draft(port, username="admin", password="falsch")
    answer = asyncio.run(against(device, port, service_of(tmp_path), body))
    assert (answer["ok"], answer["problem"]) == (False, "auth_failed")


def test_a_closed_port_is_unreachable(tmp_path):
    port = free_port()  # nothing listens
    answer = asyncio.run(service_of(tmp_path).test(draft(port)))
    assert (answer["ok"], answer["problem"]) == (False, "unreachable")


def test_something_that_is_no_shelly_is_not_a_device(tmp_path):
    port = free_port()
    device = HttpDevice()  # answers /status with its own JSON, nothing like a Shelly
    answer = asyncio.run(against(device, port, service_of(tmp_path), draft(port)))
    assert (answer["ok"], answer["problem"]) == (False, "not_a_device")


def test_the_real_check_refuses_the_simulator_on_loopback(tmp_path):
    service = service_of(tmp_path)
    service._addresses._netcheck = check_target  # as in the platform
    with pytest.raises(ToolError) as refused:
        asyncio.run(service.test(draft(free_port())))
    assert refused.value.code == "address_not_allowed"


def test_a_shelly_without_a_profile_shows_names_units_and_identity(tmp_path):
    """A Shelly has no profile: its values, their names and units come from its discovery. The
    test shows them as the device list will, and model and firmware as the device told them."""
    port = free_port()
    device = HttpDevice(routes=load_routes(FIXTURES / "routes_gen2_plus1pm.yaml"))
    answer = asyncio.run(against(device, port, service_of(tmp_path), draft(port)))
    assert answer["ok"] is True
    rows = {row["point"]: row for row in answer["entities"]}
    power = rows["switch_0_power"]
    assert (power["unit"], power["entity_type"]) == ("W", "sensor")
    assert power["name_text"] == "Switch 1 power"  # in the language of the test, English here
    assert rows["switch_0_voltage"]["unit"] == "V"
    assert all(row["name_text"] != row["point"] for row in answer["entities"])
    identity = answer["identity"]
    assert (identity["model"], identity["firmware"]) == ("SNSW-001P16EU", "1.3.3")
    assert identity["checks"] == []


def test_a_shelly_without_a_profile_is_named_in_the_language_asked_for(tmp_path):
    port = free_port()
    device = HttpDevice(routes=load_routes(FIXTURES / "routes_gen2_plus1pm.yaml"))
    service = service_of(tmp_path)

    async def in_german():
        server = await device.serve("127.0.0.1", port)
        try:
            return await service.test(draft(port), "de")
        finally:
            server.close()
            device.drop_connections()
            await server.wait_closed()

    answer = asyncio.run(in_german())
    rows = {row["point"]: row for row in answer["entities"]}
    assert rows["switch_0_voltage"]["name_text"] == "Schalter 1 Spannung"
