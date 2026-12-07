"""The Kostal plugin reads a PLENTICORE and a Smart Energy Meter through the platform. The
simulator stands in for the devices and, like the meter, answers a register nobody put there with
the exception "illegal data address"."""

import asyncio
import struct
from decimal import Decimal

from test_growatt_setup import service_of
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp


def put(registers, address, raw):
    for i in range(len(raw) // 2):
        registers[address + i] = int.from_bytes(raw[2 * i : 2 * i + 2], "big")


def put_float(registers, address, value):
    """A float as the inverter sends it from the factory: the low word first."""
    raw = struct.pack(">f", value)
    put(registers, address, raw[2:] + raw[:2])


def put_text(registers, address, value, count):
    put(registers, address, value.encode("ascii").ljust(2 * count, b"\0"))


def inverter():
    """A PLENTICORE in the factory byte order, with every register of the profile."""
    holding = {5: 0, 56: 6, 57: 0, 514: 64, 582: 0xFE0C}  # -500: the battery charges
    put_text(holding, 38, "01.30", 8)
    put_text(holding, 559, "90300ABC", 16)
    put_text(holding, 768, "PLENTICORE plus", 32)
    floats = {106: 100, 108: 200, 116: 300, 172: 4800, 214: 21, 252: -1000, 320: 12345000,
              322: 5000, 324: 900000, 1046: 2000, 1048: 1000, 1056: 12345000, 1066: 5000}  # fmt: skip
    for address, value in floats.items():
        put_float(holding, address, float(value))
    return holding


def meter():
    holding = {8193: 0x4852, 8195: 0x0206}
    put_text(holding, 8212, "KSEM", 16)
    put_text(holding, 8228, "72000001", 16)
    put(holding, 0, (0).to_bytes(4, "big") + (15000).to_bytes(4, "big"))
    put(holding, 512, (123450000).to_bytes(8, "big") + (10000).to_bytes(8, "big"))
    return holding


class RecordingSlave(ModbusSlave):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.refused = []

    def handle(self, pdu):
        answer = super().handle(pdu)
        if answer[0] & 0x80:
            self.refused.append(struct.unpack(">HH", pdu[1:5]))
        return answer


def read_through_the_platform(tmp_path, slave, profile, wanted, other=()):
    """The values of `wanted` once all are there, and those of `other` as they are then."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: dach, plugin: kostal, profile: {profile}, variant: modbus,"
        f" connection: {{resource: sim, address: {slave.unit}}}}}\n",
        encoding="utf-8",
    )
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("kostal", "dach", name) for name in (*wanted, *other)}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 30)
            for name, uid in uids.items():
                found[name] = app.states.get(uid).value if good(name) else None
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found


PLANT = ("pv_power", "house_consumption", "battery_power", "status", "firmware")


def test_a_plenticore_is_read_with_unit_71(tmp_path):
    slave = RecordingSlave(71, holding=inverter())
    found = read_through_the_platform(tmp_path, slave, "plenticore", PLANT)
    assert found == {
        "pv_power": Decimal(5000),
        "house_consumption": Decimal(600),
        "battery_power": Decimal(500),
        "status": "feed_in",
        "firmware": "01.30",
    }
    assert slave.refused == []


def test_a_register_an_older_firmware_refuses_costs_only_its_value(tmp_path):
    holding = inverter()
    del holding[214], holding[215]
    slave = RecordingSlave(71, holding=holding)
    found = read_through_the_platform(
        tmp_path, slave, "plenticore", PLANT, other=("battery_temperature",)
    )
    assert found["pv_power"] == Decimal(5000)
    assert found["battery_temperature"] is None
    assert {start for start, _ in slave.refused} == {214}


def test_the_meter_is_read_without_touching_a_register_it_does_not_know(tmp_path):
    slave = RecordingSlave(1, holding=meter())
    wanted = ("grid_power", "grid_import_energy", "grid_export_energy", "firmware")
    found = read_through_the_platform(tmp_path, slave, "ksem", wanted)
    assert found == {
        "grid_power": Decimal(-1500),
        "grid_import_energy": Decimal(12345),
        "grid_export_energy": Decimal(1),
        "firmware": "2.6",
    }
    assert slave.refused == []


async def wizard_test(service, profile):
    """The wizard's test of `profile` against the simulated PLENTICORE."""
    port = free_port()
    server = await serve_tcp([ModbusSlave(71, holding=inverter())], "127.0.0.1", port)
    try:
        return await service.test(
            {
                "plugin": "kostal",
                "resource": {
                    "kind": "tcp",
                    "host": "127.0.0.1",
                    "port": port,
                    "mode": "modbus_tcp",
                },
                "settings": {},
                "profile": profile,
                "variant": "modbus",
                "address": 71,
            }
        )
    finally:
        server.close()
        await server.wait_closed()


def test_the_wizard_test_knows_the_device(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), "plenticore"))
    assert answer["ok"] is True
    assert answer["identity"]["checks"] == []


def test_the_wrong_byte_order_is_warned_about_and_the_right_profile_suggested(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), "plenticore_sunspec"))
    assert "model_mismatch" in answer["identity"]["checks"]
    assert answer["identity"]["suggestions"] == ["plenticore"]
