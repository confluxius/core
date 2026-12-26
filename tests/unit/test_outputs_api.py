"""Outputs over the API: listing them, and changing their releases while the platform runs."""

import asyncio
from decimal import Decimal

import pytest
from control_fixtures import control_env
from net import free_port, wait_until
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from test_app import RecordingPlatform, run_app
from test_app_auth import seed_operator
from test_app_commands_api import Client
from test_app_control import charge_limit, forget_writer_modules, plugins_with_writer, writes_of
from test_integration_service import (
    FakeHooks,
    content_of,
    scenario,
    service_of,
    with_one_device,
)
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.credentials import Principal, Role
from confluxius.core.outputs import ControlState, OutputSetting
from confluxius.core.registry import device_uid
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.outputs_service import OutputsService
from confluxius.plugin_api import OutputKind
from confluxius.plugins.instances import InstanceState
from confluxius.version_changes import ChangeResult
from confluxius.web.access import POLICY
from confluxius.web.api import create_app
from confluxius.web.setup_routes import _Bad, build_integration_routes, parse_change

PATH = "/api/v1/integrations/netz"


def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


# --- GET /outputs -----------------------------------------------------------------------------


def outputs_service(env, *, editable=("inst-SN1",), plugins=None):
    plugins = {"inst-SN1": "dev"} if plugins is None else plugins

    async def editable_ids():
        return set(editable)

    return OutputsService(
        control=env.control,
        registry=env.registry,
        host=lambda: env.host.facts,
        plugin_of=plugins.get,
        editable=editable_ids,
    )


def listed(tmp_path, body, **options):
    async def run():
        async with control_env(tmp_path, ("SN1", "accept"), **options) as env:
            return await body(env)

    return asyncio.run(run())


def by_key(reply):
    return {(item["instance"], item["key"]): item for item in reply["items"]}


def test_the_list_names_each_output_with_its_values_and_settings(tmp_path):
    async def body(env):
        return await outputs_service(env).list(), env.entity_ids["SN1"], env.button_ids["SN1"]

    reply, limit, pulse = listed(tmp_path, body, button=True)

    assert reply["control_active"] is True
    found = by_key(reply)
    assert list(found) == [("inst-SN1", "charge_limit"), ("inst-SN1", "pulse")]
    assert found[("inst-SN1", "charge_limit")] == {
        "device_uid": device_uid("dev", "SN1"),
        "device_key": "SN1",
        "instance": "inst-SN1",
        "key": "charge_limit",
        "kind": "value",
        "editable": True,
        "attached_choices": ["other"],
        "settings": {"allowed": True, "attached": "other", "confirm": False, "name": ""},
        "withdrawn": False,
        "blocked": None,
        "values": [
            {
                "entity_id": limit,
                "point": "charge_limit",
                "entity_type": "number",
                "action": None,
                "writable": True,
                "limits": {
                    "minimum": "0",
                    "maximum": "5000",
                    "step": "100",
                    "values": [],
                    "unit": "W",
                },
            }
        ],
    }
    button = found[("inst-SN1", "pulse")]
    assert button["settings"] == {"allowed": False, "attached": None, "confirm": False, "name": ""}
    assert button["blocked"] == "output_not_released"
    assert button["values"] == [
        {
            "entity_id": pulse,
            "point": "pulse",
            "entity_type": "button",
            "action": "pulse",
            "writable": True,
            "limits": {
                "minimum": "1",
                "maximum": "1",
                "step": "1",
                "values": [],
                "unit": None,
            },
        }
    ]


@pytest.mark.parametrize(
    ("active", "released", "running", "blocked"),
    [
        (False, (), False, "control_off"),
        (True, (), False, "output_not_released"),
        (True, ("SN1",), False, "device_unavailable"),
        (True, ("SN1",), True, None),
    ],
)
def test_blocked_names_the_first_reason_that_applies(tmp_path, active, released, running, blocked):
    async def body(env):
        instance = env.host._instances["inst-SN1"]
        if not running:
            instance.state = InstanceState.STARTING
        reply = await outputs_service(env).list()
        instance.state = InstanceState.RUNNING
        return reply

    reply = listed(tmp_path, body, active=active, released=released)

    (item,) = reply["items"]
    assert reply["control_active"] is active
    assert item["blocked"] == blocked
    assert [value["writable"] for value in item["values"]] == [running]


