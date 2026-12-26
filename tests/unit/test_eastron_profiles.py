"""The five profiles of the Eastron meters: the same quantity sits at the same register, only
documented identification, factory line settings, and nothing that writes."""

from dataclasses import replace

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

SINGLE_PHASE = ("sdm120", "sdm220", "sdm230", "sdm320c")
ALL = (*SINGLE_PHASE, "sdm630")
ADDRESSES = {
    "voltage": 0,
    "current": 6,
    "active_power": 12,
    "apparent_power": 18,
    "reactive_power": 24,
    "power_factor": 30,
    "frequency": 70,
    "energy_import": 72,
    "energy_export": 74,
    "energy_total": 342,
}
PHASES = (
    ("voltage", 0),
    ("current", 6),
    ("active_power", 12),
    ("apparent_power", 18),
    ("reactive_power", 24),
    ("power_factor", 30),
)
THREE_ADDRESSES = {
    **{f"{name}_l{n}": first + 2 * (n - 1) for name, first in PHASES for n in (1, 2, 3)},
    "current_sum": 48,
    "active_power": 52,
    "apparent_power": 56,
    "reactive_power": 60,
    "power_factor": 62,
    "frequency": 70,
    "energy_import": 72,
    "energy_export": 74,
    "voltage_l1_l2": 200,
    "voltage_l2_l3": 202,
    "voltage_l3_l1": 204,
    "current_neutral": 224,
    "energy_total": 342,
}
SINGLE_LIMITS = {
    "voltage": (0, 500),
    "current": (0, 120),
    "active_power": (-30000, 30000),
    "apparent_power": (-30000, 30000),
    "reactive_power": (-30000, 30000),
    "power_factor": (-1, 1),
    "frequency": (40, 70),
    "energy_import": (0, 99999999),
    "energy_export": (0, 99999999),
    "energy_total": (-99999999, 99999999),
}
THREE_LIMITS = {
    **{f"{name}_l{n}": SINGLE_LIMITS[name] for name, _ in PHASES for n in (1, 2, 3)},
    "current_sum": (0, 360),
    "active_power": (-90000, 90000),
    "apparent_power": (-90000, 90000),
    "reactive_power": (-90000, 90000),
    "power_factor": (-1, 1),
    "frequency": (40, 70),
    "energy_import": (0, 99999999),
    "energy_export": (0, 99999999),
    "voltage_l1_l2": (0, 600),
    "voltage_l2_l3": (0, 600),
    "voltage_l3_l1": (0, 600),
    "current_neutral": (0, 360),
    "energy_total": (-99999999, 99999999),
}


def load(key):
    path = BUILTIN_ROOT / "eastron" / "profiles" / f"{key}.yaml"
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    return profile


def addresses_of(profile):
    points = profile.variants["modbus"].points
    return {name: points[name]["address"] for name in profile.entity_points()}


@pytest.mark.parametrize("key", SINGLE_PHASE)
def test_the_single_phase_profiles_agree(key):
    profile, reference = load(key), load("sdm120")
    assert addresses_of(profile) == ADDRESSES
    for name in ADDRESSES:
        assert profile.points[name].entity == reference.points[name].entity
        assert profile.points[name].stages == reference.points[name].stages


def test_the_sdm630_registers():
    assert addresses_of(load("sdm630")) == THREE_ADDRESSES


@pytest.mark.parametrize("key", ALL)
def test_every_measurement_is_a_float_of_the_input_registers_read_without_gaps(key):
    profile = load(key)
    variant = profile.variants["modbus"]
    assert variant.options["max_gap"] == 0
    for name in profile.entity_points():
        assert variant.points[name]["table"] == "input"
        assert profile.points[name].stages["decode"]["type"] == "f32"


@pytest.mark.parametrize(
    "key,name,limits",
    [(key, name, limits) for key in SINGLE_PHASE for name, limits in SINGLE_LIMITS.items()]
    + [("sdm630", name, limits) for name, limits in THREE_LIMITS.items()],
)
def test_the_plausible_limits(key, name, limits):
    plausible = load(key).points[name].stages["plausible"]
    assert limits == (plausible["min"], plausible["max"])


@pytest.mark.parametrize("key", ALL)
def test_energy_behaviours(key):
    points = load(key).points
    assert points["energy_import"].entity.value_behavior == "total_increasing"
    assert points["energy_export"].entity.value_behavior == "total_increasing"
    assert points["energy_total"].entity.value_behavior == "measurement"


@pytest.mark.parametrize(
    "key,baud",
    [("sdm120", 2400), ("sdm220", 9600), ("sdm230", 2400), ("sdm320c", 9600), ("sdm630", 9600)],
)
def test_the_factory_line_settings(key, baud):
    defaults = load(key).variants["modbus"].setup.defaults
    assert (defaults["baudrate"], defaults["parity"], defaults["stopbits"]) == (baud, "N", 1)


@pytest.mark.parametrize("key", ALL)
def test_every_profile_reads_only_and_names_no_role(key):
    profile = load(key)
    # only the SDM630 has a report from a real meter
    tested = "field_tested" if key == "sdm630" else "unverified"
    assert profile.verification.value == tested
    assert profile.write_points() == {}
    assert all(profile.points[n].entity.role == "none" for n in profile.entity_points())


@pytest.mark.parametrize("key", ALL)
def test_active_power_can_be_the_grid_power(key):
    profile = load(key)
    names = [n for n in profile.entity_points() if n.startswith("active_power")]
    assert names
    for name in names:
        default_catalog().check(replace(profile.points[name].entity, role="grid_power"))


@pytest.mark.parametrize(
    "key,identified",
    [("sdm120", True), ("sdm320c", True), ("sdm630", True), ("sdm220", False), ("sdm230", False)],
)
def test_identification_only_where_documented(key, identified):
    identify = load(key).identify
    assert (identify is not None) is identified
    if identified and key != "sdm120":
        assert (identify.model_point, identify.serial_point) == (None, "serial_number")


@pytest.mark.parametrize("key", ["sdm120", "sdm220", "sdm230", "sdm320c", "sdm630"])
def test_the_power_factor_has_its_class(key):
    profile = load(key)
    found = {
        n: p.entity.measurement_class for n, p in profile.points.items() if "power_factor" in n
    }
    assert found
    assert set(found.values()) == {"power_factor"}
