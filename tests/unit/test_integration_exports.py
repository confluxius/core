"""Changing what export targets get: one configuration version, nothing restarts for it."""

import pytest
from test_config_versions import active
from test_integration_service import (
    FakeHooks,
    content_of,
    integration,
    resource,
    scenario,
    with_one_device,
)

DEVICE = "meter:A1"
OTHER = "meter:B2"


class ExportHooks(FakeHooks):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.selections = []  # (instance id, selection) as handed to the running platform
        self.devices_known = (DEVICE, OTHER)
        self.file_entries = []  # export targets the platform runs from the YAML file
        self.statuses = {}  # instance id -> what `export_status` tells
        self.deliveries = {}  # instance id -> what `export_delivery` tells
        self.asked_delivery = []
        self.asked_status = []

    def export_delivery(self, integration_id, plugin):
        self.asked_delivery.append((integration_id, plugin))
        return self.deliveries.get(integration_id)

    def is_export(self, plugin):
        return plugin == "sink"

    def broker_adapter(self, plugin):
        return None

    def known_devices(self):
        return self.devices_known

    def set_export_selection(self, integration_id, selection):
        self.selections.append((integration_id, selection))

    def export_entries(self):
        return list(self.file_entries)

    def export_status(self, integration_id, plugin):
        self.asked_status.append((integration_id, plugin))
        return self.statuses.get(
            integration_id, {"state": None, "counters": {}, "peer": "", "connected": None}
        )


async def two_targets(versions, hooks):
    """A device `netz` and the targets `ziel1` and `ziel2`; the next base revision is 3."""
    service = await with_one_device(versions, hooks)
    # written into versions directly: targets without a selection, as an older version or an
    # import holds them (`add` gives every new target one)
    for number in (1, 2):
        name = f"ziel{number}"
        content = await content_of(versions, versions.active_revision)
        content["integrations"] += [integration(name, f"r{number}", plugin="sink")]
        content["resources"] += [resource(f"r{number}", f"/dev/ttyUSB{number}")]
        versions.loaded_revision = await active(versions, content, versions.active_revision)
        hooks.known.add(name)
    return service


def blocks(content):
    return {
        e["id"]: e["export_selection"] for e in content["integrations"] if "export_selection" in e
    }


