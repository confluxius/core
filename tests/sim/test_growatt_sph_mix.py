"""The Growatt plugin reads a single-phase hybrid inverter (profile sph_mix) through the platform,
in both ways over the network: two input blocks (0 to 105, 1000 to 1059), the battery, the grid, the load."""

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
    "ac_frequency",
    "battery_soc",
    "battery_voltage",
    "battery_charge_power",
    "battery_discharge_power",
    "grid_import_power",
    "grid_export_power",
    "load_power",
    "grid_export_energy",
    "battery_charge_energy",
)


def inverter(dtc=3501):
    """A hybrid inverter at noon: the registers 0 to 124 and 1000 to 1124, all defined."""
    inputs = dict.fromkeys(range(125), 0) | dict.fromkeys(range(1000, 1125), 0)
    inputs.update(
        {
            1: 0,
            2: 40000,  # PV power 4000.0 W
            35: 0,
            36: 30000,  # AC power 3000.0 W
            37: 5001,  # 50.01 Hz
            1000: 6,  # mode 6: normal
            1012: 15000,  # charging with 1500.0 W
            1013: 512,  # 51.2 V
            1014: 77,  # 77 %
            1030: 12000,  # export 1200.0 W
            1038: 8000,  # load 800.0 W
            1050: 1,  # export total: the high half is 1, 6553.6 kWh
            1059: 4321,  # charged in total 432.1 kWh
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
        "  - {id: dach, plugin: growatt, profile: sph_mix, variant: modbus,"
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
    assert found["pv_power"] == Decimal(4000)
    assert found["ac_power"] == Decimal(3000)
    assert found["ac_frequency"] == Decimal("50.01")
    assert found["battery_soc"] == Decimal(77)
    assert found["battery_voltage"] == Decimal("51.2")
    assert found["battery_charge_power"] == Decimal(1500)
    assert found["battery_discharge_power"] == Decimal(0)
    assert found["grid_import_power"] == Decimal(0)
    assert found["grid_export_power"] == Decimal(1200)
    assert found["load_power"] == Decimal(800)
    assert found["grid_export_energy"] == Decimal("6553.6")
    assert found["battery_charge_energy"] == Decimal("432.1")
    assert found["inverter_status"] == "normal"


def test_two_input_requests_and_the_identity(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions.count(4) >= 2
    assert functions[:3].count(4) + functions[:3].count(3) == 3  # a cycle: 4, 4 and the identity
    assert functions.count(3) >= 1


def test_the_identity_fits_the_profile_and_gives_the_serial(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "3501"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
