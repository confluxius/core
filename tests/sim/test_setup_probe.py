"""The throwaway configuration of the connection test works with the real probe: ProbePlatform,
the JSON configuration text and `probe_instance`, against a simulated device. The wizard itself
only allows serial ports; a TCP resource is used here because a simulator needs no serial port."""

import asyncio
from decimal import Decimal

from test_reading_end_to_end import QuietPlatform, example_plugins, free_port

from confluxius.core.clock import SystemClock
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.probe import probe_instance
from confluxius.setup_service import PROBE_INSTANCE, PROBE_RESOURCE, ProbePlatform, SetupService
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp


def test_probe_runs_on_the_throwaway_configuration_and_leaves_the_platform_alone(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    service = SetupService(
        candidates=list,
        ports=lambda: asyncio.sleep(0, result=[]),
        settings=lambda: {
            "language": "de",
            "location": {"timezone": "Europe/Berlin"},
            "plugins": {"search_paths": [example_plugins().as_posix()]},
        },
        clock=SystemClock(),
        platform=platform,
        translator=translator,
    )
    resource = {
        "id": PROBE_RESOURCE,
        "kind": "tcp",
        "host": "127.0.0.1",
        "port": port,
        "adapter": "modbus_tcp",
        "response_timeout_seconds": 1.0,
    }
    entry = {
        "id": PROBE_INSTANCE,
        "plugin": "example_device",
        "settings": {"serial": "sn9"},
        "profile": "ex_1000",
        "variant": "modbus",
        "connection": {"resource": PROBE_RESOURCE, "address": 1},
    }
    temp = tmp_path / "throwaway"
    (temp / "config").mkdir(parents=True)
    (temp / "data").mkdir()
    config_file = temp / "config" / "confluxius.yaml"
    config_file.write_text(service._config_text(resource, entry), encoding="utf-8")

    async def scenario():
        slave = ModbusSlave(1, holding={30775: 500, 30776: 1, 40100: 1000})
        server = await serve_tcp([slave], "127.0.0.1", port)
        try:
            return await probe_instance(
                ProbePlatform(platform, temp / "config", temp / "data"),
                config_file,
                PROBE_INSTANCE,
                clock=SystemClock(),
                probe_seconds=5.0,
            )
        finally:
            server.close()
            await server.wait_closed()

    code, body = asyncio.run(scenario())
    assert code == 0
    points = body["items"][0]["points"]
    assert Decimal(points["ac_power"]["value"]) == Decimal(5000)
    # the platform's own directories were not used
    assert not (platform.data_dir).exists() or not any(platform.data_dir.iterdir())
