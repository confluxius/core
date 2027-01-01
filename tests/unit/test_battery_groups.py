"""Battery groups on the side of the platform: what can be chosen, what is refused, the view."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from test_integration_checks import checks_of
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.battery_groups import BatteryGroups, group_issues
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import EntityOverrides, Registry, entity_uid
from confluxius.core.state import StateManager
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integrations.battery_group.plugin import BatteryGroup
from confluxius.plugin_api import EntityDescription, EntityType
from confluxius.web.api import create_app

T0 = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def entity(point, measurement_class="other", unit=None, name=None):
    return EntityDescription(
        point=point,
        name=name or point,
        entity_type=EntityType.SENSOR,
        measurement_class=measurement_class,
        unit=unit,
    )


def soc(point="soc", name=None):
    return entity(point, "battery_level", "%", name)


class World:
    def __init__(self):
        self.clock = FakeClock(T0)
        self.registry = Registry(default_catalog())
        self.states = StateManager(self.clock, EventBus())
        self.described = {}
        self.settings = {}
        self.service = BatteryGroups(
            registry=self.registry,
            states=self.states,
            describe=lambda instance: self.described,
            entry=lambda instance: self.settings.get(instance),
            entity_name=lambda record, language: f"{record.description.name}/{language}",
        )

    def device(self, plugin, key, name, *entities, instance=""):
        record = self.registry.add_device(
            integration=plugin, device_key=key, name=name, instance=instance
        )
        for description in entities:
            self.registry.add_entity(record.uid, description)
        return record.uid

    def group(self, **settings):
        self.settings["bank"] = {"id": "bank", "plugin": "battery_group", "settings": settings}


def full(world, key, name, **values):
    uid = world.device(
        "bluetooth_battery", key, name, soc(), entity("capacity_remaining"), entity("capacity"),
        entity("cell_voltage_delta", "voltage", "V"),
    )  # fmt: skip
    for point, value in values.items():
        world.states.update(entity_uid("bluetooth_battery", key, point), D(value), measured_at=T0)
    return uid


def test_candidates():
    world = World()
    full(world, "pq", "Power Queen 1", soc="68.5", capacity_remaining=70, capacity=100)
    world.device("daly_bms", "d", "Daly", soc(), entity("capacity_remaining"))
    world.device("mqtt_device", "m", "Keller", soc("a", "Links"), soc("b", "Rechts"))
    world.device("battery_group", "bank", "Gruppe", soc())
    off = world.device("daly_bms", "off", "Aus", soc())
    world.registry.set_overrides(
        entity_uid("daly_bms", "off", "soc"), EntityOverrides(enabled=False)
    )
    gone = world.device("daly_bms", "gone", "Weg", soc())
    world.registry.orphan_device(gone)
    assert off
    found = world.service.candidates("de")["items"]
    assert [(c["name"], c["soc"]) for c in found] == [
        ("Daly", "daly_bms:d:soc"),
        ("Keller – Links/de", "mqtt_device:m:a"),
        ("Keller – Rechts/de", "mqtt_device:m:b"),
        ("Power Queen 1", "bluetooth_battery:pq:soc"),
    ]
    assert found[0] == {
        "soc": "daly_bms:d:soc", "name": "Daly", "remaining": "daly_bms:d:capacity_remaining",
        "capacity": "", "power": "", "value": None, "capacity_value": None,
    }  # fmt: skip
    assert (found[3]["value"], found[3]["capacity_value"]) == ("68.5", "100")
    assert (found[1]["remaining"], found[1]["capacity"]) == ("", "")


def test_two_states_of_charge_never_share_a_capacity():
    world = World()
    world.device("mqtt_device", "m", "Keller", soc("a"), soc("b"), entity("capacity"))
    assert [c["capacity"] for c in world.service.candidates("de")["items"]] == ["", ""]


def power(point="power", convention="positive_charge"):
    return EntityDescription(
        point=point,
        name=point,
        entity_type=EntityType.SENSOR,
        measurement_class="power",
        unit="W",
        sign_convention=convention,
    )


@pytest.mark.parametrize(
    ("entities", "expected"),
    [
        ([power()], "daly_bms:d:power"),
        ([power("a"), power("b")], ""),
        ([power(convention="none")], ""),
        ([power("a", "none"), power("b")], "daly_bms:d:b"),
        ([], ""),
        ([power(), soc("other")], ""),
    ],
)
def test_candidate_names_its_power(entities, expected):
    world = World()
    world.device("daly_bms", "d", "Daly", soc(), *entities)
    assert {c["power"] for c in world.service.candidates("de")["items"]} == {expected}


def member(name, **more):
    return {"soc": f"akku:{name}:soc", "capacity_ah": 100, **more}


GOOD = {"batteries": [member("a"), member("b")], "reference": "victron:s:soc"}


@pytest.mark.parametrize(
    ("change", "code", "path"),
    [
        ({}, None, None),
        ({"batteries": []}, "battery_none", ("batteries",)),
        ({"batteries": [member("a"), member("a")]}, "battery_twice", ("batteries", 1, "soc")),
        ({"reference": "akku:b:soc"}, "battery_is_reference", ("reference",)),
        ({"batteries": [{"soc": "akku:a:soc"}]}, "battery_capacity_missing",
         ("batteries", 0, "capacity_ah")),
        ({"clear": 5}, "battery_limits_order", ("clear",)),
        ({"hint": 10}, "battery_limits_order", ("warning",)),
        ({"reference": "battery_group:x:soc"}, "battery_is_group", ("reference",)),
        ({"batteries": [member("a"), {"soc": "battery_group:x:soc", "capacity_ah": 1}]},
         "battery_is_group", ("batteries", 1, "soc")),
    ],
)  # fmt: skip
def test_review_codes(change, code, path):
    found = group_issues({**GOOD, **change})
    assert [(i.code, i.path) for i in found] == ([] if code is None else [(code, path)])


def test_a_group_with_a_wrong_setting_is_not_saved():
    checks = checks_of(schema=BatteryGroup.settings_schema)
    new = {"id": "bank", "plugin": "battery_group"}
    for settings, code, path in (
        ({**GOOD, "reference": "akku:a:soc"}, "battery_is_reference", ("reference",)),
        ({**GOOD, "hold_minutes": 0}, "too_small", ("hold_minutes",)),
    ):
        (issue,) = checks.new_entry({"integrations": []}, {**new, "settings": settings})
        assert (issue.code, issue.path) == (code, ("integrations", 0, "settings", *path))
        assert issue.message and "config.error" not in issue.message + issue.hint
    assert checks.new_entry({"integrations": []}, {**new, "settings": GOOD}) == ()


def test_every_refusal_has_a_text_in_both_languages():
    codes = ("none", "twice", "is_reference", "capacity_missing", "limits_order", "is_group")
    for language in ("de", "en"):
        for code in codes:
            for kind in ("error", "hint"):
                key = f"core.config.{kind}.battery_{code}"
                assert translator().translate(key, language) != key


def bank(world):
    full(
        world,
        "a",
        "Akku 1",
        soc=70,
        capacity_remaining=70,
        capacity=100,
        cell_voltage_delta="0.012",
    )
    world.device("daly_bms", "b", "Akku 2", soc())
    world.states.update("daly_bms:b:soc", D(66), measured_at=T0 - timedelta(minutes=9))
    world.device("victron", "s", "Shunt", soc())
    world.states.update("victron:s:soc", D(81), measured_at=T0)
    world.device(
        "battery_group", "bank", "Hauptbatterie", soc(), entity("remaining", unit="Ah"),
        entity("capacity", unit="Ah"), instance="bank",
    )  # fmt: skip
    world.group(
        batteries=[
            {"soc": "bluetooth_battery:a:soc", "remaining": "bluetooth_battery:a:capacity_remaining",
             "capacity": "bluetooth_battery:a:capacity"},
            {"soc": "daly_bms:b:soc", "capacity_ah": 200},
        ],
        reference="victron:s:soc",
    )  # fmt: skip


def test_view():
    world = World()
    bank(world)
    world.states.update("battery_group:bank:remaining", D("202.00"), measured_at=T0)
    world.states.update("battery_group:bank:capacity", D("300.00"), measured_at=T0)
    world.described = {
        "level": "warning", "level_since": "2026-12-28T11:30:00+00:00", "soc": "67.3",
        "reference": "81.0", "deviation": "13.7", "gaps": [],
    }  # fmt: skip
    seen = world.service.view("bank", "de")
    assert seen["name"] == "Hauptbatterie"
    assert (seen["remaining"], seen["capacity"]) == ("202.00", "300.00")
    assert seen["reference"] == {"name": "Shunt", "value": "81.0"}
    assert (seen["level"], seen["deviation"], seen["gaps"]) == ("warning", "13.7", [])
    assert seen["batteries"] == [
        {"name": "Akku 1", "soc": "70", "remaining": "70", "capacity": "100",
         "capacity_typed": False, "cell_delta": "0.012", "measured_at": T0.isoformat()},
        {"name": "Akku 2", "soc": "66", "remaining": "132.0", "capacity": "200",
         "capacity_typed": True, "cell_delta": None,
         "measured_at": (T0 - timedelta(minutes=9)).isoformat()},
    ]  # fmt: skip


def test_view_names_the_gap():
    world = World()
    bank(world)
    world.registry.orphan_device("bluetooth_battery:a")
    world.described = {
        "level": "ok", "level_since": None, "soc": None, "reference": "81.0", "deviation": None,
        "gaps": [{"source": "bluetooth_battery:a:soc", "gap": "missing"},
                 {"source": "daly_bms:b:soc", "gap": "old"}, {"source": "no:such:one", "gap": "missing"}],
    }  # fmt: skip
    gaps = world.service.view("bank", "de")["gaps"]
    assert gaps == [
        {"name": "Akku 1", "gap": "missing", "since": T0.isoformat()},
        {"name": "Akku 2", "gap": "old", "since": (T0 - timedelta(minutes=9)).isoformat()},
        {"name": None, "gap": "missing", "since": None},
    ]


def test_view_before_the_first_result():
    world = World()
    bank(world)
    world.group(batteries=[member("x")])
    seen = world.service.view("bank", "de")
    assert (seen["level"], seen["soc"], seen["deviation"], seen["gaps"]) == (None, None, None, [])
    assert seen["reference"] is None
    assert seen["batteries"][0]["name"] is None and seen["batteries"][0]["capacity"] == "100"


def test_only_groups_have_a_view():
    world = World()
    world.settings["dach"] = {"id": "dach", "plugin": "sma", "settings": {}}
    assert world.service.view("dach", "de") is None
    assert world.service.view("no", "de") is None


def test_routes():
    world = World()
    bank(world)
    app = create_app(
        FakeProvider(), translator(), auth=FakeGate(), battery_groups=world.service, ui_dist=None
    )

    def get(path, token=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return asyncio.run(request(app, f"/api/v1/{path}", headers=headers))

    for token in (VIEWER, OPERATOR):
        assert len(get("battery-candidates", token).json()["items"]) == 3
        assert get("battery-groups/bank", token).json()["name"] == "Hauptbatterie"
    assert get("battery-candidates").status_code == 401
    assert get("battery-groups/bank").status_code == 401
    refused = get("battery-groups/dach", VIEWER)
    assert (refused.status_code, refused.json()["error"]["code"]) == (404, "not_found")
    none = create_app(FakeProvider(), translator(), ui_dist=None)
    assert asyncio.run(request(none, "/api/v1/battery-candidates")).status_code == 503
