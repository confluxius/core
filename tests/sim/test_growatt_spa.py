"""The Growatt plugin reads an AC-coupled storage inverter (profile spa) through the platform, in both
ways over the network: two input groups (1000 on and 2000 on), the battery, the grid, the load."""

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
    "ac_power",
    "ac_frequency",
    "ac_voltage",
    "ac_current",
    "ac_energy_today",
    "ac_energy_total",
    "battery_soc",
    "battery_voltage",
    "battery_charge_power",
    "battery_discharge_power",
    "grid_import_power",
    "grid_export_power",
    "load_power",
    "battery_charge_energy",
    "extra_pv_energy_today",
    "extra_pv_energy_total",
)


def inverter(dtc=3701):
    """A storage inverter at noon: the registers 1000 to 1124 and 2000 to 2124, all defined."""
    inputs = dict.fromkeys(range(1000, 1125), 0) | dict.fromkeys(range(2000, 2125), 0)
    inputs.update(
        {
            2000: 1,  # normal
            2035: 0,
            2036: 15000,  # AC power 1500.0 W
            2037: 5001,  # 50.01 Hz
            2038: 2314,  # 231.4 V
            2039: 65,  # 6.5 A
            2053: 0,
            2054: 142,  # 14.2 kWh today
            2055: 1,
            2056: 0,  # 6553.6 kWh in total
            2104: 0,
            2105: 88,  # the external PV inverter: 8.8 kWh today
            2106: 0,
            2107: 12345,  # 1234.5 kWh in total
            1012: 15000,  # charging with 1500.0 W
            1013: 512,  # 51.2 V
            1014: 77,  # 77 %
            1030: 5000,  # export 500.0 W
            1038: 8000,  # load 800.0 W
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
        "  - {id: dach, plugin: growatt, profile: spa, variant: modbus,"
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
            last = entity_uid("growatt", "dach", "ac_power")  # the second request of the cycle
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
    assert found["inverter_status"] == "normal"
    assert found["ac_power"] == Decimal(1500)
    assert found["ac_frequency"] == Decimal("50.01")
    assert found["ac_voltage"] == Decimal("231.4")
    assert found["ac_current"] == Decimal("6.5")
    assert found["ac_energy_today"] == Decimal("14.2")
    assert found["ac_energy_total"] == Decimal("6553.6")  # the high half is 1
    assert found["battery_soc"] == Decimal(77)
    assert found["battery_voltage"] == Decimal("51.2")
    assert found["battery_charge_power"] == Decimal(1500)
    assert found["battery_discharge_power"] == Decimal(0)
    assert found["grid_import_power"] == Decimal(0)
    assert found["grid_export_power"] == Decimal(500)
    assert found["load_power"] == Decimal(800)
    assert found["battery_charge_energy"] == Decimal("432.1")
    assert found["extra_pv_energy_today"] == Decimal("8.8")
    assert found["extra_pv_energy_total"] == Decimal("1234.5")


def test_two_input_requests_per_cycle(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions[:3].count(4) == 2  # 1000 on and 2000 on, then the identity


def test_the_identity_fits_the_profile_and_gives_the_serial(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["identity"].identity.model == "3701"
    assert found["identity"].checks == ()
    assert found["identity"].identity.serial == SERIAL
