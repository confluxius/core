"""A second device added while the platform runs: the first keeps its rhythm, the second delivers
values, and a restart from the saved version gives the same state."""

import asyncio
from decimal import Decimal

from test_reading_end_to_end import QuietPlatform, example_plugins, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.integration_service import IntegrationService
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp

FIRST = entity_uid("example_device", "sn1", "ac_power")
SECOND = entity_uid("example_device", "sn2", "ac_power")
REGISTERS = {30775: 500, 30776: 1, 40100: 1000}


def write_config(platform, port):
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


def second_device():
    return {
        "id": "dev2",
        "plugin": "example_device",
        "settings": {"serial": "sn2"},
        "profile": "ex_1000",
        "variant": "modbus",
        "connection": {"resource": "sim", "address": 2},
    }


def test_device_added_while_running_delivers_and_survives_a_restart(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    write_config(platform, port)

    async def run_app(during):
        slaves = [ModbusSlave(1, holding=dict(REGISTERS)), ModbusSlave(2, holding=dict(REGISTERS))]
        server = await serve_tcp(slaves, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.states.get(FIRST) is not None, 15)
            await during(app)
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()
        assert code == 0

    async def add_second(app):
        await wait_until(lambda: app.config_versions is not None, 10)
        before = app.states.get(FIRST).received_at
        service = IntegrationService(
            app.config_versions,
            hooks=app.live_hooks(),
            settings=lambda: app.settings,
            translator=app.translator,
        )
        result = await service.add(None, second_device(), None)
        assert result.ok, result
        assert result.restart_required is False
        await wait_until(lambda: app.states.get(SECOND) is not None, 15)
        assert app.states.get(SECOND).value == Decimal(5000)
        assert SECOND in {e.uid for e in app.registry.entities()}
        await wait_until(lambda: app.states.get(FIRST).received_at > before, 15)  # no gap for A
        assert app.config_versions.restart_required is False

    async def after_restart(app):
        await wait_until(lambda: app.states.get(SECOND) is not None, 15)
        assert app.states.get(SECOND).value == Decimal(5000)

    asyncio.run(run_app(add_second))
    asyncio.run(run_app(after_restart))


def test_resource_loop_runs_even_when_the_platform_starts_without_resources(tmp_path):
    """A stream resource that is added later needs its read loop: without a resource at the start
    the loop must still be there (a meter added in the empty platform got no data)."""
    platform = QuietPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n", encoding="utf-8"
    )

    async def scenario():
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: "resources" in app.groups, 15)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)

    asyncio.run(scenario())


