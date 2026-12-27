"""Tasmota plugin through the whole chain: app, scheduler, HTTP reader, simulator with a route.

The simulator tells requests apart by their path only, so both read targets (`Status 10` and
`Status 11`) get the whole `Status 0` answer; the paths of the points are in it. Writing is
checked in the unit tests."""

import asyncio
import json
from decimal import Decimal
from pathlib import Path

from test_reading_end_to_end import wait_until

from confluxius.app import App
from confluxius.core.events import Event
from confluxius.platform import GenericPlatform
from confluxius.plugin_api import Quality
from confluxius.simulator.http import HttpDevice, load_routes
from confluxius.status import AppStatus
from tests.ports import free_port

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "tasmota"
MAC = "AABBCCDDEEFF"


class QuietPlatform(GenericPlatform):
    """Generic platform without signal handlers."""

    def __init__(self, root):
        super().__init__(root / "config", root / "data")
        self.config_dir.mkdir()

    def install_stop_handler(self, loop, callback):
        pass


def check_report(app, point):
    """What a feedback report gets: the raw values by path, and nothing that names the device."""
    (device,) = app.registry.devices()
    provider = AppStatus(app)
    raws = provider.raw_values(device.uid)
    assert raws["kind"] == "profile"
    rows = {row["point"]: row for block in raws["blocks"] for row in block["points"]}
    assert rows[point]["raw"] is not None and rows[point]["address"]["path"]
    (info,) = provider.integrations()
    assert info.feedback == "profile" and info.profile_check_state == "not_required"
    assert MAC not in json.dumps([raws, info.profile_in_use]).upper()


def test_a_tasmota_device_is_read_and_turns_unavailable_when_stopped(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: r1, kind: http, host: 127.0.0.1, port: {port}, adapter: http,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: sonoff, plugin: tasmota, settings: {interval_seconds: 1},"
        " connection: {resource: r1}}\n",
        encoding="utf-8",
    )

    async def scenario():
        device = HttpDevice(routes=load_routes(FIXTURES / "routes_sonoff_basic.yaml"))
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())

        def states():
            return {r.description.point: app.states.get(r.uid) for r in app.registry.entities()}

        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(
                lambda: (
                    len(app.registry.devices()) == 1
                    and len(states()) == 2
                    and all(s is not None and s.quality is Quality.VALID for s in states().values())
                ),
                20,
            )
            assert {d.device_key for d in app.registry.devices()} == {MAC}
            assert set(states()) == {"relay_1", "ds18b20_temperature"}
            assert states()["relay_1"].value is False
            assert isinstance(states()["ds18b20_temperature"].value, Decimal)
            check_report(app, "ds18b20_temperature")
            server.close()  # stop accepting, then cut the live keep-alive connections
            device.drop_connections()
            await asyncio.wait_for(server.wait_closed(), 30)
            await wait_until(
                lambda: all(s.quality is Quality.UNAVAILABLE for s in states().values()), 20
            )
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            device.drop_connections()
        return code

    assert asyncio.run(scenario()) == 0