def test_stored_settings_without_a_known_output_are_listed_without_values(tmp_path):
    async def body(env):
        env.control.apply_version(
            {
                "control": {"active": True},
                "integrations": [
                    {
                        "id": "inst-SN1",
                        "devices": {
                            "SN1": {
                                "outputs": {
                                    "gone": {
                                        "allowed": True,
                                        "attached": "door",
                                        "layout": 2,
                                        "name": "Tor",
                                    }
                                }
                            }
                        },
                    },
                    {"id": "away", "devices": {"X": {"outputs": {"r": {"allowed": False}}}}},
                    {"id": "unheard", "devices": {"Y": {"outputs": {"r": {"withdrawn": True}}}}},
                ],
            }
        )
        service = outputs_service(
            env, editable=("inst-SN1",), plugins={"inst-SN1": "dev", "away": "other"}
        )
        return await service.list()

    found = by_key(listed(tmp_path, body))

    assert found[("inst-SN1", "gone")] == {
        "device_uid": device_uid("dev", "SN1"),
        "device_key": "SN1",
        "instance": "inst-SN1",
        "key": "gone",
        "kind": None,
        "editable": True,
        "attached_choices": [],
        "settings": {"allowed": True, "attached": "door", "confirm": True, "name": "Tor"},
        "withdrawn": False,
        "blocked": "device_unavailable",
        "values": [],
    }
    away = found[("away", "r")]
    assert (away["device_uid"], away["editable"], away["blocked"]) == (
        device_uid("other", "X"),
        False,
        "output_not_released",
    )
    unheard = found[("unheard", "r")]
    assert (unheard["device_uid"], unheard["withdrawn"]) == (None, True)
    # the known output of the same device is still there, with nothing stored
    assert found[("inst-SN1", "charge_limit")]["settings"]["allowed"] is False


def test_the_list_can_be_narrowed_to_one_device(tmp_path):
    async def body(env):
        service = outputs_service(env)
        return (
            await service.list(device_uid("dev", "SN2")),
            await service.list("dev:nothing"),
        )

    async def run():
        async with control_env(tmp_path, ("SN1", "accept"), ("SN2", "accept")) as env:
            return await body(env)

    second, nothing = asyncio.run(run())

    assert [item["device_key"] for item in second["items"]] == ["SN2"]
    assert second["items"][0]["editable"] is False  # not in the active version
    assert nothing["items"] == []


def test_the_route_hands_the_device_to_the_service_and_needs_no_service_to_exist():
    class Outputs:
        async def list(self, device_uid=None):
            return {"control_active": False, "items": [], "asked": device_uid}

    app = create_app(FakeProvider(), translator(), outputs=Outputs())

    async def run():
        return (
            await request(app, "/api/v1/outputs"),
            await request(app, "/api/v1/outputs?device=dev%3ASN1"),
            await request(create_app(FakeProvider(), translator()), "/api/v1/outputs"),
        )

    all_, one, without = asyncio.run(run())

    assert (all_.status_code, all_.json()["asked"]) == (200, None)
    assert one.json()["asked"] == "dev:SN1"
    assert (without.status_code, without.json()["error"]["code"]) == (503, "config_unavailable")


def test_every_new_route_is_in_the_policy():
    assert POLICY[("GET", "/api/v1/outputs")] == "viewer"
    app = create_app(FakeProvider(), translator())
    assert "/api/v1/outputs" in [route.path for route in app.routes]


# --- who may change releases ------------------------------------------------------------------


class SpyApi:
    def __init__(self):
        self.updates = []

    async def update(self, base, integration_id, changes):
        self.updates.append((base, integration_id, changes))
        return ChangeResult(True, None, revision=base + 1)


ALLOW = {"base_revision": 1, "changes": {"outputs": {"SN1": {"r": {"allowed": False}}}}}


def patch(app, token=None, body=ALLOW):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, PATH, method="PATCH", headers=headers, json=body))


@pytest.mark.parametrize("gate", [None, FakeGate(enforcing=False), FakeGate()])
def test_changing_outputs_needs_a_login_whatever_the_gate_does(gate):
    api = SpyApi()
    app = create_app(FakeProvider(), translator(), auth=gate, integration_api=api)

    reply = patch(app)

    assert (reply.status_code, reply.json()["error"]["code"]) == (401, "unauthorized")
    assert api.updates == []


