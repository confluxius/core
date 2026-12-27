"""Shelly plugin through the whole chain: app, scheduler, HTTP reader, simulator with routes.

Two devices at once: generation 1 behind Basic authentication, generation 2 behind Digest."""

import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

from test_reading_end_to_end import wait_until

from confluxius.app import App
from confluxius.core.commands import CommandState, Origin
from confluxius.core.events import Event
from confluxius.integrations.shelly import plugin
from confluxius.platform import GenericPlatform
from confluxius.plugin_api import EntityType, Quality
from confluxius.simulator.http import HttpDevice, load_routes
from confluxius.status import AppStatus
from tests.ports import free_port

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "shelly"
MAC_1 = "AABBCCDDEEFF"
MAC_2 = "112233445566"  # the anonymised fixtures share one MAC; the instances need two


class QuietPlatform(GenericPlatform):
    """Generic platform without signal handlers."""

    def __init__(self, root):
        super().__init__(root / "config", root / "data")
        self.config_dir.mkdir()

    def install_stop_handler(self, loop, callback):
        pass


def check_reports(app):
    """What a feedback report gets: the raw values by path, and nothing that names the devices."""
    provider = AppStatus(app)
    reports = [provider.raw_values(device.uid) for device in app.registry.devices()]
    assert [report["kind"] for report in reports] == ["profile", "profile"]
    for report in reports:
        points = [point for block in report["blocks"] for point in block["points"]]
        assert any(point["raw_kind"] == "number" and point["address"]["path"] for point in points)
    infos = provider.integrations()
    assert {info.feedback for info in infos} == {"profile"}
    text = json.dumps([reports, [info.profile_in_use for info in infos]]).upper()
    assert MAC_1 not in text and MAC_2 not in text


def test_two_shelly_devices_are_read_and_turn_unavailable_when_stopped(tmp_path):
    platform = QuietPlatform(tmp_path)
    ports = free_port(), free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: r1, kind: http, host: 127.0.0.1, port: {ports[0]}, adapter: http,"
        " username: admin, password: pw1, response_timeout_seconds: 1.0}\n"
        f"  - {{id: r2, kind: http, host: 127.0.0.1, port: {ports[1]}, adapter: http,"
        " username: admin, password: pw2, response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: plug, plugin: shelly, settings: {interval_seconds: 1},"
        " connection: {resource: r1}}\n"
        "  - {id: plus, plugin: shelly, settings: {interval_seconds: 1},"
        " connection: {resource: r2}}\n",
        encoding="utf-8",
    )
    routes_2 = load_routes(FIXTURES / "routes_gen2_plus1pm.yaml")
    routes_2["/shelly"] = routes_2["/shelly"].replace(MAC_1.encode(), MAC_2.encode())

    async def scenario():
        devices = [
            HttpDevice(
                auth="basic",
                username="admin",
                password="pw1",
                routes=load_routes(FIXTURES / "routes_gen1_plugs.yaml"),
            ),
            HttpDevice(auth="digest", username="admin", password="pw2", routes=routes_2),
        ]
        servers = [await d.serve("127.0.0.1", p) for d, p in zip(devices, ports, strict=True)]
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())

        def states():
            # a button has no value and so no state
            return [
                app.states.get(r.uid)
                for r in app.registry.entities()
                if r.description.entity_type is not EntityType.BUTTON
            ]

        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(
                lambda: (
                    len(app.registry.devices()) == 2
                    and all(s is not None and s.quality is Quality.VALID for s in states())
                ),
                20,
            )
            assert len(states()) > 5
            buttons = [
                r for r in app.registry.entities() if r.description.entity_type is EntityType.BUTTON
            ]
            assert buttons and all(app.states.get(r.uid) is None for r in buttons)
            assert {d.device_key for d in app.registry.devices()} == {MAC_1, MAC_2}
            check_reports(app)
            for server, device in zip(servers, devices, strict=True):
                server.close()  # stop accepting, then cut the live keep-alive connections
                device.drop_connections()
                await asyncio.wait_for(server.wait_closed(), 30)
            await wait_until(lambda: all(s.quality is Quality.UNAVAILABLE for s in states()), 20)
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            for server, device in zip(servers, devices, strict=True):
                server.close()
                device.drop_connections()
        return code

    assert asyncio.run(scenario()) == 0


