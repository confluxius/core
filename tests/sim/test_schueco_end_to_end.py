"""Two Schüco inverters on one simulated bus, read through the whole platform."""

import asyncio
import json
import os
import socket
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from test_reading_end_to_end import wait_until

from confluxius.app import App
from confluxius.core.registry import device_uid, entity_uid
from confluxius.platform import GenericPlatform
from confluxius.plugin_api import Quality
from confluxius.simulator.schueco import (
    SchuecoBus,
    SchuecoFaults,
    load_answers,
    serve_schueco_tcp,
)
from confluxius.status import AppStatus
from confluxius.web.serialize import diagnostics_json

ROOT = Path(__file__).resolve().parents[2]
ANSWERS = ROOT / "tests" / "fixtures" / "schueco" / "answers.yaml"
PLUGIN = "schueco_inverter"


class QuietPlatform(GenericPlatform):
    """Generic platform without signal handlers."""

    def __init__(self, root):
        super().__init__(root / "config", root / "data")
        self.config_dir.mkdir()

    def install_stop_handler(self, loop, callback):
        pass


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def config_text(port):
    instance = (
        "  - {{id: {id}, plugin: schueco_inverter, profile: sgi_3502, variant: tcp,"
        " settings: {{interval_seconds: 1}}, connection: {{resource: bus, address: {address}}}}}\n"
    )
    return (
        "resources:\n"
        f"  - {{id: bus, kind: tcp, serial_bus: true, host: 127.0.0.1, port: {port},"
        " adapter: schueco, response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        + instance.format(id="sgi_a", address=1)
        + instance.format(id="sgi_b", address=2)
    )


def run_platform(tmp_path, faults, check):
    """Serve the bus, run the app and call `await check(app, bus)` while it runs."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(config_text(port), encoding="utf-8")

    async def scenario():
        bus = SchuecoBus(load_answers(ANSWERS), faults)
        server = await serve_schueco_tcp(bus, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await check(app, bus)
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()
        return code

    assert asyncio.run(scenario()) == 0


def state(app, key, point):
    return app.states.get(entity_uid(PLUGIN, key, point))


def stats(app, key):
    groups = AppStatus(app).diagnostics(device_uid(PLUGIN, key)) or []
    return {g["group"]: g for g in (diagnostics_json(item) for item in groups)}


def valid(app, key, point):
    current = state(app, key, point)
    return current is not None and current.quality is Quality.VALID


def test_two_inverters_on_one_bus_are_read(tmp_path):
    async def check(app, bus):
        for key in ("sgi_a", "sgi_b"):
            for point in ("ac_power", "status", "status_code", "energy_today"):
                await wait_until(lambda k=key, p=point: valid(app, k, p), 15)
        assert isinstance(state(app, "sgi_a", "ac_power").value, Decimal)
        assert isinstance(state(app, "sgi_b", "status").value, str)
        device = app.registry.device(device_uid(PLUGIN, "sgi_a"))
        assert device.model == "SG3502"  # read with command 9, not the profile's model name
        assert stats(app, "sgi_a")["main"]["stats"]["errors"] == 0

    run_platform(tmp_path, SchuecoFaults(delay=0.02), check)


def test_silent_device_does_not_block_the_other(tmp_path):
    async def check(app, bus):
        await wait_until(lambda: valid(app, "sgi_a", "ac_power"), 15)
        start = stats(app, "sgi_a")["main"]["stats"]["runs"]
        await wait_until(lambda: stats(app, "sgi_a")["main"]["stats"]["runs"] >= start + 4, 12)
        # one interval of 1 s plus at most one timeout of the silent device per run
        assert not valid(app, "sgi_b", "ac_power")

    run_platform(tmp_path, SchuecoFaults(silent={2}, delay=0.02), check)


def test_corrupt_answers_count_as_frame_errors(tmp_path):
    async def check(app, bus):
        await wait_until(lambda: valid(app, "sgi_a", "ac_power"), 15)

        seen = set()

        def frame_error_seen():
            for key in ("sgi_a", "sgi_b"):
                main = stats(app, key).get("main", {}).get("stats", {})
                if main.get("errors", 0) >= 1:
                    seen.add(main.get("last_error"))
            return "frame_error" in seen

        await wait_until(frame_error_seen, 15)
        assert valid(app, "sgi_a", "ac_power") or valid(app, "sgi_b", "ac_power")

    run_platform(tmp_path, SchuecoFaults(corrupt="checksum", corrupt_every=3, delay=0.02), check)


def test_probe_shows_model_and_values(tmp_path):
    port = free_port()
    config = tmp_path / "config"
    config.mkdir()
    (config / "confluxius.yaml").write_text(config_text(port), encoding="utf-8")
    sim = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "confluxius.simulator",
            "schueco",
            "--answers",
            str(ANSWERS),
            "--tcp",
            "--port",
            str(port),
            "--delay",
            "0.02",
        ],
        stdout=subprocess.PIPE,
        text=True,
        env=child_env(tmp_path),
    )
    try:
        assert json.loads(sim.stdout.readline())["port"] == port
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "confluxius",
                "--config",
                str(config / "confluxius.yaml"),
                "--probe",
                "sgi_a",
            ],
            check=False,
            capture_output=True,
            text=True,
            env=child_env(tmp_path),
            timeout=60,
        )
    finally:
        sim.kill()
        sim.communicate(timeout=10)
    assert result.returncode == 0, result.stderr
    body = json.loads(result.stdout)
    assert body["identity"]["model"] == "SG3502"
    (item,) = [i for i in body["items"] if i["group"] == "main"]
    assert item["error"] is None
    point = item["points"]["dc_voltage"]
    assert point["quality"] == "valid"
    assert point["steps"][0]["stage"] == "decode"
    assert set(item["points"]) >= {"status", "status_code", "ac_power", "energy_today"}


def child_env(root):
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(ROOT / "src"), os.environ.get("PYTHONPATH")])
        ),
        "CONFLUXIUS_CONFIG_DIR": str(root / "config"),
        "CONFLUXIUS_DATA_DIR": str(root / "data"),
    }
    env.pop("NOTIFY_SOCKET", None)
    return env
