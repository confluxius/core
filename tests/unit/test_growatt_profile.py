"""The profile of the Growatt MIC/MIN TL-X: what it reads, how it is read and who it fits."""

from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.integrations.growatt.plugin import Growatt
from confluxius.plugin_api.schema import validate
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PLUGIN = BUILTIN_ROOT / "growatt"
PROFILE = PLUGIN / "profiles" / "mic_min_tl_x.yaml"
SELECTION = (
    Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection" / "mic_min_tl_x.yaml"
)


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_is_field_tested_and_writes_only_the_power_limit(profile):
    assert profile.verification.value == "field_tested"
    assert set(profile.write_points()) == {"active_power_rate"}
    assert [name for name, point in profile.points.items() if point.write] == ["active_power_rate"]
    assert (profile.manufacturer, profile.model) == ("Growatt", "MIC/MIN TL-X")


def test_the_power_limit_is_holding_3_and_writable(profile):
    point = profile.points["active_power_rate"]
    assert point.entity.unit == "%"
    assert point.entity.measurement_class == "other"
    assert profile.variants["modbus"].points["active_power_rate"] == {
        "address": 3,
        "table": "holding",
    }
    write = profile.write_points()["active_power_rate"]
    assert (write.minimum, write.maximum, write.step) == (0, 100, 1)
    assert write.min_interval_seconds == 300
    assert point.write_spec.persistent is True


def test_the_core_set_has_about_25_entities_of_known_classes(profile):
    names = profile.entity_points()
    assert 20 <= len(names) <= 30
    catalog = default_catalog()
    for name in names:
        entity = profile.points[name].entity
        assert catalog.measurement_classes.get(entity.measurement_class) is not None


def test_input_registers_carry_the_values_and_holding_registers_the_identity_and_limit(profile):
    variant = profile.variants["modbus"]
    tables = {name: variant.points[name]["table"] for name in variant.points}
    measured = profile.entity_points() - {"active_power_rate"}
    assert {tables[name] for name in measured} == {"input"}
    assert {name for name, table in tables.items() if table == "holding"} == {
        "dtc",
        "firmware_text",
        "serial_text",
        "active_power_rate",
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


def test_the_core_set_lies_in_one_block_of_input_registers(profile):
    variant = profile.variants["modbus"]
    spans = []
    for name in profile.entity_points() - {"active_power_rate"}:
        address = variant.points[name]["address"]
        width = 2 if profile.points[name].stages["decode"]["type"] == "u32" else 1
        spans.append((address, address + width))
    assert min(first for first, _ in spans) == 3000
    assert max(end for _, end in spans) - 3000 <= 125  # the limit of one request


@pytest.mark.parametrize(
    "dtc,fits",
    [("5200", True), ("5201", True), ("5100", False), ("5400", False), ("52000", False)],
)
def test_identify_accepts_the_dtc_of_the_family_only(profile, dtc, fits):
    identity = Identity(dtc, "1.2", None, (1, 2), True)
    assert ("model_mismatch" not in profile_checks(profile, identity)) is fits


def test_the_pairs_are_32_bit_values_with_the_high_half_first(profile):
    for name in ("ac_power", "energy_total", "pv_power"):
        assert profile.points[name].stages["decode"]["type"] == "u32"
    assert dict(profile.defaults) == {"byte_order": "big", "word_order": "big"}


def test_the_profile_is_what_the_selection_builds_it_from(profile):
    selection = yaml.safe_load(SELECTION.read_text(encoding="utf-8"))
    variant = profile.variants["modbus"]
    for item in selection["points"]:
        point = profile.points[item["name"]]
        table = item.get("table", "input")
        assert variant.points[item["name"]] == {"address": item["register"], "table": table}
        assert point.entity.measurement_class == item["entity"]["class"]
        assert point.entity.unit == item["entity"].get("unit")
    assert {item["name"] for item in selection["points"]} == profile.entity_points()


@pytest.mark.parametrize(("seconds", "valid"), [(4, False), (5, True), (10, True)])
def test_the_interval_is_at_least_five_seconds(seconds, valid):
    _values, issues = validate(Growatt.settings_schema, {"interval_seconds": seconds})
    assert (issues == []) is valid