def as_principal(app, principal):
    """The app behind a login that has already happened; the route table enforces nothing."""

    async def run(scope, receive, send):
        scope.setdefault("state", {})["principal"] = principal
        await app(scope, receive, send)

    return run


@pytest.mark.parametrize(("role", "status"), [(Role.VIEWER, 403), (Role.OPERATOR, 200)])
def test_the_handler_itself_asks_for_the_operator(role, status):
    api = SpyApi()

    def error(code, status_code, **params):
        return JSONResponse({"error": {"code": code}}, status_code=status_code)

    app = Starlette(routes=build_integration_routes(api, error), middleware=list[Middleware]())

    reply = patch(as_principal(app, Principal(1, "x", role)))

    assert reply.status_code == status
    if status == 403:
        assert reply.json()["error"]["code"] == "role_forbidden"
    assert len(api.updates) == (1 if status == 200 else 0)


@pytest.mark.parametrize(
    "outputs", [None, {}, "x", {"SN1": {"r": {"allowed": True, "attached": "light"}}}]
)
def test_the_login_comes_before_the_look_at_the_shape(outputs):
    api = SpyApi()
    app = create_app(
        FakeProvider(), translator(), auth=FakeGate(enforcing=False), integration_api=api
    )

    reply = patch(app, body={"changes": {"outputs": outputs, "title": "x"}})

    assert reply.status_code == 401
    assert api.updates == []


def test_other_changes_need_no_principal_as_before():
    api = SpyApi()
    app = create_app(
        FakeProvider(), translator(), auth=FakeGate(enforcing=False), integration_api=api
    )

    reply = patch(app, body={"base_revision": 1, "changes": {"title": "x"}})

    assert reply.status_code == 200 and len(api.updates) == 1


def test_an_operator_token_gets_through_the_gate():
    api = SpyApi()
    app = create_app(FakeProvider(), translator(), auth=FakeGate(), integration_api=api)

    assert patch(app, VIEWER).status_code == 403
    assert patch(app, OPERATOR).status_code == 200
    assert len(api.updates) == 1


def test_outputs_without_any_user_need_a_login(tmp_path):
    async def body(versions):
        service = await with_one_device(versions, OutputHooks())
        app = create_app(
            FakeProvider(), translator(), auth=FakeGate(enforcing=False), integration_api=service
        )
        sent = {
            "base_revision": 1,
            "changes": {"outputs": {"SN1": {"relay_0": {"allowed": True, "attached": "light"}}}},
        }
        reply = await request(app, PATH, method="PATCH", json=sent)
        assert reply.status_code == 401
        assert versions.active_revision == 1
        assert "devices" not in (await content_of(versions, 1))["integrations"][0]

    scenario(tmp_path, body)


def test_adding_a_device_with_outputs_is_refused():
    api = SpyApi()
    app = create_app(FakeProvider(), translator(), integration_api=api)
    devices = {"SN1": {"outputs": {"relay_0": {"allowed": True, "attached": "light"}}}}
    sent = {"integration": {"id": "n", "plugin": "meter", "devices": devices}}

    reply = asyncio.run(request(app, "/api/v1/integrations", method="POST", json=sent))

    assert reply.status_code == 422
    assert reply.json()["error"]["params"] == {"name": "integration"}


# --- the shape of a PATCH ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "other", [{"title": "x"}, {"display": {"SN1": None}}, {"settings": {"a": 1}}, {"nope": 1}]
)
def test_nothing_else_stands_next_to_the_outputs(other):
    changes = {"outputs": {"SN1": {"r": None}}, **other}
    with pytest.raises(_Bad) as bad:
        parse_change({"base_revision": 1, "changes": changes})
    assert bad.value.name == "changes.outputs"


