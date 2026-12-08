"""The hybrid inverters ET and EH: values, the sign of the battery and the roles."""

from decimal import Decimal

import pytest
from goodwe_helpers import evaluate, profile, roles, u16, u32, u64, uncovered_registers

from confluxius.plugin_api.vocabulary import Quality

NAME = "hybrid_et_eh"


def s32(value):
    return u32(value & 0xFFFFFFFF, "abcd")


def pv(*powers):
    return {f"pv{i}_power": s32(power) for i, power in enumerate(powers, start=1)} | {
        "pv_power": s32(powers[0])
    }


def battery(raw, mode):
    return {"battery_raw": s32(raw), "battery_power": s32(raw), "battery_mode": u16(mode)}


def test_values_of_a_plant():
    found = evaluate(
        NAME,
        {
            **pv(2000, 1500, 0, 0),
            "pv_energy_total": s32(98765),
            "pv_energy_today": s32(153),
            "ac_power": s32(-250),
            "battery_charge_energy": s32(12000),
            "battery_discharge_energy": s32(11000),
            "battery_soc": u16(64),
            "grid_power": s32(-1200),
            "grid_export_energy": u64(1234567),
            "grid_import_energy": u64(7654321),
            "house_consumption": s32(640),
            "status": u16(1),
            "temperature": u16(381),
        },
    )
    assert found["pv_power"] == (Quality.VALID, Decimal(3500))
    assert found["pv_energy_total"] == (Quality.VALID, Decimal("9876.5"))
    assert found["pv_energy_today"] == (Quality.VALID, Decimal("15.3"))
    assert found["ac_power"] == (Quality.VALID, Decimal(-250))
    assert found["battery_charge_energy"] == (Quality.VALID, Decimal(1200))
    assert found["battery_discharge_energy"] == (Quality.VALID, Decimal(1100))
    assert found["battery_soc"] == (Quality.VALID, Decimal(64))
    assert found["grid_power"] == (Quality.VALID, Decimal(-1200))
    assert found["grid_export_energy"] == (Quality.VALID, Decimal("12345.67"))
    assert found["grid_import_energy"] == (Quality.VALID, Decimal("76543.21"))
    assert found["house_consumption"] == (Quality.VALID, Decimal(640))
    assert found["status"] == (Quality.VALID, "on_grid")
    assert found["temperature"] == (Quality.VALID, Decimal("38.1"))


def test_inputs_the_inverter_does_not_have_count_as_nothing():
    found = evaluate(NAME, pv(2000, 1500, 0xFFFFFFFF, 0xFFFFFFFF))
    assert found["pv_power"] == (Quality.VALID, Decimal(3500))


@pytest.mark.parametrize("raw", [800, -800])
@pytest.mark.parametrize(("mode", "sign"), [(3, 1), (2, -1), (1, 0), (0, 0)])
def test_only_the_mode_decides_the_sign_of_the_battery(raw, mode, sign):
    found = evaluate(NAME, battery(raw, mode))
    assert found["battery_power"] == (Quality.VALID, Decimal(sign * 800))


def test_an_unknown_mode_gives_no_battery_power():
    found = evaluate(NAME, battery(800, 7))
    assert found["battery_power"][0] is not Quality.VALID


def test_roles_are_those_of_the_design_and_grid_power_has_none():
    loaded = profile(NAME)
    assert roles(loaded) == {
        "pv_power": "pv_production",
        "pv_energy_total": "pv_production",
        "battery_power": "battery_power",
        "battery_charge_energy": "battery_charge",
        "battery_discharge_energy": "battery_discharge",
        "grid_export_energy": "grid_export",
        "grid_import_energy": "grid_import",
    }
    assert loaded.verification.value == "unverified"


def test_counters_of_all_ones_are_not_counted():
    found = evaluate(
        NAME,
        {
            "grid_export_energy": u64(2**64 - 1),
            "grid_import_energy": u64(2**64 - 1),
            "battery_charge_energy": s32(-1),
        },
    )
    for point in ("grid_export_energy", "grid_import_energy", "battery_charge_energy"):
        assert found[point][0] is not Quality.VALID, point


def test_requests_touch_only_named_registers():
    assert uncovered_registers(profile(NAME)) == []
