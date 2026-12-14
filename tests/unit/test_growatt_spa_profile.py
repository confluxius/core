"""The profile of the Growatt SPA storage inverters (AC coupled): what it reads and for whom."""

from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PROFILE = BUILTIN_ROOT / "growatt" / "profiles" / "spa.yaml"
SELECTION = Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection" / "spa.yaml"


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_loads_unverified_without_write_points(profile):
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    assert (profile.manufacturer, profile.model) == ("Growatt", "SPA")


def test_the_core_set_has_about_20_entities_of_known_classes(profile):
    names = profile.entity_points()
    assert 16 <= len(names) <= 26
    for name in names:
        entity = profile.points[name].entity
        assert default_catalog().measurement_classes.get(entity.measurement_class) is not None


def test_a_storage_inverter_has_no_pv_values(profile):
    names = profile.entity_points()
    assert not {name for name in names if name.startswith(("pv_", "pv1", "pv2", "pv3"))}
    roles = {profile.points[name].entity.role for name in names}
    assert "pv_production" not in roles


def test_the_battery_the_grid_and_the_load_are_there_with_their_roles(profile):
    roles = {name: profile.points[name].entity.role for name in profile.entity_points()}
    assert roles["battery_charge_power"] == "battery_charge"
    assert roles["battery_discharge_power"] == "battery_discharge"
    assert roles["grid_import_power"] == "grid_import"
    assert roles["grid_export_power"] == "grid_export"
    assert roles["load_power"] == "house_consumption"
    assert roles["ac_power"] in (None, "none")
    assert profile.points["battery_soc"].entity.measurement_class == "battery_level"


def test_the_ac_side_comes_from_the_2000_group(profile):
    variant = profile.variants["modbus"]
    expected = {
        "inverter_status": 2000,
        "ac_power": 2035,
        "ac_frequency": 2037,
        "ac_voltage": 2038,
        "ac_current": 2039,
        "ac_energy_today": 2053,
        "ac_energy_total": 2055,
        "inverter_temperature": 2093,
    }
    for name, address in expected.items():
        assert variant.points[name] == {"address": address, "table": "input"}


def test_the_energy_of_an_external_pv_inverter_is_there_without_a_role(profile):
    """A PV inverter next to the SPA that nobody else reads: its energy is reported by the SPA."""
    variant = profile.variants["modbus"]
    assert variant.points["extra_pv_energy_today"] == {"address": 2104, "table": "input"}
    assert variant.points["extra_pv_energy_total"] == {"address": 2106, "table": "input"}
    for name in ("extra_pv_energy_today", "extra_pv_energy_total"):
        assert profile.points[name].entity.role in (None, "none")  # it may be a device of its own
        assert profile.points[name].entity.unit == "kWh"


def test_values_come_from_input_registers_and_the_identity_from_holding(profile):
    variant = profile.variants["modbus"]
    tables = {name: variant.points[name]["table"] for name in variant.points}
    assert {tables[name] for name in profile.entity_points()} == {"input"}
    assert {name for name, table in tables.items() if table == "holding"} == {
        "dtc",
        "firmware_text",
        "serial_text",
    }


def test_the_entity_registers_fall_into_the_two_groups(profile):
    variant = profile.variants["modbus"]
    low, high = [], []
    for name in profile.entity_points():
        address = variant.points[name]["address"]
        width = 2 if profile.points[name].stages["decode"]["type"] == "u32" else 1
        (low if address < 1500 else high).append((address, address + width))
    assert min(start for start, _ in low) >= 1000
    assert max(end for _, end in low) - 1000 <= 125
    assert min(start for start, _ in high) >= 2000
    assert max(end for _, end in high) - 2000 <= 125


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
        ("3701", True),
        ("3715", True),
        ("3716", True),
        ("3735", True),
        ("3717", False),
        ("3725", False),
        ("3501", False),
        ("3601", False),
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
