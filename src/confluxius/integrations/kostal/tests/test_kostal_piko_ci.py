"""PIKO CI: no battery, and a byte order the manufacturer's document does not name (assumed as
on the PIKO IQ from the factory)."""

from decimal import Decimal

from kostal_helpers import (
    evaluate,
    f32,
    profile,
    report,
    roles,
    u32,
    uncovered_registers,
)

from confluxius.plugin_api.vocabulary import Quality


def test_values_of_a_plant():
    found = evaluate(
        "piko_ci",
        {
            "pv_power": f32(5000.0, "cdab"),
            "home_from_grid": f32(200.0, "cdab"),
            "home_from_pv_helper": f32(300.0, "cdab"),
            "house_consumption": f32(200.0, "cdab"),
            "status": u32(6, "cdab"),
        },
    )
    assert found["pv_power"] == (Quality.VALID, Decimal(5000))
    assert found["house_consumption"] == (Quality.VALID, Decimal(500))
    assert found["status"] == (Quality.VALID, "feed_in")


def test_a_large_inverter_is_within_the_limits():
    found = evaluate("piko_ci", {"pv_power": f32(110000.0, "cdab")})
    assert found["pv_power"] == (Quality.VALID, Decimal(110000))


def test_roles_are_those_of_the_design_and_there_is_no_battery():
    loaded = profile("piko_ci")
    assert roles(loaded) == {"pv_power": "pv_production", "energy_total": "pv_production"}
    assert not [name for name in loaded.points if name.startswith("battery")]
    assert loaded.verification.value == "unverified"


def test_the_inverter_raises_no_check():
    assert report("piko_ci", "PIKO CI").checks == ()


def test_it_is_not_suggested_for_a_plenticore():
    found = report("plenticore", "PLENTICORE/PIKO IQ (ABCD)")
    assert found.suggestions == ("plenticore_sunspec",)


def test_requests_touch_only_named_registers():
    assert uncovered_registers(profile("piko_ci")) == []


def test_setup_suggests_port_and_unit_id():
    setup = profile("piko_ci").variants["modbus"].setup
    assert dict(setup.defaults) == {"port": 1502, "address": 71}
