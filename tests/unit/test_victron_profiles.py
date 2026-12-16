"""The profiles of the Victron plugin: the services of a GX (Cerbo GX, Venus GX, CCGX) over Modbus
TCP, as the "CCGX Modbus-TCP register list" 3.81 names them. Value = raw value / Scalefactor; a
negative Scalefactor turns the sign. Everything comes from the holding table, read only."""

import json
from decimal import Decimal

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.processing.chain import evaluate_group
from confluxius.plugin_api import Quality
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

PLUGIN = BUILTIN_ROOT / "victron"

# point -> (address, type, divisor); None: a state without a scale
SYSTEM = {
    "consumption_l1": (817, "u16", 1),
    "consumption_l2": (818, "u16", 1),
    "consumption_l3": (819, "u16", 1),
    "grid_l1": (820, "s16", 1),
    "grid_l2": (821, "s16", 1),
    "grid_l3": (822, "s16", 1),
    "battery_voltage": (840, "u16", 10),
    "battery_current": (841, "s16", 10),
    "battery_power": (842, "s16", 1),
    "battery_soc": (843, "u16", 1),
    "battery_state": (844, "u16", None),
    "battery_consumed_ah": (845, "u16", -10),
    "battery_time_to_go": (846, "u16", 36),
    "pv_dc_power": (850, "u16", 1),
}
SOLARCHARGER = {
    "battery_voltage": (771, "u16", 100),
    "battery_current": (772, "s16", 10),
    "charge_state": (775, "u16", None),
    "pv_voltage": (776, "u16", 100),
    "pv_current": (777, "s16", 10),
    "yield_today": (784, "u16", 10),
    "error_code": (788, "u16", None),
    "pv_power": (792, "u32", 1),
}
BATTERY = {
    "voltage": (259, "u16", 100),
    "current": (261, "s16", 10),
    "temperature": (262, "s16", 10),
    "consumed_ah": (265, "u16", -10),
    "soc": (266, "u16", 10),
    "time_to_go": (303, "u16", 36),
}
PROFILES = {"system": SYSTEM, "solarcharger": SOLARCHARGER, "battery": BATTERY}
# the codes of the charger's error register (788) in the register list 3.81
ERROR_CODES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 17, 18, 19, 20, 22, 23, 34)


