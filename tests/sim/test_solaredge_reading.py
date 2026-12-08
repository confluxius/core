"""The SolarEdge plugin reads an inverter through the platform. A SunSpec map has no holes, so the
simulated device answers every register of its model blocks and refuses everything else."""

import asyncio
import struct
from decimal import Decimal

from test_growatt_setup import service_of
from test_kostal_reading import RecordingSlave, put, put_text

from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from tests.ports import free_port
from tests.sim.profile_reading import read_with_the_app


def number(holding, address, value, registers=1):
    put(holding, address, (value & (2 ** (16 * registers) - 1)).to_bytes(2 * registers, "big"))


def low_word_first(holding, address, raw):
    put(holding, address, b"".join(raw[i : i + 2] for i in range(len(raw) - 2, -1, -2)))


def inverter(meter=True, battery=False):
    holding = dict.fromkeys(range(40000, 40109), 0)
    put_text(holding, 40020, "SE5000H-RW000BNN4", 16)
    put_text(holding, 40044, "0004.0020.0036", 8)
    put_text(holding, 40052, "7E000001", 16)
    for address, value in ((40083, 5120), (40100, 532), (40101, 1), (40103, 4250), (40106, -2)):
        number(holding, address, value)
    number(holding, 40093, 1234567, 2)
    number(holding, 40095, 1)
    number(holding, 40107, 4)
    if meter:
        holding |= dict.fromkeys(range(40121, 40243 + 1), 0)
        put_text(holding, 40155, "Export+Import", 8)
        number(holding, 40188, 203)
        number(holding, 40206, 150)
        number(holding, 40210, 1)
        number(holding, 40226, 23456, 2)
        number(holding, 40234, 65432, 2)
        number(holding, 40242, 2)
    if battery:
        holding |= dict.fromkeys(range(0xE16C, 0xE188), 0)
        for address, raw in (
            (0xE16C, struct.pack(">f", 23.5)),
            (0xE174, struct.pack(">f", 1500.0)),
            (0xE176, (1_100_000).to_bytes(8, "big")),
            (0xE17A, (1_234_500).to_bytes(8, "big")),
            (0xE184, struct.pack(">f", 64.5)),
            (0xE186, (3).to_bytes(4, "big")),
        ):
            low_word_first(holding, address, raw)
    return holding


def test_an_inverter_with_meter_is_read(tmp_path):
    slave = RecordingSlave(1, holding=inverter())
    wanted = ("ac_power", "dc_power", "grid_power", "grid_import_energy", "meter_kind")
    found = read_with_the_app(tmp_path, "solaredge", "se_without_battery", slave, wanted)
    assert {name: value for name, (_, value) in found.items()} == {
        "ac_power": Decimal(5120),
        "dc_power": Decimal(5320),
        "grid_power": Decimal(-1500),
        "grid_import_energy": Decimal("6543.2"),
        "meter_kind": "Export+Import",
    }
    assert slave.refused == []


def test_the_inverter_values_arrive_without_a_meter(tmp_path):
    found = read_with_the_app(
        tmp_path,
        "solaredge",
        "se_without_battery",
        RecordingSlave(1, holding=inverter(meter=False)),
        ("ac_power", "dc_power"),
        ("grid_power",),
    )
    assert found["ac_power"] == (Quality.VALID, Decimal(5120))
    assert found["grid_power"][0] is not Quality.VALID
    assert found["grid_power"][1] is None


def test_a_battery_is_read_and_the_pv_power_calculated(tmp_path):
    slave = RecordingSlave(1, holding=inverter(battery=True))
    wanted = ("pv_power", "battery_power", "battery_soc", "battery_charge_energy")
    found = read_with_the_app(tmp_path, "solaredge", "se_with_battery", slave, wanted)
    assert {name: value for name, (_, value) in found.items()} == {
        "pv_power": Decimal(6820),
        "battery_power": Decimal(1500),
        "battery_soc": Decimal("64.5"),
        "battery_charge_energy": Decimal("1234.5"),
    }
    assert slave.refused == []


def test_the_battery_profile_on_an_inverter_without_battery(tmp_path):
    found = read_with_the_app(
        tmp_path,
        "solaredge",
        "se_with_battery",
        RecordingSlave(1, holding=inverter()),
        ("ac_power", "grid_power"),
        ("pv_power", "battery_power"),
    )
    assert found["ac_power"] == (Quality.VALID, Decimal(5120))
    assert found["pv_power"][1] is None
    assert found["battery_power"][1] is None


def wizard_test(tmp_path, holding):
    async def run():
        port = free_port()
        server = await serve_tcp([ModbusSlave(1, holding=holding)], "127.0.0.1", port)
        try:
            return await service_of(tmp_path).test(
                {
                    "plugin": "solaredge",
                    "resource": {
                        "kind": "tcp",
                        "host": "127.0.0.1",
                        "port": port,
                        "mode": "modbus_tcp",
                    },
                    "settings": {},
                    "profile": "se_with_battery",
                    "variant": "modbus",
                    "address": 1,
                }
            )
        finally:
            server.close()
            await server.wait_closed()

    return asyncio.run(run())


def test_the_wizard_test_reads_the_device(tmp_path):
    answer = wizard_test(tmp_path, inverter(battery=True))
    assert answer["ok"] is True
    assert answer["identity"]["checks"] == []
    assert answer["profile_check"]["problem"] is None
    print(
        answer["items"][0]["stats"]["errors"],
        round(answer["items"][0]["stats"]["last_duration"], 1),
    )


def test_a_plant_without_a_meter_can_be_added(tmp_path):
    answer = wizard_test(tmp_path, inverter(meter=False))
    assert answer["ok"] is True
    found = {entity["point"]: entity["quality"] for entity in answer["entities"]}
    assert found["ac_power"] == "valid"
    assert "grid_power" not in found
