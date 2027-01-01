"""The integration service: add a device on top of the configuration versions and the live hooks."""

import asyncio
import json

import pytest
from test_config_versions import active
from test_config_versions import scenario as base_scenario

from confluxius.computed_review import Checked
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_checks import _merge_settings
from confluxius.integration_service import IntegrationService, LiveStartError
from confluxius.integrations.computed.review import Finding
from confluxius.integrations.openweathermap.plugin import OpenWeatherMap
from confluxius.plugin_api.schema import Field

# the settings of the test plugin "meter": one required text, two with a default, one secret
METER_SCHEMA = Field(
    kind="object",
    fields={
        "format": Field(kind="string", default="sml"),
        "serial": Field(kind="string", required=True),
        "interval": Field(kind="integer", minimum=1, maximum=10, default=3),
        "token": Field(kind="string", secret=True),
    },
)


class FakeHooks:
    def __init__(self, *, fail=None, state="running", stop_fail=False):
        self.fail = fail
        self.stop_fail = stop_fail
        self.fail_times = -1
        self.state = state
        self.calls = []
        self.applied = []
        self.known = set()  # instances the platform runs (also those only in the YAML file)
        self.devices = {}  # instance -> device uids it registered
        self.orphaned = []
        self.forgotten = []  # instances reported as gone for good
        self.memory_dropped = []  # instances whose kept state went
        self.renamed = []
        self.on_resource = {}  # resource id -> ids of the running instances on it
        self.known_outputs = {}  # (instance, device key) -> {output key: kind}

    def resource_instances(self, resource_id):
        found = self.on_resource.get(resource_id)
        return None if found is None else tuple(found)

    async def start(self, resource_id, integration_id):
        self.calls.append(("start", resource_id, integration_id))
        self.known.add(integration_id)
        if self.fail and self.fail_times != 0:
            self.fail_times -= 1  # a negative count fails every time
            raise LiveStartError(self.fail)
        return self.state

    async def stop(self, resource_id, integration_id):
        self.calls.append(("stop", resource_id, integration_id))
        if self.stop_fail:
            raise RuntimeError("did not stop")

    def running(self, integration_id):
        return integration_id in self.known

    def devices_of(self, integration_id):
        return tuple(self.devices.get(integration_id, ()))

    def device_keys(self, integration_id):
        return ()

    def outputs_of(self, integration_id, device_key):
        return self.known_outputs.get((integration_id, device_key), {})

    def present_outputs(self, integration_id, device_key):
        return None

    def set_display(self, integration_id, device_display):
        pass

    def target_removed(self, integration_id):
        self.forgotten.append(integration_id)

    def forget_profile(self, integration_id):
        pass

    async def forget_memory(self, integration_id):
        self.memory_dropped.append(integration_id)

    def orphan(self, device_uids):
        self.orphaned.append(tuple(device_uids))

    def rename(self, device_uids, name):
        self.renamed.append((tuple(device_uids), name))

    def mark_applied(self, revision):
        self.applied.append(revision)

    def is_export(self, plugin):
        return False

    def broker_adapter(self, plugin):
        return None

    def multicast_group(self, plugin):
        return None

    def bluetooth_adapter(self, plugin):
        return "ble_bms" if plugin == "bluetooth_battery" else None

    def known_devices(self):
        return ()


def scenario(tmp_path, body):
    return base_scenario(tmp_path, body, yaml="web: {}\n")  # a file without devices


def service_of(versions, hooks, reviewer=lambda *_: None, control=None):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return IntegrationService(
        versions,
        hooks=hooks,
        settings=lambda: {"language": "en"},
        translator=translator,
        secret_settings=lambda plugin: ("token",) if plugin == "meter" else (),
        settings_schema=lambda plugin: METER_SCHEMA if plugin == "meter" else None,
        reviewer=reviewer,
        control=control,
    )


def resource(rid="ir", device="/dev/ttyUSB0"):
    return {"id": rid, "kind": "serial_stream", "device": device}


def integration(iid="netz", rid="ir", plugin="meter", address=""):
    return {"id": iid, "plugin": plugin, "connection": {"resource": rid, "address": address}}


async def content_of(versions, revision):
    found = await versions.get(revision)
    return None if found is None else found[1]


