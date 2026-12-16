"""The wizard's test of a second device at a connection that a running device already uses: it
borrows the running connection (one TCP connection at the device), and nothing it does, not even
a wrong unit ID, disturbs the running device."""

import asyncio
import sys

import httpx
import pytest
from test_eastron_reading import EastronSlave, meter
from test_reading_end_to_end import QuietPlatform, free_port, wait_until
from test_victron_reading import EXAMPLE, MPPT, SHUNT

from confluxius.app import App
from confluxius.core.health import Availability
from confluxius.core.registry import entity_uid
from confluxius.plugin_api import Quality
from confluxius.simulator.__main__ import _slaves, parse_args
from confluxius.simulator.tcp import serve_tcp


class CountingProxy:
    """A TCP relay in front of the simulator that counts the connections made to the device."""

    def __init__(self, target_port):
        self.target_port = target_port
        self.connections = 0
        self.server = None

    async def start(self, port):
        self.server = await asyncio.start_server(self._relay, "127.0.0.1", port)

    async def _relay(self, reader, writer):
        self.connections += 1
        up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.target_port)

        async def pump(source, sink):
            try:
                while data := await source.read(4096):
                    sink.write(data)
                    await sink.drain()
            except OSError:
                pass
            finally:
                sink.close()

        await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))

    async def close(self):
        self.server.close()
        await self.server.wait_closed()


def write_config(platform, port, web_port, resource, integration):
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        f"web: {{port: {web_port}}}\n"
        "resources:\n"
        f"  - {{id: gx, kind: tcp, host: 127.0.0.1, port: {port}, {resource},"
        " response_timeout_seconds: 0.5}\n"
        "integrations:\n"
        f"  - {integration}\n",
        encoding="utf-8",
    )


async def with_running_app(platform, running_uid, device_server, steps):
    """Start the app, wait until the running device has a valid state, run `steps(app, client)`."""
    app = App(platform)
    task = asyncio.create_task(app.run())
    try:
        await wait_until(lambda: app.web is not None and app.states.get(running_uid), 30)
        await asyncio.sleep(0.5)  # the web server listens
        port = app.settings["web"]["port"]
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=60) as client:
            return await steps(app, client)
    finally:
        app.request_stop()
        assert await asyncio.wait_for(task, 60) == 0
        device_server.close()
        await device_server.wait_closed()


def victron_draft(unit, profile="solarcharger"):
    return {
        "plugin": "victron",
        "resource": {"id": "gx"},
        "settings": {},
        "profile": profile,
        "variant": "modbus",
        "address": unit,
    }


def run_victron(tmp_path, steps):
    platform = QuietPlatform(tmp_path)
    sim_port, port, web_port = free_port(), free_port(), free_port()
    write_config(
        platform,
        port,
        web_port,
        "adapter: modbus_tcp",
        "{id: shunt, plugin: victron, profile: battery, variant: modbus,"
        f" settings: {{interval_seconds: 1}}, connection: {{resource: gx, address: {SHUNT}}}}}",
    )
    slaves = _slaves(parse_args(["tcp", "--registers", "0", "--values", str(EXAMPLE)]))
    proxy = CountingProxy(sim_port)

    async def scenario():
        server = await serve_tcp(slaves, "127.0.0.1", sim_port)
        await proxy.start(port)
        try:
            uid = entity_uid("victron", "shunt", "soc")
            return await with_running_app(
                platform, uid, server, lambda app, client: steps(app, client, uid, proxy)
            )
        finally:
            await proxy.close()

    return asyncio.run(scenario())


def test_a_second_service_of_the_gx_is_tested_over_the_running_connection(tmp_path):
    async def steps(app, client, uid, proxy):
        reply = await client.post("/api/v1/setup/test", json=victron_draft(MPPT))
        assert reply.status_code == 200, reply.text
        answer = reply.json()
        assert answer["ok"] is True, answer
        values = {row["point"]: row for row in answer["entities"]}
        assert values["pv_power"]["value"] == "180"
        assert answer.get("profile_check") is None  # the profile is field-tested: no check step
        assert proxy.connections == 1  # borrowed, not a connection of its own
        await asyncio.sleep(1.5)  # the running device keeps reading
        state = app.states.get(uid)
        assert state.quality is Quality.VALID
        assert app.resources.lendable("gx") is not None  # still open

    run_victron(tmp_path, steps)


def test_a_wrong_unit_fails_and_leaves_the_running_device_alone(tmp_path):
    async def steps(app, client, uid, proxy):
        reply = await client.post("/api/v1/setup/test", json=victron_draft(77))
        assert reply.status_code == 200, reply.text
        answer = reply.json()
        assert answer["ok"] is False and answer["problem"], answer
        health = app.resources.health("gx")
        assert health.blocked_for("77") == 0  # the test's timeouts count toward nothing
        assert health.availability(str(SHUNT)) is Availability.ONLINE
        before = app.states.get(uid).received_at
        await wait_until(lambda: app.states.get(uid).received_at > before, 10)
        assert app.states.get(uid).quality is Quality.VALID
        assert proxy.connections == 1

    run_victron(tmp_path, steps)


def test_unknown_or_unfit_resources_are_refused(tmp_path):
    async def steps(app, client, uid, proxy):
        unknown = await client.post(
            "/api/v1/setup/test", json={**victron_draft(MPPT), "resource": {"id": "nope"}}
        )
        assert unknown.status_code == 422
        extra = await client.post(
            "/api/v1/setup/test",
            json={**victron_draft(MPPT), "resource": {"id": "gx", "host": "10.0.0.1"}},
        )
        assert extra.status_code == 422
        # a GX connection is plain Modbus TCP: a meter that needs RTU frames does not fit it
        unfit = await client.post(
            "/api/v1/setup/test",
            json={
                "plugin": "mppsolar",
                "resource": {"id": "gx"},
                "settings": {},
                "address": 1,
            },
        )
        assert unfit.status_code == 422

    run_victron(tmp_path, steps)


