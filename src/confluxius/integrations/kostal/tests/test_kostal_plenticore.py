"""PIKO IQ and PLENTICORE: the two profiles, one per byte order of the device."""

from decimal import Decimal

import pytest
import yaml
from kostal_helpers import (
    PLUGIN,
    evaluate,
    f32,
    profile,
    report,
    roles,
    u16,
    u32,
    uncovered_registers,
)

from confluxius.plugin_api.vocabulary import Quality

BOTH = [("plenticore", "cdab"), ("plenticore_sunspec", "abcd")]
CDAB = "PLENTICORE/PIKO IQ (CDAB)"
ABCD = "PLENTICORE/PIKO IQ (ABCD)"
ROLES = {
    "pv_power": "pv_production",
    "pv_energy_total": "pv_production",
    "battery_power": "battery_power",
    "battery_charge_energy": "battery_charge",
    "battery_discharge_energy": "battery_discharge",
}


@pytest.mark.parametrize(("name", "order"), BOTH)
def test_values_of_a_plant(name, order):
    found = evaluate(
        name,
        {
            "pv_power": f32(5000.0, order),
            "home_from_battery_helper": f32(100.0, order),
            "home_from_grid": f32(200.0, order),
            "home_from_pv": f32(300.0, order),
            "house_consumption": f32(100.0, order),
            "battery_power": u16(0xFE0C),  # -500: the device charges
            "pv_energy_total": f32(12345000.0, order),
            "status": u32(6, order),
        },
    )
    assert found["pv_power"] == (Quality.VALID, Decimal(5000))
    assert found["house_consumption"] == (Quality.VALID, Decimal(600))
    assert found["battery_power"] == (Quality.VALID, Decimal(500))  # positive: charging
    assert found["pv_energy_total"] == (Quality.VALID, Decimal(12345))
    assert found["status"] == (Quality.VALID, "feed_in")


@pytest.mark.parametrize(("name", "order"), BOTH)
def test_roles_are_those_of_the_design_and_none_of_the_grid(name, order):
    loaded = profile(name)
    assert roles(loaded) == ROLES
    assert loaded.verification.value == "unverified"
    assert loaded.write_points() == {}


def test_the_two_orders_differ_in_nothing_else():
    def raw(name):
        data = yaml.safe_load((PLUGIN / "profiles" / f"{name}.yaml").read_text(encoding="utf-8"))
        del data["model"], data["defaults"]["word_order"], data["identify"]["model"]["pattern"]
        return data

    assert raw("plenticore") == raw("plenticore_sunspec")


@pytest.mark.parametrize(("name", "order"), BOTH)
def test_the_byte_order_of_the_device_becomes_its_model_text(name, order):
    # register 5 is a single register: it reads the same whatever the order
    assert evaluate(name, {"byte_order": u16(0)})["byte_order"] == (Quality.VALID, CDAB)
    assert evaluate(name, {"byte_order": u16(1)})["byte_order"] == (Quality.VALID, ABCD)


@pytest.mark.parametrize(
    ("chosen", "reported", "other"),
    [("plenticore", ABCD, "plenticore_sunspec"), ("plenticore_sunspec", CDAB, "plenticore")],
)
def test_the_wrong_order_is_told_and_the_right_profile_suggested(chosen, reported, other):
    found = report(chosen, reported)
    assert found.checks == ("model_mismatch",)
    assert found.suggestions == (other,)


@pytest.mark.parametrize(("name", "reported"), [("plenticore", CDAB), ("plenticore_sunspec", ABCD)])
def test_the_right_order_raises_no_check(name, reported):
    assert report(name, reported).checks == ()


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_no_number_is_unavailable_and_the_rest_stays(bad):
    found = evaluate(
        "plenticore", {"battery_temperature": f32(bad, "cdab"), "pv_power": f32(10.0, "cdab")}
    )
    assert found["battery_temperature"][0] is not Quality.VALID
    assert found["pv_power"][0] is Quality.VALID


def test_swapped_words_beyond_the_limits_are_not_published():
    # a safety net, not a guarantee: many swapped values look like small, plausible numbers
    swapped = f32(5006.0, "abcd")  # 459C 7000, read the other way round: about 1.6e29
    assert evaluate("plenticore", {"pv_power": swapped})["pv_power"][0] is not Quality.VALID


@pytest.mark.parametrize(("name", "order"), BOTH)
def test_requests_touch_only_named_registers(name, order):
    assert uncovered_registers(profile(name)) == []


@pytest.mark.parametrize(("name", "order"), BOTH)
def test_setup_suggests_port_and_unit_id(name, order):
    assert dict(profile(name).variants["modbus"].setup.defaults) == {"port": 1502, "address": 71}


ENERGIES = [
    (name, point)
    for name in ("plenticore", "plenticore_sunspec", "piko_ci")
    for point, found in profile(name).points.items()
    if found.entity is not None and found.entity.measurement_class == "energy"
]


@pytest.mark.parametrize(("name", "point"), ENERGIES)
def test_an_energy_counter_with_swapped_words_never_reaches_the_balance(name, point):
    # 12345 kWh read the other way round is about 6e15 kWh: counted once into the statistics,
    # it stays there for good
    order, swapped = ("abcd", "cdab") if name == "plenticore_sunspec" else ("cdab", "abcd")
    assert evaluate(name, {point: f32(12345000.0, swapped)})[point][0] is not Quality.VALID
    assert evaluate(name, {point: f32(900000.0, order)})[point] == (Quality.VALID, Decimal(900))


@pytest.mark.parametrize(
    ("point", "kwh"),
    [("energy_total", 5_000_000), ("energy_year", 500_000), ("energy_today", 2_000)],
)
def test_the_yields_of_the_largest_inverter_stay_within_the_limits(point, kwh):
    quality, value = evaluate("piko_ci", {point: f32(kwh * 1000.0, "cdab")})[point]
    assert (quality, value) == (Quality.VALID, Decimal(kwh))
