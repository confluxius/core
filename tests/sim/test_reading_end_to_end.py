"""A profile device read through the whole chain: app, scheduler, Modbus reader, simulator."""

import asyncio
import json
import socket
from decimal import Decimal
from pathlib import Path

from confluxius.app import App
from confluxius.core.events import Event
from confluxius.core.registry import entity_uid
from confluxius.platform import GenericPlatform
from confluxius.plugin_api import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from confluxius.status import AppStatus
from confluxius.web.serialize import diagnostics_json


class QuietPlatform(GenericPlatform):
    """Generic platform without signal handlers."""

    def __init__(self, root):
        super().__init__(root / "config", root / "data")
        self.config_dir.mkdir()

    def install_stop_handler(self, loop, callback):
        pass


def example_plugins():
    return Path(__file__).resolve().parents[2] / "examples" / "plugins"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# a hosted CI machine is at times many times slower than a developer's: a passing test never waits
# this long, so the limit is generous; a smaller `timeout` is raised to it
PATIENCE_SECONDS = 60.0


async def wait_until(predicate, timeout):
    timeout = max(timeout, PATIENCE_SECONDS)
    end = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError(f"condition not met within {timeout:.1f} s")
        await asyncio.sleep(0.05)


def test_profile_device_is_read_end_to_end(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dev, plugin: example_device, settings: {serial: sn1},"
        " profile: ex_1000, variant: modbus, connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    uid = entity_uid("example_device", "sn1", "ac_power")
    metrics_file = platform.data_dir / "metrics.json"

    def scheduler_metrics():
        try:
            return json.loads(metrics_file.read_text(encoding="utf-8")).get("scheduler", {})
        except (OSError, ValueError):
            return {}

    async def scenario():
        slave = ModbusSlave(1, holding={30775: 500, 30776: 1, 40100: 1000})
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(lambda: app.states.get(uid) is not None, 15)
            state = app.states.get(uid)
            assert state.value == Decimal(5000) and state.quality is Quality.VALID
            await wait_until(lambda: scheduler_metrics().get("dev", {}).get("main", {}), 15)
            main = scheduler_metrics()["dev"]["main"]
            assert main["runs"] >= 1 and main["errors"] == 0
            assert app.scheduler is not None
            (device,) = app.registry.devices()
            groups = AppStatus(app).diagnostics(device.uid)
            (group,) = [diagnostics_json(g) for g in groups]
            assert group["group"] == "main" and group["error"] is None
            point = group["points"]["ac_power"]
            assert point["value"] == "5000" and point["quality"] == "valid"
            assert next(step["stage"] for step in point["steps"]) == "decode"
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()
        return code

    assert asyncio.run(scenario()) == 0
