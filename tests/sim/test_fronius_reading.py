"""The Fronius plugin through the whole chain: app, HTTP adapter and a simulated plant, and the
wizard's test with a plant whose Solar API is switched off."""

import asyncio
import json
from decimal import Decimal

import pytest
from test_growatt_setup import service_of
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.simulator.http import HttpDevice
from confluxius.status import AppStatus

FLOW = "/solar_api/v1/GetPowerFlowRealtimeData.fcgi"


def answer(body):
    return json.dumps({"Head": {"Status": {"Code": 0}}, "Body": body}).encode()


def routes(**site):
    base = {"Mode": "bidirectional", "P_PV": None, "P_Grid": 300.0, "P_Load": -300.0}
    base.update(P_Akku=None, E_Total=7604385.5, **site)
    inverters = {"1": {"DT": 99, "SOC": 7}}
    return {
        FLOW: answer({"Data": {"Site": base, "Inverters": inverters}}),
        "/solar_api/v1/GetInverterInfo.cgi": answer({"Data": {"1": {"DT": 99, "UniqueID": "7"}}}),
        "/solar_api/v1/GetLoggerInfo.cgi": answer({"LoggerInfo": {"SWVersion": "3.14.1-10"}}),
    }


def test_a_plant_at_night_is_read_and_the_house_consumption_stays_computable(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        "  - {id: dach, plugin: fronius, connection: {resource: sim}}\n",
        encoding="utf-8",
    )
    device = HttpDevice(routes=routes())
    found = {}

    async def scenario():
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            names = ("pv_power", "grid_power", "battery_power", "energy_total")
            uids = {name: entity_uid("fronius", "dach", name) for name in names}
            await wait_until(lambda: all(app.states.get(uid) for uid in uids.values()), 30)
            found.update({name: app.states.get(uid).value for name, uid in uids.items()})
            found["balance"] = AppStatus(app).balance_now()
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())

    assert (found["pv_power"], found["battery_power"]) == (0, 0)
    assert found["grid_power"] == Decimal(300)
    assert found["energy_total"] == Decimal("7604.3855")
    house = found["balance"].values["house_consumption"]
    assert (house.status, house.watts) == ("valid", Decimal(300))
    assert device.paths[0] == FLOW  # one round only: the infos follow four seconds later
    assert device.requests == len(device.paths)


async def wizard_test(service, serve):
    port = free_port()
    server = await serve("127.0.0.1", port)
    try:
        return await service.test(
            {
                "plugin": "fronius",
                "resource": {"kind": "http", "host": "127.0.0.1", "port": port},
                "settings": {},
            }
        )
    finally:
        server.close()
        await server.wait_closed()


def test_the_wizard_test_shows_the_values_of_the_plant(tmp_path):
    answered = asyncio.run(wizard_test(service_of(tmp_path), HttpDevice(routes=routes()).serve))
    assert answered["ok"] is True, answered
    values = {row["point"]: row["value"] for row in answered["entities"]}
    assert Decimal(values["grid_power"]) == Decimal(300)
    assert values["inverter_1_model"] == "Fronius Symo Hybrid 5.0-3-S"
    suggested = {
        r["point"]: r["role_suggested"] for r in answered["entities"] if r["role_suggested"]
    }
    assert suggested == {  # the roles step of the wizard shows them, so one can be taken away
        "pv_power": "pv_production",
        "grid_power": "grid_power",
        "battery_power": "battery_power",
    }


def not_found(body):
    """A server that answers every request with 404 and `body`."""

    async def handle(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        head = f"HTTP/1.1 404 Not Found\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        writer.write(head.encode() + body)
        await writer.drain()
        writer.close()

    async def serve(host, port):
        return await asyncio.start_server(handle, host, port)

    return serve


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (b"Solar API disabled by customer config", "solar_api_disabled"),
        (b"<h1>Not Found</h1>", "not_a_device"),
    ],
)
def test_the_wizard_says_why_a_plant_does_not_answer(tmp_path, body, problem):
    answered = asyncio.run(wizard_test(service_of(tmp_path), not_found(body)))
    assert (answered["ok"], answered["problem"]) == (False, problem)
