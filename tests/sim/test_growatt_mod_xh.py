"""The Growatt plugin reads a MOD/MID TL3-XH three-phase hybrid inverter (profile mod_tl3_xh) through
the platform, in both ways over the network: three phases, the battery, the grid, two input requests."""

import asyncio
from decimal import Decimal

import pytest
from test_growatt_min_xh import inverter as min_xh_inverter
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
    "ac_voltage_l1",
    "ac_voltage_l2",
    "ac_voltage_l3",
    "ac_current_l1",
    "ac_current_l2",
    "ac_current_l3",
    "battery_soc",
    "battery_discharge_power",
    "grid_import_power",
    "load_power",
)


def inverter(dtc=5400):
    """A three-phase hybrid inverter at noon: the registers 3000 to 3249, all defined."""
    inputs, holding = min_xh_inverter(dtc)
    inputs.update(
        {
            3026: 2314,  # L1 231.4 V
            3027: 46,  # L1 4.6 A
            3030: 2301,  # L2 230.1 V
            3031: 47,
            3034: 2290,  # L3 229.0 V
            3035: 48,
        }
    )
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
        "  - {id: dach, plugin: growatt, profile: mod_tl3_xh, variant: modbus,"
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
            soc = entity_uid("growatt", "dach", "battery_soc")
            await wait_until(lambda: app.states.get(soc) is not None, 30)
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
    assert found["inverter_status"] == "on_grid"
    assert found["pv_power"] == Decimal(4000)
    assert found["ac_power"] == Decimal(3000)
    assert found["ac_voltage_l1"] == Decimal("231.4")
    assert found["ac_voltage_l2"] == Decimal("230.1")
    assert found["ac_voltage_l3"] == Decimal("229.0")
    assert found["ac_current_l1"] == Decimal("4.6")
    assert found["ac_current_l2"] == Decimal("4.7")
    assert found["ac_current_l3"] == Decimal("4.8")
    assert found["battery_soc"] == Decimal(77)
    assert found["battery_discharge_power"] == Decimal(2000)
    assert found["grid_import_power"] == Decimal(500)
    assert found["load_power"] == Decimal(3500)


def test_two_input_requests_per_cycle(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions[:3].count(4) == 2


def test_the_identity_fits_the_profile_and_gives_the_serial(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "5400"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
