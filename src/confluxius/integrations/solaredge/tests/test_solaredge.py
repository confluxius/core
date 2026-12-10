"""SolarEdge inverters (SunSpec): addresses, scale factors, the meter and the roles."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from solaredge_helpers import evaluate, f32, profile, report, roles, u16, u32, u64

from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.modbus.reading import ModbusReader
from confluxius.integrations.solaredge.plugin import SolarEdge
from confluxius.plugin_api.vocabulary import Quality

PROFILES = ("se_without_battery", "se_with_battery")
ENERGY = {"se_without_battery": "pv_energy_total", "se_with_battery": "output_energy_total"}


def s16(value):
    return u16(value & 0xFFFF)


def requests(name):
    loaded = profile(name)
    variant = loaded.variants["modbus"]
    wanted = point_addresses(loaded, variant, sorted(variant.points))
    return ModbusReader().plan(wanted, reader_options(variant))


@pytest.mark.parametrize("name", PROFILES)
def test_the_register_numbers_are_the_addresses_on_the_wire(name):
    points = profile(name).variants["modbus"].points
    wire = {p: points[p]["address"] for p in ("model_id", "ac_power", "grid_power")}
    assert wire == {"model_id": 40020, "ac_power": 40083, "grid_power": 40206}
    assert {point["table"] for point in points.values()} == {"holding"}


@pytest.mark.parametrize("name", PROFILES)
def test_the_meter_is_asked_for_apart_from_the_inverter(name):
    """An inverter without a meter refuses the request; the inverter values must still come."""
    found = sorted((r.data["start"], r.data["count"]) for r in requests(name))
    battery = [(0xE16C, 28)] if name == "se_with_battery" else []
    assert found == [(40020, 88), (40155, 8), (40188, 55), *battery]


@pytest.mark.parametrize("name", PROFILES)
def test_a_value_and_its_scale_factor_come_in_one_request(name):
    """The inverter may change a factor from one request to the next."""
    loaded = profile(name)
    together = [set(r.points) for r in requests(name)]
    pairs = [
        (point, stages["combine"]["with"])
        for point, found in loaded.points.items()
        if "combine" in (stages := found.stages)
    ]
    assert len(pairs) == 7
    for value, factor in pairs:
        assert any({value, factor} <= points for points in together), (value, factor)


def plant(name):
    return {
        "ac_power": s16(5120),
        "ac_power_sf": s16(0),
        ENERGY[name]: u32(1234567, "abcd"),
        "output_energy_sf": s16(1),
        "dc_power": s16(532),
        "dc_power_sf": s16(1),
        "temperature": s16(4250),
        "temperature_sf": s16(-2),
        "status": u16(4),
        "meter_model": u16(203),
        "grid_power": s16(150),
        "meter_power_raw": s16(150),
        "meter_power_sf": s16(1),
        "grid_export_energy": u32(23456, "abcd"),
        "meter_export_raw": u32(23456, "abcd"),
        "grid_import_energy": u32(65432, "abcd"),
        "meter_import_raw": u32(65432, "abcd"),
        "meter_energy_sf": s16(2),
    }


@pytest.mark.parametrize("name", PROFILES)
def test_the_scale_factors_are_applied(name):
    found = evaluate(name, plant(name))
    shown = (
        "ac_power",
        ENERGY[name],
        "dc_power",
        "temperature",
        "status",
        "grid_power",
        "grid_export_energy",
        "grid_import_energy",
    )
    assert {point: found[point] for point in shown} == {
        "ac_power": (Quality.VALID, Decimal(5120)),
        ENERGY[name]: (Quality.VALID, Decimal("12345.67")),
        "dc_power": (Quality.VALID, Decimal(5320)),
        "temperature": (Quality.VALID, Decimal("42.5")),
        "status": (Quality.VALID, "producing"),
        # the meter counts feeding in as positive, the platform counts drawing as positive
        "grid_power": (Quality.VALID, Decimal(-1500)),
        "grid_export_energy": (Quality.VALID, Decimal("2345.6")),
        "grid_import_energy": (Quality.VALID, Decimal("6543.2")),
    }


@pytest.mark.parametrize("did", [0, 1, 160, 0xFFFF])
def test_without_a_meter_block_there_are_no_grid_values(did):
    """Large systems keep something else at these addresses."""
    found = evaluate("se_with_battery", plant("se_with_battery") | {"meter_model": u16(did)})
    for point in ("grid_power", "grid_export_energy", "grid_import_energy"):
        assert found[point] == (Quality.IMPLAUSIBLE, None)


@pytest.mark.parametrize(
    ("point", "words"),
    [
        ("ac_power", s16(-32768)),
        ("pv_energy_total", u32(0, "abcd")),
        ("grid_power", s16(-32768)),
        ("grid_import_energy", u32(0, "abcd")),
    ],
)
def test_what_the_device_does_not_have_is_unavailable(point, words):
    raws = plant("se_without_battery") | {point: words}
    assert evaluate("se_without_battery", raws)[point] == (Quality.UNAVAILABLE, None)


@pytest.mark.parametrize("name", PROFILES)
@pytest.mark.parametrize("model", ["SE5000", "SE5000H-RW000BNN4", "SE10K-RWB48BNN4", "SE3680H"])
def test_a_house_inverter_fits(name, model):
    assert "model_mismatch" not in report(name, model).checks


@pytest.mark.parametrize("model", ["SE100K", "SE50K-RW00IBNM4", "SUN2000-10KTL-M1"])
def test_a_large_system_or_another_device_is_pointed_out(model):
    assert "model_mismatch" in report("se_without_battery", model).checks


def test_the_roles():
    grid = {
        "grid_power": "grid_power",
        "grid_import_energy": "grid_import",
        "grid_export_energy": "grid_export",
    }
    assert roles(profile("se_without_battery")) == grid | {
        "ac_power": "pv_production",  # measured where the energy counter is
        "pv_energy_total": "pv_production",
    }
    # with a battery on the DC side the PV power is calculated; the inverter's energy counter
    # holds what came out of the battery too and has no role
    assert roles(profile("se_with_battery")) == grid | {
        "pv_power": "pv_production",
        "battery_power": "battery_power",
        "battery_charge_energy": "battery_charge",
        "battery_discharge_energy": "battery_discharge",
    }


def test_the_network_port_is_that_of_solaredge():
    modes = SolarEdge.wizard.attachment.tcp_modes
    assert {mode.key: mode.default_port for mode in modes}["modbus_tcp"] == 1502


def battery_plant(dc=532, power=1500.0):
    return plant("se_with_battery") | {
        "dc_power": s16(dc),
        "pv_power": s16(dc),
        "battery_power": f32(power, "cdab"),
        "battery_soc": f32(64.5, "cdab"),
        "battery_temperature": f32(23.5, "cdab"),
        "battery_status": u32(3, "cdab"),
        "battery_charge_energy": u64(1_234_500)[::-1],
        "battery_discharge_energy": u64(1_100_000)[::-1],
    }


def test_the_battery_values_have_the_low_word_first():
    found = evaluate("se_with_battery", battery_plant())
    shown = ("battery_power", "battery_soc", "battery_temperature", "battery_status")
    shown += ("battery_charge_energy", "battery_discharge_energy")
    assert {point: found[point] for point in shown} == {
        "battery_power": (Quality.VALID, Decimal(1500)),  # positive = charging
        "battery_soc": (Quality.VALID, Decimal("64.5")),
        "battery_temperature": (Quality.VALID, Decimal("23.5")),
        "battery_status": (Quality.VALID, "charging"),
        "battery_charge_energy": (Quality.VALID, Decimal("1234.5")),
        "battery_discharge_energy": (Quality.VALID, Decimal(1100)),
    }


@pytest.mark.parametrize(
    ("dc", "battery", "panels"),
    [(532, 1500.0, 6820), (532, -1500.0, 3820), (150, -1500.0, 0), (148, -1500.0, 0)],
)
def test_the_pv_power_is_the_dc_side_plus_what_goes_into_the_battery(dc, battery, panels):
    found = evaluate("se_with_battery", battery_plant(dc, battery))
    assert found["pv_power"] == (Quality.VALID, Decimal(panels))


@pytest.mark.parametrize("words", [(0x0000, 0xFFC0), (0xFFFF, 0xFF7F), (0xFFFF, 0xFFFF)])
def test_a_missing_battery_gives_neither_battery_nor_pv_power(words):
    found = evaluate("se_with_battery", battery_plant() | {"battery_power": words})
    assert found["battery_power"][1] is None
    assert found["pv_power"] == (Quality.IMPLAUSIBLE, None)


@pytest.mark.parametrize("code", [6, 7])
def test_both_codes_for_an_idle_battery(code):
    """The technical note names 7, a widely used library 6."""
    found = evaluate("se_with_battery", battery_plant() | {"battery_status": u32(code, "cdab")})
    assert found["battery_status"] == (Quality.VALID, "idle")


@pytest.mark.parametrize("language", ["de", "en"])
def test_both_profiles_have_their_own_name_and_hint_in_each_language(language):
    folder = Path(__file__).resolve().parents[1]
    texts = json.loads((folder / "locales" / f"{language}.json").read_text(encoding="utf-8"))
    names = {texts[f"profile.{key}.name"] for key in ("se_with_battery", "se_without_battery")}
    assert len(names) == 2
    assert all(texts[f"profile.{key}.hint"] for key in ("se_with_battery", "se_without_battery"))
    # the model is the default name of the device: no text of one language in it
    assert {profile(key).model for key in ("se_with_battery", "se_without_battery")} == {"SE"}
