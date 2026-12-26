"""Changing which values a device shows: a new configuration version, no restart of the instance."""

import asyncio
import json
from types import MappingProxyType

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.testclient import TestClient
from test_integration_service import (
    FakeHooks,
    content_of,
    scenario,
    with_one_device,
)
from test_plugin_host import Meter, candidate, instance, make_host, state_of

from confluxius.plugins.instances import InstanceState
from confluxius.version_changes import ChangeResult
from confluxius.web.setup_routes import _Bad, build_integration_routes, parse_change


class DisplayHooks(FakeHooks):
    def __init__(self):
        super().__init__()
        self.displays = []
        self.keys = {"netz": ("SN1", "SN2")}

    def device_keys(self, integration_id):
        return tuple(self.keys.get(integration_id, ()))

    def set_display(self, instance_id, device_display):
        self.displays.append((instance_id, dict(device_display)))


def test_only_the_display_changes_the_version_but_not_the_running_instance(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        result = await service.update(1, "netz", {"display": {"SN1": ["power", "sum:power"]}})
        assert (result.ok, result.code, result.revision) == (True, None, 2)
        assert hooks.calls == calls  # neither stopped nor started
        assert hooks.displays == [("netz", {"SN1": ("power", "sum:power")})]
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["devices"] == {"SN1": {"display": ["power", "sum:power"]}}
        assert versions.loaded_revision == 2 and versions.restart_required is False
        assert hooks.applied[-1] == 2
        found = await service.details("netz")
        assert found["display"] == {"SN1": ["power", "sum:power"]}
        assert found["device_keys"] == ["SN1", "SN2"] and found["revision"] == 2

    scenario(tmp_path, body)


def test_display_together_with_the_title_restarts_in_one_version_step(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        result = await service.update(
            1, "netz", {"display": {"SN2": ["power"]}, "title": "Heizung"}
        )
        assert (result.ok, result.revision) == (True, 2)
        assert hooks.calls[-2:] == [("stop", None, "netz"), ("start", None, "netz")]
        assert hooks.displays == []  # the restart builds the configuration anew
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["title"] == "Heizung" and entry["devices"]["SN2"]["display"] == ["power"]

    scenario(tmp_path, body)


def test_a_wrong_base_revision_is_stale(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        result = await service.update(7, "netz", {"display": {"SN1": ["power"]}})
        assert (result.ok, result.code) == (False, "stale_revision")
        assert hooks.displays == [] and versions.active_revision == 1

    scenario(tmp_path, body)


def test_null_removes_the_selection_and_leaves_nothing_empty_behind(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        assert (await service.update(1, "netz", {"display": {"SN1": ["power"]}})).ok
        assert (await service.update(2, "netz", {"display": {"SN1": None}})).ok
        entry = (await content_of(versions, 3))["integrations"][0]
        assert "devices" not in entry
        assert hooks.displays[-1] == ("netz", {})
        assert (await service.details("netz"))["display"] == {}

    scenario(tmp_path, body)


def test_removing_a_selection_keeps_the_other_settings_of_the_device(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        assert (await service.update(1, "netz", {"display": {"SN1": ["power"], "SN2": ["x"]}})).ok
        assert (await service.update(2, "netz", {"display": {"SN1": None}})).ok
        entry = (await content_of(versions, 3))["integrations"][0]
        assert entry["devices"] == {"SN2": {"display": ["x"]}}

    scenario(tmp_path, body)


def test_a_device_key_the_instance_does_not_have_is_refused(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        result = await service.update(1, "netz", {"display": {"SN9": ["power"]}})
        assert (result.ok, result.code, result.field) == (
            False,
            "invalid_parameter",
            "changes.display",
        )
        assert versions.active_revision == 1 and hooks.displays == []

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    "display",
    [
        "power",
        {"SN1": "power"},
        {"SN1": [f"p{i}" for i in range(13)]},
        {"SN1": ["a", "a"]},
        {"SN1": [3]},
        {1: ["a"]},
        {},
    ],
)
def test_a_wrong_shape_is_refused_by_the_request_parser(display):
    with pytest.raises(_Bad) as bad:
        parse_change({"base_revision": 1, "changes": {"display": display}})
    assert bad.value.name == "changes.display"


def test_a_good_shape_passes_the_request_parser():
    body = {
        "base_revision": 1,
        "changes": {"display": {"SN1": ["power", "sum:power"], "SN2": None}},
    }
    assert parse_change(body) == (1, body["changes"])
    twelve = {"SN1": [f"p{i}" for i in range(12)]}
    assert parse_change({"base_revision": 1, "changes": {"display": twelve}})[0] == 1
    assert parse_change({"base_revision": 1, "changes": {"display": {"SN1": []}}})[0] == 1


def test_the_web_layer_answers_an_unknown_device_key_with_422_invalid_parameter():
    class Api:
        async def update(self, base, integration_id, changes):
            return ChangeResult(False, "invalid_parameter", field="changes.display")

    def error(code, status, **params):
        return JSONResponse({"error": {"code": code, "params": params}}, status_code=status)

    app = Starlette(routes=build_integration_routes(Api(), error))
    reply = TestClient(app).patch(
        "/api/v1/integrations/netz",
        json={"base_revision": 1, "changes": {"display": {"SN9": ["power"]}}},
    )
    assert reply.status_code == 422
    assert json.loads(reply.text)["error"] == {
        "code": "invalid_parameter",
        "params": {"name": "changes.display"},
    }


def test_the_host_replaces_the_display_of_a_running_instance_without_a_restart():
    host, clock, _bus, _registry = make_host([candidate(Meter)], [instance("m1", "meter")])

    async def scenario_():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        assert state_of(host, "m1") is InstanceState.RUNNING
        before = host._instances["m1"]
        plugin = host.facts.plugin("m1")
        assert host.facts.device_keys_of("m1") == ("SN1",)
        host.set_display("m1", MappingProxyType({"SN1": ("power",)}))
        assert host._instances["m1"] is before and host.facts.plugin("m1") is plugin
        assert before.config.device_display == {"SN1": ("power",)}
        assert before.config.id == "m1" and state_of(host, "m1") is InstanceState.RUNNING
        host.set_display("unknown", {})  # an instance the host does not know: ignored
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario_())


def test_display_together_with_settings_restarts_the_instance(tmp_path):
    async def body(versions):
        hooks = DisplayHooks()
        service = await with_one_device(versions, hooks)
        hooks.calls.clear()
        result = await service.update(
            1, "netz", {"display": {"SN1": ["power"]}, "settings": {"interval": 5}}
        )
        assert (result.ok, result.state) == (True, "running")  # a restart reports its state
        assert hooks.calls == [("stop", None, "netz"), ("start", None, "netz")]
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["settings"]["interval"] == 5
        assert entry["devices"] == {"SN1": {"display": ["power"]}}

    scenario(tmp_path, body)


@pytest.mark.parametrize("settings", [[], ["a"], "a", None, 5, {}, {1: 2}])
def test_a_wrong_shape_of_the_settings_is_refused_by_the_request_parser(settings):
    with pytest.raises(_Bad) as bad:
        parse_change({"base_revision": 1, "changes": {"settings": settings}})
    assert bad.value.name == "changes.settings"


def test_a_settings_object_passes_the_request_parser():
    body = {
        "base_revision": 1,
        "changes": {"settings": {"interval": 5, "format": None}, "title": "x"},
    }
    assert parse_change(body) == (1, body["changes"])