def test_add_saves_activates_and_starts(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        result = await service_of(versions, hooks).add(None, integration(), resource())
        assert (result.ok, result.code, result.state, result.revision) == (True, None, "running", 1)
        assert result.restart_required is False  # nothing else waited for a restart
        assert hooks.calls == [("start", "ir", "netz")]
        assert hooks.applied == [1] and versions.loaded_revision == 1
        assert versions.restart_required is False

    scenario(tmp_path, body)


def test_invalid_configuration_returns_issues_and_leaves_no_draft(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        bad = {**integration(), "enabled": "ja"}
        result = await service_of(versions, hooks).add(None, bad, resource())
        assert (result.ok, result.code) == (False, "invalid")
        assert any(issue.code for issue in result.issues)
        assert hooks.calls == []
        assert await versions.list() == []

    scenario(tmp_path, body)


def test_duplicate_integration_id_is_id_taken(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        again = await service.add(1, integration(), resource("ir2", "/dev/ttyUSB1"))
        assert (again.ok, again.code) == (False, "id_taken")
        assert hooks.calls == [("start", "ir", "netz")]
        assert [v.state for v in await versions.list()] == ["active"]

    scenario(tmp_path, body)


def test_new_resource_is_added_with_the_integration(tmp_path):
    async def body(versions):
        result = await service_of(versions, FakeHooks()).add(None, integration(), resource())
        content = await content_of(versions, result.revision)
        assert [r["id"] for r in content["resources"]] == ["ir"]
        assert [i["id"] for i in content["integrations"]] == ["netz"]

    scenario(tmp_path, body)


def test_existing_resource_is_shared(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration("sgi_1", "bus", "x", 1), resource("bus"))).ok
        second = await service.add(1, integration("sgi_2", "bus", "x", 2), None)
        assert second.ok, second
        content = await content_of(versions, second.revision)
        assert [r["id"] for r in content["resources"]] == ["bus"]
        assert [i["id"] for i in content["integrations"]] == ["sgi_1", "sgi_2"]
        assert hooks.calls[-1] == ("start", None, "sgi_2")  # no new resource to open

    scenario(tmp_path, body)


def test_port_used_by_another_resource_is_resource_busy(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        other = await service.add(1, integration("zwei", "ir2"), resource("ir2", "/dev/ttyUSB0"))
        assert (other.ok, other.code) == (False, "resource_busy")
        assert hooks.calls == [("start", "ir", "netz")]

    scenario(tmp_path, body)


def test_start_failure_rolls_back_hooks_and_version(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        hooks.fail = "start_failed"
        result = await service.add(1, integration("zwei", "ir2"), resource("ir2", "/dev/ttyUSB1"))
        assert (result.ok, result.code, result.rolled_back) == (False, "start_failed", True)
        assert hooks.calls[-2:] == [("start", "ir2", "zwei"), ("stop", "ir2", "zwei")]
        assert hooks.forgotten == ["zwei"]
        content = await content_of(versions, versions.active_revision)
        assert [i["id"] for i in content["integrations"]] == ["netz"]
        assert [r["id"] for r in content["resources"]] == ["ir"]
        assert versions.restart_required is False  # the rolled back state is what runs
        assert [v.state for v in await versions.list() if v.state == "draft"] == []

    scenario(tmp_path, body)


def test_rollback_without_previous_version_activates_empty_content(tmp_path):
    async def body(versions):
        hooks = FakeHooks(fail="start_failed")
        result = await service_of(versions, hooks).add(None, integration(), resource())
        assert (result.ok, result.rolled_back) == (False, True)
        assert await content_of(versions, versions.active_revision) == {}
        assert versions.restart_required is False

    scenario(tmp_path, body)


def test_unopenable_port_is_reported(tmp_path):
    async def body(versions):
        hooks = FakeHooks(fail="resource_unavailable")
        result = await service_of(versions, hooks).add(None, integration(), resource())
        assert (result.ok, result.code) == (False, "resource_unavailable")
        assert ("stop", "ir", "netz") in hooks.calls

    scenario(tmp_path, body)


def test_stale_base_revision(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        result = await service_of(versions, hooks).add(3, integration(), resource())
        assert (result.ok, result.code, result.active) == (False, "stale_revision", None)
        assert hooks.calls == [] and await versions.list() == []

    scenario(tmp_path, body)


def test_two_concurrent_adds_one_wins(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        first, second = await asyncio.gather(
            service.add(None, integration("a", "ra"), resource("ra", "/dev/ttyUSB0")),
            service.add(None, integration("b", "rb"), resource("rb", "/dev/ttyUSB1")),
        )
        assert sorted([first.ok, second.ok]) == [False, True]
        loser = second if first.ok else first
        assert loser.code == "stale_revision"
        assert len([c for c in hooks.calls if c[0] == "start"]) == 1
        assert [v.state for v in await versions.list()] == ["active"]

    scenario(tmp_path, body)


def test_pending_restart_stays_pending(tmp_path):
    async def body(versions):
        base = await active(versions, {"name": "Haus"})  # a change that waits for a restart
        assert versions.restart_required is True
        hooks = FakeHooks()
        result = await service_of(versions, hooks).add(base, integration(), resource())
        assert result.ok and result.restart_required is True
        assert versions.restart_required is True
        assert hooks.applied == []  # the loaded state is not the active one

    scenario(tmp_path, body)


# --- remove -----------------------------------------------------------------------------------


def test_remove_the_only_instance_removes_its_resource_and_orphans_its_devices(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        hooks.devices["netz"] = ["meter:k1"]
        result = await service.remove(1, "netz")
        assert (result.ok, result.code, result.revision) == (True, None, 2)
        assert hooks.calls[-1] == ("stop", "ir", "netz")
        assert hooks.orphaned == [("meter:k1",)]
        assert hooks.forgotten == ["netz"]
        assert hooks.memory_dropped == ["netz"]
        content = await content_of(versions, versions.active_revision)
        assert content.get("integrations", []) == [] and content.get("resources", []) == []
        assert versions.restart_required is False and versions.loaded_revision == 2

    scenario(tmp_path, body)


def test_remove_one_of_two_instances_keeps_the_shared_resource(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        assert (await service.add(1, integration("zwei", "ir", address="2"), None)).ok
        result = await service.remove(2, "zwei")
        assert result.ok
        assert hooks.calls[-1] == ("stop", None, "zwei")  # the resource stays open
        content = await content_of(versions, versions.active_revision)
        assert [i["id"] for i in content["integrations"]] == ["netz"]
        assert [r["id"] for r in content["resources"]] == ["ir"]
        last = await service.remove(3, "netz")  # the last one takes the resource with it
        assert last.ok and hooks.calls[-1] == ("stop", "ir", "netz")

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("running", "kept"),
    [
        (["netz", "from_the_file"], True),
        (["from_the_file"], True),  # the removed one waits for the restart
        (["netz"], False),
        ([], False),
        (None, False),  # the platform does not run the resource
    ],
)
def test_a_resource_that_something_else_runs_on_stays_when_its_last_instance_goes(
    tmp_path, running, kept
):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        if running is not None:
            hooks.on_resource["ir"] = running

        result = await service.remove(1, "netz")

        assert result.ok, result
        assert hooks.calls[-1] == ("stop", None if kept else "ir", "netz")
        content = await content_of(versions, versions.active_revision)
        assert [r["id"] for r in content.get("resources", [])] == (["ir"] if kept else [])

    scenario(tmp_path, body)


def test_a_stop_that_fails_leaves_a_shared_resource_alone(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        hooks.on_resource["ir"] = ["netz", "from_the_file"]
        hooks.stop_fail = True

        result = await service.remove(1, "netz")

        assert (result.ok, result.code, result.rolled_back) == (False, "stop_failed", True)
        assert [c for c in hooks.calls if c[0] == "stop"] == [("stop", None, "netz")]
        content = await content_of(versions, versions.active_revision)
        assert [r["id"] for r in content["resources"]] == ["ir"]

    scenario(tmp_path, body)


def test_the_password_of_a_resource_that_something_else_runs_on_stays(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = secret_service(versions, hooks, tmp_path)
        added = await service.add(None, shelly(), network_resource())
        assert added.ok, added
        hooks.on_resource["dev"] = ["dev", "from_the_file"]

        removed = await service.remove(added.revision, "dev")

        assert removed.ok, removed.code
        assert secrets_of(tmp_path) == {"dev_password": "geheim"}

    scenario(tmp_path, body)


def test_remove_refusals_change_nothing(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        hooks.known.add("aus_yaml")
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        calls = list(hooks.calls)
        assert (await service.remove(1, "gibt_es_nicht")).code == "not_found"
        assert (await service.remove(1, "aus_yaml")).code == "from_yaml"
        stale = await service.remove(0, "netz")
        assert (stale.code, stale.active) == ("stale_revision", 1)
        assert hooks.calls == calls and versions.active_revision == 1
        assert [v.state for v in await versions.list() if v.state == "draft"] == []

    scenario(tmp_path, body)


def test_remove_that_cannot_stop_is_rolled_back(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        hooks.stop_fail = True
        result = await service.remove(1, "netz")
        assert (result.ok, result.code, result.rolled_back) == (False, "stop_failed", True)
        # the stop failed: the instance may still run, so nothing is started on top of it
        assert hooks.calls[-1] == ("stop", "ir", "netz")
        content = await content_of(versions, versions.active_revision)
        assert [i["id"] for i in content["integrations"]] == ["netz"]
        assert hooks.orphaned == [] and hooks.forgotten == []
        assert hooks.memory_dropped == []
        assert versions.restart_required is False

    scenario(tmp_path, body)


def test_remove_keeps_a_pending_restart_pending(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(), resource())).ok
        base = await active(versions, {**(await content_of(versions, 1)), "name": "Haus"}, 1)
        assert versions.restart_required is True
        result = await service.remove(base, "netz")
        assert result.ok and result.restart_required is True
        assert versions.restart_required is True

    scenario(tmp_path, body)


# --- update -----------------------------------------------------------------------------------


async def with_one_device(versions, hooks):
    service = service_of(versions, hooks)
    entry = {**integration(), "settings": {"format": "sml", "serial": "A1"}}
    assert (await service.add(None, entry, resource())).ok
    return service


def test_update_changes_settings_address_and_roles_and_restarts_only_the_instance(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        changes = {
            "settings": {"format": "d0"},
            "address": "7",
            "entities": {"p1": {"role": "grid_import"}},
        }
        result = await service.update(1, "netz", changes)
        assert (result.ok, result.code, result.state, result.revision) == (True, None, "running", 2)
        assert hooks.calls[-2:] == [("stop", None, "netz"), ("start", None, "netz")]
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["settings"] == {"format": "d0", "serial": "A1"}  # only the named field changes
        assert entry["connection"] == {"resource": "ir", "address": "7"}
        assert entry["entities"] == {"p1": {"role": "grid_import"}}
        assert entry["plugin"] == "meter"
        assert versions.restart_required is False and versions.loaded_revision == 2

    scenario(tmp_path, body)


def test_update_refuses_what_cannot_change(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        for field in ("plugin", "profile", "variant", "connection", "name", "id", "enabled"):
            result = await service.update(1, "netz", {field: "x"})
            assert (result.ok, result.code, result.field) == (False, "not_changeable", field)
        assert hooks.calls == calls and versions.active_revision == 1

    scenario(tmp_path, body)


def test_update_with_an_invalid_value_changes_and_restarts_nothing(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        result = await service.update(1, "netz", {"address": ["nicht", "so"]})
        assert (result.ok, result.code) == (False, "invalid") and result.issues
        assert hooks.calls == calls and versions.active_revision == 1
        assert [v.state for v in await versions.list() if v.state == "draft"] == []

    scenario(tmp_path, body)


def test_update_refusals_change_nothing(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        hooks.known.add("aus_yaml")
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        assert (await service.update(1, "gibt_es_nicht", {"address": "2"})).code == "not_found"
        assert (await service.update(1, "aus_yaml", {"address": "2"})).code == "from_yaml"
        assert (await service.update(0, "netz", {"address": "2"})).code == "stale_revision"
        assert hooks.calls == calls and versions.active_revision == 1

    scenario(tmp_path, body)


def test_update_whose_restart_fails_is_rolled_back_and_the_instance_runs_as_before(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        hooks.fail, hooks.fail_times = "start_failed", 1  # the new settings fail once
        result = await service.update(1, "netz", {"settings": {"format": "kaputt"}})
        assert (result.ok, result.code, result.rolled_back) == (False, "start_failed", True)
        assert hooks.calls[-3:] == [
            ("start", None, "netz"),
            ("stop", None, "netz"),  # whatever the failed start left
            ("start", None, "netz"),
        ]
        entry = (await content_of(versions, versions.active_revision))["integrations"][0]
        assert entry["settings"] == {"format": "sml", "serial": "A1"}  # the old ones are back
        assert versions.restart_required is False

    scenario(tmp_path, body)


def test_details_show_what_the_dialog_may_change_and_never_a_secret(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        entry = {
            **integration(address="3"),
            "settings": {"password": "geheim"},
            "entities": {"p1": {"role": "grid_import"}},
        }
        assert (await service.add(None, entry, resource())).ok
        service._secrets.settings_of = lambda plugin: (
            "password",
        )  # the clear text of an old state
        found = await service.details("netz")
        assert found == {
            "id": "netz",
            "revision": versions.active_revision,
            "plugin": "meter",
            "address": "3",
            "title": "",
            "entities": {"p1": {"role": "grid_import"}},
            "availability": {},
            "display": {},
            "device_keys": [],
            "settings": {},
            "secrets_set": ["password"],
        }
        assert "geheim" not in str(found)
        assert await service.details("nope") is None

    scenario(tmp_path, body)


def test_update_whose_stop_fails_says_stop_failed_and_starts_nothing(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(address="3"), resource())).ok
        hooks.stop_fail = True
        hooks.calls.clear()
        result = await service.update(1, "netz", {"address": "4"})
        assert (result.ok, result.code, result.rolled_back) == (False, "stop_failed", True)
        assert [c[0] for c in hooks.calls] == ["stop"]
        content = await content_of(versions, versions.active_revision)
        assert content["integrations"][0]["connection"]["address"] == "3"

    scenario(tmp_path, body)


def test_a_restart_that_fails_after_the_undo_is_not_reported_as_rolled_back(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration(address="3"), resource())).ok
        hooks.fail = "start_failed"  # every start fails, also the one after the undo
        result = await service.update(1, "netz", {"address": "4"})
        assert (result.ok, result.code) == (False, "start_failed")
        assert result.rolled_back is False and result.restart_required is True
        content = await content_of(versions, versions.active_revision)
        assert content["integrations"][0]["connection"]["address"] == "3"  # the version is back

    scenario(tmp_path, body)


def test_details_carry_the_revision_they_were_read_at(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())
        assert (await service.add(None, integration(address="3"), resource())).ok
        found = await service.details("netz")
        assert found["revision"] == versions.active_revision

    scenario(tmp_path, body)


async def store_by_hand(versions, entry):
    """A version as an older state or a hand edit left it: saved and active without the service."""
    saved = await versions.save_draft(
        {"integrations": [entry], "resources": [owm_resource()]},
        versions.active_revision,
        origin="hand",
    )
    assert saved.ok, saved.code
    assert (await versions.activate(saved.revision, versions.active_revision)).ok


def test_details_give_the_settings_and_the_names_of_the_set_secrets(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        entry = weather(appid="k3y-geheim", interval_hours=6)
        assert (await service.add(None, entry, owm_resource())).ok
        found = await service.details("wetter")
        assert found["settings"] == {"location_id": "2950159", "interval_hours": 6}
        assert found["secrets_set"] == ["appid"]
        assert "k3y-geheim" not in json.dumps(found)

    scenario(tmp_path, body)


def test_a_clear_text_secret_of_an_old_version_is_neither_shown_nor_hidden_as_unset(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        entry = {
            **weather(),
            "settings": {"appid": "klartext-geheim", "interval_hours": 6},
        }
        await store_by_hand(versions, entry)
        found = await service.details("wetter")
        assert found["settings"] == {"interval_hours": 6}
        assert found["secrets_set"] == ["appid"]
        assert "klartext-geheim" not in json.dumps(found)

    scenario(tmp_path, body)


def test_details_of_an_unknown_schema_give_neither_settings_nor_secrets(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        assert (await service.add(None, weather(), owm_resource())).ok
        service._secrets.settings_of = lambda plugin: None
        found = await service.details("wetter")
        assert found["settings"] == {} and found["secrets_set"] == []
        assert "k3y-geheim" not in json.dumps(found) and "2950159" not in json.dumps(found)

    scenario(tmp_path, body)


def test_a_secret_reference_never_counts_as_a_setting_and_an_empty_secret_is_not_set(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        assert (await service.add(None, weather(), owm_resource())).ok  # stores wetter_appid
        entry = {
            **weather(),
            "settings": {"other": {"$secret": "wetter_appid"}, "appid": "", "interval_hours": 6},
        }
        await store_by_hand(versions, entry)
        found = await service.details("wetter")
        assert found["settings"] == {"interval_hours": 6}
        assert found["secrets_set"] == []

    scenario(tmp_path, body)


def test_the_details_route_never_answers_with_a_secret_value(tmp_path):
    from test_web_access import VIEWER, FakeGate
    from web_fakes import FakeProvider, request

    from confluxius.web.api import create_app

    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        entry = {
            **weather(),
            "settings": {"appid": "klartext-geheim", "location_id": "2950159"},
        }
        await store_by_hand(versions, entry)
        translator = Translator()
        translator.load_namespace("core", CORE_LOCALES)
        app = create_app(FakeProvider(), translator, auth=FakeGate(), integration_api=service)
        headers = {"Authorization": f"Bearer {VIEWER}"}
        reply = await request(app, "/api/v1/integrations/wetter", headers=headers)
        assert reply.status_code == 200
        assert "klartext-geheim" not in reply.text
        assert reply.json()["settings"] == {"location_id": "2950159"}
        assert reply.json()["secrets_set"] == ["appid"]

    scenario(tmp_path, body)


# --- secrets and devices without a connection (phase 10d) ------------------------------------


def secret_service(versions, hooks, tmp_path):
    from confluxius.config.secret_store import SecretStore

    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return IntegrationService(
        versions,
        hooks=hooks,
        settings=lambda: {"language": "en"},
        translator=translator,
        secrets=SecretStore(tmp_path / "secrets.yaml", lambda path: None),
    )


def network_resource(rid="dev", password="geheim"):
    found = {"id": rid, "kind": "http", "host": "192.168.1.30", "adapter": "http"}
    return {**found, "username": "admin", "password": password} if password else found


def shelly(iid="dev", rid="dev"):
    return {"id": iid, "plugin": "shelly", "connection": {"resource": rid}}


def secrets_of(tmp_path):
    import yaml

    path = tmp_path / "secrets.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {} if path.exists() else {}


def test_a_password_is_stored_as_a_secret_and_never_in_clear(tmp_path):
    async def body(versions):
        service = secret_service(versions, FakeHooks(), tmp_path)
        result = await service.add(None, shelly(), network_resource())
        assert result.ok, result.code
        stored = json.dumps(await content_of(versions, result.revision))
        assert '{"$secret": "dev_password"}' in stored and "geheim" not in stored
        assert secrets_of(tmp_path) == {"dev_password": "geheim"}

    scenario(tmp_path, body)


def test_without_a_password_nothing_is_written(tmp_path):
    async def body(versions):
        result = await secret_service(versions, FakeHooks(), tmp_path).add(
            None, shelly(), network_resource(password="")
        )
        assert result.ok
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_a_failed_check_removes_the_secret(tmp_path):
    async def body(versions):
        result = await secret_service(versions, FakeHooks(), tmp_path).add(
            None, shelly(rid="gibt_es_nicht"), network_resource()
        )
        assert (result.ok, result.code) == (False, "invalid")
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_a_stale_revision_removes_the_secret(tmp_path):
    async def body(versions):
        result = await secret_service(versions, FakeHooks(), tmp_path).add(
            5, shelly(), network_resource()
        )
        assert (result.ok, result.code) == (False, "stale_revision")
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_a_failed_start_removes_the_secret_and_the_device(tmp_path):
    async def body(versions):
        hooks = FakeHooks(fail="resource_unavailable")
        result = await secret_service(versions, hooks, tmp_path).add(
            None, shelly(), network_resource()
        )
        assert (result.ok, result.code) == (False, "resource_unavailable")
        assert secrets_of(tmp_path) == {}
        assert "geheim" not in json.dumps(await content_of(versions, result.revision))

    scenario(tmp_path, body)


def test_a_failed_rollback_removes_the_secret_too(tmp_path):
    async def body(versions):
        hooks = FakeHooks(fail="resource_unavailable", stop_fail=True)
        result = await secret_service(versions, hooks, tmp_path).add(
            None, shelly(), network_resource()
        )
        assert not result.ok
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_two_adds_with_a_password_keep_their_secrets_apart(tmp_path):
    async def body(versions):
        service = secret_service(versions, FakeHooks(), tmp_path)
        first, second = await asyncio.gather(
            service.add(None, shelly("a", "a"), network_resource("a", "pw-a")),
            service.add(None, shelly("b", "b"), network_resource("b", "pw-b")),
        )
        assert sorted(r.ok for r in (first, second)) == [
            False,
            True,
        ]  # the second sees a stale base
        ok_id = "a" if first.ok else "b"
        assert secrets_of(tmp_path) == {f"{ok_id}_password": f"pw-{ok_id}"}

    scenario(tmp_path, body)


def test_a_device_without_a_connection_starts_without_a_resource(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        result = await secret_service(versions, hooks, tmp_path).add(
            None, {"id": "wetter", "plugin": "openweathermap"}, None
        )
        assert result.ok, result.code
        assert hooks.calls == [("start", None, "wetter")]

    scenario(tmp_path, body)


def test_removing_a_device_removes_its_secret_too(tmp_path):
    async def body(versions):
        service = secret_service(versions, FakeHooks(), tmp_path)
        added = await service.add(None, shelly(), network_resource())
        assert added.ok and secrets_of(tmp_path) == {"dev_password": "geheim"}
        removed = await service.remove(added.revision, "dev")
        assert removed.ok, removed.code
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_a_secret_shared_with_another_device_stays(tmp_path):
    async def body(versions):
        service = secret_service(versions, FakeHooks(), tmp_path)
        first = await service.add(
            None,
            {**shelly(), "connection": {"resource": "dev", "address": "1"}},
            network_resource(),
        )
        # a second device on the same resource: the resource, and with it the secret, stays
        second = await service.add(
            first.revision,
            {"id": "dev2", "plugin": "shelly", "connection": {"resource": "dev"}},
            None,
        )
        assert second.ok, second.code
        assert (await service.remove(second.revision, "dev")).ok
        assert secrets_of(tmp_path) == {"dev_password": "geheim"}

    scenario(tmp_path, body)


def test_update_changes_the_title_and_restarts_the_instance(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        result = await service.update(1, "netz", {"title": "Wärmepumpe"})
        assert result.ok, result.code
        assert hooks.calls[-2:] == [("stop", None, "netz"), ("start", None, "netz")]
        assert (await content_of(versions, 2))["integrations"][0]["title"] == "Wärmepumpe"
        assert (await service.details("netz"))["title"] == "Wärmepumpe"

    scenario(tmp_path, body)


def test_a_title_must_be_text(tmp_path):
    async def body(versions):
        service = await with_one_device(versions, FakeHooks())
        result = await service.update(1, "netz", {"title": 5})
        assert (result.ok, result.code) == (False, "invalid")

    scenario(tmp_path, body)


def test_a_secret_of_the_same_name_that_a_person_wrote_stays_whatever_happens(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text("dev_password: hand\n", encoding="utf-8")
        service = secret_service(versions, FakeHooks(), tmp_path)
        stale = await service.add(5, shelly(), network_resource())  # fails
        assert not stale.ok
        assert secrets_of(tmp_path) == {"dev_password": "hand"}
        done = await service.add(None, shelly(), network_resource())
        assert done.ok
        stored = json.dumps(await content_of(versions, done.revision))
        assert "dev_password_2" in stored  # the new one got its own name
        assert secrets_of(tmp_path) == {"dev_password": "hand", "dev_password_2": "geheim"}

    scenario(tmp_path, body)


def test_the_secret_stays_while_the_version_that_names_it_is_still_active(tmp_path):
    async def body(versions):
        hooks = FakeHooks(fail="resource_unavailable")
        service = secret_service(versions, hooks, tmp_path)
        original = versions.activate

        async def refuse_undo(revision, base):  # the add is activated, undoing it fails
            if revision != 1:
                return await original(revision, base)
            return await original(revision, base)

        calls = {"n": 0}
        real = versions.save_draft

        async def failing_save(content, base, **kw):
            calls["n"] += 1
            if kw.get("comment") == "undo add":
                return type("R", (), {"ok": False, "revision": None, "code": "x"})()
            return await real(content, base, **kw)

        versions.save_draft = failing_save
        result = await service.add(None, shelly(), network_resource())
        assert not result.ok and not result.rolled_back
        assert secrets_of(tmp_path) == {"dev_password": "geheim"}  # revision 1 still names it

    scenario(tmp_path, body)


def test_removing_a_device_keeps_a_secret_that_another_resource_still_uses(tmp_path):
    async def body(versions):
        service = secret_service(versions, FakeHooks(), tmp_path)
        first = await service.add(
            None,
            {**shelly(), "connection": {"resource": "dev", "address": "1"}},
            network_resource(),
        )
        other = {
            **network_resource("dev_b", ""),
            "host": "192.168.1.31",
            "username": "admin",
            "password": {"$secret": "dev_password"},
        }
        second = await service.add(
            first.revision,
            {"id": "dev_b", "plugin": "shelly", "connection": {"resource": "dev_b"}},
            other,
        )
        assert second.ok, second.code
        assert (await service.remove(second.revision, "dev")).ok
        assert secrets_of(tmp_path) == {"dev_password": "geheim"}

    scenario(tmp_path, body)


def test_a_title_is_trimmed_and_an_empty_one_is_dropped(tmp_path):
    async def body(versions):
        service = await with_one_device(versions, FakeHooks())
        assert (await service.update(1, "netz", {"title": "  Heizung  "})).ok
        assert (await content_of(versions, 2))["integrations"][0]["title"] == "Heizung"
        assert (await service.update(2, "netz", {"title": "   "})).ok
        assert "title" not in (await content_of(versions, 3))["integrations"][0]

    scenario(tmp_path, body)


def test_a_new_title_shows_at_once_without_waiting_for_the_device_to_report_again(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        hooks.devices["netz"] = ["meter:abc"]
        assert (await service.update(1, "netz", {"title": " Heizung "})).ok
        assert hooks.renamed == [(("meter:abc",), "Heizung")]
        hooks.renamed.clear()
        assert (await service.update(2, "netz", {"address": "9"})).ok
        assert hooks.renamed == []  # nothing renamed when the title was not touched

    scenario(tmp_path, body)


# --- a secret setting of a service (10e-2a) ------------------------------------------------------


def weather(iid="wetter", appid="k3y-geheim", **settings):
    return {
        "id": iid,
        "plugin": "openweathermap",
        "connection": {"resource": iid},
        "settings": {"appid": appid, "location_id": "2950159", **settings},
    }


def owm_resource(rid="wetter"):
    return {
        "id": rid,
        "kind": "http",
        "host": "api.openweathermap.org",
        "port": 443,
        "tls": True,
        "adapter": "http",
    }


def weather_service(versions, hooks, tmp_path):
    from confluxius.config.secret_store import SecretStore

    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return IntegrationService(
        versions,
        hooks=hooks,
        settings=lambda: {"language": "en"},
        translator=translator,
        secrets=SecretStore(tmp_path / "secrets.yaml", lambda path: None),
        secret_settings=lambda plugin: ("appid",) if plugin == "openweathermap" else (),
        settings_schema=lambda plugin: (
            OpenWeatherMap.settings_schema if plugin == "openweathermap" else None
        ),
    )


def test_a_secret_setting_is_stored_as_a_secret_and_never_in_clear(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        result = await service.add(None, weather(), owm_resource())
        assert result.ok, result.code
        stored = json.dumps(await content_of(versions, result.revision))
        assert '"appid": {"$secret": "wetter_appid"}' in stored and "k3y-geheim" not in stored
        assert "2950159" in stored  # the other settings stay as typed
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}

    scenario(tmp_path, body)


def test_a_failed_start_removes_the_secret_setting(tmp_path):
    async def body(versions):
        hooks = FakeHooks(fail="resource_unavailable")
        result = await weather_service(versions, hooks, tmp_path).add(
            None, weather(), owm_resource()
        )
        assert (result.ok, result.code) == (False, "resource_unavailable")
        assert secrets_of(tmp_path) == {}
        assert "k3y-geheim" not in json.dumps(await content_of(versions, result.revision))

    scenario(tmp_path, body)


def test_a_stale_revision_removes_the_secret_setting(tmp_path):
    async def body(versions):
        result = await weather_service(versions, FakeHooks(), tmp_path).add(
            5, weather(), owm_resource()
        )
        assert (result.ok, result.code) == (False, "stale_revision")
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_removing_the_service_removes_its_secret_setting(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        added = await service.add(None, weather(), owm_resource())
        assert added.ok and secrets_of(tmp_path)
        removed = await service.remove(added.revision, "wetter")
        assert removed.ok
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_an_empty_secret_setting_writes_nothing(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        await service.add(None, weather(appid=""), owm_resource())
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_a_too_long_id_is_refused_and_the_key_is_never_stored(tmp_path):
    async def body(versions):
        long_id = "w" * 62  # "<id>_appid" is longer than a secret name may be
        result = await weather_service(versions, FakeHooks(), tmp_path).add(
            None, weather(iid=long_id), owm_resource(long_id)
        )
        assert (result.ok, result.code) == (False, "secret_name_invalid")
        assert secrets_of(tmp_path) == {}
        assert "k3y-geheim" not in json.dumps(await content_of(versions, versions.active_revision))

    scenario(tmp_path, body)


def test_without_a_secret_store_the_key_is_refused_not_kept_in_clear(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())  # no secrets file at all
        service._secrets.settings_of = lambda plugin: ("appid",)
        result = await service.add(None, weather(), owm_resource())
        assert (result.ok, result.code) == (False, "secret_store_unavailable")
        assert "k3y-geheim" not in json.dumps(await content_of(versions, versions.active_revision))

    scenario(tmp_path, body)


def test_the_codes_of_a_refused_secret_have_texts_and_a_status():
    from pathlib import Path

    import confluxius.i18n
    from confluxius.web.setup_routes import INTEGRATION_STATUS

    locales = Path(confluxius.i18n.__file__).parent / "locales"
    for code in ("secret_name_invalid", "secret_store_unavailable"):
        assert code in INTEGRATION_STATUS
        for lang in ("en", "de"):
            texts = json.loads((locales / f"{lang}.json").read_text(encoding="utf-8"))
            assert texts[f"api.error.{code}"]


def test_an_unknown_schema_refuses_the_add_instead_of_keeping_the_key(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        service._secrets.settings_of = lambda plugin: None
        result = await service.add(None, weather(), owm_resource())
        assert (result.ok, result.code) == (False, "plugin_unknown")
        assert secrets_of(tmp_path) == {}
        assert "k3y-geheim" not in json.dumps(await content_of(versions, versions.active_revision))

    scenario(tmp_path, body)


def test_the_secret_settings_come_from_the_first_candidate_like_the_host():
    from types import SimpleNamespace

    from confluxius.integrations.openweathermap.plugin import OpenWeatherMap
    from confluxius.plugin_facts import PluginFacts

    def candidate(plugin_class):
        return SimpleNamespace(
            manifest=SimpleNamespace(id="openweathermap"), plugin_class=plugin_class
        )

    def asked(candidates):
        host = None if candidates is None else SimpleNamespace(candidates=lambda: candidates)
        return PluginFacts(lambda: host).secret_settings("openweathermap")

    assert asked([candidate(OpenWeatherMap)]) == ("appid",)
    assert asked([candidate(OpenWeatherMap), candidate(None)]) == ("appid",)  # a duplicate follows
    assert asked([candidate(None), candidate(OpenWeatherMap)]) is None  # the first is the host's
    assert asked([]) is None
    assert asked(None) is None  # no host yet


# --- change single settings (10e-2b) --------------------------------------------------------------


def test_merge_settings_replaces_removes_and_keeps_the_rest():
    stored = {"format": "sml", "serial": "A1", "interval": 5}
    patch = {"format": "d0", "interval": None, "new": 1}
    assert _merge_settings(stored, patch) == {"format": "d0", "serial": "A1", "new": 1}
    assert stored == {"format": "sml", "serial": "A1", "interval": 5}  # the input stays as it was
    assert _merge_settings({}, {"a": None}) == {}
    assert _merge_settings({"a": 1}, {}) == {"a": 1}
    # falsy values are values
    assert _merge_settings({"a": 1}, {"a": 0, "b": False}) == {"a": 0, "b": False}


def test_a_settings_change_names_only_the_changed_field_and_keeps_the_others(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        hooks.calls.clear()
        result = await service.update(1, "netz", {"settings": {"interval": 7}})
        assert (result.ok, result.code, result.state, result.revision) == (True, None, "running", 2)
        assert hooks.calls == [("stop", None, "netz"), ("start", None, "netz")]
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["settings"] == {"format": "sml", "serial": "A1", "interval": 7}

    scenario(tmp_path, body)


def test_null_removes_an_optional_setting_so_that_the_default_applies(tmp_path):
    async def body(versions):
        service = await with_one_device(versions, FakeHooks())
        assert (await service.update(1, "netz", {"settings": {"format": None}})).ok
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["settings"] == {"serial": "A1"}  # no key: the default of the plugin applies

    scenario(tmp_path, body)


def test_null_on_a_required_setting_is_refused_and_the_old_version_stays(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        result = await service.update(1, "netz", {"settings": {"serial": None}})
        assert (result.ok, result.code) == (False, "invalid")
        assert [(i.code, i.path[-1]) for i in result.issues] == [("required", "serial")]
        assert result.issues[0].message  # the same shape as the issues of the configuration check
        assert hooks.calls == calls and versions.active_revision == 1
        assert [v for v in await versions.list() if v.state == "draft"] == []
        entry = (await content_of(versions, 1))["integrations"][0]
        assert entry["settings"] == {"format": "sml", "serial": "A1"}

    scenario(tmp_path, body)


def test_a_wrong_type_or_a_value_out_of_range_is_refused(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        for patch, code in (
            ({"interval": "oft"}, "wrong_type"),
            ({"interval": 99}, "too_large"),
            ({"interval": 0}, "too_small"),
            ({"format": 5}, "wrong_type"),
        ):
            result = await service.update(1, "netz", {"settings": patch})
            assert (result.ok, result.code) == (False, "invalid"), patch
            assert [i.code for i in result.issues] == [code], patch
        assert hooks.calls == calls and versions.active_revision == 1

    scenario(tmp_path, body)


def test_an_unknown_setting_or_no_object_is_an_invalid_parameter(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        unknown = await service.update(1, "netz", {"settings": {"nope": 1}})
        assert (unknown.ok, unknown.code, unknown.field) == (
            False,
            "invalid_parameter",
            "changes.settings.nope",
        )
        for bad in (["format"], "format", None, 5, {}):
            result = await service.update(1, "netz", {"settings": bad})
            assert (result.ok, result.code, result.field) == (
                False,
                "invalid_parameter",
                "changes.settings",
            ), bad
        assert hooks.calls == calls and versions.active_revision == 1

    scenario(tmp_path, body)


def test_an_unknown_schema_refuses_a_settings_change(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        service._checks._settings_schema = lambda plugin: None  # the plugin cannot be told
        result = await service.update(1, "netz", {"settings": {"interval": 4}})
        assert (result.ok, result.code) == (False, "plugin_unknown")
        # a change without settings does not need the schema
        assert (await service.update(1, "netz", {"address": "2"})).ok
        assert hooks.calls[: len(calls)] == calls

    scenario(tmp_path, body)


def test_the_default_schema_callback_is_unknown(tmp_path):
    async def body(versions):
        translator = Translator()
        translator.load_namespace("core", CORE_LOCALES)
        service = IntegrationService(
            versions, hooks=FakeHooks(), settings=lambda: {"language": "en"}, translator=translator
        )
        assert (await service.add(None, integration(), resource())).ok
        result = await service.update(1, "netz", {"settings": {"interval": 4}})
        assert (result.ok, result.code) == (False, "plugin_unknown")

    scenario(tmp_path, body)


def test_a_stale_revision_refuses_a_settings_change(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        calls = list(hooks.calls)
        result = await service.update(0, "netz", {"settings": {"interval": 4}})
        assert (result.ok, result.code, result.active) == (False, "stale_revision", 1)
        assert hooks.calls == calls and versions.active_revision == 1

    scenario(tmp_path, body)


def test_title_and_settings_together_restart_once_and_both_apply(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        hooks.devices["netz"] = ("uid1",)
        hooks.calls.clear()
        result = await service.update(
            1, "netz", {"title": " Keller ", "settings": {"interval": 8, "format": None}}
        )
        assert (result.ok, result.revision) == (True, 2)
        assert hooks.calls == [("stop", None, "netz"), ("start", None, "netz")]  # one restart
        entry = (await content_of(versions, 2))["integrations"][0]
        assert entry["title"] == "Keller"
        assert entry["settings"] == {"serial": "A1", "interval": 8}
        assert hooks.renamed == [(("uid1",), "Keller")]

    scenario(tmp_path, body)


def test_a_settings_change_that_does_not_start_is_undone_with_the_old_settings(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        hooks.fail, hooks.fail_times = "start_failed", 1
        result = await service.update(1, "netz", {"settings": {"interval": 9}})
        assert (result.ok, result.code, result.rolled_back) == (False, "start_failed", True)
        entry = (await content_of(versions, versions.active_revision))["integrations"][0]
        assert entry["settings"] == {"format": "sml", "serial": "A1"}

    scenario(tmp_path, body)


def test_a_real_plugin_schema_decides_what_is_valid(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        assert (await service.add(None, weather(), owm_resource())).ok
        # the key is a reference now: it counts as set, the clear text is not asked for again
        ok = await service.update(1, "wetter", {"settings": {"interval_hours": 12}})
        assert (ok.ok, ok.code) == (True, None), ok.issues
        entry = (await content_of(versions, ok.revision))["integrations"][0]
        assert entry["settings"]["interval_hours"] == 12
        assert entry["settings"]["appid"] == {"$secret": "wetter_appid"}
        too_big = await service.update(ok.revision, "wetter", {"settings": {"horizon_hours": 500}})
        assert (too_big.code, [i.code for i in too_big.issues]) == ("invalid", ["too_large"])
        bad_id = await service.update(ok.revision, "wetter", {"settings": {"location_id": "ab"}})
        assert [i.code for i in bad_id.issues] == ["pattern_mismatch"]

    scenario(tmp_path, body)


def test_the_settings_schema_comes_from_the_first_candidate_like_the_host():
    from types import SimpleNamespace

    from confluxius.plugin_facts import PluginFacts

    def candidate(plugin_class):
        return SimpleNamespace(
            manifest=SimpleNamespace(id="openweathermap"), plugin_class=plugin_class
        )

    def asked(candidates):
        host = None if candidates is None else SimpleNamespace(candidates=lambda: candidates)
        return PluginFacts(lambda: host).settings_schema("openweathermap")

    assert asked([candidate(OpenWeatherMap)]) is OpenWeatherMap.settings_schema
    assert asked([candidate(None), candidate(OpenWeatherMap)]) is None
    assert asked([]) is None
    assert asked(None) is None


# --- change and tidy secret settings (10e-2b, task 3) ---------------------------------------------


def everything_stored(versions):
    """The text of every version, drafts included: what could leak a secret."""

    async def read():
        found = []
        for info in await versions.list():
            got = await versions.get(info.revision)
            found.append(json.dumps(got[1]) if got else "")
        return "\n".join(found)

    return read()


def own_resource(rid):
    """A weather resource of its own: two of them may not share one endpoint."""
    return {**owm_resource(rid), "host": f"{rid}.example.org"}


def meter_secret_service(versions, hooks, tmp_path):
    from confluxius.config.secret_store import SecretStore

    service = service_of(versions, hooks)
    service._secrets.store = SecretStore(tmp_path / "secrets.yaml", lambda path: None)
    return service


async def active_entry(versions, iid="wetter"):
    content = await content_of(versions, versions.active_revision)
    return next(e for e in content["integrations"] if e["id"] == iid)


def test_a_new_secret_replaces_the_old_one_after_a_successful_restart(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        assert added.ok
        result = await service.update(added.revision, "wetter", {"settings": {"appid": "neu-1"}})
        assert (result.ok, result.code) == (True, None), result.issues
        entry = await active_entry(versions)
        assert entry["settings"]["appid"] == {"$secret": "wetter_appid_2"}  # the old name was taken
        assert secrets_of(tmp_path) == {"wetter_appid_2": "neu-1"}  # the old line is gone
        assert "neu-1" not in await everything_stored(versions)
        # a second change leaves one line again, under the free name
        again = await service.update(result.revision, "wetter", {"settings": {"appid": "neu-2"}})
        assert again.ok
        assert secrets_of(tmp_path) == {"wetter_appid": "neu-2"}
        assert (await active_entry(versions))["settings"]["appid"] == {"$secret": "wetter_appid"}
        assert "interval_hours" not in (await active_entry(versions))["settings"]

    scenario(tmp_path, body)


def test_a_start_that_fails_keeps_the_old_secret_and_removes_the_new_one(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        hooks.fail, hooks.fail_times = "resource_unavailable", 1
        result = await service.update(
            added.revision, "wetter", {"settings": {"appid": "neu-geheim", "interval_hours": 9}}
        )
        assert (result.ok, result.code, result.rolled_back) == (
            False,
            "resource_unavailable",
            True,
        )
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}
        entry = await active_entry(versions)
        assert entry["settings"]["appid"] == {"$secret": "wetter_appid"}
        assert "interval_hours" not in entry["settings"]
        assert "neu-geheim" not in await everything_stored(versions)
        assert "neu-geheim" not in repr(result)

    scenario(tmp_path, body)


def test_a_stop_that_fails_keeps_the_old_secret_and_removes_the_new_one(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        hooks.stop_fail = True
        result = await service.update(added.revision, "wetter", {"settings": {"appid": "neu-x"}})
        assert (result.ok, result.code) == (False, "stop_failed")
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}

    scenario(tmp_path, body)


def test_a_refused_change_never_writes_a_secret(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        calls = list(hooks.calls)
        for patch, code in (
            ({"appid": "neu-geheim", "horizon_hours": 500}, "invalid"),
            ({"appid": None}, "invalid"),  # required: it must stay
            ({"appid": 5}, "invalid_parameter"),
            ({"appid": ""}, "invalid_parameter"),
            ({"appid": {"$secret": "anderer"}}, "invalid_parameter"),
        ):
            result = await service.update(added.revision, "wetter", {"settings": patch})
            assert (result.ok, result.code) == (False, code), patch
            assert "neu-geheim" not in repr(result)
        stale = await service.update(99, "wetter", {"settings": {"appid": "neu-geheim"}})
        assert stale.code == "stale_revision"
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}
        assert hooks.calls == calls and versions.active_revision == added.revision
        assert [v for v in await versions.list() if v.state == "draft"] == []
        assert "neu-geheim" not in await everything_stored(versions)

    scenario(tmp_path, body)


def test_a_secret_that_another_place_names_is_never_deleted_by_a_replacement(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text(
            'wetter_appid: "k3y-geheim"\nmein_schluessel: "hand"\n', encoding="utf-8"
        )
        other = {**weather("zwei"), "settings": {"appid": {"$secret": "wetter_appid"}}}
        shared = {**weather("drei"), "settings": {"appid": {"$secret": "mein_schluessel"}}}
        mine = {**weather("wetter"), "settings": {"appid": {"$secret": "mein_schluessel"}}}
        res = {**own_resource("zwei"), "username": "u", "password": {"$secret": "mein_schluessel"}}
        saved = await versions.save_draft(
            {
                "integrations": [mine, other, shared],
                "resources": [owm_resource(), res, own_resource("drei")],
            },
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = weather_service(versions, FakeHooks(), tmp_path)
        result = await service.update(
            versions.active_revision, "wetter", {"settings": {"appid": "neu-3"}}
        )
        assert result.ok, result.code
        # nothing points at wetter_appid... except the instance "zwei": it stays
        assert secrets_of(tmp_path)["mein_schluessel"] == "hand"
        assert secrets_of(tmp_path)["wetter_appid"] == "k3y-geheim"
        assert "neu-3" in secrets_of(tmp_path).values()
        # removing "drei": "mein_schluessel" is still named by "zwei"'s resource
        gone = await service.remove(result.revision, "drei")
        assert gone.ok
        assert secrets_of(tmp_path)["mein_schluessel"] == "hand"

    scenario(tmp_path, body)


def test_a_hand_written_name_is_never_deleted_by_a_replacement(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text('mein_schluessel: "hand"\n', encoding="utf-8")
        mine = {**weather("wetter"), "settings": {"appid": {"$secret": "mein_schluessel"}}}
        saved = await versions.save_draft(
            {"integrations": [mine], "resources": [owm_resource()]},
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = weather_service(versions, FakeHooks(), tmp_path)
        result = await service.update(
            versions.active_revision, "wetter", {"settings": {"appid": "neu-4"}}
        )
        assert result.ok
        # the file may be used by the configuration file too: only own names are tidied
        assert secrets_of(tmp_path) == {"mein_schluessel": "hand", "wetter_appid": "neu-4"}

    scenario(tmp_path, body)


def test_null_removes_an_optional_secret_with_its_line(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = meter_secret_service(versions, hooks, tmp_path)
        entry = {**integration(), "settings": {"serial": "A1", "token": "t0k"}}
        assert (await service.add(None, entry, resource())).ok
        assert secrets_of(tmp_path) == {"netz_token": "t0k"}
        result = await service.update(1, "netz", {"settings": {"token": None}})
        assert (result.ok, result.code) == (True, None)
        assert (await active_entry(versions, "netz"))["settings"] == {"serial": "A1"}
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_null_on_a_secret_that_was_never_set_changes_nothing_else(tmp_path):
    async def body(versions):
        service = meter_secret_service(versions, FakeHooks(), tmp_path)
        entry = {**integration(), "settings": {"serial": "A1"}}
        assert (await service.add(None, entry, resource())).ok
        result = await service.update(1, "netz", {"settings": {"token": None, "interval": 4}})
        assert result.ok
        assert (await active_entry(versions, "netz"))["settings"] == {"serial": "A1", "interval": 4}
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_an_unnamed_secret_stays_as_it_was(tmp_path):
    async def body(versions):
        service = meter_secret_service(versions, FakeHooks(), tmp_path)
        entry = {**integration(), "settings": {"serial": "A1", "token": "t0k"}}
        assert (await service.add(None, entry, resource())).ok
        assert (await service.update(1, "netz", {"settings": {"interval": 4}})).ok
        assert (await active_entry(versions, "netz"))["settings"]["token"] == {
            "$secret": "netz_token"
        }
        assert secrets_of(tmp_path) == {"netz_token": "t0k"}

    scenario(tmp_path, body)


def test_no_clear_text_in_any_answer_version_or_log(tmp_path, caplog):
    async def body(versions):
        import logging

        caplog.set_level(logging.DEBUG)
        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        results = [
            await service.update(added.revision, "wetter", {"settings": {"appid": "klar-1"}}),
        ]
        hooks.fail, hooks.fail_times = "resource_unavailable", 1
        results.append(
            await service.update(
                versions.active_revision, "wetter", {"settings": {"appid": "klar-2"}}
            )
        )
        hooks.stop_fail = True
        results.append(
            await service.update(
                versions.active_revision, "wetter", {"settings": {"appid": "klar-3"}}
            )
        )
        hooks.stop_fail = False
        results.append(
            await service.update(
                versions.active_revision, "wetter", {"settings": {"appid": "klar-4", "x": 1}}
            )
        )
        results.append(
            await service.update(
                versions.active_revision,
                "wetter",
                {"settings": {"appid": "klar-5", "horizon_hours": 999}},
            )
        )
        shown = repr(results) + json.dumps(await service.details("wetter"))
        shown += await everything_stored(versions) + caplog.text
        for word in ("klar-2", "klar-3", "klar-4", "klar-5", "klar-1", "k3y-geheim"):
            assert word not in shown, word

    scenario(tmp_path, body)


def test_a_secret_change_without_a_secret_file_is_refused_and_changes_nothing(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        service._secrets.store = None
        calls = list(hooks.calls)
        result = await service.update(added.revision, "wetter", {"settings": {"appid": "klar-9"}})
        assert (result.ok, result.code) == (False, "secret_store_unavailable")
        assert hooks.calls == calls and versions.active_revision == added.revision
        assert "klar-9" not in repr(result) + await everything_stored(versions)
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}

    scenario(tmp_path, body)


def test_a_name_that_is_too_long_is_refused_and_nothing_is_written(tmp_path):
    async def body(versions):
        long_id = "w" * 62
        entry = {
            **weather(long_id),
            "settings": {"appid": {"$secret": "alt"}, "location_id": "2950159"},
        }
        (tmp_path / "secrets.yaml").write_text('alt: "alt-wert"\n', encoding="utf-8")
        res = owm_resource(long_id)
        saved = await versions.save_draft(
            {"integrations": [entry], "resources": [res]},
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = weather_service(versions, FakeHooks(), tmp_path)
        result = await service.update(
            versions.active_revision, long_id, {"settings": {"appid": "klar-8"}}
        )
        assert (result.ok, result.code) == (False, "secret_name_invalid")
        assert secrets_of(tmp_path) == {"alt": "alt-wert"}
        assert "klar-8" not in await everything_stored(versions)

    scenario(tmp_path, body)


def test_an_unknown_schema_refuses_a_secret_change_and_writes_nothing(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        added = await service.add(None, weather(), owm_resource())
        service._secrets.settings_of = lambda plugin: None
        service._checks._settings_schema = lambda plugin: None
        result = await service.update(added.revision, "wetter", {"settings": {"appid": "klar-7"}})
        assert (result.ok, result.code) == (False, "plugin_unknown")
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}

    scenario(tmp_path, body)


def test_removing_an_instance_removes_the_secrets_its_references_name(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        added = await service.add(None, weather(), owm_resource())
        changed = await service.update(added.revision, "wetter", {"settings": {"appid": "neu-6"}})
        assert secrets_of(tmp_path) == {"wetter_appid_2": "neu-6"}  # not named <id>_<field>
        assert (await service.remove(changed.revision, "wetter")).ok
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_removing_an_instance_keeps_a_secret_another_instance_still_names(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text('mein_schluessel: "hand"\n', encoding="utf-8")
        ref = {"$secret": "mein_schluessel"}
        one = {**weather("wetter"), "settings": {"appid": ref}}
        two = {**weather("zwei"), "settings": {"appid": ref}}
        saved = await versions.save_draft(
            {"integrations": [one, two], "resources": [owm_resource(), own_resource("zwei")]},
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = weather_service(versions, FakeHooks(), tmp_path)
        assert (await service.remove(versions.active_revision, "wetter")).ok
        assert secrets_of(tmp_path) == {"mein_schluessel": "hand"}
        assert (await service.remove(versions.active_revision, "zwei")).ok
        assert secrets_of(tmp_path) == {"mein_schluessel": "hand"}  # not the platform's own name

    scenario(tmp_path, body)


def test_a_name_that_belongs_to_another_instance_is_never_deleted(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text('zwei_appid: "fremd"\n', encoding="utf-8")
        mine = {**weather("wetter"), "settings": {"appid": {"$secret": "zwei_appid"}}}
        saved = await versions.save_draft(
            {"integrations": [mine], "resources": [owm_resource()]},
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = weather_service(versions, FakeHooks(), tmp_path)
        result = await service.update(
            versions.active_revision, "wetter", {"settings": {"appid": "neu-5"}}
        )
        assert result.ok
        assert secrets_of(tmp_path) == {"zwei_appid": "fremd", "wetter_appid": "neu-5"}
        assert (await service.remove(result.revision, "wetter")).ok
        assert secrets_of(tmp_path) == {"zwei_appid": "fremd"}

    scenario(tmp_path, body)


def test_null_never_deletes_a_hand_written_secret(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text('mein_schluessel: "hand"\n', encoding="utf-8")
        mine = {
            **integration(),
            "settings": {"serial": "A1", "token": {"$secret": "mein_schluessel"}},
        }
        saved = await versions.save_draft(
            {"integrations": [mine], "resources": [resource()]},
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = meter_secret_service(versions, FakeHooks(), tmp_path)
        result = await service.update(
            versions.active_revision, "netz", {"settings": {"token": None}}
        )
        assert result.ok
        assert secrets_of(tmp_path) == {"mein_schluessel": "hand"}

    scenario(tmp_path, body)


def test_a_password_secret_of_a_hand_written_name_stays_when_the_device_goes(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text('mein_passwort: "hand"\n', encoding="utf-8")
        res = {**network_resource(), "password": {"$secret": "mein_passwort"}}
        saved = await versions.save_draft(
            {"integrations": [shelly()], "resources": [res]},
            versions.active_revision,
            origin="hand",
        )
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        service = secret_service(versions, FakeHooks(), tmp_path)
        assert (await service.remove(versions.active_revision, "dev")).ok
        assert secrets_of(tmp_path) == {"mein_passwort": "hand"}

    scenario(tmp_path, body)


def test_a_failed_undo_keeps_the_new_secret_that_the_active_version_names(tmp_path):
    async def body(versions):
        from types import SimpleNamespace

        hooks = FakeHooks()
        service = weather_service(versions, hooks, tmp_path)
        added = await service.add(None, weather(), owm_resource())
        hooks.fail, hooks.fail_times = "resource_unavailable", 1
        real = versions.activate
        calls = []

        async def activate(revision, base):
            calls.append(revision)
            if len(calls) == 2:  # the undo cannot be activated
                return SimpleNamespace(ok=False, code="invalid", issues=(), active_revision=None)
            return await real(revision, base)

        versions.activate = activate
        result = await service.update(added.revision, "wetter", {"settings": {"appid": "neu-7"}})
        assert (result.ok, result.rolled_back, result.restart_required) == (False, False, True)
        # the new version is still the active one: it needs its line, and the old one stays
        assert (await active_entry(versions))["settings"]["appid"] == {"$secret": "wetter_appid_2"}
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim", "wetter_appid_2": "neu-7"}

    scenario(tmp_path, body)


def test_an_exception_while_applying_removes_the_new_secret_and_keeps_the_old(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        added = await service.add(None, weather(), owm_resource())

        async def broken(*args, **kwargs):
            raise RuntimeError("bug")

        service._apply_change = broken
        try:
            await service.update(added.revision, "wetter", {"settings": {"appid": "neu-8"}})
        except RuntimeError:
            pass
        else:
            raise AssertionError("the exception must not be swallowed")
        assert secrets_of(tmp_path) == {"wetter_appid": "k3y-geheim"}

    scenario(tmp_path, body)


def test_a_secret_file_that_fails_halfway_leaves_nothing_and_refuses_cleanly(tmp_path):
    async def body(versions):
        service = meter_secret_service(versions, FakeHooks(), tmp_path)
        entry = {**integration(), "settings": {"serial": "A1"}}
        assert (await service.add(None, entry, resource())).ok
        service._secrets.settings_of = lambda plugin: ("token", "serial")
        real = service._secrets.store.put_new
        count = []

        async def flaky(base, value):
            count.append(base)
            if len(count) == 2:
                raise OSError("disk full")
            return await real(base, value)

        service._secrets.store.put_new = flaky
        result = await service.update(
            1, "netz", {"settings": {"token": "klar-a", "serial": "klar-b"}}
        )
        assert (result.ok, result.code) == (False, "secret_store_unavailable")
        assert secrets_of(tmp_path) == {}
        assert versions.active_revision == 1

    scenario(tmp_path, body)


def test_a_place_number_replaces_hidden_coordinates_that_were_stored(tmp_path):
    async def body(versions):
        (tmp_path / "secrets.yaml").write_text('wetter_appid: "k3y"\n', encoding="utf-8")
        entry = {
            **weather("wetter"),
            "settings": {"appid": {"$secret": "wetter_appid"}, "latitude": 50.1, "longitude": 8.6},
        }
        await store_by_hand(versions, entry)
        service = weather_service(versions, FakeHooks(), tmp_path)
        result = await service.update(
            versions.active_revision, "wetter", {"settings": {"location_id": "2950159"}}
        )
        assert (result.ok, result.code) == (True, None), result.issues
        stored = (await active_entry(versions))["settings"]
        assert stored == {"appid": {"$secret": "wetter_appid"}, "location_id": "2950159"}

    scenario(tmp_path, body)


def test_a_hidden_field_that_the_change_sets_itself_is_still_refused(tmp_path):
    async def body(versions):
        service = weather_service(versions, FakeHooks(), tmp_path)
        added = await service.add(None, weather(), owm_resource())  # location_id is stored
        result = await service.update(added.revision, "wetter", {"settings": {"latitude": 1}})
        assert (result.ok, result.code) == (False, "invalid")
        assert [(i.code, i.path[-1]) for i in result.issues] == [("not_applicable", "latitude")]
        assert versions.active_revision == added.revision

    scenario(tmp_path, body)


def test_a_hidden_secret_goes_with_its_reference(tmp_path):
    from dataclasses import replace

    async def body(versions):
        service = meter_secret_service(versions, FakeHooks(), tmp_path)
        schema = replace(
            METER_SCHEMA,
            fields={
                **METER_SCHEMA.fields,
                "token": Field(kind="string", secret=True, visible_when={"format": "d0"}),
            },
        )
        service._checks._settings_schema = lambda plugin: schema
        entry = {**integration(), "settings": {"format": "d0", "serial": "A1", "token": "t0k"}}
        assert (await service.add(None, entry, resource())).ok
        assert secrets_of(tmp_path) == {"netz_token": "t0k"}
        result = await service.update(1, "netz", {"settings": {"format": "sml"}})
        assert result.ok, result.issues
        assert (await active_entry(versions, "netz"))["settings"] == {
            "format": "sml",
            "serial": "A1",
        }
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_the_text_rules_of_a_secret_are_not_checked_against_a_stand_in(tmp_path):
    from dataclasses import replace

    async def body(versions):
        service = meter_secret_service(versions, FakeHooks(), tmp_path)
        schema = replace(
            METER_SCHEMA,
            fields={
                **METER_SCHEMA.fields,
                "token": Field(kind="string", secret=True, pattern="[0-9a-f]{8}"),
            },
        )
        service._checks._settings_schema = lambda plugin: schema
        entry = {**integration(), "settings": {"serial": "A1", "token": "0123abcd"}}
        assert (await service.add(None, entry, resource())).ok
        # other settings change although a stored secret is set (it is no "x")
        assert (await service.update(1, "netz", {"settings": {"interval": 4}})).ok
        assert (await service.update(2, "netz", {"settings": {"token": "89abcdef"}})).ok
        assert secrets_of(tmp_path) == {"netz_token_2": "89abcdef"}
        # a secret that is required stays required
        required = replace(
            schema,
            fields={**schema.fields, "token": Field(kind="string", secret=True, required=True)},
        )
        service._checks._settings_schema = lambda plugin: required
        result = await service.update(3, "netz", {"settings": {"token": None}})
        assert (result.ok, result.code) == (False, "invalid")
        assert [i.code for i in result.issues] == ["required"]

    scenario(tmp_path, body)


class FakeReviewer:
    """Answers every review with `findings` and records what it was asked."""

    def __init__(self, *findings):
        self.findings = list(findings)
        self.asked = []

    def __call__(self, plugin, instance, settings, stored):
        self.asked.append((plugin, instance, settings, stored))
        return Checked(uids={}, findings=self.findings, previews={}, schema=[])


FAULT = Finding(severity="error", code="no_inputs", index=0, field="formula")
NOTE = Finding(severity="hint", code="unused_input", index=0, field="inputs", input=1)


def test_an_add_with_a_fault_saves_and_starts_nothing(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        reviewer = FakeReviewer(NOTE, FAULT)
        service = secret_service(versions, hooks, tmp_path)
        service._checks._reviewer = reviewer
        entry = {**shelly(), "settings": {"password": "x"}}

        result = await service.add(None, entry, network_resource())

        assert (result.ok, result.code, result.revision) == (False, "invalid", None)
        (issue,) = result.issues  # the hint is no reason
        assert issue.path == ("integrations", 0, "settings", "values", 0, "formula")
        assert issue.code == "no_inputs"
        assert issue.message != "core.computed.finding.no_inputs" and issue.message
        assert issue.hint != "core.computed.advice.no_inputs" and issue.hint
        assert hooks.calls == [] and versions.active_revision is None
        assert await versions.list() == []
        assert secrets_of(tmp_path) == {}

    scenario(tmp_path, body)


def test_an_update_with_a_fault_leaves_the_instance_running(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        reviewer = FakeReviewer(FAULT)
        service._checks._reviewer = reviewer
        calls = list(hooks.calls)

        result = await service.update(1, "netz", {"settings": {"format": "d0"}})

        assert (result.ok, result.code) == (False, "invalid")
        assert result.issues[0].path[:3] == ("integrations", 0, "settings")
        assert hooks.calls == calls and versions.active_revision == 1
        plugin, instance, merged, stored = reviewer.asked[0]
        assert (plugin, instance) == ("meter", "netz")
        assert merged == {"format": "d0", "serial": "A1"}
        assert stored == {"format": "sml", "serial": "A1"}

    scenario(tmp_path, body)


def test_hints_alone_do_not_refuse_a_change(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        service._checks._reviewer = FakeReviewer(NOTE)

        assert (await service.update(1, "netz", {"settings": {"format": "d0"}})).ok

    scenario(tmp_path, body)


def test_a_change_without_settings_is_not_reviewed(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        reviewer = FakeReviewer(FAULT)
        service._checks._reviewer = reviewer

        assert (await service.update(1, "netz", {"title": "Neu"})).ok
        assert reviewer.asked == []

    scenario(tmp_path, body)


def test_a_taken_id_is_not_reviewed(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = await with_one_device(versions, hooks)
        reviewer = FakeReviewer(FAULT)
        service._checks._reviewer = reviewer

        result = await service.add(1, integration(), None)

        assert result.code == "id_taken" and reviewer.asked == []

    scenario(tmp_path, body)


def test_every_finding_code_has_its_texts_in_both_languages():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    codes = (
        "formula_invalid",
        "unknown_name",
        "duplicate_input",
        "no_inputs",
        "no_values",
        "duplicate_key",
        "unit_not_allowed",
        "unknown_entry",
        "behavior_needs_counter",
        "cycle",
        "resetting_inputs",
        "counter_replacement",
        "locked",
        "key_used",
        "unused_input",
        "mixed_units",
        "source_missing",
        "breaks_other",
        "read_by_other",
    )
    texts = {}
    for language in ("de", "en"):
        for code in codes:
            for kind in ("finding", "advice"):
                key = f"core.computed.{kind}.{code}"
                texts[language, key] = translator.translate(key, language)
                assert texts[language, key] != key, (language, key)
    assert texts["de", "core.computed.finding.cycle"] != texts["en", "core.computed.finding.cycle"]
    assert "als Messwert anlegen" in texts["de", "core.computed.advice.resetting_inputs"]


def test_a_second_device_at_a_taken_address_of_the_same_connection_is_refused(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        first = {**integration("shunt", "gx", "x", 225), "title": "Batteriewächter"}
        assert (await service.add(None, first, resource("gx"))).ok
        calls = list(hooks.calls)
        # the address as the config holds it or as the wizard sends it: the same device
        for address in (225, "225", " 225 "):
            again = await service.add(1, integration("mppt", "gx", "x", address), None)
            assert (again.ok, again.code) == (False, "invalid"), again
            (issue,) = again.issues
            assert issue.code == "address_taken"
            assert issue.path == ("integrations", 1, "connection", "address")
            assert "225" in issue.message and "Batteriewächter" in issue.message
        assert hooks.calls == calls and versions.active_revision == 1
        # another address at the same connection, the same address at another one: fine
        assert (await service.add(1, integration("mppt", "gx", "x", 226), None)).ok
        assert (
            await service.add(
                2, integration("other", "gx2", "x", 225), resource("gx2", "/dev/ttyUSB1")
            )
        ).ok

    scenario(tmp_path, body)


def test_a_device_the_platform_runs_from_another_file_holds_its_address_too(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())
        service.configured = lambda: [integration("by_hand", "gx", "x", 225)]
        refused = await service.add(None, integration("mppt", "gx", "x", 225), resource("gx"))
        assert (refused.ok, refused.code) == (False, "invalid")
        assert "by_hand" in refused.issues[0].message  # no title: the id names it

    scenario(tmp_path, body)


def test_changing_the_address_to_a_taken_one_is_refused_and_other_changes_go_through(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        assert (await service.add(None, integration("a", "gx", "x", 225), resource("gx"))).ok
        assert (await service.add(1, integration("b", "gx", "x", 226), None)).ok
        refused = await service.update(2, "b", {"address": 225})
        assert (refused.ok, refused.code) == (False, "invalid")
        assert refused.issues[0].code == "address_taken"
        assert versions.active_revision == 2
        # its own address again, and a change of anything else, are no conflict
        assert (await service.update(2, "b", {"address": "226"})).ok
        assert (await service.update(3, "b", {"title": "MPPT"})).ok

    scenario(tmp_path, body)


# --- sections with secrets, and the night setting ---


def with_secrets(versions, hooks, tmp_path):
    from confluxius.config.secret_store import SecretStore

    service = service_of(versions, hooks)
    path = tmp_path / "secrets.yaml"
    service._secrets.store = SecretStore(path, lambda _: None)
    return service, path


def test_a_section_keeps_its_secrets_in_the_file(tmp_path):
    async def body(versions):
        service, path = with_secrets(versions, FakeHooks(), tmp_path)
        path.write_text('notifications_ntfy_topic: "von Hand"\n', encoding="utf-8")

        async def save(fresh, ntfy, base):
            section = {"enabled": True, "ntfy": ntfy}
            return await service.save_section_with_secrets(
                "notifications", section, {"ntfy": fresh}, base
            )

        first = await save({"topic": "eins", "token": "tk"}, {}, None)
        assert first.ok
        stored = (await content_of(versions, first.revision))["notifications"]
        assert stored["ntfy"] == {
            "topic": {"$secret": "notifications_ntfy_topic_2"},
            "token": {"$secret": "notifications_ntfy_token"},
        }
        # another topic, the token stays as it is
        kept = {"token": stored["ntfy"]["token"]}
        second = await save({"topic": "zwei"}, kept, first.revision)
        assert second.ok
        lines = path.read_text(encoding="utf-8").splitlines()
        assert sorted(lines) == [
            'notifications_ntfy_token: "tk"',
            'notifications_ntfy_topic: "von Hand"',
            'notifications_ntfy_topic_3: "zwei"',
        ]
        # a refused change leaves nothing behind
        stale = await save({"topic": "drei"}, kept, first.revision)
        assert (stale.code, stale.active) == ("stale_revision", second.revision)
        invalid = await service.save_section_with_secrets(
            "notifications",
            {"enabled": "ja", "ntfy": {}},
            {"ntfy": {"topic": "vier"}},
            second.revision,
        )
        assert invalid.code == "invalid"
        assert path.read_text(encoding="utf-8").splitlines() == lines

    scenario(tmp_path, body)


def test_a_section_with_secrets_needs_a_store(tmp_path):
    async def body(versions):
        service = service_of(versions, FakeHooks())
        result = await service.save_section_with_secrets(
            "notifications", {"ntfy": {}}, {"ntfy": {"topic": "x"}}, None
        )
        assert (result.ok, result.code) == (False, "secret_store_unavailable")

    scenario(tmp_path, body)


def test_secrets_of_two_groups_and_an_old_name(tmp_path):
    """Each group has its own names; a name of the old form (without the group) is still the
    platform's own and goes when it is replaced."""

    async def body(versions):
        service, path = with_secrets(versions, FakeHooks(), tmp_path)
        path.write_text('notifications_topic: "alt"\n', encoding="utf-8")
        old = {"enabled": False, "ntfy": {"topic": {"$secret": "notifications_topic"}}}
        first = await service.save_section_with_secrets("notifications", old, {}, None)
        assert first.ok
        section = {"enabled": False, "ntfy": {}, "telegram": {"chat_id": "7"}}
        fresh = {"ntfy": {"topic": "neu"}, "telegram": {"token": "123:aaaaaaaaaaaaaaaaaaaaaaaaa"}}
        second = await service.save_section_with_secrets(
            "notifications", section, fresh, first.revision
        )
        assert second.ok
        stored = (await content_of(versions, second.revision))["notifications"]
        assert stored["ntfy"] == {"topic": {"$secret": "notifications_ntfy_topic"}}
        assert stored["telegram"] == {
            "chat_id": "7",
            "token": {"$secret": "notifications_telegram_token"},
        }
        assert sorted(path.read_text(encoding="utf-8").splitlines()) == [
            'notifications_ntfy_topic: "neu"',
            'notifications_telegram_token: "123:aaaaaaaaaaaaaaaaaaaaaaaaa"',
        ]

    scenario(tmp_path, body)


PLACE = {"latitude": 52.5, "longitude": 13.4, "timezone": "Europe/Berlin"}


def test_the_night_setting_keeps_the_times_that_are_there(tmp_path):
    async def body(versions):
        hooks = FakeHooks()
        service = service_of(versions, hooks)
        entry = {**integration(), "availability": {"after_sunset_minutes": -20}}
        added = await service.add(None, entry, resource())
        refused = await service.update(
            added.revision, "netz", {"availability": {"offline_at_night": True}}
        )
        assert refused.code == "invalid"
        assert [issue.code for issue in refused.issues] == ["requires_location"]
        placed = await service.save_section("location", PLACE, added.revision)
        hooks.calls.clear()
        changed = await service.update(
            placed.revision, "netz", {"availability": {"offline_at_night": True}}
        )
        assert changed.ok
        assert hooks.calls == [("stop", None, "netz"), ("start", None, "netz")]
        details = await service.details("netz")
        assert details["availability"] == {
            "after_sunset_minutes": -20,
            "offline_at_night": True,
        }

    scenario(tmp_path, body)


def multicast_resource(**changes):
    return {
        "id": "multicast_9522",
        "kind": "multicast",
        "group": "239.12.255.254",
        "port": 9522,
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "declared", "rid", "ok"),
    [
        ({}, ("239.12.255.254", 9522), "multicast_9522", True),
        ({"interface": "192.168.1.20"}, ("239.12.255.254", 9522), "multicast_9522", True),
        ({"group": "239.1.1.1"}, ("239.12.255.254", 9522), "multicast_9522", False),
        ({"port": 9999}, ("239.12.255.254", 9522), "multicast_9522", False),
        ({}, None, "multicast_9522", False),  # the plugin has no multicast attachment
        ({}, ("239.12.255.254", 9522), "other", False),  # the connection names another resource
    ],
)
def test_a_multicast_resource_must_be_the_plugins(tmp_path, changes, declared, rid, ok):
    async def body(versions):
        hooks = FakeHooks()
        hooks.multicast_group = lambda plugin: declared
        service = service_of(versions, hooks)
        result = await service.add(
            None, integration("zaehler", rid, "x"), multicast_resource(**changes)
        )
        assert result.ok is ok
        if not ok:
            assert (result.code, result.field) == ("invalid_parameter", "resource")
            assert hooks.calls == []

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("group", "port", "declared", "ok"),
    [
        ("239.12.255.254", 9522, ("239.12.255.254", 9522), True),
        ("239.1.1.1", 9522, ("239.12.255.254", 9522), False),
        ("239.12.255.254", 9999, ("239.12.255.254", 9522), False),
        ("239.12.255.254", 9522, None, False),
    ],
)
def test_a_device_at_an_existing_multicast_resource_needs_the_plugins_group(
    tmp_path, group, port, declared, ok
):
    seeded = {"resources": [multicast_resource(group=group, port=port)]}

    async def body(versions):
        await active(versions, seeded)
        hooks = FakeHooks()
        hooks.multicast_group = lambda plugin: declared
        service = service_of(versions, hooks)
        result = await service.add(
            versions.active_revision, integration("zweiter", "multicast_9522", "x"), None
        )
        assert result.ok is ok
        if not ok:
            assert (result.code, result.field) == ("invalid_parameter", "resource")

    scenario(tmp_path, body)
