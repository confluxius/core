"""Change a device while the platform runs: its neighbour on the bus keeps its rhythm, a change
that cannot start is undone and the device runs as before."""

import asyncio

from test_add_integration import FIRST, REGISTERS, SECOND, second_device, write_config
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.integration_service import IntegrationService
from confluxius.plugin_api.schema import Field
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp


def test_change_one_device_of_a_bus_and_undo_a_change_that_cannot_start(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    write_config(platform, port)

    async def scenario():
        slaves = [ModbusSlave(1, holding=dict(REGISTERS)), ModbusSlave(2, holding=dict(REGISTERS))]
        server = await serve_tcp(slaves, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.states.get(FIRST) is not None, 15)
            service = IntegrationService(
                app.config_versions,
                hooks=app.live_hooks(),
                settings=lambda: app.settings,
                translator=app.translator,
                # a schema that lets the wrong type of the serial through: the plugin refuses at start
                settings_schema=lambda plugin: Field(
                    kind="object", fields={"serial": Field(kind="integer")}
                ),
            )
            added = await service.add(None, second_device(), None)
            assert added.ok, added
            await wait_until(lambda: app.states.get(SECOND) is not None, 15)
            before = app.states.get(FIRST).received_at

            # a change that starts: the instance of dev2 is restarted, dev's rhythm goes on
            changed = await service.update(added.revision, "dev2", {"address": "3"})
            assert changed.ok and changed.state in ("starting", "running"), changed
            await wait_until(lambda: app.states.get(FIRST).received_at > before, 15)

            # a change that cannot start: undone, dev2 runs as before
            bad = await service.update(changed.revision, "dev2", {"settings": {"serial": 5}})
            assert (bad.ok, bad.code, bad.rolled_back) == (False, "start_failed", True), bad
            assert {s.instance_id: s.state.value for s in app.plugins.facts.status()}["dev2"] in (
                "starting",
                "running",
            )
            kept = (await app.config_versions.get(app.config_versions.active_revision))[1]
            entry = next(e for e in kept["integrations"] if e["id"] == "dev2")
            assert entry["settings"] == {"serial": "sn2"} and entry["connection"]["address"] == "3"
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
