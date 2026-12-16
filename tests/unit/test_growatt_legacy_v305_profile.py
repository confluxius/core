"""The profile of older Growatt inverters (firmware "G.", protocol V3.05 of 2013)."""

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.identity import Identity, profile_checks
from confluxius.plugins.profiles import load_profile

PROFILE = BUILTIN_ROOT / "growatt" / "profiles" / "legacy_v305.yaml"


@pytest.fixture(scope="module")
def profile():
    loaded, problems = load_profile(PROFILE, default_catalog(), allow_unverified=True)
    assert problems == []
    return loaded


def test_the_profile_is_field_tested_and_writes_only_the_power_limit(profile):
    assert profile.verification.value == "field_tested"  # two devices of a user, 15.12.2026
    assert set(profile.write_points()) == {"active_power_rate"}
    assert profile.manufacturer == "Growatt"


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


def test_the_power_limit_is_not_read_with_the_dtc(profile):
    """A device of V3.05 may refuse holding 43; that must not cost the power limit."""
    pairs = [list(pair) for pair in profile.variants["modbus"].no_read_together]
    assert ["device_type_code", "active_power_rate"] in pairs


def test_the_registers_are_the_ones_of_the_v305_table(profile):
    """Table 4.2 of the protocol V3.05; the old application of a user reads the same."""
    variant = profile.variants["modbus"]
    expected = {
        "inverter_status": 0,
        "pv_power": 1,
        "pv1_voltage": 3,
        "pv1_current": 4,
        "pv1_power": 5,
        "pv2_voltage": 7,
        "pv2_current": 8,
        "pv2_power": 9,
        "ac_power": 11,
        "ac_frequency": 13,
        "ac_voltage": 14,
        "ac_current": 15,
        "energy_today": 26,
        "energy_total": 28,
        "inverter_temperature": 32,
        "fault_code": 40,
        "pv1_energy_today": 48,
        "pv1_energy_total": 50,
        "pv2_energy_today": 52,
        "pv2_energy_total": 54,
        "pv_energy_total": 56,
        "warning_code": 64,
    }
    expected_holding = {"device_type_code": 43, "active_power_rate": 3}
    assert set(profile.entity_points()) == set(expected) | set(expected_holding)
    for name, address in expected.items():
        assert variant.points[name] == {"address": address, "table": "input"}, name
    for name, address in expected_holding.items():
        assert variant.points[name] == {"address": address, "table": "holding"}, name


@pytest.mark.parametrize(
    ("name", "kind", "divisor"),
    [
        ("pv_power", "u32", 10),
        ("pv1_voltage", "u16", 10),
        ("pv1_current", "u16", 10),
        ("ac_power", "u32", 10),
        ("ac_frequency", "u16", 100),
        ("ac_voltage", "u16", 10),
        ("ac_current", "u16", 10),
        ("energy_today", "u32", 10),
        ("energy_total", "u32", 10),
        ("pv1_energy_today", "u32", 10),
        ("pv2_energy_total", "u32", 10),
        ("pv_energy_total", "u32", 10),
        ("inverter_temperature", "s16", 10),
    ],
)
def test_the_units_of_the_table(profile, name, kind, divisor):
    stages = profile.points[name].stages
    assert stages["decode"]["type"] == kind
    assert stages["scale"]["divisor"] == divisor


def test_the_production_sits_on_the_ac_power_and_the_energy_counts_up(profile):
    roles = {name: profile.points[name].entity.role for name in profile.entity_points()}
    assert roles["ac_power"] == "pv_production"
    assert [name for name, role in roles.items() if role not in (None, "none")] == ["ac_power"]
    assert profile.points["energy_total"].entity.value_behavior == "total_increasing"
    assert profile.points["energy_today"].entity.value_behavior == "total_resetting"
    for name in ("pv1_energy_total", "pv2_energy_total", "pv_energy_total"):
        assert profile.points[name].entity.value_behavior == "total_increasing", name
    for name in ("pv1_energy_today", "pv2_energy_today"):
        assert profile.points[name].entity.value_behavior == "total_resetting", name


def test_the_status_names_the_states_of_the_table(profile):
    values = profile.points["inverter_status"].stages["map"]["values"]
    assert dict(values) == {0: "standby", 1: "on_grid", 3: "fault"}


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


def test_the_device_type_code_is_read_apart_from_the_identity(profile):
    """V3.14 names the DTC in holding 43 (001xx to 010xx, e.g. 210: two trackers, one phase);
    V3.05 does not have it, so a device without it must not lose firmware and serial."""
    variant = profile.variants["modbus"]
    point = profile.points["device_type_code"]
    assert point.stages["decode"]["type"] == "u16"
    assert point.entity.measurement_class == "other"
    assert ("device_type_code", "firmware_text") in variant.no_read_together or (
        "firmware_text",
        "device_type_code",
    ) in variant.no_read_together
    requests = ModbusReader().plan(
        point_addresses(profile, variant, list(variant.points)), reader_options(variant)
    )
    holding = [
        r.data for r in requests if r.data["start"] <= 43 < r.data["start"] + r.data["count"]
    ]
    assert [(r["start"], r["count"]) for r in holding] == [(43, 1)]


def test_the_variant_waits_a_second_between_requests(profile):
    variant = profile.variants["modbus"]
    assert variant.setup.min_pause_seconds == 1.0  # at least 850 ms, 1 s suggested
    assert dict(variant.setup.defaults)["baudrate"] == 9600
    assert dict(variant.setup.defaults)["address"] == 1


def test_the_identity_comes_from_the_holding_registers_of_the_table(profile):
    variant = profile.variants["modbus"]
    assert variant.points["firmware_text"] == {"address": 9, "table": "holding", "length": 3}
    assert variant.points["serial_text"] == {"address": 23, "table": "holding", "length": 5}
    assert profile.identify.model_point == "firmware_text"


@pytest.mark.parametrize(
    ("firmware", "fits"),
    [("G.1.8", True), ("G.2.0", True), ("GH1.0", False), ("AL1.0", False), ("RA1.0", False)],
)
def test_only_a_firmware_of_the_g_line_fits(profile, firmware, fits):
    """Newer devices (protocol V1.39) name their firmware GH, AL, DH, RA or YA."""
    identity = Identity(firmware, firmware, None, (1, 8), True)
    assert ("model_mismatch" not in profile_checks(profile, identity)) is fits
