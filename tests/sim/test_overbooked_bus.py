"""A device that became slow overbooks its bus: that refuses what adds to the bus, and nothing else.
Renaming, removing and a longer interval are what a person needs just then."""

import asyncio

from test_live_equals_restart import PATIENCE_SECONDS, PLUG, home_of, sdm120


async def until_overbooked(session):
    end = asyncio.get_running_loop().time() + PATIENCE_SECONDS
    while not (await session.get("health"))["load"]["bus"]["findings"]:
        assert asyncio.get_running_loop().time() < end
        await asyncio.sleep(0.3)


def test_a_slow_device_does_not_lock_the_other_changes(tmp_path, monkeypatch):
    home = home_of(tmp_path, monkeypatch)

    async def during(session):
        here = {"host": "127.0.0.1"}
        bus = {"id": "bus", "kind": "tcp", "adapter": "modbus_tcp", "port": home.bus, **here}
        await session.add("eastron", "netz", bus, 1, **sdm120("Netz"))
        http = {"kind": "http", "adapter": "http", "username": "admin", "password": "pw", **here}
        plug = {"id": "dose_netz", "port": home.plug, **http}
        await session.add("shelly", "dose", plug, title="Dose")
        await session.settled(eastron__netz="valid", **{PLUG.replace(":", "__"): "valid"})
        home.slaves[1].faults.delay = 0.45  # eight requests every two seconds
        await until_overbooked(session)

        second = {"id": "keller", "plugin": "eastron", **sdm120("Keller")}
        second["connection"] = {"resource": "bus", "address": 2}
        refused = await session.client.post(
            "integrations", json={"base_revision": home.revision, "integration": second}
        )
        assert refused.json()["error"]["code"] == "load_not_feasible"

        await session.save("PATCH", "integrations/dose", changes={"title": "Lampe"})
        await session.save("DELETE", "integrations/dose")
        slower = {"settings": {"interval_seconds": 60}}
        await session.save("PATCH", "integrations/netz", changes=slower)
        stored = await session.get("integrations/netz")
        assert stored["settings"]["interval_seconds"] == 60

    asyncio.run(home.run(during))
