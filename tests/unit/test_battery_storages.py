"""Which value is the storage of the plant, and what the energy page shows of it now."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from test_battery_groups import World as Groups
from test_battery_groups import entity, soc, translator
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.battery_storages import BatteryStorages
from confluxius.core.balance import assign
from confluxius.core.catalog import CatalogError, default_catalog
from confluxius.plugin_api import EntityDescription, EntityType, Quality
from confluxius.web.api import create_app

T0 = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
LEVEL = "battery_level"


def level(point="soc", role="none"):
    return EntityDescription(
        point=point, name=point, entity_type=EntityType.SENSOR, measurement_class=LEVEL,
        unit="%", role=role,
    )  # fmt: skip


def watts(point="power", convention="positive_charge", role="none", unit="W"):
    return EntityDescription(
        point=point, name=point, entity_type=EntityType.SENSOR, measurement_class="power",
        unit=unit, sign_convention=convention, role=role,
    )  # fmt: skip


class World(Groups):
    def __init__(self):
        super().__init__()
        self.chosen_by_hand = set()
        self.storages = BatteryStorages(
            registry=self.registry,
            groups=self.service,
            role_source=lambda r: "config" if r.uid in self.chosen_by_hand else "profile",
        )

    def set(self, uid, value, at=T0):
        self.states.update(uid, D(value), measured_at=at)

    def now(self):
        return self.storages.now("de")

    def names(self):
        return [item["name"] for item in self.now()["items"]]

    def bank(self, role="none"):
        self.device(
            "battery_group", "bank", "Hauptbatterie", level(role=role),
            entity("remaining", unit="Ah"), entity("capacity", unit="Ah"), watts(),
            instance="bank",
        )  # fmt: skip
        self.group(
            batteries=[{"soc": "daly_bms:a:soc", "capacity_ah": 100}], reference="victron:s:soc"
        )


def plant(world, inverter_role="none"):
    for key in "abcd":
        world.device("daly_bms", key, f"Akku {key}", level(), watts())
    world.device("victron", "s", "Shunt", level())
    world.device("sma", "w", "Wechselrichter", level("battery_soc", inverter_role))


def test_a_group_stands_for_its_batteries():
    world = World()
    plant(world)
    world.bank()
    assert world.names() == ["Hauptbatterie"]


def test_the_role_wins():
    world = World()
    plant(world, inverter_role=LEVEL)
    world.bank()
    assert world.names() == ["Wechselrichter"]


def test_two_roles_are_two_storages():
    world = World()
    world.device("sma", "z", "Zelt", level(role=LEVEL))
    world.device("sma", "h", "haus", level(role=LEVEL))
    world.set("sma:z:soc", 40)
    world.set("sma:h:soc", 60)
    assert [(i["name"], i["soc"]) for i in world.now()["items"]] == [("haus", "60"), ("Zelt", "40")]


def test_the_only_one_is_taken():
    world = World()
    world.device("sma", "w", "Wechselrichter", level())
    assert world.names() == ["Wechselrichter"]


def test_several_are_not_guessed():
    world = World()
    world.device("sma", "w", "Wechselrichter", level())
    world.device("victron", "s", "Shunt", level())
    found = world.now()
    assert (found["items"], found["candidates"], found["suggest_group"]) == ([], 2, False)
    world = World()
    plant(world)
    found = world.now()
    assert (found["items"], found["candidates"], found["suggest_group"]) == ([], 6, True)


def test_two_values_of_one_device_are_not_guessed_either():
    world = World()
    world.device("mqtt_device", "m", "Keller", level("a"), level("b"))
    assert world.now()["candidates"] == 2


def test_no_role_on_purpose_leaves_out():
    world = World()
    world.device("sma", "w", "Wechselrichter", level())
    world.device("victron", "s", "Shunt", level())
    world.chosen_by_hand.add("victron:s:soc")
    assert world.names() == ["Wechselrichter"]
    world.bank()
    assert world.names() == ["Hauptbatterie"]
    world.chosen_by_hand.add("battery_group:bank:soc")
    assert world.names() == ["Wechselrichter"]


def test_an_unavailable_storage_stays():
    world = World()
    world.device("sma", "w", "Wechselrichter", level(role=LEVEL))
    world.device("victron", "s", "Shunt", level())
    world.set("victron:s:soc", 50)
    world.states.update("sma:w:soc", None, measured_at=T0, quality=Quality.UNAVAILABLE)
    (item,) = world.now()["items"]
    assert (item["name"], item["soc"]) == ("Wechselrichter", None)


def test_a_removed_one_does_not():
    world = World()
    gone = world.device("sma", "w", "Wechselrichter", level(role=LEVEL))
    world.device("victron", "s", "Shunt", level())
    world.registry.orphan_device(gone)
    assert world.names() == ["Shunt"]


def test_nothing_there():
    assert World().now() == {
        "items": [], "candidates": 0, "suggest_group": False, "counted": True,
    }  # fmt: skip


@pytest.mark.parametrize(
    ("entities", "values", "expected"),
    [
        ([watts()], {"power": 850}, "850"),
        ([watts(unit="kW")], {"power": "-1.2"}, "-1200.0"),
        ([watts("a"), watts("b", role="battery_power")], {"a": 1, "b": 2}, "2"),
        ([watts("a"), watts("b")], {"a": 1, "b": 2}, None),
        ([watts(convention="none")], {"power": 5}, None),
        ([watts("c", "none", "battery_charge"), watts("d", "none", "battery_discharge")],
         {"c": 0, "d": 300}, "-300"),
        ([watts("c", "none", "battery_charge"), watts("d", "none", "battery_discharge")],
         {"c": 0}, None),
        ([watts("d", "none", "battery_discharge")], {"d": 300}, None),
        ([], {}, None),
    ],
)  # fmt: skip
def test_power_of_one_device(entities, values, expected):
    world = World()
    world.device("sma", "w", "Wechselrichter", level(), *entities)
    for point, value in values.items():
        world.set(f"sma:w:{point}", value)
    assert world.now()["items"][0]["power_w"] == expected


def test_what_a_battery_says():
    world = World()
    world.device(
        "bluetooth_battery", "p", "Akku", soc(), entity("capacity_remaining"), entity("capacity")
    )
    for point, value in (("soc", 68), ("capacity_remaining", 70), ("capacity", 100)):
        world.set(f"bluetooth_battery:p:{point}", value)
    (item,) = world.now()["items"]
    assert item == {
        "entity_id": "sensor.p_soc", "name": "Akku", "soc": "68", "power_w": None,
        "remaining": "70", "capacity": "100", "measured_at": T0.isoformat(), "group": None,
    }  # fmt: skip


def test_what_a_group_says():
    world = World()
    plant(world)
    world.bank()
    for point, value in (("soc", 68), ("remaining", 272), ("capacity", 400), ("power", 850)):
        world.set(f"battery_group:bank:{point}", value, T0 - timedelta(minutes=1))
    world.described = {
        "level": "warning", "level_since": T0.isoformat(), "reference": "81.0", "gaps": [],
    }  # fmt: skip
    (item,) = world.now()["items"]
    assert (item["soc"], item["remaining"], item["capacity"], item["power_w"]) == (
        "68", "272", "400", "850",
    )  # fmt: skip
    assert item["group"] == {
        "instance": "bank", "level": "warning", "level_since": T0.isoformat(),
        "reference_name": "Shunt", "reference": "81.0",
    }  # fmt: skip


def test_whether_it_is_counted():
    world = World()
    world.device("daly_bms", "a", "Akku", level(), watts())
    assert world.now()["counted"] is True  # nothing is known to flow
    world.set("daly_bms:a:power", 200)
    assert world.now()["counted"] is False
    world.device("sma", "w", "Zähler", watts("x", role="battery_power"))
    assert world.now()["counted"] is True
    without_power = World()
    without_power.device("victron", "s", "Shunt", level())
    assert without_power.now()["counted"] is True


def test_role_changes_nothing_in_the_balance():
    def assigned(role):
        world = World()
        world.device("sma", "w", "Wechselrichter", level(role=role), watts(role="battery_power"))
        return assign(world.registry.entities())

    assert assigned(LEVEL) == assigned("none")


def test_role_needs_a_state_of_charge():
    humidity = EntityDescription(
        point="h", name="h", entity_type=EntityType.SENSOR, measurement_class="other",
        unit="%", role=LEVEL,
    )  # fmt: skip
    default_catalog().check(level(role=LEVEL))
    with pytest.raises(CatalogError) as refused:
        default_catalog().check(humidity)
    assert refused.value.code == "role_class_mismatch"


def test_route():
    world = World()
    world.device("sma", "w", "Wechselrichter", level())
    app = create_app(
        FakeProvider(), translator(), auth=FakeGate(), storages=world.storages, ui_dist=None
    )

    def get(token=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return asyncio.run(request(app, "/api/v1/storages", headers=headers))

    for token in (VIEWER, OPERATOR):
        assert get(token).json()["items"][0]["name"] == "Wechselrichter"
    assert get().status_code == 401
    none = create_app(FakeProvider(), translator(), ui_dist=None)
    assert asyncio.run(request(none, "/api/v1/storages")).status_code == 503
