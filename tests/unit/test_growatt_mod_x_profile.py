"""The profile of the Growatt MOD TL3-X three-phase inverters without a battery."""

from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PROFILE = BUILTIN_ROOT / "growatt" / "profiles" / "mod_tl3_x.yaml"
SELECTION = (
    Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection" / "mod_tl3_x.yaml"
)


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_loads_unverified_without_write_points(profile):
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    assert (profile.manufacturer, profile.model) == ("Growatt", "MOD TL3-X")


def test_the_core_set_has_about_25_entities_of_known_classes(profile):
    names = profile.entity_points()
    assert 20 <= len(names) <= 32
    for name in names:
        entity = profile.points[name].entity
        assert default_catalog().measurement_classes.get(entity.measurement_class) is not None


def test_there_is_no_battery_no_grid_and_no_load(profile):
    names = profile.entity_points()
    assert not {name for name in names if name.startswith(("battery_", "grid_"))}
    assert "load_power" not in names


def test_every_phase_has_a_voltage_and_a_current_at_its_register(profile):
    variant = profile.variants["modbus"]
    expected = {
        "ac_voltage_l1": 3026,
        "ac_current_l1": 3027,
        "ac_voltage_l2": 3030,
        "ac_current_l2": 3031,
        "ac_voltage_l3": 3034,
        "ac_current_l3": 3035,
    }
    for name, address in expected.items():
        assert variant.points[name] == {"address": address, "table": "input"}


def test_the_pv_production_is_the_ac_power_of_a_device_without_a_battery(profile):
    roles = {name: profile.points[name].entity.role for name in profile.entity_points()}
    assert roles["ac_power"] == "pv_production"
    assert roles["pv_power"] in (None, "none")
    assert roles["pv_energy_total"] in (None, "none")


def test_values_come_from_input_registers_and_the_identity_from_holding(profile):
    variant = profile.variants["modbus"]
    tables = {name: variant.points[name]["table"] for name in variant.points}
    assert {tables[name] for name in profile.entity_points()} == {"input"}
    assert {name for name, table in tables.items() if table == "holding"} == {
        "dtc",
        "firmware_text",
        "serial_text",
    }


def test_the_core_set_is_one_input_request(profile):
    variant = profile.variants["modbus"]
    requests = ModbusReader().plan(
        point_addresses(profile, variant, list(profile.entity_points())), reader_options(variant)
    )
    inputs = [r.data for r in requests if r.data["table"] == "input"]
    assert len(inputs) == 1
    assert inputs[0]["start"] == 3000 and inputs[0]["count"] <= 125


def test_the_variant_asks_for_the_pause(profile):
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


@pytest.mark.parametrize(
    "dtc,fits",
    [
        ("5002", True),
        ("5001", False),
        ("5003", False),
        ("5400", False),
        ("5401", False),
        ("5100", False),
    ],
)
def test_identify_accepts_the_dtc_of_the_family_only(profile, dtc, fits):
    identity = Identity(dtc, "1.2", None, (1, 2), True)
    assert ("model_mismatch" not in profile_checks(profile, identity)) is fits


def test_the_serial_number_is_part_of_the_identity(profile):
    assert profile.identify.serial_point == "serial_text"


def test_the_profile_is_what_the_selection_builds_it_from(profile):
    selection = yaml.safe_load(SELECTION.read_text(encoding="utf-8"))
    variant = profile.variants["modbus"]
    for item in selection["points"]:
        point = profile.points[item["name"]]
        assert variant.points[item["name"]] == {"address": item["register"], "table": "input"}
        assert point.entity.measurement_class == item["entity"]["class"]
        assert point.entity.unit == item["entity"].get("unit")
    assert {item["name"] for item in selection["points"]} == profile.entity_points()
