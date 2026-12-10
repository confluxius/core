"""The SH hybrid inverters: addresses, values, the direction of the battery and the roles."""

from decimal import Decimal

import pytest
from sungrow_helpers import evaluate, profile, report, roles, u16, u32, uncovered_registers

from confluxius.plugin_api.vocabulary import Quality

NAME = "sh_hybrid"
CHARGING, DISCHARGING = 0b010, 0b100


def u32le(value):
    """Sungrow sends the low word first."""
    return u32(value & 0xFFFFFFFF, "cdab")


def battery(raw, flow):
    return {"battery_raw": u32le(raw), "battery_power": u32le(raw), "power_flow": u16(flow)}


def test_the_registers_are_read_one_below_their_number():
    """The address on the wire is one below the documented register number."""
    points = profile(NAME).variants["modbus"].points
    wire = {name: points[name]["address"] for name in ("model_name", "serial_id", "battery_soc")}
    assert wire == {"model_name": 4999, "serial_id": 4989, "battery_soc": 13022}
    assert {point["table"] for point in points.values()} == {"input"}


def test_no_request_asks_for_a_register_without_a_point():
    assert uncovered_registers(profile(NAME)) == []


def test_the_low_word_comes_first():
    """A 32 bit counter in two registers: the second one counts the 65536s."""
    found = evaluate(NAME, {"output_energy_total": (0x2BF6, 0x000B)})
    assert found["output_energy_total"] == (Quality.VALID, Decimal(73215))


def test_values_of_a_plant():
    found = evaluate(
        NAME,
        {
            "pv_power": u32le(5400),
            "pv_energy_total": u32le(98765),
            "pv_energy_today": u16(153),
            "ac_power": u32le(-250),
            "output_energy_total": u32le(87650),
            "battery_charge_energy": u32le(12000),
            "battery_discharge_energy": u32le(11000),
            "battery_soc": u16(645),
            "battery_soh": u16(990),
            "battery_temperature": u16(231),
            "grid_power": u32le(-1200),
            "grid_import_energy": u32le(76543),
            "grid_export_energy": u32le(12345),
            "house_consumption": u32le(640),
            "status": u16(0x0040),
            "temperature": u16(425),
        },
    )
    assert {
        name: value for name, (quality, value) in found.items() if quality is Quality.VALID
    } == {
        "pv_power": Decimal(5400),
        "pv_energy_total": Decimal("9876.5"),
        "pv_energy_today": Decimal("15.3"),
        "ac_power": Decimal(-250),
        "output_energy_total": Decimal(8765),
        "battery_charge_energy": Decimal(1200),
        "battery_discharge_energy": Decimal(1100),
        "battery_soc": Decimal("64.5"),
        "battery_soh": Decimal(99),
        "battery_temperature": Decimal("23.1"),
        "grid_power": Decimal(-1200),
        "grid_import_energy": Decimal("7654.3"),
        "grid_export_energy": Decimal("1234.5"),
        "house_consumption": Decimal(640),
        "status": "feed_in",
        "temperature": Decimal("42.5"),
    }


@pytest.mark.parametrize("raw", [800, -800])
def test_the_direction_of_the_battery_comes_from_the_power_flow(raw):
    """The protocol names no sign for the battery power: only its size is taken from it."""
    for flow in range(256):
        charging, discharging = bool(flow & CHARGING), bool(flow & DISCHARGING)
        expected = 800 if charging and not discharging else -800
        if charging == discharging:
            expected = 0
        found = evaluate(NAME, battery(raw, flow))
        assert found["battery_power"] == (Quality.VALID, Decimal(expected)), flow


@pytest.mark.parametrize(
    ("point", "words"),
    [
        ("pv_power", u32le(0xFFFFFFFF)),
        ("grid_power", u32le(0x7FFFFFFF)),
        ("battery_soc", u16(0xFFFF)),
        ("temperature", u16(0x7FFF)),
        ("status", u16(0xFFFF)),  # no unmapped number that keeps the last state
    ],
)
def test_what_the_device_does_not_have_is_unavailable(point, words):
    assert evaluate(NAME, {point: words})[point] == (Quality.UNAVAILABLE, None)


@pytest.mark.parametrize(("state", "word"), [(0x1400, "standby"), (0x0008, "standby"),
                                            (0x5500, "fault"), (0x0100, "fault")])  # fmt: skip
def test_both_numbers_of_a_state_give_the_same_word(state, word):
    assert evaluate(NAME, {"status": u16(state)})["status"] == (Quality.VALID, word)


@pytest.mark.parametrize(
    ("code", "model"), [(0x0E03, "SH10RT"), (0x0D17, "SH3.0RS"), (0x0E28, "SH25T")]
)
def test_the_type_code_names_the_model(code, model):
    assert evaluate(NAME, {"model_name": u16(code)})["model_name"] == (Quality.VALID, model)


@pytest.mark.parametrize("model", ["SH10RT", "SH3.0RS", "SH8.0RT-V112", "SH25T", "SH10RL",
                                   "SH30TA", "SH5SA"])  # fmt: skip
def test_the_house_models_fit_the_profile(model):
    assert "model_mismatch" not in report(NAME, model).checks


@pytest.mark.parametrize("model", ["SH50CX", "SH125CX", "MG10RL", "MG25TL"])
def test_other_series_do_not_fit_the_profile(model):
    assert "model_mismatch" in report(NAME, model).checks


def test_the_roles():
    assert roles(profile(NAME)) == {
        "pv_power": "pv_production",
        "pv_energy_total": "pv_production",
        "battery_power": "battery_power",
        "battery_charge_energy": "battery_charge",
        "battery_discharge_energy": "battery_discharge",
        "grid_power": "grid_power",
        "grid_import_energy": "grid_import",
        "grid_export_energy": "grid_export",
        "house_consumption": "house_consumption",
    }