@pytest.mark.parametrize(
    ("outputs", "name"),
    [
        (None, "changes.outputs"),
        ({}, "changes.outputs"),
        ([], "changes.outputs"),
        ({"": {"r": None}}, "changes.outputs"),
        ({"SN1": None}, "changes.outputs"),
        ({"SN1": {}}, "changes.outputs"),
        ({"SN1": {"": None}}, "changes.outputs"),
        ({"x" * 301: {"r": None}}, "changes.outputs"),
        ({"SN1": {"x" * 301: None}}, "changes.outputs"),
        ({"SN1": {"r": True}}, "changes.outputs.SN1.r"),
        ({"SN1": {"r": {}}}, "changes.outputs.SN1.r.allowed"),
        ({"SN1": {"r": {"allowed": 1}}}, "changes.outputs.SN1.r.allowed"),
        ({"SN1": {"r": {"allowed": "true"}}}, "changes.outputs.SN1.r.allowed"),
        ({"SN1": {"r": {"allowed": False, "withdrawn": False}}}, "changes.outputs.SN1.r"),
        ({"SN1": {"r": {"allowed": False, "attached": "tor"}}}, "changes.outputs.SN1.r.attached"),
        ({"SN1": {"r": {"allowed": False, "attached": ["a"]}}}, "changes.outputs.SN1.r.attached"),
        ({"SN1": {"r": {"allowed": False, "confirm": None}}}, "changes.outputs.SN1.r.confirm"),
        ({"SN1": {"r": {"allowed": False, "name": None}}}, "changes.outputs.SN1.r.name"),
        ({"SN1": {"r": {"allowed": False, "name": "x" * 81}}}, "changes.outputs.SN1.r.name"),
    ],
)
def test_a_wrong_shape_of_the_outputs_is_refused(outputs, name):
    with pytest.raises(_Bad) as bad:
        parse_change({"base_revision": 1, "changes": {"outputs": outputs}})
    assert bad.value.name == name


def test_a_good_shape_of_the_outputs_passes():
    outputs = {
        "SN1": {
            "a": {"allowed": True, "attached": "door", "confirm": False, "name": f" {'x' * 80} "},
            "b": {"allowed": False, "attached": None},
            "c": None,
        }
    }
    body = {"base_revision": 1, "changes": {"outputs": outputs}}
    assert parse_change(body) == (1, body["changes"])


# --- the change itself ------------------------------------------------------------------------


class OutputHooks(FakeHooks):
    """The device `SN1` of `netz` with two switches and a roller."""

    def __init__(self):
        super().__init__()
        self.known_outputs = {
            ("netz", "SN1"): {
                "relay_0": OutputKind.SWITCH,
                "relay_1": OutputKind.SWITCH,
                "roller_0": OutputKind.ROLLER,
            }
        }

    def device_keys(self, integration_id):
        return ("SN1",)


def with_control(versions, **options):
    control = ControlState(**options)
    versions.add_activation_listener(control.apply_version)
    return control


async def one_device(versions, control=None, hooks=None):
    hooks = hooks or OutputHooks()
    service = service_of(versions, hooks, control=control)
    await with_one_device(versions, hooks)  # revision 1, through a service of its own
    return service, hooks


async def stored(versions, revision):
    return (await content_of(versions, revision))["integrations"][0].get("devices")


def outputs_of(**entries):
    return {"outputs": {"SN1": entries}}


def test_allowing_saves_a_version_and_applies_it_without_a_restart(tmp_path):
    async def body(versions):
        control = with_control(versions)
        service, hooks = await one_device(versions, control)
        calls = list(hooks.calls)

        result = await service.update(
            1, "netz", outputs_of(relay_0={"allowed": True, "attached": "light"})
        )

        assert (result.ok, result.code, result.revision) == (True, None, 2)
        assert result.restart_required is False and versions.loaded_revision == 2
        assert hooks.applied[-1] == 2
        assert hooks.calls == calls  # neither stopped nor started
        assert await stored(versions, 2) == {
            "SN1": {
                "outputs": {
                    "relay_0": {
                        "allowed": True,
                        "attached": "light",
                        "confirm": False,
                        "layout": 2,
                    }
                }
            }
        }
        assert control.allows(("netz", "SN1", "relay_0"), OutputKind.SWITCH)

    scenario(tmp_path, body)


def test_a_release_without_layout_is_listed_as_withdrawn(tmp_path):
    async def body(env):
        env.control.apply_version(
            {
                "control": {"active": True},
                "integrations": [
                    {
                        "id": "inst-SN1",
                        "devices": {
                            "SN1": {
                                "outputs": {"charge_limit": {"allowed": True, "attached": "other"}}
                            }
                        },
                    }
                ],
            }
        )
        return await outputs_service(env).list()

    item = by_key(listed(tmp_path, body))[("inst-SN1", "charge_limit")]

    assert item["withdrawn"] is True
    assert item["settings"] == {"allowed": False, "attached": "other", "confirm": False, "name": ""}
    assert item["blocked"] == "output_not_released"