def test_stop_integration_also_closes_a_resource_that_was_loaded_at_the_start(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    write_config(platform, port)

    async def scenario():
        slaves = [ModbusSlave(1, holding=dict(REGISTERS))]
        server = await serve_tcp(slaves, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.states.get(FIRST) is not None, 15)
            assert [r.id for r in app.resources.info()] == ["sim"]
            await app.stop_integration("sim", "dev")  # `sim` came from the configuration
            assert app.resources.info() == []
            assert "dev" not in {s.instance_id for s in app.plugins.facts.status()}
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_remove_one_device_of_a_bus_keeps_the_other_running_and_the_data(tmp_path):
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
            )
            added = await service.add(None, second_device(), None)
            assert added.ok, added
            await wait_until(lambda: app.states.get(SECOND) is not None, 15)
            before = app.states.get(FIRST).received_at
            removed = await service.remove(added.revision, "dev2")
            assert removed.ok, removed
            assert "dev2" not in {s.instance_id for s in app.plugins.facts.status()}
            assert [r.id for r in app.resources.info()] == ["sim"]  # the bus stays open
            entity = app.registry.entity(SECOND)  # the entity and its value stay (orphaned)
            assert entity.orphaned and app.states.get(SECOND) is not None
            assert not app.registry.entity(FIRST).orphaned
            await wait_until(lambda: app.states.get(FIRST).received_at > before, 15)  # no gap
            again = await service.add(removed.revision, second_device(), None)  # comes back
            assert again.ok, again
            await wait_until(lambda: not app.registry.entity(SECOND).orphaned, 15)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_a_network_device_with_a_password_is_added_through_a_secret_and_read_after_a_restart(
    tmp_path, caplog
):
    """The wizard's way: a Shelly behind Basic authentication, the password only in secrets.yaml."""
    from pathlib import Path

    from confluxius.config.secret_store import SecretStore
    from confluxius.simulator.http import HttpDevice, load_routes

    fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "shelly"
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text("web: {}\n", encoding="utf-8")
    secret = "Sehr-Geheim-42"

    def readings(app):
        values = [app.states.get(e.uid) for e in app.registry.entities()]
        return [s for s in values if s is not None and s.quality.value == "valid"]

    async def run_app(during):
        device = HttpDevice(
            auth="basic",
            username="admin",
            password=secret,
            routes=load_routes(fixtures / "routes_gen1_plugs.yaml"),
        )
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.config_versions is not None, 15)
            await during(app)
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            device.drop_connections()
            await server.wait_closed()
        assert code == 0

    async def add(app):
        service = IntegrationService(
            app.config_versions,
            hooks=app.live_hooks(),
            settings=lambda: app.settings,
            translator=app.translator,
            secrets=SecretStore(platform.config_dir / "secrets.yaml", platform.protect_secret_file),
        )
        resource = {
            "id": "plug",
            "kind": "http",
            "host": "127.0.0.1",
            "port": port,
            "adapter": "http",
            "response_timeout_seconds": 1.0,
            "username": "admin",
            "password": secret,
        }
        integration = {
            "id": "plug",
            "plugin": "shelly",
            "settings": {"interval_seconds": 1},
            "connection": {"resource": "plug"},
        }
        result = await service.add(app.config_versions.active_revision, integration, resource)
        assert result.ok, result
        await wait_until(lambda: len(readings(app)) > 3, 20)

    async def after_restart(app):
        await wait_until(lambda: len(readings(app)) > 3, 20)

    with caplog.at_level("DEBUG"):
        asyncio.run(run_app(add))
        asyncio.run(run_app(after_restart))
    assert secret in (platform.config_dir / "secrets.yaml").read_text(encoding="utf-8")
    assert secret not in (platform.config_dir / "confluxius.yaml").read_text(encoding="utf-8")
    assert secret not in caplog.text
    assert not any(secret in p.read_text(errors="ignore") for p in platform.data_dir.rglob("*.log"))


def test_live_start_refuses_what_it_cannot_start(tmp_path):
    """The codes of the live hook: no host, no version, an unknown integration or resource,
    and a resource that is open already."""
    from confluxius.integration_service import LiveStartError

    platform = QuietPlatform(tmp_path)
    port = free_port()
    write_config(platform, port)

    async def code_of(app, resource_id, integration_id):
        try:
            await app.start_integration(resource_id, integration_id)
        except LiveStartError as error:
            return error.code
        return None

    async def scenario():
        assert await code_of(App(platform), None, "dev") == "not_available"
        slaves = [ModbusSlave(1, holding=dict(REGISTERS)), ModbusSlave(2, holding=dict(REGISTERS))]
        server = await serve_tcp(slaves, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.states.get(FIRST) is not None, 15)
            assert await code_of(app, None, "dev") == "start_failed"  # no version yet
            service = IntegrationService(
                app.config_versions,
                hooks=app.live_hooks(),
                settings=lambda: app.settings,
                translator=app.translator,
            )
            added = await service.add(None, second_device(), None)
            assert added.ok, added
            assert await code_of(app, None, "nope") == "start_failed"
            assert await code_of(app, "nope", "dev2") == "start_failed"
            assert await code_of(app, "sim", "dev2") == "resource_busy"
            assert [r.id for r in app.resources.info()] == ["sim"]
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
