"""The SUN2000 inverters: addresses, values, the direction of grid and battery, and the roles."""

from decimal import Decimal

import pytest
from huawei_helpers import evaluate, profile, report, roles, u16, u32, uncovered_registers

from confluxius.plugin_api.vocabulary import Quality

PROFILES = ("sun2000_map0", "sun2000_m1")


def s32(value):
    return u32(value & 0xFFFFFFFF, "abcd")


@pytest.mark.parametrize("name", PROFILES)
def test_the_register_numbers_are_the_addresses_on_the_wire(name):
    points = profile(name).variants["modbus"].points
    wire = {p: points[p]["address"] for p in ("model_id", "serial_id", "pv_power", "battery_soc")}
    assert wire == {"model_id": 30000, "serial_id": 30015, "pv_power": 32064, "battery_soc": 37760}
    assert {point["table"] for point in points.values()} == {"holding"}


@pytest.mark.parametrize("name", PROFILES)
def test_no_request_asks_for_a_register_without_a_point(name):
    assert uncovered_registers(profile(name)) == []


@pytest.mark.parametrize("name", PROFILES)
def test_values_of_a_plant(name):
    found = evaluate(
        name,
        {
            "pv_power": s32(5400),
            "pv_energy_total": s32(987650),
            "ac_power": s32(-250),
            "output_energy_total": s32(876500),
            "output_energy_today": s32(1530),
            "temperature": u16(425),
            "battery_power": s32(-800),
            "battery_soc": u16(645),
            "battery_status": u16(2),
            "battery_charge_energy": s32(120000),
            "battery_discharge_energy": s32(110000),
            "battery_temperature": u16(231),
            "grid_export_energy": s32(123450),
            "grid_import_energy": s32(765430),
        },
    )
    assert {
        point: value for point, (quality, value) in found.items() if quality is Quality.VALID
    } == {
        "pv_power": Decimal(5400),
        "pv_energy_total": Decimal("9876.5"),
        "ac_power": Decimal(-250),
        "output_energy_total": Decimal(8765),
        "output_energy_today": Decimal("15.3"),
        "temperature": Decimal("42.5"),
        "battery_power": Decimal(-800),  # negative = discharging, as the platform counts it
        "battery_soc": Decimal("64.5"),
        "battery_status": "running",
        "battery_charge_energy": Decimal(1200),
        "battery_discharge_energy": Decimal(1100),
        "battery_temperature": Decimal("23.1"),
        "grid_export_energy": Decimal("1234.5"),
        "grid_import_energy": Decimal("7654.3"),
    }


@pytest.mark.parametrize("name", PROFILES)
@pytest.mark.parametrize(("meter", "grid"), [(1200, -1200), (-3000, 3000), (0, 0)])
def test_the_grid_power_is_turned_round(name, meter, grid):
    """The meter counts feeding in as positive, the platform counts drawing as positive."""
    assert evaluate(name, {"grid_power": s32(meter)})["grid_power"] == (
        Quality.VALID,
        Decimal(grid),
    )


@pytest.mark.parametrize(
    ("point", "words"),
    [
        ("grid_power", s32(0x7FFFFFFF)),
        ("battery_soc", u16(0xFFFF)),
        ("battery_power", s32(0x7FFFFFFF)),
        ("temperature", u16(0x7FFF)),
    ],
)
def test_what_the_device_does_not_have_is_unavailable(point, words):
    assert evaluate("sun2000_m1", {point: words})[point] == (Quality.UNAVAILABLE, None)


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("sun2000_map0", "SUN2000-10K-MAP0"),
        ("sun2000_map0", "SUN5000-12K-MAP0"),
        ("sun2000_map0", "SUN2000_8K_MAP0_ZH"),
        ("sun2000_m1", "SUN2000-10KTL-M1"),
        ("sun2000_m1", "SUN2000-6KTL-M0"),
        ("sun2000_m1", "SUN2000-5KTL-L0"),
    ],
)
def test_a_listed_model_fits_its_profile(name, model):
    assert "model_mismatch" not in report(name, model).checks


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("sun2000_map0", "SUN2000-10KTL-M1"),
        ("sun2000_m1", "SUN2000-10K-MAP0"),
        ("sun2000_m1", "SUN2000-5KTL-L1"),  # in neither document
        ("sun2000_m1", "SUN2000-100KTL-M1X"),
        ("sun2000_m1", "SUN2000-100KTL-M1"),  # a commercial plant
        ("sun2000_m1", "SUN2000-110KTL-M0"),
        ("sun2000_m1", "SUN2000-20KTL-M0"),
    ],
)
def test_another_model_is_pointed_out(name, model):
    assert "model_mismatch" in report(name, model).checks


@pytest.mark.parametrize("name", PROFILES)
def test_the_roles(name):
    assert roles(profile(name)) == {
        "pv_power": "pv_production",
        "pv_energy_total": "pv_production",
        "battery_power": "battery_power",
        "battery_charge_energy": "battery_charge",
        "battery_discharge_energy": "battery_discharge",
        "grid_power": "grid_power",
        "grid_import_energy": "grid_import",
        "grid_export_energy": "grid_export",
    }


@pytest.mark.parametrize("name", PROFILES)
def test_a_battery_status_of_ffff_is_no_value_and_no_old_state_stays(name):
    """0xFFFF is "no value": unavailable, not an unmapped number that keeps the last state."""
    assert evaluate(name, {"battery_status": u16(0xFFFF)})["battery_status"] == (
        Quality.UNAVAILABLE,
        None,
    )