def test_a_second_meter_on_an_rtu_bus_is_tested_over_the_running_gateway(tmp_path):
    platform = QuietPlatform(tmp_path)
    port, web_port = free_port(), free_port()
    write_config(
        platform,
        port,
        web_port,
        "adapter: modbus_rtu, serial_bus: true",
        "{id: zaehler, plugin: eastron, profile: sdm120, variant: modbus,"
        " connection: {resource: gx, address: 1}}",
    )
    inputs, holding = meter("sdm120")
    slaves = [EastronSlave(1, inputs=inputs, holding=holding)]
    slaves.append(EastronSlave(2, inputs=dict(inputs), holding=dict(holding)))

    async def steps(app, client):
        reply = await client.post(
            "/api/v1/setup/test",
            json={
                "plugin": "eastron",
                "resource": {"id": "gx"},
                "settings": {},
                "profile": "sdm120",
                "variant": "modbus",
                "address": 2,
            },
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["ok"] is True, reply.json()
        assert slaves[1].reads  # the second meter was asked over the bus

    async def scenario():
        server = await serve_tcp(slaves, "127.0.0.1", port, rtu=True)
        uid = entity_uid("eastron", "zaehler", "voltage")
        await with_running_app(platform, uid, server, steps)

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX")
def test_a_second_meter_on_a_serial_port_is_tested_over_the_running_port(tmp_path):
    from confluxius.simulator.pty import serve_pty

    platform = QuietPlatform(tmp_path)
    web_port = free_port()
    inputs, holding = meter("sdm120")
    slaves = [
        EastronSlave(1, inputs=inputs, holding=holding),
        EastronSlave(2, inputs=dict(inputs), holding=dict(holding)),
    ]
    path, stop = serve_pty(slaves, baudrate=9600)
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        f"web: {{port: {web_port}}}\n"
        "resources:\n"
        f"  - {{id: bus, kind: serial, device: '{path}', adapter: modbus_rtu, baudrate: 9600,"
        " response_timeout_seconds: 0.5}\n"
        "integrations:\n"
        "  - {id: zaehler, plugin: eastron, profile: sdm120, variant: modbus,"
        " connection: {resource: bus, address: 1}}\n",
        encoding="utf-8",
    )

    class Stopper:
        def close(self):
            stop.set()

        async def wait_closed(self):
            pass

    async def steps(app, client):
        reply = await client.post(
            "/api/v1/setup/test",
            json={
                "plugin": "eastron",
                "resource": {"id": "bus"},
                "settings": {},
                "profile": "sdm120",
                "variant": "modbus",
                "address": 2,
            },
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["ok"] is True, reply.json()
        assert slaves[1].reads  # asked over the port the running meter holds
        assert app.resources.lendable("bus") is not None

    uid = entity_uid("eastron", "zaehler", "voltage")
    asyncio.run(with_running_app(platform, uid, Stopper(), steps))


def test_a_test_that_reads_no_value_at_all_fails(tmp_path):
    # the GX refuses every register of the system service at the battery monitor's unit: each
    # register is asked alone and comes back empty, which is no device of this kind
    async def steps(app, client, uid, proxy):
        reply = await client.post("/api/v1/setup/test", json=victron_draft(SHUNT, "system"))
        answer = reply.json()
        assert answer["ok"] is False, answer
        assert answer["problem"] == "not_a_device"
        assert answer["entities"] == []

    run_victron(tmp_path, steps)


def test_the_taken_addresses_follow_add_change_and_remove(tmp_path):
    # through the real platform: the list the wizard asks for and the refusal of the server
    def mppt(unit):
        return {
            "base_revision": None,
            "integration": {
                "id": "mppt",
                "plugin": "victron",
                "profile": "solarcharger",
                "variant": "modbus",
                "settings": {"interval_seconds": 1},
                "connection": {"resource": "gx", "address": unit},
            },
        }

    async def taken(client):
        reply = await client.get("/api/v1/setup/resources?taken=gx")
        return sorted(item["address"] for item in reply.json()["items"])

    async def steps(app, client, uid, proxy):
        assert await taken(client) == [str(SHUNT)]  # the device of the hand-written file
        refused = await client.post("/api/v1/integrations", json=mppt(SHUNT))
        assert refused.status_code == 422, refused.text
        assert [i["code"] for i in refused.json()["issues"]] == ["address_taken"]
        added = await client.post("/api/v1/integrations", json=mppt(MPPT))
        assert added.status_code == 201, added.text
        assert await taken(client) == sorted([str(SHUNT), str(MPPT)])
        revision = added.json()["revision"]
        moved = await client.patch(
            "/api/v1/integrations/mppt",
            json={"base_revision": revision, "changes": {"address": SHUNT}},
        )
        assert moved.status_code == 422, moved.text
        moved = await client.patch(
            "/api/v1/integrations/mppt",
            json={"base_revision": revision, "changes": {"address": 99}},
        )
        assert moved.status_code == 200, moved.text
        assert await taken(client) == sorted([str(SHUNT), "99"])
        gone = await client.request(
            "DELETE", "/api/v1/integrations/mppt", json={"base_revision": moved.json()["revision"]}
        )
        assert gone.status_code == 200, gone.text
        assert await taken(client) == [str(SHUNT)]

    run_victron(tmp_path, steps)
