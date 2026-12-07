"""The command API end to end (phase 8c-2): HTTP, login, role, command core, plugin that writes."""

import json

import httpx
from net import free_port, wait_until
from test_app import RecordingPlatform, run_app
from test_app_auth import PASSWORD, seed_operator
from test_app_control import (
    ALLOWED,
    charge_limit,
    forget_writer_modules,
    plugins_with_writer,
    writes_of,
)

from confluxius.status import AppStatus

OPEN = "{enabled: true, active: true, device_min_interval_seconds: 0}"
CLOSED = "{enabled: true}"


def configure(platform, plugins, control, port):
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        f"control: {control}\n"
        f"web: {{port: {port}}}\n"
        "resources:\n"
        "  - {id: bus1, kind: tcp, host: 127.0.0.1, port: 59999, adapter: modbus_tcp}\n"
        "integrations:\n"
        "  - {id: dev, plugin: writer_device, settings: {serial: sn1},"
        " connection: {resource: bus1, address: 1}, profile: ex_1000, variant: modbus,"
        f" devices: {ALLOWED}}}\n",
        encoding="utf-8",
    )


class Client:
    def __init__(self, port):
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}/api/v1", timeout=10)

    async def call(self, method, path, token=None, **kwargs):
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        return await self.http.request(method, path, headers=headers, **kwargs)

    async def login(self):
        reply = await self.call("POST", "/auth/login", json={"name": "admin", "password": PASSWORD})
        return reply.json()["token"]

    async def close(self):
        await self.http.aclose()


def run(tmp_path, control, scenario):
    forget_writer_modules()
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    configure(platform, plugins_with_writer(tmp_path), control, port)
    seed_operator(platform)
    out = {}

    async def during(app):
        entity = await charge_limit(app)
        await wait_until(lambda: app.web is not None and app.web.started)
        client = Client(port)
        try:
            out["result"] = await scenario(app, client, entity)
        finally:
            await client.close()
        out["writes"] = list(writes_of(app))
        out["health"] = AppStatus(app).health().commands

    try:
        _app, code, _events, _logs = run_app(platform, during, start_web=True)
    finally:
        forget_writer_modules()
    assert code == 0
    return out


def test_an_operator_sends_a_command_and_reads_its_trail(tmp_path):
    async def scenario(app, client, entity):
        token = await client.login()
        me = (await client.call("GET", "/auth/me", token)).json()
        sent = await client.call(
            "POST",
            "/commands?wait=5",
            token,
            json={"entity_id": entity, "setpoint": "1000", "key": "e2e"},
        )
        command_id = sent.json()["id"]
        one = (await client.call("GET", f"/commands/{command_id}", token)).json()
        trail = (await client.call("GET", f"/commands/{command_id}/events", token)).json()
        listed = (await client.call("GET", "/commands?state=confirmed", token)).json()
        return me, sent, one, trail, listed

    out = run(tmp_path, OPEN, scenario)
    me, sent, one, trail, listed = out["result"]
    assert sent.status_code == 202 and sent.json()["state"] == "confirmed"
    assert one["state"] == "confirmed" and one["origin"] == "user"
    assert one["actor"] == me["token_id"] and one["setpoint"] == "1000"
    assert trail["items"][0]["state"] == "requested"
    assert trail["items"][-1]["state"] == "confirmed"
    assert [item["id"] for item in listed["items"]] == [one["id"]]
    assert [(p, str(v)) for p, v in out["writes"]] == [("charge_limit", "1000")]
    assert out["health"]["submitted"] == {"api": 1, "internal": 0}


def test_a_viewer_token_cannot_command_and_nothing_reaches_the_plugin(tmp_path):
    async def scenario(app, client, entity):
        token = await client.login()
        made = await client.call(
            "POST", "/auth/tokens", token, json={"role": "viewer", "label": "reader"}
        )
        viewer = made.json()["token"]
        refused = await client.call(
            "POST", "/commands", viewer, json={"entity_id": entity, "setpoint": "1000"}
        )
        reading = await client.call("GET", "/commands", viewer)
        return refused, reading

    out = run(tmp_path, OPEN, scenario)
    refused, reading = out["result"]
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "role_forbidden"
    assert reading.status_code == 200 and reading.json() == {"items": []}
    assert out["writes"] == []


def test_no_token_and_a_revoked_token_are_unauthorized(tmp_path):
    async def scenario(app, client, entity):
        body = {"entity_id": entity, "setpoint": "1000"}
        anonymous = await client.call("POST", "/commands", json=body)
        token = await client.login()
        await client.call("POST", "/auth/logout", token)
        revoked = await client.call("POST", "/commands", token, json=body)
        return anonymous.status_code, revoked.status_code

    out = run(tmp_path, OPEN, scenario)
    assert out["result"] == (401, 401) and out["writes"] == []


def test_a_closed_layer_is_422_with_its_reason(tmp_path):
    async def scenario(app, client, entity):
        token = await client.login()
        reply = await client.call(
            "POST", "/commands", token, json={"entity_id": entity, "setpoint": "1000"}
        )
        return reply.status_code, reply.json()

    out = run(tmp_path, CLOSED, scenario)
    status, body = out["result"]
    assert status == 422 and body["error"]["code"] == "control_off"
    assert body["command"]["state"] == "rejected" and out["writes"] == []


def test_the_port_list_is_for_operators_and_listen_refuses_unknown_paths(tmp_path):
    async def scenario(app, client, entity):
        token = await client.login()
        ports = await client.call("GET", "/system/ports", token)
        unknown = await client.call(
            "POST", "/system/listen", token, json={"device": "/definitely/not/a/port"}
        )
        anonymous = await client.call("GET", "/system/ports")
        return ports.status_code, json.dumps(ports.json())[:1], unknown, anonymous.status_code

    out = run(tmp_path, CLOSED, scenario)
    ports, first, unknown, anonymous = out["result"]
    assert ports == 200 and first == "{" and anonymous == 401
    assert unknown.status_code == 422 and unknown.json()["error"]["code"] == "unknown_port"
