"""The command routes against the real command core, the real Shelly plugin and a simulated
Shelly (phase 8c-2); the role is checked by the access guard and again by the core."""

from decimal import Decimal

from command_fixtures import all_rows
from shelly_fixtures import gen1
from test_app_control_shelly import go, shelly_env
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.commands import Caller, Origin
from confluxius.core.credentials import Role
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app


def app_of(manager):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return create_app(FakeProvider(), translator, auth=FakeGate(), commands=manager)


async def post(app, body, token, query=""):
    return await request(
        app,
        "/api/v1/commands" + query,
        method="POST",
        headers={"Authorization": f"Bearer {token}"},
        json=body,
    )


def test_a_switch_is_written_through_the_route_and_confirmed(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            app = app_of(env.manager)
            reply = await post(
                app, {"entity_id": env.entity("relay_0"), "setpoint": 1}, OPERATOR, "?wait=5"
            )
            rows = await all_rows(env.db)
            return reply, env.device.writes, rows

    reply, writes, rows = go(tmp_path, scenario)
    assert reply.status_code == 202 and reply.json()["state"] == "confirmed"
    assert writes == [("/relay/0", {"turn": "on"})]
    assert [(row.origin, row.actor) for row in rows] == [("user", 2)]


def test_a_viewer_is_stopped_at_the_guard_and_never_reaches_the_device(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            reply = await post(
                app_of(env.manager), {"entity_id": env.entity("relay_0"), "setpoint": 1}, VIEWER
            )
            return reply, env.device.writes, await all_rows(env.db)

    reply, writes, rows = go(tmp_path, scenario)
    assert reply.status_code == 403 and writes == [] and rows == []


def test_the_core_stops_a_viewer_even_if_the_guard_is_bypassed(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            sub = await env.manager.submit(
                entity_id=env.entity("relay_0"),
                setpoint=Decimal(1),
                origin=Origin.USER,
                caller=Caller(9, Role.VIEWER),
            )
            return sub, env.device.writes

    sub, writes = go(tmp_path, scenario)
    assert sub.reason == "role_forbidden" and writes == []


def test_the_same_key_twice_is_one_command(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            app = app_of(env.manager)
            body = {"entity_id": env.entity("relay_0"), "setpoint": 1, "key": "once"}
            first = await post(app, body, OPERATOR, "?wait=5")
            second = await post(app, body, OPERATOR)
            return first, second, env.device.writes

    first, second, writes = go(tmp_path, scenario)
    assert second.status_code == 202 and second.json()["duplicate_of"] == first.json()["id"]
    assert len(writes) == 1