def test_saving_an_output_stores_layout_2(tmp_path):
    async def body(versions):
        service, _ = await one_device(versions)
        locked = {"allowed": False, "attached": "light"}
        assert (await service.update(1, "netz", outputs_of(relay_0=locked))).ok
        entry = (await stored(versions, 2))["SN1"]["outputs"]["relay_0"]
        assert entry["layout"] == 2
        # the wish cannot bring a layout of its own: it stays an unknown key of the wish
        wished = {"allowed": True, "attached": "light", "layout": 3}
        assert (await service.update(2, "netz", outputs_of(relay_0=wished))).ok
        assert (await stored(versions, 3))["SN1"]["outputs"]["relay_0"]["layout"] == 2

    scenario(tmp_path, body)


def test_an_old_release_shows_as_withdrawn_and_saving_allows_it_again(tmp_path):
    async def body(versions):
        control = with_control(versions)
        service, _ = await one_device(versions, control)
        key = ("netz", "SN1", "relay_0")
        old = {"relay_0": {"allowed": True, "attached": "light", "confirm": False}}
        content = dict(await content_of(versions, 1))
        entry = dict(content["integrations"][0])
        entry["devices"] = {"SN1": {"outputs": old}}
        content["integrations"] = [entry]
        await activate(versions, content, 1)

        assert control.allows(key, OutputKind.SWITCH) is False
        assert control.setting(key).withdrawn is True

        assert (await service.update(2, "netz", outputs_of(relay_0=old["relay_0"]))).ok
        assert control.allows(key, OutputKind.SWITCH)

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("entry", "kept"),
    [
        ({"allowed": True, "attached": "door"}, {"confirm": True}),
        ({"allowed": True, "attached": "door", "confirm": False}, {"confirm": False}),
        ({"allowed": True, "attached": "socket", "confirm": True}, {"confirm": True}),
        ({"allowed": False}, {"confirm": False}),
        ({"allowed": False, "attached": None, "name": "   "}, {"confirm": False}),
        ({"allowed": False, "name": "  Tor  "}, {"confirm": False, "name": "Tor"}),
    ],
)
def test_confirm_has_a_default_and_nothing_empty_is_stored(tmp_path, entry, kept):
    async def body(versions):
        service, _ = await one_device(versions)
        assert (await service.update(1, "netz", outputs_of(relay_0=entry))).ok
        expected = {"allowed": entry["allowed"], "layout": 2, **kept}
        if entry.get("attached"):
            expected["attached"] = entry["attached"]
        assert (await stored(versions, 2))["SN1"]["outputs"]["relay_0"] == expected

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("device_key", "output", "attached", "field"),
    [
        ("SN1", "relay_9", "light", "changes.outputs.SN1.relay_9"),
        ("SN9", "relay_0", "light", "changes.outputs.SN9.relay_0"),
        ("SN1", "relay_0", None, "changes.outputs.SN1.relay_0.attached"),
        ("SN1", "relay_0", "cover", "changes.outputs.SN1.relay_0.attached"),
        ("SN1", "roller_0", "light", "changes.outputs.SN1.roller_0.attached"),
    ],
)
def test_only_a_known_output_with_a_fitting_attached_can_be_allowed(
    tmp_path, device_key, output, attached, field
):
    async def body(versions):
        service, _ = await one_device(versions)
        entry = {"allowed": True, "attached": attached}
        changes = {
            "outputs": {
                "SN1": {"relay_1": {"allowed": True, "attached": "other"}},
            }
        }
        changes["outputs"].setdefault(device_key, {})[output] = entry

        result = await service.update(1, "netz", changes)

        assert (result.ok, result.code, result.field) == (False, "invalid_parameter", field)
        assert versions.active_revision == 1  # nothing of the change is saved
        assert [v.state for v in await versions.list()] == ["active"]

    scenario(tmp_path, body)


def test_an_output_nobody_knows_or_stored_cannot_get_an_entry(tmp_path):
    async def body(versions):
        service, _ = await one_device(versions)
        result = await service.update(1, "netz", outputs_of(typo={"allowed": False}))
        assert (result.code, result.field) == ("invalid_parameter", "changes.outputs.SN1.typo")
        assert versions.active_revision == 1

    scenario(tmp_path, body)


