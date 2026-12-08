"""The Huawei plugin reads an inverter through the platform. The simulated device knows only the
registers the profiles name, so a request across a gap would be refused."""

import asyncio
from decimal import Decimal

import pytest
from test_growatt_setup import service_of
from test_kostal_reading import RecordingSlave, put, put_text

from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from tests.ports import free_port
from tests.sim.profile_reading import read_with_the_app


def number(holding, address, value, registers=1):
    put(holding, address, (value & (2 ** (16 * registers) - 1)).to_bytes(2 * registers, "big"))


def inverter(model="SUN2000-10KTL-M1"):
    holding = {}
    put_text(holding, 30000, model, 15)
    put_text(holding, 30015, "HV0000000001", 10)
    for address, value in ((32087, 425), (37022, 231), (37760, 645), (37762, 2)):
        number(holding, address, value)
    for address, value in ((32064, 5400), (32080, 3300), (32106, 876500), (32108, 987650)):
        number(holding, address, value, 2)
    for address, value in ((32114, 1530), (37113, 1200), (37119, 123450), (37121, 765430)):
        number(holding, address, value, 2)
    for address, value in ((37765, -800), (37780, 120000), (37782, 110000)):
        number(holding, address, value, 2)
    return holding


@pytest.mark.parametrize(
    ("profile", "model"),
    [("sun2000_m1", "SUN2000-10KTL-M1"), ("sun2000_map0", "SUN2000-10K-MAP0")],
)
def test_an_inverter_is_read_through_the_platform(tmp_path, profile, model):
    slave = RecordingSlave(1, holding=inverter(model))
    wanted = ("pv_power", "battery_power", "grid_power", "grid_export_energy", "model_name")
    found = read_with_the_app(tmp_path, "huawei", profile, slave, wanted)
    assert {name: value for name, (_, value) in found.items()} == {
        "pv_power": Decimal(5400),
        "battery_power": Decimal(-800),
        "grid_power": Decimal(-1200),
        "grid_export_energy": Decimal("1234.5"),
        "model_name": model,
    }
    assert slave.refused == []


def test_the_other_values_arrive_without_battery_and_meter(tmp_path):
    holding = {address: word for address, word in inverter().items() if address < 37000}
    found = read_with_the_app(
        tmp_path,
        "huawei",
        "sun2000_m1",
        RecordingSlave(1, holding=holding),
        ("pv_power", "ac_power"),
        ("battery_power", "grid_power"),
    )
    assert found["pv_power"] == (Quality.VALID, Decimal(5400))
    assert found["ac_power"] == (Quality.VALID, Decimal(3300))
    for name in ("battery_power", "grid_power"):
        assert found[name][0] is not Quality.VALID
        assert found[name][1] is None


async def wizard_test(service, profile, holding):
    port = free_port()
    server = await serve_tcp([ModbusSlave(1, holding=holding)], "127.0.0.1", port)
    try:
        return await service.test(
            {
                "plugin": "huawei",
                "resource": {
                    "kind": "tcp",
                    "host": "127.0.0.1",
                    "port": port,
                    "mode": "modbus_tcp",
                },
                "settings": {},
                "profile": profile,
                "variant": "modbus",
                "address": 1,
            }
        )
    finally:
        server.close()
        await server.wait_closed()


def test_the_wizard_test_reads_the_device(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), "sun2000_m1", inverter()))
    assert answer["ok"] is True
    assert answer["identity"]["checks"] == []
    assert answer["profile_check"]["problem"] is None


def test_the_wizard_points_out_the_other_generation(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), "sun2000_map0", inverter()))
    assert answer["identity"]["checks"] == ["model_mismatch"]


def test_a_plant_without_battery_and_meter_can_still_be_added(tmp_path):
    """The device refuses the registers of what it does not have."""
    holding = {address: word for address, word in inverter().items() if address < 37000}
    answer = asyncio.run(wizard_test(service_of(tmp_path), "sun2000_m1", holding))
    assert answer["ok"] is True
    found = {entity["point"]: entity["quality"] for entity in answer["entities"]}
    assert found["pv_power"] == "valid"
    assert not [p for p in found if p.startswith(("battery_", "grid_"))]  # simply not listed
