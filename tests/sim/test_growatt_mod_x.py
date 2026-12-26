"""The Growatt plugin reads a MOD TL3-X three-phase inverter without a battery (profile mod_tl3_x)
through the platform, in both ways over the network: three phases in one input request."""

import asyncio
from decimal import Decimal

import pytest
from test_growatt_mod_xh import inverter as mod_xh_inverter
from test_growatt_reading import CountingSlave
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.simulator.tcp import serve_tcp

SERIAL = "XY12345678"
NAMES = (
    "inverter_status",
    "pv_power",
    "ac_power",
    "ac_frequency",
    "ac_voltage_l1",
    "ac_voltage_l2",
    "ac_voltage_l3",
    "ac_current_l1",
    "ac_current_l2",
    "ac_current_l3",
    "energy_today",
    "inverter_temperature",
)


def inverter(dtc=5002):
    """A three-phase inverter at noon: the registers 3000 to 3249 (the battery ones stay unused)."""
    inputs, holding = mod_xh_inverter(dtc)
    inputs.update({3025: 5002, 3049: 0, 3050: 142, 3093: 456})  # 50.02 Hz, 14.2 kWh, 45.6 degrees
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
        "  - {id: dach, plugin: growatt, profile: mod_tl3_x, variant: modbus,"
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
            first = entity_uid("growatt", "dach", "ac_power")
            await wait_until(lambda: app.states.get(first) is not None, 30)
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
    assert found["inverter_status"] == "on_grid"  # the high byte is a mode, not part of the state
    assert found["pv_power"] == Decimal(4000)
    assert found["ac_power"] == Decimal(3000)
    assert found["ac_frequency"] == Decimal("50.02")
    assert found["ac_voltage_l1"] == Decimal("231.4")
    assert found["ac_voltage_l2"] == Decimal("230.1")
    assert found["ac_voltage_l3"] == Decimal("229.0")
    assert found["ac_current_l1"] == Decimal("4.6")
    assert found["ac_current_l2"] == Decimal("4.7")
    assert found["ac_current_l3"] == Decimal("4.8")
    assert found["energy_today"] == Decimal("14.2")
    assert found["inverter_temperature"] == Decimal("45.6")


def test_one_input_request_per_cycle(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions.count(4) == 1


def test_the_identity_fits_the_profile_and_gives_the_serial(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "5002"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
