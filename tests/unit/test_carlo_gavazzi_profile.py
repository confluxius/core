"""The profile of the Carlo Gavazzi EM24 Ethernet (E1): the registers of the document "EM24_E1
Communication Protocol" (V0 R1.3), the 32-bit integers with the low word first, the scale of each
value, and the identification code that only a request of one register returns."""

import json
import re

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

PLUGIN = BUILTIN_ROOT / "carlo_gavazzi"

# point -> (physical address, type, divisor)
REGISTERS = {
    "voltage_l1": (0, "s32", 10),
    "voltage_l2": (2, "s32", 10),
    "voltage_l3": (4, "s32", 10),
    "voltage_l1_l2": (6, "s32", 10),
    "voltage_l2_l3": (8, "s32", 10),
    "voltage_l3_l1": (10, "s32", 10),
    "current_l1": (12, "s32", 1000),
    "current_l2": (14, "s32", 1000),
    "current_l3": (16, "s32", 1000),
    "active_power_l1": (18, "s32", 10),
    "active_power_l2": (20, "s32", 10),
    "active_power_l3": (22, "s32", 10),
    "apparent_power_l1": (24, "s32", 10),
    "apparent_power_l2": (26, "s32", 10),
    "apparent_power_l3": (28, "s32", 10),
    "reactive_power_l1": (30, "s32", 10),
    "reactive_power_l2": (32, "s32", 10),
    "reactive_power_l3": (34, "s32", 10),
    "active_power": (40, "s32", 10),
    "apparent_power": (42, "s32", 10),
    "reactive_power": (44, "s32", 10),
    "power_factor_l1": (46, "s16", 1000),
    "power_factor_l2": (47, "s16", 1000),
    "power_factor_l3": (48, "s16", 1000),
    "power_factor": (49, "s16", 1000),
    "frequency": (51, "s16", 10),
    "energy_import": (52, "s32", 10),
    "energy_import_l1": (64, "s32", 10),
    "energy_import_l2": (66, "s32", 10),
    "energy_import_l3": (68, "s32", 10),
    "energy_export": (78, "s32", 10),
}
PHASE_POWER = (-10_000_000, 10_000_000)
TOTAL_POWER = (-30_000_000, 30_000_000)
LIMITS = {
    **{f"voltage_l{n}": (0, 500) for n in (1, 2, 3)},
    **{name: (0, 900) for name in ("voltage_l1_l2", "voltage_l2_l3", "voltage_l3_l1")},
    **{f"current_l{n}": (0, 10000) for n in (1, 2, 3)},
    **{
        f"{kind}_l{n}": PHASE_POWER
        for kind in ("active_power", "apparent_power", "reactive_power")
        for n in (1, 2, 3)
    },
    **{kind: TOTAL_POWER for kind in ("active_power", "apparent_power", "reactive_power")},
    **{
        name: (-1, 1)
        for name in ("power_factor_l1", "power_factor_l2", "power_factor_l3", "power_factor")
    },
    "frequency": (40, 70),
    **{name: (0, 214748364.7) for name in REGISTERS if name.startswith("energy_")},
}


def load():
    profile, problems = load_profile(
        PLUGIN / "profiles" / "em24_e1.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return profile


def texts(language):
    return json.loads((PLUGIN / "locales" / f"{language}.json").read_text(encoding="utf-8"))


def test_the_documented_registers_are_read_from_the_holding_table():
    profile = load()
    points = profile.variants["modbus"].points
    assert {name: points[name]["address"] for name in profile.entity_points()} == {
        name: address for name, (address, _, _) in REGISTERS.items()
    }
    assert all(points[name]["table"] == "holding" for name in profile.entity_points())


def test_the_model_code_is_read_alone_from_the_input_table():
    # register 11 holds the code only in a request of length 1; a longer one gives V L3-L1
    points = load().variants["modbus"].points
    assert points["model_code"] == {"address": 11, "table": "input"}
    assert [name for name, point in points.items() if point["table"] == "input"] == ["model_code"]


@pytest.mark.parametrize("name", REGISTERS)
def test_type_and_divisor(name):
    _, kind, divisor = REGISTERS[name]
    stages = load().points[name].stages
    assert stages["decode"]["type"] == kind
    assert stages["scale"]["divisor"] == divisor


@pytest.mark.parametrize("name", LIMITS)
def test_the_plausible_limits(name):
    plausible = load().points[name].stages["plausible"]
    low, high = LIMITS[name]
    assert plausible["min"] == low
    assert plausible["max"] == high


def test_the_32_bit_values_have_the_low_word_first():
    defaults = load().defaults
    assert (defaults["byte_order"], defaults["word_order"]) == ("big", "little")


def test_it_never_writes_and_is_field_tested():
    profile = load()
    assert profile.verification == "field_tested"
    assert all("write" not in point for point in profile.variants["modbus"].points.values())


def test_the_energy_counts_up_and_power_is_positive_on_import():
    points = load().points
    for name in REGISTERS:
        if name.startswith("energy_"):
            assert points[name].entity.value_behavior == "total_increasing"
        if name.startswith("active_power"):
            assert points[name].entity.sign_convention == "positive_import"


@pytest.mark.parametrize(
    "code,fits", [("1647", False), ("1648", True), ("1650", True), ("1653", True), ("1654", False)]
)
def test_the_model_pattern_takes_the_six_e1_codes(code, fits):
    pattern = load().identify.model_pattern
    assert (re.fullmatch(pattern, code) is not None) is fits


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_entity_and_the_profile_have_a_text(language):
    profile, words = load(), texts(language)
    for name in profile.entity_points():
        assert profile.points[name].entity.name in words
    assert {"name", "description", "profile.em24_e1.name", "profile.em24_e1.hint"} <= set(words)
