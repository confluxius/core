"""The two battery profiles: from the answer of the device to the values of the platform."""

import asyncio
import struct
from decimal import Decimal

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.processing import evaluate_group
from confluxius.core.scheduler import point_addresses, reader_options
from confluxius.integrations.ble_bms.reading import BleBmsReader
from confluxius.integrations.bluetooth_battery.plugin import BluetoothBattery, recognize
from confluxius.plugin_api import PluginKind, Recognized
from confluxius.plugin_api.setup import check_setup
from confluxius.plugins.contract import check_plugin
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

FOLDER = BUILTIN_ROOT / "bluetooth_battery"
POWER_QUEEN = "power_queen_p24100bnn160"
HYSINCERE = "hysincere_hy24314b"
# recorded at a P-24100BNN160 (feedback of 2026-12-28)
RECORDED = bytes.fromhex(
    "000065019355aa0094650000de660000dc0cdb0cdc0cdc0cdc0cdc0cdb0cdc0c"
    "00000000000000000000000000000000000000000d000d000e00000000005e0e"
    "9828000000000000000000000000000000000000000000000000230067000000"
    "e90000009d5c000033"
)
CELLS = [f"cell_{n}" for n in range(1, 9)]
BOTH = {
    "soc", "voltage", "current", "power", *CELLS, "cell_voltage_min", "cell_voltage_max",
    "cell_voltage_delta", "temperature_1", "temperature_2",
}  # fmt: skip


def registers(**changes):
    """The data of a Hysincere answer, built from the description."""
    found = [0] * 62
    found[:8] = [3286] * 8
    found[32:34] = [54, 55]
    found[40:43] = [263, 29893, 381]
    found[49:51] = [8, 2]
    for name, value in changes.items():
        found[int(name[1:])] = value
    return struct.pack(">62H", *found)


def load(name):
    profile, problems = load_profile(
        FOLDER / "profiles" / f"{name}.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return profile


def outcomes(name, data):
    """Every value of the device, read as the platform reads it."""

    class Client:
        async def query(self, status):
            return data

    profile = load(name)
    variant = profile.variants["bluetooth"]
    reader = BleBmsReader()
    [request] = reader.plan(
        point_addresses(profile, variant, sorted(variant.points)), reader_options(variant)
    )
    raws = asyncio.run(reader.read(Client(), request))
    return evaluate_group(profile, variant, raws, last_valid={})


def values(name, data):
    found = outcomes(name, data)
    assert {point: o.quality for point, o in found.items() if o.quality != "valid"} == {}
    return {point: o.value for point, o in found.items()}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("P-24100BNN160-A1", Recognized("Power Queen P-24100BNN160", POWER_QUEEN)),
        ("HY24314B-03", Recognized("Hysincere HY24314B", HYSINCERE)),
        ("", None),
        ("P-24100", None),
        ("P-24100BNN100-1", None),
        ("Fernseher", None),
    ],
)
def test_recognize(name, expected):
    assert recognize(name) == expected


def test_power_queen_values():
    found = values(POWER_QUEEN, RECORDED)
    assert set(found) == BOTH | {"capacity_remaining", "capacity"}
    expected = {
        "soc": "35", "voltage": "26.334", "current": "0", "power": "0",
        "capacity_remaining": "36.78", "capacity": "103.92", "cell_1": "3.292",
        "cell_2": "3.291", "cell_voltage_min": "3.291", "cell_voltage_max": "3.292",
        "cell_voltage_delta": "0.001", "temperature_1": "13", "temperature_2": "13",
    }  # fmt: skip
    assert {name: found[name] for name in expected} == {
        name: Decimal(value) for name, value in expected.items()
    }


def test_hysincere_values():
    found = values(HYSINCERE, registers())
    assert set(found) == BOTH
    expected = {
        "soc": "38.1", "voltage": "26.3", "current": "-10.7", "power": "-281.41",
        "cell_8": "3.286", "cell_voltage_delta": "0", "temperature_1": "14",
        "temperature_2": "15",
    }  # fmt: skip
    assert {name: found[name] for name in expected} == {
        name: Decimal(value) for name, value in expected.items()
    }


def test_current_direction():
    for name in (POWER_QUEEN, HYSINCERE):
        for point in ("current", "power"):
            assert load(name).points[point].entity.sign_convention == "positive_charge"
    changed = bytearray(RECORDED)
    struct.pack_into("<i", changed, 48, -1250)
    assert values(POWER_QUEEN, bytes(changed))["current"] == Decimal("-1.25")


def test_implausible_values_are_not_numbers():
    changed = bytearray(RECORDED)
    struct.pack_into("<H", changed, 90, 101)
    struct.pack_into("<H", changed, 16, 0)
    found = outcomes(POWER_QUEEN, bytes(changed))
    assert found["soc"].quality == found["cell_1"].quality == "implausible"
    assert found["cell_2"].quality == "valid"
    # no smallest cell when one is missing
    assert found["cell_voltage_min"].quality != "valid"


def test_a_missing_sensor_is_no_temperature():
    assert outcomes(HYSINCERE, registers(r33=0))["temperature_2"].quality == "implausible"


def test_the_profiles_only_read_and_are_field_tested():
    for name in (POWER_QUEEN, HYSINCERE):
        profile = load(name)
        assert profile.write_points() == {}
        assert profile.verification.value == "field_tested"


def test_the_plugin_passes_the_contract_kit():
    assert [f for f in check_plugin(FOLDER) if f.severity != "info"] == []


def test_the_wizard_and_the_interval():
    assert check_setup(BluetoothBattery.wizard, None, PluginKind.DEVICE, 2) == []
    field = BluetoothBattery.settings_schema.fields["interval_seconds"]
    assert (field.minimum, field.maximum, field.default) == (30, 86400, 120)
