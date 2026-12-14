"""The profile of the Growatt SPF off-grid inverters: what it reads, how, and for whom."""

from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PROFILE = BUILTIN_ROOT / "growatt" / "profiles" / "spf.yaml"
SELECTION = Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection" / "spf.yaml"


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_loads_unverified_without_write_points(profile):
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    assert (profile.manufacturer, profile.model) == ("Growatt", "SPF/SPE Off-Grid")


def test_the_core_set_has_about_30_entities_of_known_classes(profile):
    names = profile.entity_points()
    assert 24 <= len(names) <= 36
    for name in names:
        entity = profile.points[name].entity
        assert default_catalog().measurement_classes.get(entity.measurement_class) is not None


def test_the_registers_are_the_ones_of_the_table(profile):
    variant = profile.variants["modbus"]
    expected = {
        "inverter_status": 0,
        "pv1_voltage": 1,
        "pv2_voltage": 2,
        "pv1_power": 3,
        "pv2_power": 5,
        "output_power": 9,
        "ac_charge_power": 13,
        "battery_voltage": 17,
        "battery_soc": 18,
        "grid_voltage": 20,
        "grid_frequency": 21,
        "output_voltage": 22,
        "output_frequency": 23,
        "inverter_temperature": 25,
        "load_percent": 27,
        "output_current": 34,
        "battery_net_power": 77,
    }
    for name, address in expected.items():
        assert variant.points[name] == {"address": address, "table": "input"}, name


def test_the_battery_power_is_a_signed_32_bit_value_and_the_pairs_are_big_endian(profile):
    assert profile.points["battery_net_power"].stages["decode"]["type"] == "s32"
    assert profile.points["output_power"].stages["decode"]["type"] == "u32"
    assert dict(profile.defaults) == {"byte_order": "big", "word_order": "big"}


def test_the_pv_production_sits_on_the_sums_of_the_strings_and_not_on_a_string(profile):
    """The balance takes one entity per role and device: the role belongs on the sum."""
    roles = {name: profile.points[name].entity.role for name in profile.entity_points()}
    assert roles["pv_power"] == "pv_production"
    assert roles["pv_energy_total"] == "pv_production"
    for name in ("pv1_power", "pv2_power", "pv1_energy_total", "pv2_energy_total"):
        assert roles[name] in (None, "none"), name
    assert "pv1_power + pv2_power" in profile.points["pv_power"].stages["formula"]["expr"]
    assert (
        "pv1_energy_total + pv2_energy_total"
        in profile.points["pv_energy_total"].stages["formula"]["expr"]
    )
    assert roles["battery_discharge_power"] == "battery_discharge"
    assert roles["battery_discharge_energy_total"] == "battery_discharge"
    assert roles["output_power"] in (None, "none")


def test_the_status_names_every_state_of_the_table(profile):
    values = profile.points["inverter_status"].stages["map"]["values"]
    assert set(values) == {0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}
    assert values[3] == "fault"
    assert 1 not in values  # "no use" in the table


def test_values_come_from_input_registers_and_the_identity_from_holding(profile):
    variant = profile.variants["modbus"]
    tables = {name: variant.points[name]["table"] for name in variant.points}
    assert {tables[name] for name in profile.entity_points()} == {"input"}
    assert {name for name, table in tables.items() if table == "holding"} == {
        "dtc",
        "firmware_text",
        "serial_text",
    }


def test_every_read_stays_in_one_window_of_45_registers(profile):
    """The document: at most 45 words per read, and a read lies within one multiple of 45."""
    variant = profile.variants["modbus"]
    for names in (list(variant.points), list(profile.entity_points())):
        requests = ModbusReader().plan(
            point_addresses(profile, variant, names), reader_options(variant)
        )
        assert requests
        for request in requests:
            first, count = request.data["start"], request.data["count"]
            assert count <= 45, request.data
            assert first // 45 == (first + count - 1) // 45, request.data


def test_the_registers_are_in_one_block_and_far_from_30000(profile):
    variant = profile.variants["modbus"]
    ends = []
    for point, address in variant.points.items():
        width = 2 if profile.points[point].stages["decode"]["type"] in ("u32", "s32") else 1
        ends.append(address["address"] + width)
    assert max(ends) <= 125
    assert max(address["address"] for address in variant.points.values()) < 1000  # never 30000 on


def test_the_variant_asks_for_the_pause_and_one_block(profile):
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
        ("3400", True),
        ("3401", True),
        ("3403", True),
        ("20105", True),
        ("64541", True),
        ("3404", False),
        ("64540", False),
        ("3501", False),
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