def test_credentials_from_secrets_yaml_authenticate_basic_and_digest(tmp_path):
    platform = QuietPlatform(tmp_path)
    ports = free_port(), free_port()
    (platform.config_dir / "secrets.yaml").write_text(
        "plug_login: admin\nplug_password: pw1\nplus_login: admin\nplus_password: pw2\n",
        encoding="utf-8",
    )
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: r1, kind: http, host: 127.0.0.1, port: {ports[0]}, adapter: http,"
        " username: !secret plug_login, password: !secret plug_password,"
        " response_timeout_seconds: 1.0}\n"
        f"  - {{id: r2, kind: http, host: 127.0.0.1, port: {ports[1]}, adapter: http,"
        " username: !secret plus_login, password: !secret plus_password,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: plug, plugin: shelly, settings: {interval_seconds: 1},"
        " connection: {resource: r1}}\n"
        "  - {id: plus, plugin: shelly, settings: {interval_seconds: 1},"
        " connection: {resource: r2}}\n",
        encoding="utf-8",
    )
    routes_2 = load_routes(FIXTURES / "routes_gen2_plus1pm.yaml")
    routes_2["/shelly"] = routes_2["/shelly"].replace(MAC_1.encode(), MAC_2.encode())

    async def scenario():
        devices = [
            HttpDevice(
                auth="basic",
                username="admin",
                password="pw1",
                routes=load_routes(FIXTURES / "routes_gen1_plugs.yaml"),
            ),
            HttpDevice(auth="digest", username="admin", password="pw2", routes=routes_2),
        ]
        servers = [await d.serve("127.0.0.1", p) for d, p in zip(devices, ports, strict=True)]
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(
                lambda: (
                    len(app.registry.devices()) == 2
                    and all(
                        (s := app.states.get(r.uid)) is not None and s.quality is Quality.VALID
                        for r in app.registry.entities()
                        if r.description.entity_type is not EntityType.BUTTON
                    )
                ),
                20,
            )
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            for server, device in zip(servers, devices, strict=True):
                server.close()
                device.drop_connections()
        return code

    assert asyncio.run(scenario()) == 0


def write_config(platform, port):
    (platform.config_dir / "confluxius.yaml").write_text(
        "control: {active: true, device_min_interval_seconds: 0}\n"
        "resources:\n"
        f"  - {{id: r1, kind: http, host: 127.0.0.1, port: {port}, adapter: http,"
        " response_timeout_seconds: 3.0}\n"
        "integrations:\n"
        "  - {id: plug, plugin: shelly, settings: {interval_seconds: 1},"
        " connection: {resource: r1},"
        f" devices: {{{MAC_1}: {{outputs: {{relay_0: {{allowed: true, attached: socket}}}}}}}}}}\n",
        encoding="utf-8",
    )


def run_write(tmp_path, device_options, *, patch=None):
    """One relay write through the app against a simulated plug; returns the command, the
    device and whether the plug's states are valid again after it."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    write_config(platform, port)
    device = HttpDevice(routes=load_routes(FIXTURES / "routes_gen1_plugs.yaml"), **device_options)
    out = {}

    async def scenario():
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())

        def states():
            return [
                app.states.get(r.uid)
                for r in app.registry.entities()
                if r.description.entity_type is not EntityType.BUTTON
            ]

        def valid():
            return bool(states()) and all(
                s is not None and s.quality is Quality.VALID for s in states()
            )

        try:
            await wait_until(lambda: len(app.registry.devices()) == 1 and valid(), 20)
            relay = next(
                r.entity_id for r in app.registry.entities() if r.description.point == "relay_0"
            )
            if patch is not None:
                patch()
            sub = await app.commands.submit(
                entity_id=relay, setpoint=Decimal(1), origin=Origin.USER
            )
            out["command"] = await app.commands.wait(sub.id, 60)
            out["paths"] = list(device.paths)
            device.drop_paths = frozenset()
            device.slow_paths = {}
            await wait_until(valid, 20)  # a later read gives valid states again
            out["valid"] = valid()
        finally:
            app.request_stop()
            out["code"] = await asyncio.wait_for(task, 60)
            server.close()
            device.drop_connections()
            await asyncio.wait_for(server.wait_closed(), 30)

    asyncio.run(scenario())
    assert out["code"] == 0
    return out


def test_a_write_dropped_after_it_arrived_is_sent_once_and_unconfirmed(tmp_path):
    out = run_write(tmp_path, {"drop_paths": frozenset({"/relay/0"})})

    assert out["command"].state is CommandState.UNCONFIRMED
    assert out["command"].reason == "executor_error"
    assert out["paths"].count("/relay/0") == 1
    assert out["valid"]


def test_a_write_cut_by_the_deadline_leaves_the_connection_usable(tmp_path, monkeypatch):
    def shorten():
        # the app loads the plugin from its files as a module of its own: patch that one
        loaded = [m for n, m in sys.modules.items() if n.endswith("shelly.plugin")]
        assert any(m is not plugin for m in loaded)
        for module in loaded:
            monkeypatch.setattr(module, "WRITE_DEADLINE_SECONDS", 1.0)

    # deadline 1 s < response timeout 3 s < the 5 s the path takes: the deadline cuts it
    out = run_write(tmp_path, {"slow_paths": {"/relay/0": 5.0}}, patch=shorten)

    assert out["command"].state is CommandState.UNCONFIRMED
    assert out["command"].reason == "timeout"
    assert out["paths"].count("/relay/0") == 1
    assert out["valid"]
