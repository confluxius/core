"""The Growatt plugin reads a MIN TL-XH hybrid inverter (profile min_tl_xh) through the platform, in
both ways over the network: two input requests (3000 on and 3127 on), the battery, the grid."""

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
    "pv_power",
    "ac_power",
    "battery_soc",
    "battery_voltage",
    "battery_charge_power",
    "battery_discharge_power",
    "grid_import_power",
    "grid_export_power",
    "load_power",
    "battery_charge_energy",
    "battery_discharge_energy",
)


def inverter(dtc=5100):
    """A hybrid inverter at noon: the registers 3000 to 3249, all defined."""
    inputs = dict.fromkeys(range(3000, 3250), 0)
    inputs.update(
        {
            3000: 0x0101,  # mode 1, state 1: on grid
            3001: 0,
            3002: 40000,  # PV power 4000.0 W
            3023: 0,
            3024: 30000,  # AC power 3000.0 W
            3041: 0,
            3042: 5000,  # from the grid 500.0 W
            3043: 0,
            3044: 0,
            3045: 0,
            3046: 35000,  # load 3500.0 W
            3127: 0,
            3128: 1234,  # discharged in total 123.4 kWh
            3131: 0,
            3132: 4321,  # charged in total 432.1 kWh
            3169: 5120,  # 51.20 V
            3171: 77,  # 77 %
            3178: 0,
            3179: 20000,  # discharging with 2000.0 W
            3180: 0,
            3181: 0,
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
        "  - {id: dach, plugin: growatt, profile: min_tl_xh, variant: modbus,"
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
    assert found["inverter_status"] == "on_grid"  # the high byte is a mode, not part of the state
    assert found["pv_power"] == Decimal(4000)
    assert found["ac_power"] == Decimal(3000)
    assert found["battery_soc"] == Decimal(77)
    assert found["battery_voltage"] == Decimal("51.2")
    assert found["battery_discharge_power"] == Decimal(2000)
    assert found["battery_charge_power"] == Decimal(0)
    assert found["grid_import_power"] == Decimal(500)
    assert found["grid_export_power"] == Decimal(0)
    assert found["load_power"] == Decimal(3500)
    assert found["battery_discharge_energy"] == Decimal("123.4")
    assert found["battery_charge_energy"] == Decimal("432.1")


def test_two_input_requests_per_cycle(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions.count(4) >= 2
    assert functions[:3].count(4) == 2  # 3000 to 3106 and 3127 to 3181, then the identity


def test_the_identity_fits_the_profile_and_gives_the_serial(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "5100"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
