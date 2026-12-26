"""The pause between two requests of a connection: what the profile asks for is the default, what the
entry names wins, and without both there is none."""

import asyncio
import shutil

import pytest
from test_reading_end_to_end import QuietPlatform, example_plugins, free_port, wait_until

from confluxius.app import App
from confluxius.platform_connections import PlatformConnections
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp

# a plugin id of its own: the platform keeps the imported module of a plugin id for the whole
# process, and this copy changes the profile
PLUGIN_ID = "pause_device"
MODBUS_HEAD = "    transport: modbus\n    addressing: register\n"
REGISTERS = {30775: 500, 30776: 1, 40100: 1000}


def plugins_with(tmp_path, setup):
    root = tmp_path / "plugins"
    shutil.copytree(example_plugins() / "example_device", root / PLUGIN_ID)
    manifest = root / PLUGIN_ID / "manifest.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("id: example_device", f"id: {PLUGIN_ID}"),
        encoding="utf-8",
    )
    profile = root / PLUGIN_ID / "profiles" / "ex_1000.yaml"
    text = profile.read_text(encoding="utf-8")
    assert MODBUS_HEAD in text
    profile.write_text(text.replace(MODBUS_HEAD, MODBUS_HEAD + setup, 1), encoding="utf-8")
    return root


def pause_of(tmp_path, monkeypatch, *, profile_setup="", entry_pause=None):
    """The pause of the connection that the instance `dev` got."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    root = plugins_with(tmp_path, profile_setup)
    own = "" if entry_pause is None else f", min_pause_seconds: {entry_pause}"
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{root.as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: dev, plugin: {PLUGIN_ID}, settings: {{serial: sn1}},"
        f" profile: ex_1000, variant: modbus, connection: {{resource: sim, address: 1{own}}}}}\n",
        encoding="utf-8",
    )
    found = {}
    original = PlatformConnections.connection_for

    def noting(app, entry, known):
        connection = original(app, entry, known)
        found[entry["id"]] = None if connection is None else connection.min_pause
        return connection

    monkeypatch.setattr(PlatformConnections, "connection_for", noting)

    async def scenario():
        server = await serve_tcp([ModbusSlave(1, holding=dict(REGISTERS))], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: "dev" in found, 15)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found["dev"]


ASKS = "    setup: {min_pause_seconds: 0.85}\n"


@pytest.mark.parametrize(
    "profile_setup,entry_pause,expected",
    [
        (ASKS, None, 0.85),  # the profile asks, the entry says nothing
        (ASKS, 2, 2.0),  # the entry names a number: it wins
        (ASKS, 0, 0.0),  # even zero wins: the person switched the pause off
        ("", None, 0.0),  # nobody asks
        ("", 1.5, 1.5),
    ],
)
def test_the_pause_of_a_connection(tmp_path, monkeypatch, profile_setup, entry_pause, expected):
    assert pause_of(
        tmp_path, monkeypatch, profile_setup=profile_setup, entry_pause=entry_pause
    ) == pytest.approx(expected)
