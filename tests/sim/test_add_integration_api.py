"""A device created through the HTTP API of a running platform shows up in the device list and
delivers values."""

import asyncio

import httpx
from test_reading_end_to_end import QuietPlatform, example_plugins, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp

SECOND = entity_uid("example_device", "sn2", "ac_power")
REGISTERS = {30775: 500, 30776: 1, 40100: 1000}


def test_device_created_through_the_api_is_listed_and_read(tmp_path):
    platform = QuietPlatform(tmp_path)
    port, web_port = free_port(), free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        f"web: {{port: {web_port}}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n",
        encoding="utf-8",
    )
    body = {
        "base_revision": None,
        "integration": {
            "id": "dev2",
            "plugin": "example_device",
            "settings": {"serial": "sn2"},
            "profile": "ex_1000",
            "variant": "modbus",
            "connection": {"resource": "sim", "address": 2},
        },
    }

    async def scenario():
        server = await serve_tcp([ModbusSlave(2, holding=dict(REGISTERS))], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.config_versions is not None and app.web is not None, 15)
            await asyncio.sleep(0.5)  # the web server listens
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{web_port}") as client:
                bad = await client.post("/api/v1/integrations", json={"integration": 3})
                assert bad.status_code == 422
                reply = await client.post("/api/v1/integrations", json=body)
                assert reply.status_code == 201, reply.text
                assert reply.json()["restart_required"] is False
                await wait_until(lambda: app.states.get(SECOND) is not None, 15)
                devices = (await client.get("/api/v1/devices")).json()["items"]
                assert any(d.get("integration") == "dev2" or "sn2" in str(d) for d in devices)
                states = (await client.get("/api/v1/states")).json()["items"]
                assert any(s["entity_id"] == SECOND or SECOND in str(s) for s in states)
                again = await client.post("/api/v1/integrations", json=body)
                assert again.status_code == 409  # stale: the base revision moved on
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()
        return code

    assert asyncio.run(scenario()) == 0


def test_device_is_changed_and_removed_through_the_api(tmp_path):
    platform = QuietPlatform(tmp_path)
    port, web_port = free_port(), free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        f"web: {{port: {web_port}}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: aus_yaml, plugin: example_device, settings: {serial: sn1}, profile: ex_1000,"
        " variant: modbus, connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    new = {
        "id": "dev2",
        "plugin": "example_device",
        "settings": {"serial": "sn2"},
        "profile": "ex_1000",
        "variant": "modbus",
        "connection": {"resource": "sim", "address": 2},
    }

    async def scenario():
        slaves = [ModbusSlave(1, holding=dict(REGISTERS)), ModbusSlave(2, holding=dict(REGISTERS))]
        server = await serve_tcp(slaves, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.config_versions is not None and app.web is not None, 15)
            await asyncio.sleep(0.5)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{web_port}") as client:
                made = await client.post(
                    "/api/v1/integrations", json={"base_revision": None, "integration": new}
                )
                assert made.status_code == 201, made.text
                revision = made.json()["revision"]
                await wait_until(lambda: app.states.get(SECOND) is not None, 15)
                listed = {
                    i["id"]: i["editable"]
                    for i in (await client.get("/api/v1/integrations")).json()["items"]
                }
                assert listed == {"aus_yaml": False, "dev2": True}

                yaml_only = await client.request(
                    "DELETE", "/api/v1/integrations/aus_yaml", json={"base_revision": revision}
                )
                assert (
                    yaml_only.status_code == 409
                    and yaml_only.json()["error"]["code"] == "from_yaml"
                )
                fixed = await client.patch(
                    "/api/v1/integrations/dev2",
                    json={"base_revision": revision, "changes": {"plugin": "x"}},
                )
                assert (
                    fixed.status_code == 422
                    and fixed.json()["error"]["params"]["field"] == "plugin"
                )
                changed = await client.patch(
                    "/api/v1/integrations/dev2",
                    json={"base_revision": revision, "changes": {"settings": {"serial": "sn2"}}},
                )
                assert changed.status_code == 200, changed.text
                await wait_until(lambda: app.plugins.facts.device_keys_of("dev2") == ("sn2",), 15)
                running = app.plugins.facts.plugin("dev2")
                chosen = await client.patch(
                    "/api/v1/integrations/dev2",
                    json={
                        "base_revision": changed.json()["revision"],
                        "changes": {"display": {"sn2": ["ac_power"]}},
                    },
                )
                assert chosen.status_code == 200, chosen.text
                assert app.plugins.facts.plugin("dev2") is running  # not restarted
                assert app.plugins._instances["dev2"].config.device_display == {
                    "sn2": ("ac_power",)
                }
                shown = (await client.get("/api/v1/integrations/dev2")).json()
                assert shown["display"] == {"sn2": ["ac_power"]}
                assert shown["device_keys"] == ["sn2"]
                wrong = await client.patch(
                    "/api/v1/integrations/dev2",
                    json={
                        "base_revision": chosen.json()["revision"],
                        "changes": {"display": {"nope": ["ac_power"]}},
                    },
                )
                assert wrong.status_code == 422
                assert wrong.json()["error"]["params"]["name"] == "changes.display"
                changed = chosen
                gone = await client.request(
                    "DELETE",
                    "/api/v1/integrations/dev2",
                    json={"base_revision": changed.json()["revision"]},
                )
                assert gone.status_code == 200, gone.text
                listed = [
                    i["id"] for i in (await client.get("/api/v1/integrations")).json()["items"]
                ]
                assert listed == ["aus_yaml"]
                again = await client.request(
                    "DELETE",
                    "/api/v1/integrations/dev2",
                    json={"base_revision": gone.json()["revision"]},
                )
                assert again.status_code == 404
        finally:
            app.request_stop()
            code = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()
        return code

    assert asyncio.run(scenario()) == 0