def test_a_stored_output_that_is_gone_can_be_locked_and_removed_but_not_allowed(tmp_path):
    async def body(versions):
        service, hooks = await one_device(versions)
        allow = {"allowed": True, "attached": "light"}
        assert (await service.update(1, "netz", outputs_of(relay_0=allow, relay_1=allow))).ok
        hooks.known_outputs = {}

        again = await service.update(2, "netz", outputs_of(relay_0=allow))
        assert (again.code, again.field) == ("invalid_parameter", "changes.outputs.SN1.relay_0")
        locked = {"allowed": False, "attached": "light"}
        assert (await service.update(2, "netz", outputs_of(relay_0=locked))).ok
        assert (await stored(versions, 3))["SN1"]["outputs"]["relay_0"]["allowed"] is False
        assert (await service.update(3, "netz", outputs_of(relay_0=None))).ok
        assert list((await stored(versions, 4))["SN1"]["outputs"]) == ["relay_1"]
        assert (await service.update(4, "netz", outputs_of(relay_1=None))).ok
        assert await stored(versions, 5) is None  # nothing empty stays behind

    scenario(tmp_path, body)


def test_an_entry_replaces_the_setting_and_keeps_everything_else(tmp_path):
    async def body(versions):
        service, _ = await one_device(versions)
        content = dict(await content_of(versions, 1))
        entry = dict(content["integrations"][0])
        entry["devices"] = {
            "SN1": {
                "display": ["power"],
                "entities": {"p1": {"role": "grid_import"}},
                "schedules": [{"every": "10s"}],
                "outputs": {
                    "relay_0": {"allowed": False, "withdrawn": True, "name": "alt"},
                    "relay_1": {"allowed": False, "withdrawn": True},
                },
            }
        }
        content["integrations"] = [entry]
        await activate(versions, content, 1)

        result = await service.update(
            2, "netz", outputs_of(relay_0={"allowed": True, "attached": "light"})
        )

        assert result.ok
        device = (await stored(versions, 3))["SN1"]
        assert device["outputs"] == {
            "relay_0": {"allowed": True, "attached": "light", "confirm": False, "layout": 2},
            "relay_1": {"allowed": False, "withdrawn": True},
        }
        assert device["display"] == ["power"] and device["schedules"] == [{"every": "10s"}]
        assert device["entities"] == {"p1": {"role": "grid_import"}}
        # removing the last outputs leaves the rest of the device
        assert (await service.update(3, "netz", outputs_of(relay_0=None, relay_1=None))).ok
        assert "outputs" not in (await stored(versions, 4))["SN1"]
        assert (await stored(versions, 4))["SN1"]["display"] == ["power"]

    scenario(tmp_path, body)


async def activate(versions, content, base):
    saved = await versions.save_draft(content, base, origin="test")
    assert saved.ok, saved
    assert (await versions.activate(saved.revision, base)).ok


def test_changing_the_display_keeps_the_outputs(tmp_path):
    async def body(versions):
        service, _ = await one_device(versions)
        allow = {"allowed": True, "attached": "light", "name": "Flur"}
        assert (await service.update(1, "netz", outputs_of(relay_0=allow))).ok
        before = (await stored(versions, 2))["SN1"]["outputs"]

        assert (await service.update(2, "netz", {"display": {"SN1": ["power"]}})).ok
        assert (await stored(versions, 3))["SN1"] == {"outputs": before, "display": ["power"]}
        assert (await service.update(3, "netz", {"display": {"SN1": None}})).ok
        assert await stored(versions, 4) == {"SN1": {"outputs": before}}

    scenario(tmp_path, body)


def test_saving_by_the_user_ends_a_withdrawal(tmp_path):
    async def body(versions):
        control = with_control(versions)
        service, _ = await one_device(versions, control)
        allow = {"allowed": True, "attached": "light"}
        assert (await service.update(1, "netz", outputs_of(relay_0=allow, relay_1=allow))).ok
        first, second = ("netz", "SN1", "relay_0"), ("netz", "SN1", "relay_1")
        assert control.withdraw(first) and control.withdraw(second)

        assert (await service.update(2, "netz", outputs_of(relay_0=allow))).ok

        assert control.allows(first, OutputKind.SWITCH)
        # the one the user did not save stays withdrawn
        assert control.setting(second) == OutputSetting(attached="light", withdrawn=True)

    scenario(tmp_path, body)


def test_a_refused_change_ends_no_withdrawal(tmp_path):
    async def body(versions):
        control = with_control(versions)
        service, _ = await one_device(versions, control)
        allow = {"allowed": True, "attached": "light"}
        assert (await service.update(1, "netz", outputs_of(relay_0=allow))).ok
        first = ("netz", "SN1", "relay_0")
        control.withdraw(first)

        assert not (await service.update(1, "netz", outputs_of(relay_0=allow))).ok

        assert control.setting(first).withdrawn

    scenario(tmp_path, body)