def load(key):
    profile, problems = load_profile(
        PLUGIN / "profiles" / f"{key}.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return profile


def texts(language):
    return json.loads((PLUGIN / "locales" / f"{language}.json").read_text(encoding="utf-8"))


def registers(key):
    return [(name, *spec) for name, spec in PROFILES[key].items()]


def assert_registers(key, name, address, kind, divisor):
    profile = load(key)
    assert profile.variants["modbus"].points[name] == {"address": address, "table": "holding"}
    stages = profile.points[name].stages
    assert stages["decode"]["type"] == kind
    if divisor is None:
        assert "scale" not in stages
    elif divisor == 1:
        assert stages.get("scale", {"divisor": 1})["divisor"] == 1
    else:
        assert stages["scale"]["divisor"] == divisor


@pytest.mark.parametrize(
    "key,name,address,kind,divisor",
    [(key, *spec) for key in PROFILES for spec in registers(key)],
)
def test_registers(key, name, address, kind, divisor):
    assert_registers(key, name, address, kind, divisor)


@pytest.mark.parametrize("key", PROFILES)
def test_each_profile_reads_exactly_the_listed_values(key):
    assert set(load(key).entity_points()) == set(PROFILES[key])


@pytest.mark.parametrize("key", ["solarcharger", "battery"])
def test_no_unit_is_suggested(key):
    variant = load(key).variants["modbus"]
    assert "address" not in variant.setup.defaults
    assert variant.setup.hints == ("setup.gx",)
    assert variant.options["max_gap"] == 0


def test_solarcharger_never_reads_773_or_774():
    addresses = {p["address"] for p in load("solarcharger").variants["modbus"].points.values()}
    assert not addresses & {773, 774, 778, 779, 780, 781, 782, 783}


def test_temperature_and_time_to_go_are_read_alone():
    together = load("battery").variants["modbus"].no_read_together
    assert ("current", "temperature") in together
    assert ("temperature", "consumed_ah") not in together  # 263, 264 lie between: no gap is bridged
    assert all("time_to_go" not in group for group in together)  # far from the rest anyway


def test_charge_state_texts():
    stages = load("solarcharger").points["charge_state"].stages
    assert stages["map"]["values"] == {
        0: "off",
        2: "fault",
        3: "bulk",
        4: "absorption",
        5: "float",
        6: "storage",
        7: "equalize",
        11: "other",
        245: "wake_up",
        252: "external_control",
    }


@pytest.mark.parametrize("language", ["de", "en"])
def test_error_code_is_a_number_with_texts(language):
    point = load("solarcharger").points["error_code"]
    assert point.entity.entity_type == "sensor"
    assert "map" not in point.stages
    words = texts(language)
    assert all(f"value.error_code.{code}" in words for code in ERROR_CODES)


def test_system_suggests_unit_100():
    assert dict(load("system").variants["modbus"].setup.defaults) == {"address": 100}


def test_system_serial_is_the_mac_text():
    profile = load("system")
    assert profile.identify.serial_point == "serial_text"
    assert profile.points["serial_text"].stages["decode"]["type"] == "string"
    assert profile.variants["modbus"].points["serial_text"] == {
        "address": 800,
        "table": "holding",
        "length": 6,
    }


def test_system_reads_no_gap_and_time_to_go_alone():
    variant = load("system").variants["modbus"]
    assert variant.options["max_gap"] == 0
    assert ("battery_consumed_ah", "battery_time_to_go") in variant.no_read_together


def test_battery_state_texts():
    stages = load("system").points["battery_state"].stages
    assert stages["map"]["values"] == {0: "idle", 1: "charging", 2: "discharging"}


@pytest.mark.parametrize("key", PROFILES)
def test_never_writes_and_is_field_tested(key):
    profile = load(key)
    assert profile.verification == "field_tested"
    assert profile.write_points() == {}


@pytest.mark.parametrize("key", PROFILES)
@pytest.mark.parametrize("language", ["de", "en"])
def test_every_entity_and_profile_has_a_text(key, language):
    profile, words = load(key), texts(language)
    for name in profile.entity_points():
        assert profile.points[name].entity.name in words
        for code in profile.points[name].stages.get("map", {}).get("values", {}).values():
            assert f"value.{code}" in words
    assert {f"profile.{key}.name", f"profile.{key}.hint", f"profile.{key}.group"} <= set(words)
    assert {"name", "description", "setup.gx"} <= set(words)


def outcome(key, point, *words):
    profile = load(key)
    return evaluate_group(profile, profile.variants["modbus"], {point: words}, last_valid={})[point]


def test_pv_power_is_the_32_bit_register():
    # 789 (u16 / 10) ends at 6553.5 W; a large charger reaches more
    result = outcome("solarcharger", "pv_power", 0, 11500)
    assert result.quality is Quality.VALID and result.value == Decimal(11500)


@pytest.mark.parametrize("key,point", [("system", "battery_time_to_go"), ("battery", "time_to_go")])
def test_time_to_go_is_in_hours_and_none_while_charging(key, point):
    assert outcome(key, point, 0).quality is not Quality.VALID  # 0 = charging, says the list
    result = outcome(key, point, 90)  # 9000 s
    assert result.quality is Quality.VALID and result.value == Decimal("2.5")
    assert texts("de")[load(key).points[point].entity.name].endswith("(h)")


def test_an_unknown_charge_state_is_invalid_not_wrong():
    assert outcome("solarcharger", "charge_state", 8).quality is not Quality.VALID


@pytest.mark.parametrize(
    "key,point,raw,value",
    [("system", "grid_l1", 65036, -500), ("system", "battery_power", 65036, -500)],
)
def test_export_and_discharge_keep_their_sign(key, point, raw, value):
    result = outcome(key, point, raw)
    assert result.quality is Quality.VALID and result.value == Decimal(value)


@pytest.mark.parametrize(
    ("key", "shown"),
    [
        ("system", ("pv_dc_power", "battery_power", "battery_soc", "grid_l1", "consumption_l1")),
        ("solarcharger", ("pv_power", "charge_state", "yield_today")),
        ("battery", ("soc", "current", "voltage")),
    ],
)
def test_the_device_list_shows_the_main_values_of_each_service(key, shown):
    from confluxius.integrations.victron.plugin import Victron

    entities = [point.entity for point in load(key).points.values() if point.entity is not None]
    assert Victron().display_defaults(entities) == shown