def test_two_targets_change_in_one_version_without_a_restart(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        calls = list(hooks.calls)
        result = await service.set_exports(
            3,
            {"ziel1": {"devices": {DEVICE: ["power"]}}, "ziel2": {"new_devices": False}},
        )
        assert (result.ok, result.code, result.revision) == (True, None, 4), result
        assert result.restart_required is False and hooks.calls == calls
        assert versions.loaded_revision == 4 and hooks.applied[-1] == 4
        assert blocks(await content_of(versions, 4)) == {
            "ziel1": {"new_devices": True, "devices": {DEVICE: ["power"], OTHER: "all"}},
            "ziel2": {"new_devices": False, "devices": {DEVICE: "all", OTHER: "all"}},
        }
        assert [name for name, _ in hooks.selections] == ["ziel1", "ziel2"]
        first = hooks.selections[0][1]
        assert first.allows(DEVICE, "power") and not first.allows(DEVICE, "energy")

    scenario(tmp_path, body)


def test_a_device_already_in_the_block_may_be_changed_when_it_is_gone(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        assert (await service.set_exports(3, {"ziel1": {"devices": {DEVICE: "none"}}})).ok
        hooks.devices_known = ()
        result = await service.set_exports(4, {"ziel1": {"devices": {DEVICE: "all"}}})
        assert result.ok, result

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("target", "change", "code", "field"),
    [
        ("nobody", {"new_devices": False}, "not_found", None),
        ("in_file", {"new_devices": False}, "from_yaml", None),
        ("netz", {"new_devices": False}, "invalid_parameter", "targets.netz"),
        ("ziel2", {"devices": {"meter:XX": "all"}}, "invalid_parameter", "targets.ziel2.devices"),
    ],
)
def test_one_wrong_target_saves_nothing(tmp_path, target, change, code, field):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        hooks.known.add("in_file")
        result = await service.set_exports(3, {"ziel1": {"new_devices": False}, target: change})
        assert (result.ok, result.code, result.field) == (False, code, field)
        assert versions.active_revision == 3 and hooks.selections == []

    scenario(tmp_path, body)


def test_a_stale_base_revision_is_refused(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        result = await service.set_exports(2, {"ziel1": {"new_devices": False}})
        assert (result.ok, result.code, result.active) == (False, "stale_revision", 3)
        assert hooks.selections == []

    scenario(tmp_path, body)


def test_a_device_change_and_its_exports_are_one_version(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        calls = len(hooks.calls)
        changes = {"title": "Keller", "exports": {"ziel1": {"devices": {DEVICE: "none"}}}}
        result = await service.update(3, "netz", changes)
        assert (result.ok, result.revision) == (True, 4), result
        assert hooks.calls[calls:] == [("stop", None, "netz"), ("start", None, "netz")]
        content = await content_of(versions, 4)
        netz = next(e for e in content["integrations"] if e["id"] == "netz")
        assert netz["title"] == "Keller" and "export_selection" not in netz
        assert blocks(content)["ziel1"]["devices"][DEVICE] == "none"
        assert [name for name, _ in hooks.selections] == ["ziel1"]

    scenario(tmp_path, body)


def test_a_failed_start_takes_the_selection_back_too(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        hooks.fail, hooks.fail_times = "start_failed", 1
        changes = {"title": "Keller", "exports": {"ziel1": {"new_devices": False}}}
        result = await service.update(3, "netz", changes)
        assert (result.ok, result.rolled_back) == (False, True), result
        assert blocks(await content_of(versions, versions.active_revision)) == {}
        assert hooks.selections == []

    scenario(tmp_path, body)


def test_only_display_and_exports_restart_nothing(tmp_path):
    class Hooks(ExportHooks):
        def device_keys(self, integration_id):
            return ("SN1",)

    async def body(versions):
        hooks = Hooks()
        service = await two_targets(versions, hooks)
        calls = list(hooks.calls)
        changes = {"display": {"SN1": ["power"]}, "exports": {"ziel1": {"new_devices": False}}}
        result = await service.update(3, "netz", changes)
        assert (result.ok, result.revision) == (True, 4), result
        assert hooks.calls == calls and versions.loaded_revision == 4
        assert [name for name, _ in hooks.selections] == ["ziel1"]

    scenario(tmp_path, body)


def test_only_exports_restart_nothing_and_leave_the_display_alone(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        calls = list(hooks.calls)
        result = await service.update(3, "netz", {"exports": {"ziel1": {"new_devices": False}}})
        assert result.ok and hooks.calls == calls

    scenario(tmp_path, body)


def test_exports_in_an_update_must_name_a_target(tmp_path):
    async def body(versions):
        service = await two_targets(versions, ExportHooks())
        result = await service.update(
            3, "netz", {"title": "x", "exports": {"nobody": {"new_devices": False}}}
        )
        assert (result.ok, result.code) == (False, "not_found")
        assert versions.active_revision == 3

    scenario(tmp_path, body)


def test_the_list_tells_state_counters_and_connection(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        hooks.statuses = {
            "ziel1": {
                "state": "running",
                "counters": {"sent": 3},
                "peer": "192.168.1.20",
                "connected": False,
                "username": "nicht-zeigen",
                "password": "geheim",
            }
        }
        _revision, items = await service.exports()
        assert items[0]["state"] == "running" and items[0]["counters"] == {"sent": 3}
        assert items[0]["connection"] == {"peer": "192.168.1.20", "connected": False}
        assert "geheim" not in str(items) and "nicht-zeigen" not in str(items)

    scenario(tmp_path, body)


def test_a_target_without_a_broker_has_no_connection(tmp_path):
    async def body(versions):
        service = await two_targets(versions, ExportHooks())
        _revision, items = await service.exports()
        assert [(i["state"], i["counters"], i["connection"]) for i in items] == [
            (None, {}, None),
            (None, {}, None),
        ]

    scenario(tmp_path, body)


def test_the_list_names_targets_of_the_file_as_not_editable(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        hooks.file_entries = [
            {
                "id": "datei",
                "plugin": "sink",
                "title": "",
                "settings": {"exclude": {"entities": ["sensor.secret*"]}, "token": "geheim"},
                "export_selection": None,
            }
        ]
        assert (await service.set_exports(3, {"ziel2": {"new_devices": False}})).ok
        revision, items = await service.exports()
        assert revision == 4
        assert [(i["id"], i["editable"], i["file_filter"]) for i in items] == [
            ("datei", False, True),
            ("ziel1", True, False),
            ("ziel2", True, False),
        ]
        assert items[1]["selection"] is None and items[2]["selection"]["new_devices"] is False
        shown = {"id", "plugin", "title", "editable", "selection", "file_filter"}
        assert all(set(i) == shown | {"state", "counters", "connection", "delivery"} for i in items)

    scenario(tmp_path, body)


def test_the_list_carries_the_delivery_of_a_history_target(tmp_path):
    async def body(versions):
        hooks = ExportHooks()
        service = await two_targets(versions, hooks)
        told = {"state": "ok", "cause": "", "peer": "192.168.1.20:8086"}
        hooks.deliveries["ziel2"] = told

        _revision, items = await service.exports()

        assert [(item["id"], item["delivery"]) for item in items] == [
            ("ziel1", None),
            ("ziel2", told),
        ]
        # the plugin comes from the entry: a target that is only saved has no running one
        assert hooks.asked_delivery == [("ziel1", "sink"), ("ziel2", "sink")]
        assert hooks.asked_status == hooks.asked_delivery

    scenario(tmp_path, body)
