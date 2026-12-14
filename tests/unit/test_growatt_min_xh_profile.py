"""The profile of the Growatt MIN TL-XH hybrid inverters: what it reads, in how many blocks, for whom."""

from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PROFILE = BUILTIN_ROOT / "growatt" / "profiles" / "min_tl_xh.yaml"
SELECTION = (
    Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection" / "min_tl_xh.yaml"
)


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_loads_unverified_without_write_points(profile):
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    assert (profile.manufacturer, profile.model) == ("Growatt", "MIN TL-XH")


def test_the_core_set_has_about_30_entities_of_known_classes(profile):
    names = profile.entity_points()
    assert 25 <= len(names) <= 36
    for name in names:
        entity = profile.points[name].entity
        assert default_catalog().measurement_classes.get(entity.measurement_class) is not None


def test_no_dead_values_of_a_third_string(profile):
    assert not {name for name in profile.entity_points() if name.startswith("pv3_")}


def test_the_battery_the_grid_and_the_load_are_there_with_their_roles(profile):
    roles = {name: profile.points[name].entity.role for name in profile.entity_points()}
    assert roles["battery_charge_power"] == "battery_charge"
    assert roles["battery_discharge_power"] == "battery_discharge"
    assert roles["battery_charge_energy"] == "battery_charge"
    assert roles["battery_discharge_energy"] == "battery_discharge"
    assert roles["grid_import_power"] == "grid_import"
    assert roles["grid_export_power"] == "grid_export"
    assert roles["load_power"] == "house_consumption"
    assert profile.points["battery_soc"].entity.measurement_class == "battery_level"


def test_the_pv_production_is_the_dc_side_not_the_ac_output(profile):
    """On a hybrid the AC output holds the battery's share too; the role would count it twice."""
    roles = {name: profile.points[name].entity.role for name in profile.entity_points()}
    assert roles["pv_power"] == "pv_production"
    assert roles["pv_energy_total"] == "pv_production"
    assert roles["ac_power"] in (None, "none")


def test_values_come_from_input_registers_and_the_identity_from_holding(profile):
    variant = profile.variants["modbus"]
    tables = {name: variant.points[name]["table"] for name in variant.points}
    assert {tables[name] for name in profile.entity_points()} == {"input"}
    assert {name for name, table in tables.items() if table == "holding"} == {
        "dtc",
        "firmware_text",
        "serial_text",
    }


def test_the_variant_asks_for_the_pause_and_the_blocks(profile):
    variant = profile.variants["modbus"]
    assert dict(variant.options) == {"max_gap": 100}
    assert variant.setup.min_pause_seconds == 0.85
    assert dict(variant.setup.defaults) == {
        "baudrate": 9600,
        "bytesize": 8,
        "parity": "N",
        "stopbits": 1,
        "address": 1,
    }


def test_the_entity_registers_lie_in_3000_to_3190(profile):
    variant = profile.variants["modbus"]
    spans = []
    for name in profile.entity_points():
        address = variant.points[name]["address"]
        width = 2 if profile.points[name].stages["decode"]["type"] == "u32" else 1
        spans.append((address, address + width))
    assert min(start for start, _ in spans) == 3000
    assert max(end for _, end in spans) <= 3190


@pytest.mark.parametrize(
    "dtc,fits",
    [
        ("5100", True),
        ("5101", False),
        ("5200", False),
        ("5201", False),
        ("5400", False),
        ("5401", False),
    ],
)
def test_identify_accepts_the_dtc_of_the_family_only(profile, dtc, fits):
    identity = Identity(dtc, "1.2", None, (1, 2), True)
    assert ("model_mismatch" not in profile_checks(profile, identity)) is fits


def test_the_serial_number_is_part_of_the_identity(profile):
    assert profile.identify.serial_point == "serial_text"


def test_the_state_is_the_low_byte_of_the_status_register(profile):
    stages = profile.points["inverter_status"].stages
    assert "status_raw" in stages["formula"]["expr"]
    assert stages["map"]["values"][1] == "on_grid"


def test_the_profile_is_what_the_selection_builds_it_from(profile):
    selection = yaml.safe_load(SELECTION.read_text(encoding="utf-8"))
    variant = profile.variants["modbus"]
    for item in selection["points"]:
        point = profile.points[item["name"]]
        assert variant.points[item["name"]] == {"address": item["register"], "table": "input"}
        assert point.entity.measurement_class == item["entity"]["class"]
        assert point.entity.unit == item["entity"].get("unit")
    assert {item["name"] for item in selection["points"]} == profile.entity_points()
