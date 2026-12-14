"""The profile of the Growatt MAX/MID/MAC TL3-X: what it reads, how it is read and who it fits."""

from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PROFILE = BUILTIN_ROOT / "growatt" / "profiles" / "tl3_x.yaml"
SELECTION = Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection" / "tl3_x.yaml"


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_loads_unverified_without_write_points(profile):
    assert profile.verification.value == "unverified"
    assert profile.write_points() == {}
    assert (profile.manufacturer, profile.model) == ("Growatt", "MAX/MID/MAC TL3-X")


def test_the_core_set_has_about_25_entities_of_known_classes(profile):
    names = profile.entity_points()
    assert 20 <= len(names) <= 32
    for name in names:
        entity = profile.points[name].entity
        assert default_catalog().measurement_classes.get(entity.measurement_class) is not None


def test_every_phase_has_a_voltage_and_a_current(profile):
    names = profile.entity_points()
    for phase in ("l1", "l2", "l3"):
        assert {f"ac_voltage_{phase}", f"ac_current_{phase}"} <= names


def test_values_come_from_input_registers_and_the_identity_from_holding(profile):
    variant = profile.variants["modbus"]
    tables = {name: variant.points[name]["table"] for name in variant.points}
    assert {tables[name] for name in profile.entity_points()} == {"input"}
    assert {name for name, table in tables.items() if table == "holding"} == {
        "dtc",
        "firmware_text",
        "serial_text",
    }


def test_the_variant_asks_for_one_block_and_the_pause(profile):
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


def test_the_core_set_lies_in_one_block_of_the_low_registers(profile):
    variant = profile.variants["modbus"]
    spans = []
    for name in profile.entity_points():
        address = variant.points[name]["address"]
        width = 2 if profile.points[name].stages["decode"]["type"] == "u32" else 1
        spans.append((address, address + width))
    assert min(first for first, _ in spans) == 0
    assert max(end for _, end in spans) <= 125  # the limit of one request


@pytest.mark.parametrize(
    "dtc,fits",
    [
        ("5000", True),
        ("5001", True),
        ("5003", True),
        ("5500", True),
        ("5502", True),
        ("5002", False),
        ("5200", False),
        ("5400", False),
        ("5503", False),
    ],
)
def test_identify_accepts_the_dtc_of_the_family_only(profile, dtc, fits):
    identity = Identity(dtc, "1.2", None, (1, 2), True)
    assert ("model_mismatch" not in profile_checks(profile, identity)) is fits


def test_the_pairs_are_32_bit_values_with_the_high_half_first(profile):
    for name in ("ac_power", "pv_power", "energy_today", "energy_total", "pv_energy_total"):
        assert profile.points[name].stages["decode"]["type"] == "u32"
    assert dict(profile.defaults) == {"byte_order": "big", "word_order": "big"}


def test_the_profile_is_what_the_selection_builds_it_from(profile):
    selection = yaml.safe_load(SELECTION.read_text(encoding="utf-8"))
    variant = profile.variants["modbus"]
    for item in selection["points"]:
        point = profile.points[item["name"]]
        assert variant.points[item["name"]] == {"address": item["register"], "table": "input"}
        assert point.entity.measurement_class == item["entity"]["class"]
        assert point.entity.unit == item["entity"].get("unit")
    assert {item["name"] for item in selection["points"]} == profile.entity_points()
