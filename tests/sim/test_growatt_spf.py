"""The Growatt plugin reads an off-grid inverter (profile spf) through the platform, in both ways
over the network: one input block, a signed 32-bit battery power, and never a register from 30000."""

import asyncio
from decimal import Decimal

import pytest
from test_growatt_reading import CountingSlave, text_words
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.simulator.tcp import serve_tcp

FIRMWARE = "AB1.23"
SERIAL = "XY12345678"
NAMES = (
    "inverter_status",
    "pv1_voltage",
    "pv1_power",
    "pv_power",
    "pv_energy_total",
    "output_power",
    "output_voltage",
    "output_frequency",
    "grid_voltage",
    "battery_voltage",
    "battery_soc",
    "battery_net_power",
    "load_percent",
    "inverter_temperature",
    "battery_discharge_energy_total",
)


def inverter(dtc=3401):
    """An off-grid inverter at noon: the registers 0 to 124 and the identity."""
    inputs = dict.fromkeys(range(125), 0)
    inputs.update(
        {
            0: 5,  # PV charge
            1: 3500,  # PV1 350.0 V
            3: 0,
            4: 22000,  # PV1 2200.0 W
            5: 0,
            6: 10000,  # PV2 1000.0 W
            50: 0,
            51: 500,  # PV1 50.0 kWh in total
            54: 0,
            55: 300,  # PV2 30.0 kWh in total
            9: 0,
            10: 15000,  # output 1500.0 W
            17: 5120,  # 51.20 V
            18: 88,  # 88 %
            22: 2300,  # 230.0 V
            23: 5000,  # 50.00 Hz
            20: 0,  # no grid
            27: 250,  # 25.0 %
            25: 456,  # 45.6 degrees
            62: 0,
            63: 1234,  # discharged in total 123.4 kWh
            77: 0xFFFF,
            78: 47536,  # -1800.0 W: charging (the 32-bit value 0xFFFFB9B0 is -18000 steps of 0.1 W)
        }
    )
    holding = dict.fromkeys(range(9, 44), 0)
    holding.update(dict(zip(range(9, 12), text_words(FIRMWARE), strict=True)))
    holding.update(dict(zip(range(23, 28), text_words(SERIAL), strict=True)))
    holding[43] = dtc
    return inputs, holding


class WatchingSlave(CountingSlave):
    """Also remembers the highest register it was asked for."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.highest = 0
        self.reads = []

    def handle(self, pdu):
        if pdu[0] in (3, 4) and len(pdu) >= 5:
            start, count = int.from_bytes(pdu[1:3], "big"), int.from_bytes(pdu[3:5], "big")
            self.highest = max(self.highest, start + count - 1)
            self.reads.append((start, count))
        return super().handle(pdu)


def run(tmp_path, serial_bus):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    adapter = "modbus_rtu, serial_bus: true" if serial_bus else "modbus_tcp"
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: {adapter},"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dach, plugin: growatt, profile: spf, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    inputs, holding = inverter()
    slave = WatchingSlave(1, inputs=inputs, holding=holding)
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port, rtu=serial_bus)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            last = entity_uid("growatt", "dach", "battery_net_power")  # in the second read
            await wait_until(lambda: app.states.get(last) is not None, 30)
            for name in NAMES:
                found[name] = app.states.get(entity_uid("growatt", "dach", name)).value
            found["identity"] = app.plugins.facts.identity("dach")
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found, slave


@pytest.mark.parametrize("serial_bus", [False, True], ids=["modbus_tcp", "rtu_over_tcp"])
def test_the_core_set_is_read_in_both_modes(tmp_path, serial_bus):
    found, _ = run(tmp_path, serial_bus)
    assert found["inverter_status"] == "pv_charge"
    assert found["pv1_voltage"] == Decimal(350)
    assert found["pv1_power"] == Decimal(2200)
    assert found["pv_power"] == Decimal(3200)  # both strings: the role sits on the sum
    assert found["pv_energy_total"] == Decimal(80)
    assert found["output_power"] == Decimal(1500)
    assert found["output_voltage"] == Decimal(230)
    assert found["output_frequency"] == Decimal(50)
    assert found["battery_voltage"] == Decimal("51.2")
    assert found["battery_soc"] == Decimal(88)
    assert found["load_percent"] == Decimal(25)
    assert found["inverter_temperature"] == Decimal("45.6")
    assert found["battery_discharge_energy_total"] == Decimal("123.4")


def test_the_battery_power_is_signed_negative_is_charging(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["battery_net_power"] == Decimal(-1800)


def test_every_read_is_at_most_45_registers_in_one_window_and_never_from_30000(tmp_path):
    _, slave = run(tmp_path, False)
    assert slave.reads
    for start, count in slave.reads:
        assert count <= 45
        assert start // 45 == (start + count - 1) // 45  # the document: a multiple of 45
    assert slave.highest < 1000  # a device of this family resets when 30000 is read


def test_the_identity_fits_the_profile_and_gives_the_serial(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "3401"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