def test_the_service_refuses_outputs_next_to_other_changes(tmp_path):
    async def body(versions):
        service, _ = await one_device(versions)
        changes = {**outputs_of(relay_0=None), "title": "x"}
        result = await service.update(1, "netz", changes)
        assert (result.code, result.field) == ("invalid_parameter", "changes.outputs")
        assert versions.active_revision == 1

    scenario(tmp_path, body)


# --- the running app ---------------------------------------------------------------------------


def test_the_app_answers_only_for_the_devices_an_instance_owns():
    from types import SimpleNamespace

    from confluxius.app import _AppHooks
    from confluxius.core.catalog import default_catalog
    from confluxius.core.registry import Registry
    from confluxius.plugin_api import WritePoint

    registry = Registry(default_catalog())
    uid = device_uid("dev", "SN1")
    registry.add_device("dev", "SN1", name="d")
    point = WritePoint(
        point="relay_0",
        minimum=Decimal(0),
        maximum=Decimal(1),
        output="relay_0",
        kind=OutputKind.SWITCH,
    )
    owner = {uid: "first"}
    plugins = SimpleNamespace(
        devices_of=lambda instance: (uid,),
        device_owner=owner.get,
        write_points=lambda device: {"relay_0": point},
    )
    hooks = _AppHooks(SimpleNamespace(instance_facts=plugins, registry=registry))

    assert hooks.outputs_of("first", "SN1") == {"relay_0": OutputKind.SWITCH}
    assert hooks.outputs_of("second", "SN1") == {}  # it registered it too, but does not own it
    assert hooks.outputs_of("first", "SN2") == {}
    assert _AppHooks(SimpleNamespace(instance_facts=None)).outputs_of("first", "SN1") == {}


def test_allowing_works_without_a_restart_and_a_command_goes_through(tmp_path):
    forget_writer_modules()
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    plugins = plugins_with_writer(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        "control: {enabled: true, active: true, device_min_interval_seconds: 0}\n"
        f"web: {{port: {port}}}\n"
        "resources:\n"
        "  - {id: bus1, kind: tcp, host: 127.0.0.1, port: 59999, adapter: modbus_tcp}\n",
        encoding="utf-8",
    )
    seed_operator(platform)
    out = {}

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        client = Client(port)
        try:
            token = await client.login()
            added = await client.call(
                "POST",
                "/integrations",
                token,
                json={
                    "base_revision": None,
                    "integration": {
                        "id": "dev",
                        "plugin": "writer_device",
                        "settings": {"serial": "sn1"},
                        "connection": {"resource": "bus1", "address": "1"},
                        "profile": "ex_1000",
                        "variant": "modbus",
                    },
                },
            )
            assert added.status_code == 201, added.text
            entity = await charge_limit(app)
            command = {"entity_id": entity, "setpoint": "1000"}
            out["before"] = await client.call("POST", "/commands", token, json=command)
            out["listed"] = await client.call("GET", "/outputs", token)
            revision = added.json()["revision"]
            allow = {"sn1": {"charge_limit": {"allowed": True, "attached": "other"}}}
            out["patched"] = await client.call(
                "PATCH",
                "/integrations/dev",
                token,
                json={"base_revision": revision, "changes": {"outputs": allow}},
            )
            out["after"] = await client.call("POST", "/commands?wait=5", token, json=command)
            out["listed_after"] = await client.call("GET", "/outputs", token)
        finally:
            await client.close()
        out["writes"] = list(writes_of(app))

    try:
        _app, code, _events, _logs = run_app(platform, during, start_web=True)
    finally:
        forget_writer_modules()

    assert code == 0
    assert out["before"].json()["error"]["code"] == "output_not_released"
    (item,) = out["listed"].json()["items"]
    assert (item["instance"], item["editable"], item["blocked"]) == (
        "dev",
        True,
        "output_not_released",
    )
    assert out["patched"].status_code == 200, out["patched"].text
    assert out["patched"].json()["restart_required"] is False
    assert out["after"].status_code == 202 and out["after"].json()["state"] == "confirmed"
    assert out["listed_after"].json()["items"][0]["blocked"] is None
    assert out["writes"] == [("charge_limit", Decimal(1000))]
