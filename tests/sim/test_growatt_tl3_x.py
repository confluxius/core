"""The Growatt plugin reads a three-phase inverter (profile tl3_x) through the platform, in both
ways over the network, in one request for the measurements."""

import asyncio
from decimal import Decimal

import pytest
from test_growatt_reading import CountingSlave, text_words
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.simulator.tcp import serve_tcp

FIRMWARE = "AB1.23"
SERIAL = "XY12345678"  # five registers of two characters
NAMES = (
    "ac_power",
    "pv_power",
    "ac_frequency",
    "ac_voltage_l1",
    "ac_voltage_l2",
    "ac_voltage_l3",
    "ac_current_l1",
    "ac_current_l2",
    "ac_current_l3",
    "energy_today",
    "energy_total",
    "inverter_temperature",
    "inverter_status",
)


def inverter(dtc=5001):
    """A three-phase inverter at noon: the input registers 0 to 124 (a hole would break the block)."""
    inputs = dict.fromkeys(range(125), 0)
    inputs.update(
        {
            0: 1,  # normal
            1: 1,
            2: 32464,  # PV power 9800.0 W: 98000 is 1 * 65536 + 32464
            35: 0,
            36: 32140,  # AC power 3214.0 W
            37: 5002,  # 50.02 Hz
            38: 2314,  # L1 231.4 V
            39: 46,  # L1 4.6 A
            42: 2301,  # L2 230.1 V
            43: 47,
            46: 2290,  # L3 229.0 V
            47: 48,
            53: 0,
            54: 142,  # 14.2 kWh today
            55: 1,
            56: 0,  # 6553.6 kWh total: the high half counts
            93: 456,  # 45.6 degrees
        }
    )
    holding = dict.fromkeys(range(9, 44), 0)
    holding.update(dict(zip(range(9, 12), text_words(FIRMWARE), strict=True)))
    holding.update(dict(zip(range(23, 28), text_words(SERIAL), strict=True)))
    holding[43] = dtc
    return inputs, holding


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
        "  - {id: dach, plugin: growatt, profile: tl3_x, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    inputs, holding = inverter()
    slave = CountingSlave(1, inputs=inputs, holding=holding)
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port, rtu=serial_bus)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            ac_power = entity_uid("growatt", "dach", "ac_power")
            await wait_until(lambda: app.states.get(ac_power) is not None, 20)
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
    assert found["ac_power"] == Decimal(3214)
    assert found["pv_power"] == Decimal(9800)
    assert found["ac_frequency"] == Decimal("50.02")
    assert found["ac_voltage_l1"] == Decimal("231.4")
    assert found["ac_voltage_l2"] == Decimal("230.1")
    assert found["ac_voltage_l3"] == Decimal("229.0")
    assert found["ac_current_l1"] == Decimal("4.6")
    assert found["ac_current_l2"] == Decimal("4.7")
    assert found["ac_current_l3"] == Decimal("4.8")
    assert found["energy_today"] == Decimal("14.2")
    assert found["energy_total"] == Decimal("6553.6")  # the high half is 1: 65536 / 10
    assert found["inverter_temperature"] == Decimal("45.6")
    assert found["inverter_status"] == "on_grid"


def test_the_measurements_are_one_input_request_per_cycle(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions.count(4) == 1  # all of 0 to 105 in one block
    assert functions.count(3) >= 1  # the identity


def test_the_identity_fits_the_profile(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "5001"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
