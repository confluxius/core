"""One profile read through the whole platform, for the reading tests of the plugins."""

import asyncio

from test_reading_end_to_end import QuietPlatform, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.tcp import serve_tcp
from tests.ports import free_port


def read_with_the_app(tmp_path, plugin, profile, slave, wanted, also=()):
    """(quality, value) per point, once all wanted points are valid."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: dach, plugin: {plugin}, profile: {profile}, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid(plugin, "dach", name) for name in (*wanted, *also)}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 60)
            if also:
                await asyncio.sleep(1)  # the cycle has asked for these too
            for name, uid in uids.items():
                state = app.states.get(uid)
                found[name] = (state.quality, state.value) if state else (None, None)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found
