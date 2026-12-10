"""The Peacefair plugin reads a PZEM module through the platform: the registers of the documents,
the 32-bit values with the low word first, and only requests a real module would answer."""

from decimal import Decimal

import pytest
from test_growatt_setup import service_of
from test_kostal_reading import RecordingSlave

from confluxius.plugin_api.vocabulary import Quality
from tests.sim.profile_reading import read_with_the_app

DC_NAMES = ("voltage", "current", "power", "energy")
AC_NAMES = (*DC_NAMES, "frequency", "power_factor")
# 100.00 V, 1.00 A, 100.0 W (0x03E8 low word first), 12.345 kWh (0x3039 low word first)
DC = {0: 10000, 1: 100, 2: 1000, 3: 0, 4: 12345, 5: 0}
# 220.0 V, 1.000 A, 220.0 W, 12.345 kWh, 50.0 Hz, power factor 1.00, alarm status
AC = {0: 2200, 1: 1000, 2: 0, 3: 2200, 4: 0, 5: 12345, 6: 0, 7: 500, 8: 100, 9: 0}


def values_of(found):
    return {name: value for name, (_, value) in found.items()}


def test_a_dc_module_is_read_scaled_with_the_low_word_first(tmp_path):
    slave = RecordingSlave(1, inputs=DC)
    found = read_with_the_app(tmp_path, "peacefair", "pzem_003_017", slave, DC_NAMES)
    assert values_of(found) == {
        "voltage": Decimal(100),
        "current": Decimal(1),
        "power": Decimal(100),
        "energy": Decimal("12.345"),
    }
    assert slave.refused == []


def test_an_ac_module_is_read_scaled_with_the_low_word_first(tmp_path):
    slave = RecordingSlave(1, inputs=AC)
    found = read_with_the_app(tmp_path, "peacefair", "pzem_004t_v3", slave, AC_NAMES)
    assert values_of(found) == {
        "voltage": Decimal(220),
        "current": Decimal(1),
        "power": Decimal(220),
        "energy": Decimal("12.345"),
        "frequency": Decimal(50),
        "power_factor": Decimal(1),
    }
    assert slave.refused == []


@pytest.mark.parametrize(
    "profile,registers,names",
    [
        ("pzem_003_017", 6, DC_NAMES),
        ("pzem_004t_v3", 10, ("voltage", "current", "power", "energy")),
    ],
)
def test_a_module_without_load_gives_zeros_that_are_values_not_gaps(
    tmp_path, profile, registers, names
):
    slave = RecordingSlave(1, inputs=dict.fromkeys(range(registers), 0))
    # the limits start at 0, so a switched-off circuit (0 V, 0 A, 0 W, 0 kWh) is valid
    found = read_with_the_app(tmp_path, "peacefair", profile, slave, names)
    assert all(quality is Quality.VALID for quality, _ in found.values())
    assert values_of(found) == dict.fromkeys(names, Decimal(0))


def test_a_refusal_of_the_module_leaves_the_values_out_and_the_platform_alive(tmp_path):
    slave = RecordingSlave(1, inputs={})  # every register is refused with "illegal address"
    found = read_with_the_app(tmp_path, "peacefair", "pzem_003_017", slave, (), also=DC_NAMES)
    assert slave.refused != []
    assert all(quality is not Quality.VALID for quality, _ in found.values())


def test_the_wizard_offers_the_stop_bits_of_each_profile(tmp_path):
    plugin = next(p for p in service_of(tmp_path).plugins("de") if p["id"] == "peacefair")
    profiles = {p["key"]: p for p in plugin["profiles"]}
    assert list(profiles) == ["pzem_003_017", "pzem_004t_v3"]
    assert {p["verification"] for p in profiles.values()} == {"unverified"}
    assert [p["group"] for p in profiles.values()] == ["Gleichstrom", "Wechselstrom"]
    stop_bits = {key: p["variants"][0]["defaults"]["stopbits"] for key, p in profiles.items()}
    assert stop_bits == {"pzem_003_017": 2, "pzem_004t_v3": 1}
