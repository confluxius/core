"""A device can be removed whether it answers, has answered once or never did."""

import asyncio

import httpx
import pytest
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import device_uid

UID = device_uid("tasmota", "A1B2C3D4E5F6")


NEW_PLUG = {
    "integration": {
        "id": "dose",
        "plugin": "tasmota",
        "title": "Teststeckdose",
        "connection": {"resource": "dose_net"},
    },
}


async def listed(client):
    devices = (await client.get("/api/v1/devices")).json()["items"]
    setups = (await client.get("/api/v1/integrations")).json()["items"]
    return {d["uid"]: d for d in devices}, {i["id"]: i for i in setups}


@pytest.mark.parametrize("name", [None, "Teststeckdose", "Von früher"])
def test_a_plug_that_is_switched_off_can_be_removed(tmp_path, name):
    """`name`: that of the device in the database, from before setups were stored; None: the
    device never answered. One whose name fits no setup is removed by itself."""
    platform = QuietPlatform(tmp_path)
    web_port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"web: {{port: {web_port}}}\nresources:\n"
        "  - {id: dose_net, kind: http, host: 127.0.0.1, adapter: http,"
        f" port: {free_port()}}}\n",
        encoding="utf-8",
    )

    async def scenario():
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.web is not None and app.web.started, 15)
            if name is not None:
                app.registry.add_device("tasmota", "A1B2C3D4E5F6", name=name)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{web_port}") as client:
                made = await client.post(
                    "/api/v1/integrations", json={"base_revision": None, **NEW_PLUG}
                )
                assert made.status_code == 201, made.text
                devices, setups = await listed(client)
                plug = setups["dose"]
                assert (plug["title"], plug["expects_device"], plug["editable"]) == (
                    "Teststeckdose",
                    True,
                    True,
                )
                known = name == "Teststeckdose"
                if name is not None:
                    assert devices[UID]["instance"] == ("dose" if known else None)
                    alone = await client.delete(f"/api/v1/devices/{UID}")
                    assert alone.status_code == (409 if known else 200), alone.text
                gone = await client.request(
                    "DELETE",
                    "/api/v1/integrations/dose",
                    json={"base_revision": made.json()["revision"]},
                )
                assert gone.status_code == 200, gone.text
                devices, setups = await listed(client)
                assert "dose" not in setups
                assert all(d["orphaned"] for d in devices.values())
                assert (await client.delete("/api/v1/devices/tasmota:nie")).status_code == 404
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)

    asyncio.run(scenario())
